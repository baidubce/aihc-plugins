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

"""P5 · 算子2 源格式路由（detect_format，纯 CPU glue）.

按目录特征判定源格式：含 TFRecord→rlds；含 meta/info.json→v21；否则 unknown。
独立运行：
    python <path>/steps/p5_2_route.py --input tmp_data/p5/s1_dirs.jsonl \\
        --output tmp_data/p5/s2_routed.jsonl
输入列：dir。输出列：dir, fmt。
"""

from __future__ import annotations

import glob
import os

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows


def detect_format(dataset_dir: str) -> str:
    """根据参数 dataset_dir 下的数据文件返回格式标识 rlds、v21 或 unknown。"""
    if glob.glob(os.path.join(dataset_dir, "**/*.tfrecord*"), recursive=True):
        return "rlds"
    if glob.glob(os.path.join(dataset_dir, "**/meta/info.json"), recursive=True):
        return "v21"
    return "unknown"


def main() -> None:
    """解析参数并执行源格式路由算子。"""
    args = base_parser(__doc__).parse_args()

    rows = read_rows(args.input)
    routed = [{"dir": r["dir"], "fmt": detect_format(r["dir"])} for r in rows]
    counts: dict[str, int] = {}
    for r in routed:
        counts[r["fmt"]] = counts.get(r["fmt"], 0) + 1

    write_rows(args.output, routed)
    print(f"[P5-route] {counts} -> {args.output}")


if __name__ == "__main__":
    main()
