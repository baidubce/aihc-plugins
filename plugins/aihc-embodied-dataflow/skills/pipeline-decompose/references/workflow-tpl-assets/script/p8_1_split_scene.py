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

"""P8 · 算子1 按场景切分（VideoSplitByScene，CPU）→ explode.

输入列：``video``（绝对路径）。输出新增列：``clip``（片段路径，已 explode）。
``--no-split`` 时 clip=video 直通，用于输入已切好片段的场景。

推荐参数（PySceneDetect ContentDetector）：
    --threshold 25 --min-scene-len 120

参数命名与 p6_02_split_scene.py 保持一致：--input / --output / --tmp-dir 由
``base_parser`` 提供；--num-cpus / --num-gpus / --concurrency / --batch-size 直接
定义在本文件内，方便把此 step 单独摘出去转百舸 Ray Job 工作流。

独立运行：
    python <path>/steps/p8/p8_1_split_scene.py \\
        --input  input_data/p8/manifest.json \\
        --output tmp_data/p8/s1_clips.jsonl \\
        --tmp-dir tmp_data/p8
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import (base_parser, read_rows, run_column_op_on_subset,
                                        write_rows)
from daft.aihc.functions.video.video_split_by_scene import VideoSplitByScene


def main() -> None:
    """CLI 入口：对输入视频做场景切分，输出 clip 级 JSONL。"""
    ap = base_parser(__doc__)
    ap.add_argument("--no-split", action="store_true",
                    help="跳过切分（输入已经是切好的 clip），clip=video 直通")
    ap.add_argument("--detector", default="ContentDetector",
                    help="PySceneDetect detector；默认 ContentDetector")
    ap.add_argument("--threshold", type=float, default=25.0,
                    help="ContentDetector 阈值；推荐 25（默认 27）")
    ap.add_argument("--min-scene-len", type=int, default=120,
                    help="最小场景帧数（30fps 下 120=4s）；推荐 120")
    # Ray/Daft actor 资源控制（每个 step 独立声明，方便拆节点到 Ray Job）
    ap.add_argument("--num-cpus", type=float, default=4.0,
                    help="每个 UDF actor 请求的 CPU 数")
    ap.add_argument("--num-gpus", type=float, default=0.0,
                    help="每个 UDF actor 请求的 GPU 数；本 stage 是 CPU，给 0")
    ap.add_argument("--concurrency", type=int, default=None,
                    help="并发 actor 数上限；默认按 daft 分区数（=段数）")
    ap.add_argument("--batch-size", type=int, default=1,
                    help="每次 UDF 调用处理的 row 数")
    args = ap.parse_args()

    if args.no_split:
        rows = read_rows(args.input)
        for r in rows:
            r["clip"] = r.get("video")
        write_rows(args.output, rows)
        print(f"[P8-split] no-split passthrough {len(rows)} rows -> {args.output}")
        return

    run_column_op_on_subset(
        args, VideoSplitByScene,
        predicate=lambda r: bool(r.get("video")),
        default_row_value={"clip": None},
        construct_args={
            "detector": args.detector,
            "threshold": args.threshold,
            "min_scene_len": args.min_scene_len,
            "output_dir": os.path.join(args.tmp_dir, "clips"),
            "fail_on_error": True,
        },
        in_cols=["video"],
        out_col="clip",
        explode=True,
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size,
        use_process=True,
    )


if __name__ == "__main__":
    main()
