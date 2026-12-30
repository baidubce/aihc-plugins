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

"""P6 · 算子20 视频 NSFW（VideoNsfwDetect，GPU/CPU）—— 仅 modality=video."""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.video.video_nsfw_detect import VideoNsfwDetect
from daft.aihc.common.pipeline import is_video, run_column_op_on_subset
from daft.aihc.common.pipeline import resolve_model_dir
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：对视频/图像跑 NSFW 检测模型，标注 video_nsfw 概率列。结果写入指定输出，不返回数据。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-path", default="/opt/aihc/models",
                    help="模型 root（若 --model-name 是绝对路径则忽略）")
    ap.add_argument("--model-name", default="Falconsai/nsfw_image_detection",
                    help="HF 前缀（拼在 --model-path 后）或绝对路径（直接用，忽略 --model-path）")
    ap.add_argument("--num-frames", type=int, default=8,
                    help="每个视频均匀抽帧数（透传给 VideoNsfwDetect.count_k，"
                         "算子默认 count_k=None 会抽 0 帧 → 输出 None，必须显式给正数）")
    add_ray_args(ap, default_num_cpus=2.0, default_num_gpus=0.25,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    mp, mn = resolve_model_dir(args.model_path, args.model_name)

    def _src(r: dict) -> str:
        """从行参数 r 依次选取 compressed、cropped、clip 或 url，返回首个可用媒体路径。"""
        return r.get("compressed") or r.get("cropped") or r.get("clip") or r.get("url")

    from daft.aihc.common.pipeline import read_rows, write_rows

    rows = read_rows(args.input)
    for r in rows:
        r["video_input"] = _src(r) if is_video(r) else None
    write_rows(args.input, rows)

    run_column_op_on_subset(
        args, VideoNsfwDetect,
        predicate=lambda r: is_video(r) and _src(r),
        default_row_value={"video_nsfw": None},
        construct_args={
            "video_src_type": "video_url",
            "model_path": mp, "model_name": mn,
            "count_k": args.num_frames,
        },
        in_cols=["video_input"],
        out_col="video_nsfw",
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
        use_process=False,
    )


if __name__ == "__main__":
    main()
