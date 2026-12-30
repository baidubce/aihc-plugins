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

"""P4 · 算子1 RLDS/OXE → LeRobot v3.0 分片转换（ConvertRldsToLerobot，CPU）.

按 split_idx 并行转换，分片写到 ``{tmp_dir}/{dataset}_split_i``；p4_2_merge 合并到最终产物。

**Ray/Daft 工作流标准 3 参**：
    --input <dir>     : 含 RLDS/OXE 数据集的父目录（PFS/BOS 挂载路径）；实际数据集在 ``<input>/<dataset>``
    --output <jsonl>  : 本 step 的产物清单 JSONL（每行含 ``dir`` = 该 dataset 的 shard 根目录）
    --tmp-dir <dir>   : 分片实际落盘位置（``{tmp_dir}/{dataset}_split_i``）；同时也是给 p4_2_merge 的 shard 根

独立运行：
    python <path>/steps/p4_1_convert.py --input input_data/p4/oxe --output tmp_data/p4/s1_convert.jsonl \\
        --tmp-dir tmp_data/p4/shards --dataset cmu_play_fusion --num-splits 2

向后兼容：``--data-dir`` / ``--out`` 保留为 deprecated alias（转发到 --input / --tmp-dir）。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import init_runtime, write_rows


def main() -> None:
    """解析命令行参数并执行 RLDS 分片转换。有分片转换失败时抛出 RuntimeError，不启动合并。"""
    ap = argparse.ArgumentParser(description=__doc__)
    # 标准 3 参
    ap.add_argument("--input", dest="input", default=None,
                    help="含 RLDS 数据集的父目录（PFS/BOS 挂载路径）")
    ap.add_argument("--output", dest="output", default=None,
                    help="转换结果清单 JSONL（每行含 dir=shard 根）")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=None,
                    help="分片落盘位置；shard 根在 ``{tmp_dir}/{dataset}``")
    # 业务参数（都有默认值，workflow 里不填也能跑）
    ap.add_argument("--dataset", required=True, help="OXE 数据集名，如 cmu_play_fusion")
    ap.add_argument("--num-splits", type=int, default=2)
    ap.add_argument("--no-videos", action="store_true")
    ap.add_argument("--vcodec", default="h264",
                    help="视频编码器：h264(默认,快)/auto(自动选硬件编码nvenc)/libsvtav1(慢,高压缩)")
    ap.add_argument("--encoder-threads", type=int, default=None,
                    help="每个编码器实例的线程数；多分片并行转换时可限制")
    # Deprecated aliases（保 backward compat）
    ap.add_argument("--data-dir", dest="input", help="[deprecated] alias of --input")
    ap.add_argument("--out", dest="tmp_dir", help="[deprecated] alias of --tmp-dir")
    args = ap.parse_args()
    if not args.input or not args.output or not args.tmp_dir:
        ap.error("--input, --output, --tmp-dir are all required (or their deprecated aliases)")

    if args.vcodec not in {"auto", "h264_nvenc", "hevc_nvenc"}:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    shard_root = os.path.join(args.tmp_dir, args.dataset)
    os.makedirs(args.tmp_dir, exist_ok=True)

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.convert_rlds_to_lerobot_udf import ConvertRldsToLerobot

    ds = daft.from_pydict({"split_idx": list(range(args.num_splits))}).into_partitions(args.num_splits)
    ds = ds.with_column(
        "convert_result",
        aihc_udf(
            ConvertRldsToLerobot,
            construct_args={"dataset_name": args.dataset, "data_dir": args.input,
                            "output_path": shard_root, "num_splits": args.num_splits,
                            "use_videos": not args.no_videos,
                            "vcodec": args.vcodec, "encoder_threads": args.encoder_threads},
            num_cpus=1, num_gpus=0, batch_size=1, concurrency=args.num_splits, use_process=True,
        )(col("split_idx")),
    )
    result = ds.collect().to_pylist()
    for row in result:
        print("[P4-convert]", row["convert_result"])
    failed = [r["convert_result"] for r in result if not str(r["convert_result"]).startswith("SUCCESS:")]
    if failed:
        raise RuntimeError(f"{len(failed)}/{len(result)} RLDS splits failed; merge was not started")

    # 输出 handoff jsonl：一条记录，指向 shard 根（p4_2_merge 从这里拿 shard 位置和 dataset 名）
    write_rows(args.output, [{"dir": shard_root, "dataset": args.dataset,
                              "num_splits": args.num_splits, "convert_result": r["convert_result"]}
                             for r in result])
    print(f"[P4-convert] shards -> {shard_root} ({len(result)} splits); handoff -> {args.output}")


if __name__ == "__main__":
    main()