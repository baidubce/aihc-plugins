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

"""P3 · 算子2 取代表帧（VideoFirstFrame，CPU）.

独立运行：
    python <path>/steps/p3_2_first_frame.py --input tmp_data/p3/s1_clips.jsonl \\
        --output tmp_data/p3/s2_frame.jsonl
输入列：clip。输出新增列：frame（代表帧图片路径，供 YOLO 检测）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.video.video_first_frame import VideoFirstFrame


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--output-format", default="jpg")
    args = ap.parse_args()

    run_column_op(
        args, VideoFirstFrame,
        construct_args={"output_format": args.output_format},
        in_cols=["clip"],
        out_col="frame",
    )


if __name__ == "__main__":
    main()