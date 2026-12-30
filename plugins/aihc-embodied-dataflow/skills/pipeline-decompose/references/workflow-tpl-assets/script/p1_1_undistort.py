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

"""P1 · 算子1 视频去畸变（VideoUndistort，CPU）.

独立运行（任意目录）：
    python <path>/steps/p1_1_undistort.py --input input_data/p1/manifest.json \\
        --output tmp_data/p1/s1_undistort.jsonl --tmp-dir tmp_data/p1
输入列：video, intrinsics, distortion。输出新增列：undistorted（去畸变后视频路径）。
公共依赖来自 aihc 算子库：``from daft.aihc.common.pipeline import ...``（平台镜像自带，任意目录可导入）。
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.video.video_undistort import VideoUndistort


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--camera-model", default="pinhole")
    args = ap.parse_args()

    run_column_op(
        args, VideoUndistort,
        construct_args={"camera_model": args.camera_model,
                        "output_video_dir": os.path.join(args.tmp_dir, "undistort"),
                        "fail_on_error": True},
        in_cols=["video", "intrinsics", "distortion"],
        out_col="undistorted",
    )


if __name__ == "__main__":
    main()