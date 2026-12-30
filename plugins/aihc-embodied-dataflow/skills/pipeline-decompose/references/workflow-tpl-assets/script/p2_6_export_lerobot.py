# Copyright 2026 Baidu, Inc. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""P2 · 算子6 导出 LeRobot v3.0（ExportToLeRobotV30，CPU）路 C 模式：aihc_udf 分片写 + 主进程 merge.

pipeline P2 的最终产物是 ``--out`` 指向的 v3.0 数据集目录（PFS/BOS 挂载路径）；
``--output`` 只写一份导出结果小结（JSONL）。

**架构说明（路 C）**：
    走完整 aihc_udf(Ray + daft) 分布式模型：每个 UDF batch 写一个独立 shard
    (``<out>_shard_<...>``，batch 内 add_frame + save_episode + finalize
    全走完），主脚本 ``ds.collect()`` 后拿到所有 shard 路径去重，用
    ``merge_shards_to_final`` 合并到最终 ``--out``（复用 lerobot 的
    aggregate_datasets，中间 concat 依赖镜像内修补过的 ffmpeg 实现）。
    此模式与 P4/P5 ``ConvertRldsToLerobot + merge_splits`` 的做法完全对齐。

独立运行：
    python <path>/steps/p2_6_export_lerobot.py --input tmp_data/p2/s5_segments.jsonl \\
        --out output_data/p2/lerobot --repo-id human_demo_v3 --output tmp_data/p2/s6_export.jsonl
输入列：clip, action_smooth, state, task。
"""

from __future__ import annotations

import argparse
import os
import shutil

from daft.aihc.common.pipeline import (init_runtime, partitions_for, read_rows,
                                        to_pydict, write_rows)


def main() -> None:
    """解析命令行参数并执行 LeRobot v3.0 导出。没有可合并的分片或 Parquet 文件尾校验失败时抛出 RuntimeError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="上一算子输出 JSONL（含 clip/action_smooth/state/task）")
    ap.add_argument("--out", required=True, help="LeRobot v3.0 数据集**最终**输出目录（pipeline 最终产物；shard 写在同级 <out>_shard_*）")
    ap.add_argument("--output", required=True, help="导出结果小结 JSONL")
    ap.add_argument("--repo-id", default="human_demo_v3")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--use-videos", action="store_true")
    ap.add_argument("--vcodec", default="h264")
    ap.add_argument("--encoder-threads", type=int, default=None)
    args = ap.parse_args()

    rows = read_rows(args.input)
    if os.path.exists(args.out):
        shutil.rmtree(args.out)
    # 清残留 shard，避免上一次异常终止的脏数据参与 merge
    parent = os.path.dirname(os.path.abspath(args.out)) or "."
    base = os.path.basename(os.path.abspath(args.out))
    for name in os.listdir(parent):
        if name.startswith(f"{base}_shard_"):
            shutil.rmtree(os.path.join(parent, name), ignore_errors=True)

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.export_to_lerobot_v30 import ExportToLeRobotV30, merge_shards_to_final

    if not rows:
        write_rows(args.output, [])
        print(f"[P2-export] empty input -> {args.out}")
        return

    n = partitions_for(len(rows))
    ds = daft.from_pydict(
        to_pydict(rows, ["clip", "action_smooth", "state", "task"])
    ).into_partitions(n)

    export_video = col("clip") if args.use_videos else col("task")
    ds = ds.with_column(
        "export_result",
        aihc_udf(ExportToLeRobotV30,
                 construct_args={"output_path": args.out, "repo_id": args.repo_id, "fps": args.fps,
                                 "robot_type": "generic_hand", "action_dim": 7,
                                 "use_videos": args.use_videos, "vcodec": args.vcodec,
                                 "encoder_threads": args.encoder_threads,
                                 "fail_on_error": True},
                 num_cpus=1, num_gpus=0, batch_size=1, concurrency=1, use_process=False)(
            export_video, col("action_smooth"), col("state"), col("task")),
    )

    result = ds.collect().to_pylist()

    # 每行 export_result 是 shard 目录；去重后就是本次运行的所有 shard。
    shard_dirs = [r["export_result"] for r in result if r["export_result"]]
    seen = []
    for sp in shard_dirs:
        if sp not in seen:
            seen.append(sp)

    ok = len(shard_dirs)
    print(f"[P2-export] 分片写入 {ok}/{len(result)} episodes -> {len(seen)} shard(s)")

    if not seen:
        raise RuntimeError("[P2-export] 没有可 merge 的 shard，产物失败")

    # 主进程 merge shards -> 最终 args.out（受 ffmpeg concat patch 保护）
    print(f"[P2-export] merging {len(seen)} shards -> {args.out} ...")
    merge_shards_to_final(shard_dirs=seen, repo_id=args.repo_id, output_dir=args.out, cleanup=True)

    # 校验：产物 parquet footer 一定要是 PAR1（fail-loud，不允许假成功）
    _verify_final_output(args.out)

    write_rows(args.output, [{"export_result": args.out} for _ in result])
    print(f"[P2-export] exported {ok}/{len(result)} episodes -> {args.out} (repo_id={args.repo_id})")


def _verify_final_output(out_root: str) -> None:
    """检查参数 out_root 指向的导出目录，数据分片文件尾不是 PAR1 时抛出 RuntimeError。"""
    import glob
    bad: list = []
    for p in glob.glob(os.path.join(out_root, "data", "*", "*.parquet")):
        with open(p, "rb") as f:
            f.seek(-4, 2)
            tail = f.read(4)
        if tail != b"PAR1":
            bad.append((p, tail.hex()))
    if bad:
        details = "\n  ".join(f"{p}: tail={t}" for p, t in bad)
        raise RuntimeError(f"P2 export 产物 parquet footer 校验失败:\n  {details}")
    print(f"[P2-export] parquet footer 校验通过（{out_root}）")


if __name__ == "__main__":
    main()