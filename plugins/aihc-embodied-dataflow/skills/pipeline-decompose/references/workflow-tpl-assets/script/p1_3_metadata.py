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

"""P1 · 算子3 提取视频元数据（VideoExtractMetadata，CPU / ffprobe）.

独立运行：
    python <path>/steps/p1_3_metadata.py --input tmp_data/p1/s2_clips.jsonl \\
        --output tmp_data/p1/s3_meta.jsonl
输入列：clip。输出新增列：meta（含 duration 等）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.video.video_extract_metadata import VideoExtractMetadata


def main() -> None:
    """解析命令行参数并执行算子。"""
    args = base_parser(__doc__).parse_args()
    run_column_op(
        args, VideoExtractMetadata,
        construct_args={},
        in_cols=["clip"],
        out_col="meta",
    )


if __name__ == "__main__":
    main()