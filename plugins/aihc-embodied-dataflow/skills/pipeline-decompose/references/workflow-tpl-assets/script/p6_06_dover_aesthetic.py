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

"""P6 · 算子16 视频美学质量分（DOVERVideoAesthetic，GPU）—— 仅 modality=video.

- ``--backend dover``（默认）：DOVER 官方 aesthetic 分支（ConvNeXt3D + VQAHead），
  权重路径默认 ``/opt/aihc/model/dover``（DOVER.pth）。
- ``--backend laion``：CLIP + LAION MLP 兜底，权重路径默认
  ``/opt/aihc/model/laion_aesthetic_v2`` + ``/opt/aihc/model/openai/clip-vit-large-patch14``。
"""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.video.dover_video_aesthetic import DOVERVideoAesthetic
from daft.aihc.common.pipeline import is_video, run_column_op_on_subset
from daft.aihc.common.pipeline import resolve_model_dir
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：对视频行跑 DOVER/LAION 美学评分，写入 dover_aesthetic 字段。结果写入指定输出，不返回数据。"""
    ap = base_parser(__doc__)
    ap.add_argument("--backend", default="dover", choices=["dover", "laion"],
                    help="美学评分 backend：dover=DOVER 官方（推荐）；laion=CLIP+LAION MLP 兜底")
    # DOVER 权重路径
    ap.add_argument("--model-path", default="/opt/aihc/model/dover",
                    help="DOVER 权重目录（含 DOVER.pth）或 .pth 文件绝对路径")
    ap.add_argument("--model-name", default="",
                    help="可选，与 --model-path 拼接；传绝对路径则忽略 --model-path")
    # LAION fallback 权重路径
    ap.add_argument("--laion-mlp-path", default="/opt/aihc/model/laion_aesthetic_v2",
                    help="LAION MLP 权重目录（含 sac+logos+ava1-l14-linearMSE.pth）")
    ap.add_argument("--clip-model", default="/opt/aihc/model/openai/clip-vit-large-patch14",
                    help="LAION 分支 CLIP encoder 目录（transformers-style）")
    # 抽帧参数
    ap.add_argument("--num-frames", type=int, default=32,
                    help="每 clip 抽帧数；DOVER 默认 32，LAION 内部自动降到 8")
    ap.add_argument("--num-clips", type=int, default=1)
    add_ray_args(ap, default_num_cpus=2.0, default_num_gpus=0.5,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    mp, mn = resolve_model_dir(args.model_path, args.model_name)

    def _pred(r: dict) -> bool:
        """行参数 r 为视频时返回可用媒体路径供筛选，非视频或路径缺失时返回假值。"""
        return is_video(r) and (r.get("compressed") or r.get("cropped") or r.get("clip") or r.get("url"))

    def _src(r: dict) -> str:
        """从行参数 r 依次选取 compressed、cropped、clip 或 url，返回首个可用媒体路径。"""
        return r.get("compressed") or r.get("cropped") or r.get("clip") or r.get("url")

    from daft.aihc.common.pipeline import read_rows, write_rows

    rows = read_rows(args.input)
    for r in rows:
        r["video_input"] = _src(r) if is_video(r) else None
    write_rows(args.input, rows)

    run_column_op_on_subset(
        args, DOVERVideoAesthetic,
        predicate=lambda r: bool(_pred(r)),
        default_row_value={"dover_aesthetic": None},
        construct_args={
            "video_src_type": "video_url",
            "backend": args.backend,
            "model_path": mp, "model_name": mn,
            "laion_mlp_path": args.laion_mlp_path,
            "clip_model": args.clip_model,
            "num_frames": args.num_frames,
            "num_clips": args.num_clips,
            "fail_on_error": False,
        },
        in_cols=["video_input"],
        out_col="dover_aesthetic",
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
        use_process=False,
    )


if __name__ == "__main__":
    main()
