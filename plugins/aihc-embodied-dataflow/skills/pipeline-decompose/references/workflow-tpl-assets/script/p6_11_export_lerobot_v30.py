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

"""P6 · 算子11 导出 LeRobot v3.0（ExportToLeRobotV30，CPU）.

**最终物化算子**（视频治理主干 s01..s10 之后）——把治理完的样本
按 LeRobot v3.0 数据集格式落盘，供下游模仿学习 / VLA / Cosmos3 训练直接使用。
与 s10 WebDataset shard 并列的另一种物化形态：shard 面向 WebDataset DataLoader
（图/视文本对训练），LeRobot v3.0 面向具身 policy 训练（episode 级 action/state/video 三元组）。

- 仅对 ``keep=True`` 的行导出（不使用 judge_faith 阈值）。
- 输入列容错：``video`` 优先，退化到 ``clip`` / ``url``。
- 视频类样本：``action`` / ``state`` 若上游未打，允许为空占位（下游脚本按需
  补 dummy）。

架构走 P2 相同的路 C（``aihc_udf`` 分片写 + 主进程 merge），复用
``daft.aihc.functions.embodied.export_to_lerobot_v30`` 里的 ``ExportToLeRobotV30``
与 ``merge_shards_to_final``。

**资源控制**：4 个统一参数全部生效（透传给 aihc_udf）。
默认 ``--batch-size=1``（一次导出一个 episode，符合 lerobot 分片写盘语义），
``--concurrency=1``（单 actor 串行，避免 disk 争用）。

独立运行：
    python steps/p6/p6_11_export_lerobot_v30.py \\
        --input tmp_data/p6/s10_shard.jsonl \\
        --out output_data/p6/lerobot_v3 --repo-id p6_curated_v3 \\
        --output tmp_data/p6/s11_export.jsonl
"""

from __future__ import annotations

# LeRobotDataset 构造时默认联网查 HF Hub refs（拉版本号）；本地新建的 repo_id
# 会 401 报错。这里显式 offline，让 lerobot / huggingface_hub 走纯本地。
import os
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import shutil
import sys
from typing import Any

from daft.aihc.common.pipeline import (base_parser, init_runtime, partitions_for,
                                        read_rows, to_pydict, write_rows,
                                        keep_true)
from daft.aihc.common.pipeline import add_ray_args


def _pick_media(row: dict) -> str | None:
    """从行参数 row 返回首个可用的媒体地址，依次尝试 video、clip、url。"""
    return row.get("video") or row.get("clip") or row.get("url")


def _pick_action(row: dict) -> list | None:
    """从行参数 row 返回平滑动作 action_smooth，不可用时回退到 action。"""
    return row.get("action_smooth") or row.get("action")


def _pick_state(row: dict) -> list | None:
    """返回行参数 row 的 state 值，缺少该字段时返回 None。"""
    return row.get("state")


def _pick_task(row: dict) -> str:
    """从行参数 row 返回任务描述，依次尝试 task、caption、category，默认返回 p6_curated。"""
    return row.get("task") or row.get("caption") or row.get("category") or "p6_curated"


