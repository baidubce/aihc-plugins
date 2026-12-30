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

"""P4 · 算子2 合并分片为单一 v3.0 数据集（merge_splits，CPU）.

pipeline P4 最终产物：``--output`` 指向的合并后 v3.0 数据集目录（**终结 step，output 是数据集根目录**）。

**Ray/Daft 工作流标准 3 参**：
    --input <jsonl>   : p4_1 产物清单（每行含 dir=shard 根、num_splits、dataset）
    --output <dir>    : 合并后 v3.0 数据集根目录（也可以直接等于 shard 根做 in-place 合并）
    --tmp-dir <dir>   : scratch（p4_2 里通常不用；预留一致接口）

独立运行：
    python <path>/steps/p4_2_merge.py --input tmp_data/p4/s1_convert.jsonl \\
        --output output_data/p4/cmu_play_fusion --tmp-dir tmp_data/p4

向后兼容：``--out`` 保留为 deprecated alias（转发到 --output）。
"""

from __future__ import annotations

import argparse
import os
import shutil

from daft.aihc.common.pipeline import read_rows
from daft.aihc.functions.embodied.convert_rlds_to_lerobot_udf import merge_splits


def main() -> None:
    """解析命令行参数并合并分片为单一 v3.0 数据集。输入目录中没有可合并的分片时抛出 RuntimeError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", default=None,
                    help="p4_1 产物 JSONL（含 shard 根路径）")
    ap.add_argument("--output", dest="output", default=None,
                    help="合并后 v3.0 数据集根目录（本 step 最终产物）")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=".", help="scratch（预留一致接口）")
    ap.add_argument("--repo-id", default=None, help="HuggingFace repo id；缺省 = dataset 名（从 jsonl 推）")
    ap.add_argument("--num-splits", type=int, default=None,
                    help="覆盖 jsonl 里的 num_splits；缺省用 jsonl 里的")
    ap.add_argument("--no-cleanup", action="store_true", help="合并后保留分片子目录")
    # Deprecated aliases
    ap.add_argument("--out", dest="output", help="[deprecated] alias of --output")
    args = ap.parse_args()
    if not args.input or not args.output:
        ap.error("--input, --output are required (or their deprecated aliases)")

    rows = read_rows(args.input)
    if not rows:
        raise RuntimeError(f"[P4-merge] --input {args.input} 是空的")
    # jsonl 里同一 shard 根出现多次（每 split 一条），去重取第一条
    first = rows[0]
    shard_root = first["dir"]
    dataset = first.get("dataset") or os.path.basename(shard_root.rstrip("/"))
    num_splits = args.num_splits or int(first.get("num_splits") or len(rows))
    repo_id = args.repo_id or dataset

    # merge_splits 会把 ``{shard_root}_split_i`` 合并到 ``shard_root``。
    # 若指定的 --output != shard_root，先在 shard_root 就地合并，然后 mv 到 --output。
    merged_inplace = merge_splits(output_path=shard_root, repo_id=repo_id,
                                  num_splits=num_splits, cleanup=not args.no_cleanup)

    if os.path.abspath(args.output) != os.path.abspath(merged_inplace):
        if os.path.exists(args.output):
            shutil.rmtree(args.output)
        os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)
        shutil.move(merged_inplace, args.output)
        print(f"[P4-merge] merged -> {args.output} (moved from {merged_inplace})")
    else:
        print(f"[P4-merge] merged -> {args.output}")


if __name__ == "__main__":
    main()