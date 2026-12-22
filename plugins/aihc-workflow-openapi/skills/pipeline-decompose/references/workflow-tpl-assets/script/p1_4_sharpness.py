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

"""P1 · 算子4 清晰度评分（VideoSharpness，CPU / laplacian 方差）.

独立运行：
    python <path>/steps/p1_4_sharpness.py --input tmp_data/p1/s3_meta.jsonl \\
        --output tmp_data/p1/s4_clarity.jsonl
输入列：clip。输出新增列：clarity（含 mean 等；越大越清晰）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.video.video_sharpness import VideoSharpness


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--method", default="laplacian")
    ap.add_argument("--fps", type=float, default=2.0)
    ap.add_argument("--max-frames", type=int, default=60)
    args = ap.parse_args()

    run_column_op(
        args, VideoSharpness,
        construct_args={"method": args.method, "fps": args.fps, "max_frames": args.max_frames},
        in_cols=["clip"],
        out_col="clarity",
    )


if __name__ == "__main__":
    main()