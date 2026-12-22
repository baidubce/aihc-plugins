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

"""P2 · 算子5 原子动作切分（AtomicActionSegment，CPU）.

独立运行：
    python <path>/steps/p2_5_atomic_segment.py --input tmp_data/p2/s4_smooth.jsonl \\
        --output tmp_data/p2/s5_segments.jsonl
输入列：action_smooth。输出新增列：segments（[{start,end,...}]）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.embodied.atomic_action_segment import AtomicActionSegment


def main() -> None:
    """解析参数并执行原子动作切分算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--min-segment-len", type=int, default=3)
    args = ap.parse_args()

    run_column_op(
        args, AtomicActionSegment,
        construct_args={"min_segment_len": args.min_segment_len},
        in_cols=["action_smooth"],
        out_col="segments",
    )


if __name__ == "__main__":
    main()
