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

"""P5 · 算子4 v2.1 分支转换（ConvertDatasetV21ToV30，CPU）.

读路由结果，取 fmt==v21 的目录，转换到 ``--tmp-dir``。

**Ray/Daft 工作流标准 3 参**：
    --input <jsonl>   : p5_2 路由结果 JSONL
    --output <jsonl>  : 本 step 已转换子集目录清单 JSONL（每行含 ``dir``、``convert_result``）
    --tmp-dir <dir>   : v3.0 转换产物根目录（每个数据集一个子目录）

独立运行：
    python <path>/steps/p5_4_convert_v21.py --input tmp_data/p5/s2_routed.jsonl \\
        --output tmp_data/p5/s4_v21.jsonl --tmp-dir tmp_data/p5/converted

向后兼容：``--out`` 保留为 deprecated alias（转发到 --tmp-dir）。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import init_runtime, partitions_for, read_rows, write_rows


def main() -> None:
    """解析命令行参数并执行 v2.1 分支转换。有数据集转换失败时抛出 RuntimeError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", required=True, help="p5_2 路由结果 JSONL")
    ap.add_argument("--output", dest="output", required=True, help="转换结果清单 JSONL")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=None,
                    help="v3.0 转换产物根目录")
    # Deprecated aliases
    ap.add_argument("--out", dest="tmp_dir", help="[deprecated] alias of --tmp-dir")
    args = ap.parse_args()
    if not args.tmp_dir:
        ap.error("--tmp-dir is required (or --out alias)")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

    v21_dirs = [r["dir"] for r in read_rows(args.input) if r.get("fmt") == "v21"]
    if not v21_dirs:
        print("[P5-v21] no v2.1 datasets, skip")
        write_rows(args.output, [])
        return

    os.makedirs(args.tmp_dir, exist_ok=True)
    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.convert_dataset_v21_to_v30_udf import ConvertDatasetV21ToV30

    n = partitions_for(len(v21_dirs))
    vds = daft.from_pydict({
        "input_repoid": [os.path.basename(d.rstrip("/")) for d in v21_dirs],
        "input_path": [os.path.dirname(d.rstrip("/")) for d in v21_dirs],
        "output_path": [args.tmp_dir] * len(v21_dirs),
    }).into_partitions(n)
    vds = vds.with_column(
        "convert_result",
        aihc_udf(ConvertDatasetV21ToV30, construct_args={"force_conversion": True},
                 num_cpus=1, num_gpus=0, batch_size=1, concurrency=n, use_process=True)(
            col("input_repoid"), col("input_path"), col("output_path")),
    )
    result = vds.collect().to_pylist()
    for row in result:
        print("[P5-v21]", row["convert_result"])
    failed = [r["convert_result"] for r in result
              if not str(r["convert_result"]).startswith("SUCCESS")]
    if failed:
        raise RuntimeError(f"{len(failed)}/{len(result)} v2.1 conversions failed")
    write_rows(args.output, [{
        "dir": os.path.join(r["output_path"], r["input_repoid"]),
        "convert_result": r["convert_result"],
    } for r in result])


if __name__ == "__main__":
    main()