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

"""P1 · 算子2 按场景切分（VideoSplitByScene，CPU）→ explode 到片段粒度.

独立运行：
    python <path>/steps/p1_2_split_scene.py --input tmp_data/p1/s1_undistort.jsonl \\
        --output tmp_data/p1/s2_clips.jsonl --tmp-dir tmp_data/p1 --video-col undistorted
未做去畸变时 ``--video-col video``。输入列：<video-col>。输出新增列：clip（单个片段路径，已 explode）。
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.video.video_split_by_scene import VideoSplitByScene


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--video-col", default="video", help="作为切分输入的视频列名（video 或 undistorted）")
    ap.add_argument("--detector", default="ContentDetector")
    ap.add_argument("--threshold", type=float, default=27.0)
    ap.add_argument("--min-scene-len", type=int, default=15)
    args = ap.parse_args()

    run_column_op(
        args, VideoSplitByScene,
        construct_args={"detector": args.detector, "threshold": args.threshold,
                        "min_scene_len": args.min_scene_len,
                        "output_dir": os.path.join(args.tmp_dir, "clips"),
                        "fail_on_error": True},
        in_cols=[args.video_col],
        out_col="clip",
        explode=True,
    )


if __name__ == "__main__":
    main()