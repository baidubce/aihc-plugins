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

"""P2 · 算子3 动作解算（HandActionCompute，CPU）：相机系 7-DoF 动作 + 状态.

独立运行：
    python <path>/steps/p2_3_hand_action.py --input tmp_data/p2/s2_recon.jsonl \\
        --output tmp_data/p2/s3_action.jsonl
输入列：hand_pose_seq。输出新增列：action_raw、action([N,7])、state([N,7])。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.embodied.hand_action_compute import HandActionCompute


def main() -> None:
    """解析参数并执行手部动作解算算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--coordinate-frame", default="camera")
    ap.add_argument("--rotation-format", default="axis_angle")
    args = ap.parse_args()

    run_column_op(
        args, HandActionCompute,
        construct_args={"coordinate_frame": args.coordinate_frame,
                        "rotation_format": args.rotation_format},
        in_cols=["hand_pose_seq"],
        out_col="action_raw",
        struct_fields=[("action", "action"), ("state", "state")],
    )


if __name__ == "__main__":
    main()
