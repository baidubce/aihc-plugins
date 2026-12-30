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

"""P2 · 算子4 轨迹平滑（TrajectorySmooth，CPU / savgol）.

独立运行：
    python <path>/steps/p2_4_traj_smooth.py --input tmp_data/p2/s3_action.jsonl \\
        --output tmp_data/p2/s4_smooth.jsonl
输入列：action。输出新增列：action_smooth。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.embodied.trajectory_smooth import TrajectorySmooth


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--method", default="savgol")
    ap.add_argument("--window", type=int, default=5)
    ap.add_argument("--polyorder", type=int, default=2)
    args = ap.parse_args()

    run_column_op(
        args, TrajectorySmooth,
        construct_args={"method": args.method, "window": args.window, "polyorder": args.polyorder},
        in_cols=["action"],
        out_col="action_smooth",
    )


if __name__ == "__main__":
    main()