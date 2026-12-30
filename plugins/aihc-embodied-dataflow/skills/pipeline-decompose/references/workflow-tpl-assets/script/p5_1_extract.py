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

"""P5 · 算子1 递归解压 tar 归档（RecursiveTarUncompress，CPU）.

扫描 --input 下所有 tar，解压到 ``--tmp-dir/<归档名>``；输出解压后目录清单 JSONL。

**Ray/Daft 工作流标准 3 参**：
    --input <dir>     : 含 .tar/.tar.gz 的目录（PFS/BOS 挂载路径）
    --output <jsonl>  : 解压后目录清单 JSONL（每行含 ``dir``）
    --tmp-dir <dir>   : 解压目标根目录

独立运行：
    python <path>/steps/p5_1_extract.py --input input_data/p5/archive \\
        --output tmp_data/p5/s1_dirs.jsonl --tmp-dir tmp_data/p5/extracted

向后兼容：``--archive-dir`` 保留为 deprecated alias（转发到 --input）。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import init_runtime, partitions_for, write_rows
from daft.aihc.functions.process.recursive_tar_extractor_udf import (
    RecursiveTarUncompress, find_tar_files, strip_tar_ext)


def main() -> None:
    """解析命令行参数并执行递归解压。未找到 tar 文件时抛出 ValueError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", default=None,
                    help="含 .tar/.tar.gz 的目录（PFS/BOS 挂载路径）")
    ap.add_argument("--output", dest="output", required=True,
                    help="解压后目录清单 JSONL")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=None,
                    help="解压目标根目录（PFS/BOS 挂载路径）")
    # Deprecated aliases
    ap.add_argument("--archive-dir", dest="input", help="[deprecated] alias of --input")
    args = ap.parse_args()
    if not args.input or not args.tmp_dir:
        ap.error("--input and --tmp-dir are required (or their deprecated aliases)")

    tar_files = find_tar_files(args.input)
    if not tar_files:
        raise ValueError(f"no tar files under {args.input}")
    out_dirs = [os.path.join(args.tmp_dir, strip_tar_ext(os.path.basename(t))) for t in tar_files]

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf

    n = partitions_for(len(tar_files))
    ds = daft.from_pydict({"input_path": tar_files, "output_path": out_dirs}).into_partitions(n)
    ds = ds.with_column(
        "extract_result",
        aihc_udf(RecursiveTarUncompress, construct_args={},
                 num_cpus=1, num_gpus=0, batch_size=1, concurrency=n, use_process=True)(
            col("input_path"), col("output_path")),
    )
    result = ds.collect().to_pylist()
    write_rows(args.output, [{"dir": r["output_path"]} for r in result])
    print(f"[P5-extract] extracted {len(result)} archives -> {args.output}")


if __name__ == "__main__":
    main()