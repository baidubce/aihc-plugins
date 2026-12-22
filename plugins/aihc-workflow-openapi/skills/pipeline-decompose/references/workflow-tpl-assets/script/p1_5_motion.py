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

"""P1 · 算子5 运动分（VideoMotionScore，CPU / farneback 光流）.

独立运行：
    python <path>/steps/p1_5_motion.py --input tmp_data/p1/s4_clarity.jsonl \\
        --output tmp_data/p1/s5_motion.jsonl
输入列：clip。输出新增列：motion（含 standardized_score ∈ [0,1]）。
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import base_parser, run_column_op


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--optical-flow-algorithm", default="farneback")
    ap.add_argument("--use-cuda", action="store_true")
    args = ap.parse_args()
    if not args.use_cuda:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    from daft.aihc.functions.video.video_motion_score import VideoMotionScore

    run_column_op(
        args, VideoMotionScore,
        construct_args={"optical_flow_algorithm": args.optical_flow_algorithm,
                        "use_cuda": args.use_cuda},
        in_cols=["clip"],
        out_col="motion",
        num_gpus=1 if args.use_cuda else 0,
    )


if __name__ == "__main__":
    main()