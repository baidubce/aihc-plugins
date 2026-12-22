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

"""P3 · 算子7 Caption/意图识别（QwenVLVideoUnderstandingVLLM，GPU）★核心.

独立运行（百舸 GPU）：
    DAFT_RUNNER=ray python <path>/steps/p3_7_caption.py --input tmp_data/p3/s6_lift.jsonl \\
        --output tmp_data/p3/s7_caption.jsonl --qwenvl-enforce-eager
    # 升级到更大模型（多卡张量并行）：
    DAFT_RUNNER=ray python <path>/steps/p3_7_caption.py --input ... --output ... \\
        --qwenvl-model-name Qwen2.5-VL-32B-Instruct --qwenvl-tensor-parallel 2
输入列：clip。输出新增列：task_description。concurrency=1（单 vLLM 引擎，避免抢显存 OOM）。

零环境变量契约：本脚本作为 Ray job / 百舸工作流节点运行时，不需要设置任何环境变量。
    - --qwenvl-backend 默认 auto，算子内按 GPU 架构自动选（部分新架构 GPU 走 transformers，其他走 vLLM）
    - --qwenvl-fail-on-error 硬默认 True，推理失败立即抛错，避免"假成功"
    - 可选 env 只作为**调试逃生舱**或**镜像级路径兜底**：
        AIHC_MODEL_DIR        模型仓路径兜底；显式传 --qwenvl-model-path 时优先
        P3_QWENVL_BACKEND     调试用后端覆盖；显式传 --qwenvl-backend 时优先
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import base_parser, run_column_op
from daft.aihc.functions.multimodal.qwen_vl_video_understanding_vllm import QwenVLVideoUnderstandingVLLM


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-dir", required=True, help="模型根目录")
    ap.add_argument("--caption-prompt", default="请用一句话描述视频中人手正在执行的操作意图。")
    ap.add_argument("--qwenvl-model-path", default=None)
    ap.add_argument("--qwenvl-model-name", default="Qwen2.5-VL-7B-Instruct",
                    help="模型规格，权重需放在 {model-path}/{model-name} 下。可选："
                         "Qwen2.5-VL-7B-Instruct(-AWQ) / Qwen2.5-VL-32B-Instruct(-AWQ) / "
                         "Qwen2.5-VL-72B-Instruct。32B(非量化)需 tp=2，72B 需 tp=4，AWQ 量化版可减卡")
    ap.add_argument("--qwenvl-tensor-parallel", type=int, default=1,
                    help="张量并行 GPU 数；7B=1，32B=2，72B=4（daft num_gpus 会同步分配）")
    ap.add_argument("--qwenvl-dtype", default="auto",
                    choices=["auto", "bfloat16", "float16", "float32"],
                    help="推理精度；auto 按 GPU 能力选择 BF16/FP16，AWQ 建议显式 float16")
    ap.add_argument("--qwenvl-quantization", default=None,
                    help="权重量化方式，透传 vLLM；加载 -AWQ 模型建议设 awq/awq_marlin，None 时自动探测")
    ap.add_argument("--qwenvl-gpu-mem", type=float, default=0.8)
    ap.add_argument("--qwenvl-max-model-len", type=int, default=8192,
                    help="最大上下文长度；默认 8192 兼顾 16/24GB GPU，长视频可显式调大")
    ap.add_argument("--qwenvl-enforce-eager", action="store_true")
    ap.add_argument("--qwenvl-max-pixels", type=int, default=602112)
    ap.add_argument("--qwenvl-fps", type=float, default=2.0)
    ap.add_argument("--qwenvl-backend",
                    default=os.environ.get("P3_QWENVL_BACKEND", "auto"),
                    choices=["auto", "vllm", "transformers"],
                    help="推理后端。生产建议保持 auto：算子内按 GPU 架构自动选择"
                         "（部分新架构 GPU 走 transformers 绕开 vLLM/FlashInfer 支持缺失，其他架构走 vLLM）。"
                         "env P3_QWENVL_BACKEND 仅作调试逃生舱")
    ap.add_argument("--qwenvl-fail-on-error", dest="qwenvl_fail_on_error",
                    action="store_true", default=True,
                    help="推理失败时立即抛异常（默认已开启）；工作流场景保持默认")
    ap.add_argument("--no-qwenvl-fail-on-error", dest="qwenvl_fail_on_error",
                    action="store_false",
                    help="调试用：关闭 fail-on-error，允许推理失败时静默返回空 caption。生产/工作流严禁使用")
    args = ap.parse_args()
    if args.qwenvl_model_path is None:
        args.qwenvl_model_path = args.model_dir

    if not 0.0 < args.qwenvl_gpu_mem < 1.0:
        ap.error("--qwenvl-gpu-mem must be between 0 and 1")
    tp = max(1, args.qwenvl_tensor_parallel)
    run_column_op(
        args, QwenVLVideoUnderstandingVLLM,
        construct_args={"video_src_type": "video_url", "prompt": args.caption_prompt,
                        "model_path": args.qwenvl_model_path, "model_name": args.qwenvl_model_name,
                        "tensor_parallel_size": tp, "dtype": args.qwenvl_dtype,
                        "quantization": args.qwenvl_quantization,
                        "gpu_memory_utilization": args.qwenvl_gpu_mem,
                        "max_model_len": args.qwenvl_max_model_len,
                        "enforce_eager": args.qwenvl_enforce_eager,
                        "max_pixels": args.qwenvl_max_pixels, "fps": args.qwenvl_fps,
                        "backend": args.qwenvl_backend,
                        "fail_on_error": args.qwenvl_fail_on_error},
        in_cols=["clip"],
        out_col="task_description",
        num_cpus=2, num_gpus=tp, concurrency=1, use_process=False,
    )


if __name__ == "__main__":
    main()