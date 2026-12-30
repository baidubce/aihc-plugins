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

"""P6 · 算子02 按场景切分（VideoSplitByScene，CPU）—— 仅 modality=video，explode."""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.video.video_split_by_scene import VideoSplitByScene
from daft.aihc.common.pipeline import is_video, run_column_op_on_subset
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：对视频行做 PySceneDetect 场景切分，输出 clip 级 JSONL。"""
    ap = base_parser(__doc__)
    ap.add_argument("--detector", default="ContentDetector")
    ap.add_argument("--threshold", type=float, default=27.0)
    ap.add_argument("--min-scene-len", type=int, default=15)
    add_ray_args(ap, default_num_cpus=4.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    run_column_op_on_subset(
        args, VideoSplitByScene,
        predicate=is_video,
        default_row_value={"clip": None},
        construct_args={
            "detector": args.detector, "threshold": args.threshold,
            "min_scene_len": args.min_scene_len,
            "output_dir": os.path.join(args.tmp_dir, "clips"),
            "fail_on_error": True,
        },
        in_cols=["url"],
        out_col="clip",
        explode=True,
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
    )


if __name__ == "__main__":
    main()
