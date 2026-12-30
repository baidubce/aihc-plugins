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

"""P5 · 算子6 统一合并为单一数据集（merge_datasets，CPU）—— 终结 step.

pipeline P5 最终产物：``--output`` 指向的单一 v3.0 数据集目录。

**Ray/Daft 工作流标准 3 参**：
    --input <jsonl> [<jsonl> ...]  : 上游产物清单（fan-in），每行含 dir（可以直接接 p5_3+p5_4 或 p5_5）
    --output <dir>                 : 合并后 v3.0 数据集根目录（**终结 step，output 是数据集目录**）
    --tmp-dir <dir>                : scratch（预留一致接口）

独立运行：
    python <path>/steps/p5_6_merge.py --input tmp_data/p5/s5_aligned.jsonl \\
        --output output_data/p5/unified_v3

向后兼容：``--out`` 保留为 deprecated alias（转发到 --output）。
"""

from __future__ import annotations

import argparse
import os


def main() -> None:
    """解析命令行参数并执行统一合并。输入清单缺失时抛出 FileNotFoundError，未列出数据集或数据集缺失时抛出 ValueError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", nargs="+", default=None,
                    help="一个或多个上游产物 JSONL（fan-in），每行含 dir")
    ap.add_argument("--output", dest="output", default=None,
                    help="合并后 v3.0 数据集根目录（本 step 最终产物）")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=".", help="scratch（预留一致接口）")
    ap.add_argument("--aggr-repo-id", default="unified_v3")
    # Deprecated aliases
    ap.add_argument("--out", dest="output", help="[deprecated] alias of --output")
    args = ap.parse_args()
    if not args.input or not args.output:
        ap.error("--input, --output are required (or --out alias)")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

    from daft.aihc.common.pipeline import read_rows
    from daft.aihc.functions.embodied.merge_lerobot_v30 import merge_datasets

    listed: list[str] = []
    seen: set[str] = set()
    for jf in args.input:
        if not os.path.exists(jf):
            raise FileNotFoundError(f"[P5-merge] --input jsonl 不存在: {jf}")
        for r in read_rows(jf):
            d = r.get("dir")
            if d and d not in seen:
                seen.add(d)
                listed.append(d)
    if not listed:
        raise ValueError(f"[P5-merge] --input {args.input} 未列出任何数据集")

    missing = []
    for d in listed:
        if not (os.path.isdir(d) and os.path.exists(os.path.join(d, "meta", "info.json"))):
            missing.append(d)
    if missing:
        raise ValueError(f"[P5-merge] --input 列出的目录不存在或缺 meta/info.json: {missing}")

    # 从 --input 里所有 dir 求公共父目录，作为 lerobot merge_datasets 的 base_path 起点。
    # merge_datasets 会在 base_path 下扫描 v3.0 子集；listed 都在同一父目录下（P5 惯例）。
    common = os.path.commonpath([os.path.abspath(d) for d in listed])
    if not os.path.isdir(common):
        common = os.path.dirname(common)

    print(f"[P5-merge] 契约校验通过：union {len(args.input)} 个上游 jsonl → {len(listed)} "
          f"个数据集，common parent = {common}")

    merged = merge_datasets(output_path=args.output, base_path=common,
                            aggr_repo_id=args.aggr_repo_id, force_merge=True)
    print(f"[P5-merge] unified -> {merged}")


if __name__ == "__main__":
    main()