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

"""P5 · 算子3 RLDS 分支转换（ConvertRldsToLerobot + merge_splits，CPU）.

读路由结果，取 fmt==rlds 的目录，逐个分片转换并合并到 ``{tmp_dir}/{name}``。

**Ray/Daft 工作流标准 3 参**：
    --input <jsonl>   : p5_2 路由结果 JSONL
    --output <jsonl>  : 本 step 已转换子集目录清单 JSONL（每行含 ``dir``）
    --tmp-dir <dir>   : 转换后 v3.0 数据集根目录（每个源数据集一个子目录：``{tmp_dir}/{name}``）

独立运行：
    python <path>/steps/p5_3_convert_rlds.py --input tmp_data/p5/s2_routed.jsonl \\
        --output tmp_data/p5/s3_rlds.jsonl --tmp-dir tmp_data/p5/converted --num-splits 3

向后兼容：``--out`` 保留为 deprecated alias（转发到 --tmp-dir）。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import init_runtime, read_rows, write_rows


def main() -> None:
    """解析命令行参数并执行 RLDS 分支转换。有分片转换失败时抛出 RuntimeError，不启动合并。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", required=True, help="p5_2 路由结果 JSONL")
    ap.add_argument("--output", dest="output", required=True, help="已转换子集清单 JSONL")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=None,
                    help="v3.0 转换产物根目录（每个数据集一个子目录）")
    ap.add_argument("--num-splits", type=int, default=3)
    ap.add_argument("--vcodec", default="h264",
                    help="视频编码器；默认 h264，显式 auto 才允许自动选择硬件编码")
    ap.add_argument("--encoder-threads", type=int, default=None)
    # Deprecated aliases
    ap.add_argument("--out", dest="tmp_dir", help="[deprecated] alias of --tmp-dir")
    args = ap.parse_args()
    if not args.tmp_dir:
        ap.error("--tmp-dir is required (or --out alias)")

    if args.vcodec not in {"auto", "h264_nvenc", "hevc_nvenc"}:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    rlds_dirs = [r["dir"] for r in read_rows(args.input) if r.get("fmt") == "rlds"]
    if not rlds_dirs:
        print("[P5-rlds] no rlds datasets, skip")
        write_rows(args.output, [])
        return

    os.makedirs(args.tmp_dir, exist_ok=True)
    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.convert_rlds_to_lerobot_udf import ConvertRldsToLerobot, merge_splits

    converted = []
    for ds_dir in rlds_dirs:
        name = os.path.basename(ds_dir.rstrip("/"))
        out_sub = os.path.join(args.tmp_dir, name)
        rds = daft.from_pydict({"split_idx": list(range(args.num_splits))}).into_partitions(args.num_splits)
        rds = rds.with_column(
            "convert_result",
            aihc_udf(ConvertRldsToLerobot,
                     construct_args={"dataset_name": name, "data_dir": ds_dir,
                                     "output_path": out_sub, "num_splits": args.num_splits,
                                     "use_videos": True, "vcodec": args.vcodec,
                                     "encoder_threads": args.encoder_threads},
                     num_cpus=1, num_gpus=0, batch_size=1, concurrency=args.num_splits, use_process=True)(
                col("split_idx")),
        )
        results = rds.collect().to_pylist()
        failed = [r["convert_result"] for r in results
                  if not str(r["convert_result"]).startswith("SUCCESS:")]
        if failed:
            raise RuntimeError(f"{len(failed)}/{len(results)} RLDS splits failed; merge was not started")
        merge_splits(output_path=out_sub, repo_id=name, num_splits=args.num_splits, cleanup=True)
        converted.append({"dir": out_sub})
        print(f"[P5-rlds] converted {name} -> {out_sub}")

    write_rows(args.output, converted)


if __name__ == "__main__":
    main()