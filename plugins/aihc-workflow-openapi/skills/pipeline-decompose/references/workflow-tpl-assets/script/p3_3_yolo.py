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

"""P3 · 算子3 2D 目标检测（ImageDetectionYolo，GPU/CPU：YOLO11）.

独立运行（百舸 GPU）：
    DAFT_RUNNER=ray python <path>/steps/p3_3_yolo.py --input tmp_data/p3/s2_frame.jsonl \\
        --output tmp_data/p3/s3_yolo.jsonl
输入列：frame。输出新增列：yolo（{bbox, cls, conf}）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.image.image_detection_yolo import ImageDetectionYolo


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-dir", required=True, help="模型根目录")
    ap.add_argument("--yolo-model", default=None)
    ap.add_argument("--gpu-concurrency", type=int, default=1)
    ap.add_argument("--perception-gpu-frac", type=float, default=1.0,
                    help="每个模型实例申请的 GPU 数；默认独占整卡以兼容小显存 GPU")
    args = ap.parse_args()
    if args.yolo_model is None:
        args.yolo_model = f"{args.model_dir}/yolo11x.pt"
    if not 0 < args.perception_gpu_frac <= 1:
        ap.error("--perception-gpu-frac must be in (0, 1]")

    run_column_op(
        args, ImageDetectionYolo,
        construct_args={
            "model_path": args.yolo_model,
            "image_src_type": "image_url",
            "fail_on_error": True,
        },
        in_cols=["frame"],
        out_col="yolo",
        num_cpus=1, num_gpus=args.perception_gpu_frac,
        concurrency=args.gpu_concurrency, use_process=False,
    )


if __name__ == "__main__":
    main()