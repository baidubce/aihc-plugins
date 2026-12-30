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

"""P6 · 算子05 视频 embedding（CosmosVideoEmbedding，GPU）—— 仅 modality=video."""

from __future__ import annotations

import os
import sys

# 允许直接以脚本方式运行时能 import 同目录的 _paths.py
from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.multimodal.embedding.cosmos_video_embedding import CosmosVideoEmbedding
from daft.aihc.common.pipeline import is_video, run_column_op_on_subset
from daft.aihc.common.pipeline import resolve_model_dir
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：对视频/图像用 Cosmos-Embed 模型提 embedding 列。结果写入指定输出，不返回数据。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-name", default="nvidia/Cosmos-Embed1-448p",
                    help="HF 前缀（拼在 --model-path 后）或绝对路径（直接用，忽略 --model-path）")
    ap.add_argument("--model-path", default="/opt/aihc/models",
                    help="模型 root（若 --model-name 是绝对路径则忽略）")
    ap.add_argument("--model-batch-size", type=int, default=4,
                    help="Cosmos-Embed 模型内部 GPU forward batch（区别于 --batch-size 的 Ray 层批）")
    ap.add_argument("--num-frames", type=int, default=8)
    add_ray_args(ap, default_num_cpus=2.0, default_num_gpus=1.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    # 绝对路径 override：拆成 (dir, name) 再传给 Operator，Operator 内部拼接不变
    mp, mn = resolve_model_dir(args.model_path, args.model_name)

    def _video_col(r: dict) -> str:
        """从行参数 r 依次选取 compressed、cropped、clip 或 url，返回首个可用路径或空串。"""
        return r.get("compressed") or r.get("cropped") or r.get("clip") or r.get("url") or ""

    from daft.aihc.common.pipeline import read_rows, write_rows

    rows = read_rows(args.input)
    for r in rows:
        r["video_input"] = _video_col(r) if is_video(r) else None
    write_rows(args.input, rows)

    run_column_op_on_subset(
        args, CosmosVideoEmbedding,
        predicate=lambda r: is_video(r) and r.get("video_input"),
        default_row_value={"video_embed": None},
        construct_args={
            "video_src_type": "video_url",
            "model_path": mp, "model_name": mn,
            "batch_size": args.model_batch_size, "num_frames": args.num_frames,
            "fail_on_error": True,
        },
        in_cols=["video_input"],
        out_col="video_embed",
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
        use_process=False,
    )


if __name__ == "__main__":
    main()