def main() -> None:
    """CLI 入口：把 curated 行导出为 LeRobot v3.0 数据集。结果写入指定输出，不返回数据。没有可合并的分片或 Parquet 文件尾校验失败时抛出 RuntimeError。"""
    ap = base_parser(__doc__)
    ap.add_argument("--out", required=True,
                    help="LeRobot v3.0 数据集**最终**输出目录（pipeline 最终产物；shard 写在同级 <out>_shard_*）")
    ap.add_argument("--repo-id", default="p6_curated_v3")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--robot-type", default="generic_hand")
    ap.add_argument("--action-dim", type=int, default=7)
    ap.add_argument("--use-videos", action="store_true",
                    help="传入则用视频列作为 export_video，否则用 task_description")
    ap.add_argument("--vcodec", default="h264")
    ap.add_argument("--encoder-threads", type=int, default=None)
    ap.add_argument("--actor-memory-gb", type=float, default=None)
    add_ray_args(ap, default_num_cpus=1.0, default_num_gpus=0.0,
                 default_concurrency=1, default_batch_size=1)
    args = ap.parse_args()

    rows_all = read_rows(args.input)

    # 过滤 keep=True + 有 media + 有 action/state 之一
    # （lerobot 对 0 frames 的 episode 会跳过写入完整 meta，导致 merge 阶段爆
    # ``meta/tasks.parquet not found``。通用视频/图像样本没有 embodied 动作序列时
    # 也 skip 整个 s11——只在 P2/P4/P5 具身数据下 s11 才做实事）
    def _pass(r: dict) -> bool:
        """返回行参数 r 是否满足导出条件：已保留、有媒体且至少有动作或状态之一。"""
        if not keep_true(r):
            return False
        if not _pick_media(r):
            return False
        if not (_pick_action(r) or _pick_state(r)):
            return False
        return True

    kept: list[dict] = []
    for r in rows_all:
        if not _pass(r):
            continue
        r = dict(r)
        r["_media"] = _pick_media(r)
        r["_action"] = _pick_action(r) or []
        r["_state"] = _pick_state(r) or []
        r["_task"] = _pick_task(r)
        kept.append(r)

    if not kept:
        write_rows(args.output, [])
        total = len(rows_all)
        print(
            f"[P6-export] 0/{total} rows have both keep=True + media + action/state; "
            f"skip lerobot_v3 export (非具身数据下这是预期行为)",
        )
        return

    if os.path.exists(args.out):
        shutil.rmtree(args.out)
    parent = os.path.dirname(os.path.abspath(args.out)) or "."
    base = os.path.basename(os.path.abspath(args.out))
    for name in os.listdir(parent):
        if name.startswith(f"{base}_shard_"):
            shutil.rmtree(os.path.join(parent, name), ignore_errors=True)

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.export_to_lerobot_v30 import (
        ExportToLeRobotV30, merge_shards_to_final,
    )

    n = partitions_for(len(kept))
    ds = daft.from_pydict(
        to_pydict(kept, ["_media", "_action", "_state", "_task"])
    ).into_partitions(n)

    export_video = col("_media") if args.use_videos else col("_task")
    _actor_mem_bytes = int(args.actor_memory_gb * 1024 * 1024 * 1024) if args.actor_memory_gb else None
    ds = ds.with_column(
        "export_result",
        aihc_udf(ExportToLeRobotV30,
                 construct_args={"output_path": args.out, "repo_id": args.repo_id, "fps": args.fps,
                                 "robot_type": args.robot_type, "action_dim": args.action_dim,
                                 "use_videos": args.use_videos, "vcodec": args.vcodec,
                                 "encoder_threads": args.encoder_threads,
                                 "fail_on_error": True},
                 num_cpus=args.num_cpus, num_gpus=args.num_gpus, memory_bytes=_actor_mem_bytes,
                 batch_size=args.batch_size if args.batch_size is not None else 1,
                 concurrency=args.concurrency if args.concurrency is not None else 1,
                 use_process=False)(
            export_video, col("_action"), col("_state"), col("_task")),
    )

    result = ds.collect().to_pylist()
    shard_dirs = [r["export_result"] for r in result if r["export_result"]]
    seen: list[str] = []
    for sp in shard_dirs:
        if sp not in seen:
            seen.append(sp)

    print(f"[P6-export] 分片写入 {len(shard_dirs)}/{len(result)} episodes -> {len(seen)} shard(s)")
    if not seen:
        raise RuntimeError("[P6-export] 没有可 merge 的 shard，产物失败")

    print(f"[P6-export] merging {len(seen)} shards -> {args.out} ...")
    merge_shards_to_final(shard_dirs=seen, repo_id=args.repo_id, output_dir=args.out, cleanup=True)

    _verify_final_output(args.out)

    write_rows(args.output, [{"export_result": args.out} for _ in result])
    print(f"[P6-export] exported {len(result)} episodes -> {args.out} (repo_id={args.repo_id})")


def _verify_final_output(out_root: str) -> None:
    """检查参数 out_root 指向的导出目录，数据分片文件尾不是 PAR1 时抛出 RuntimeError。"""
    import glob
    bad: list[Any] = []
    for p in glob.glob(os.path.join(out_root, "data", "*", "*.parquet")):
        with open(p, "rb") as f:
            f.seek(-4, 2)
            tail = f.read(4)
        if tail != b"PAR1":
            bad.append((p, tail.hex()))
    if bad:
        details = "\n  ".join(f"{p}: tail={t}" for p, t in bad)
        raise RuntimeError(f"P6 export 产物 parquet footer 校验失败:\n  {details}")
    print(f"[P6-export] parquet footer 校验通过（{out_root}）")


if __name__ == "__main__":
    main()
