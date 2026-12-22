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

"""P8 · 算子2 视频理解 Caption（QwenVLVideoUnderstandingVLLM，GPU）— 单模型.

**多模型支持**：本 step 是**单模型 caption**，pipeline 编排里循环调用多次实现多模型。
每次调用通过 ``--caption-col`` 指定输出列名（如 ``caption_32b_awq``），避免多次覆盖。

参数命名与 p6_09_caption.py 保持一致：
- ``--input`` / ``--output`` / ``--tmp-dir``  → 由 ``base_parser`` 提供
- ``--model-path`` / ``--model-name``          → 模型定位（--model-name 支持绝对路径）
- ``--tensor-parallel-size`` / ``--gpu-memory-utilization`` / ``--max-model-len`` / ``--enforce-eager``
- ``--num-cpus`` / ``--num-gpus`` / ``--concurrency`` / ``--batch-size``  → Ray/Daft actor 资源

**Ray Job 拆节点**：本 step 完全 self-contained，无跨目录 import。可以直接把
这一整个文件放进 Ray Job 目录跑，只要运行环境中有 daft-aihc（平台镜像自带）即可。

独立运行（Qwen3-VL-235B-FP8, tp=4）：
    DAFT_RUNNER=ray python <path>/steps/p8/p8_2_caption.py \\
        --input  tmp_data/p8/s1_clips.jsonl \\
        --output tmp_data/p8/s2_235b.jsonl \\
        --tmp-dir tmp_data/p8 \\
        --model-name Qwen3-VL-235B-A22B-Instruct-FP8 \\
        --tensor-parallel-size 4 --enforce-eager \\
        --caption-col caption_235b_fp8

内置 ``_STRUCTURED_PROMPT``（具身场景 JSON schema）。可通过 ``--caption-prompt`` 覆盖为
自定义单句 prompt（此时 caption 列直接是描述字符串，Step 3 不做 JSON 解析）。
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import base_parser, run_column_op_on_subset
from daft.aihc.functions.multimodal.qwen_vl_video_understanding_vllm import QwenVLVideoUnderstandingVLLM


_MODEL_DIR = os.environ.get("AIHC_MODEL_DIR", "/opt/aihc/model/")


_STRUCTURED_PROMPT = (
    "你是具身机器人训练数据的结构化标注器。仔细观察视频中操作者（人或机械臂）执行的动作。\n\n"
    "**只输出以下 JSON**（不要 markdown 代码块、不要解释、不要任何前后缀文字）：\n\n"
    "{\n"
    '  "instruction": "<10-20字中文短指令，格式：动作+被操作物体+目标位置>",\n'
    '  "description_zh": "<20-40字中文长描述，含操作者、动作细节、物体属性、目标位置>",\n'
    '  "description_en": "<corresponding English description of similar length>",\n'
    '  "task_id": "<短任务标签：择菜/洗碗/擦拭台面/扔垃圾/倒菜/移动物品/... >",\n'
    '  "manipulated_object": "<被操作物体，必须含颜色和材质，如 黄色海绵/红色塑料袋/白色瓷碗>",\n'
    '  "target_object_or_location": "<动作的目标位置或容器，如 蓝色垃圾桶/水槽/黑色台面>",\n'
    '  "execution_status": "success 或 failure",\n'
    '  "clip_quality_flags": [],\n'
    '  "confidence": <0.0-1.0 之间的浮点数>\n'
    "}\n\n"
    "关键要求：\n"
    "1. manipulated_object 必须写清颜色/材质。\n"
    "2. task_id 是短标签，不是完整句子。\n"
    "3. description_zh/en 描述整个动作过程，不只是最终状态。\n"
    "4. 严格 JSON 格式，字段名不变，字符串用双引号。\n"
)


def _resolve_model_dir(model_path: str, model_name: str) -> tuple[str, str]:
    """支持 --model-name 传绝对路径：拆成 (dir, basename) 再交给 Operator。"""
    if not model_name:
        return model_path, model_name
    if os.path.isabs(model_name):
        clean = model_name.rstrip("/") or "/"
        return os.path.dirname(clean), os.path.basename(clean)
    return model_path, model_name


def main() -> None:
    """CLI 入口：对 clip 用 Qwen-VL 生成结构化 caption。"""
    ap = base_parser(__doc__)
    ap.add_argument("--caption-col", default="caption",
                    help="输出列名。多模型场景下建议区分（如 caption_32b_awq / caption_235b_fp8）")
    ap.add_argument("--caption-prompt", default=_STRUCTURED_PROMPT,
                    help="Caption prompt；默认内置具身场景 structured_json prompt")
    # 模型定位
    ap.add_argument("--model-path", default=_MODEL_DIR,
                    help="模型 root（若 --model-name 是绝对路径则忽略）")
    ap.add_argument("--model-name", default="Qwen2.5-VL-32B-Instruct-AWQ",
                    help="HF 前缀（拼在 --model-path 后）或绝对路径")
    # vLLM 参数
    ap.add_argument("--backend", default="vllm", choices=["auto", "vllm", "transformers"])
    ap.add_argument("--tensor-parallel-size", type=int, default=2,
                    help="张量并行 GPU 数；7B=1，32B-AWQ=1~2，32B-BF16=2，72B-BF16=2~4，235B-FP8=4")
    ap.add_argument("--gpu-memory-utilization", type=float, default=0.85,
                    help="vLLM 每卡显存占用比例")
    ap.add_argument("--max-model-len", type=int, default=16384)
    ap.add_argument("--enforce-eager", action="store_true", default=True,
                    help="vLLM 禁用 CUDA graph；默认开启（新卡兼容性优先）")
    ap.add_argument("--dtype", default="auto",
                    choices=["auto", "bfloat16", "float16", "float32"])
    ap.add_argument("--quantization", default=None,
                    help="AWQ 模型建议 awq_marlin；FP8 权重 vLLM 自动识别不用传")
    # QwenVL 视频专用
    ap.add_argument("--max-pixels", type=int, default=200000,
                    help="单帧最大像素；长视频 clip 建议 20-50W")
    ap.add_argument("--fps", type=float, default=1.0)
    ap.add_argument("--max-tokens", type=int, default=512,
                    help="生成上限；structured_json 需要 400+")
    ap.add_argument("--fail-on-error", dest="fail_on_error",
                    action="store_true", default=True)
    ap.add_argument("--no-fail-on-error", dest="fail_on_error",
                    action="store_false",
                    help="调试用：关闭 fail-on-error，允许推理失败时静默返回空 caption")
    # Ray/Daft actor 资源控制
    ap.add_argument("--num-cpus", type=float, default=2.0,
                    help="每个 UDF actor 请求的 CPU 数")
    ap.add_argument("--num-gpus", type=float, default=0.0,
                    help="每个 UDF actor 请求的 GPU 数；默认 0 表示按 tensor-parallel-size 自动设为 tp")
    ap.add_argument("--concurrency", type=int, default=1,
                    help="并发 actor 数上限；vLLM 建议 = 可用 GPU / tp")
    ap.add_argument("--batch-size", type=int, default=1,
                    help="每次 UDF 调用处理的 row 数")
    args = ap.parse_args()

    if not 0.0 < args.gpu_memory_utilization < 1.0:
        ap.error("--gpu-memory-utilization must be between 0 and 1")
    tp = max(1, args.tensor_parallel_size)
    # actor 占卡数：显式传 --num-gpus 就用它；否则默认 = tp
    num_gpus = float(args.num_gpus) if args.num_gpus > 0 else float(tp)
    mp, mn = _resolve_model_dir(args.model_path, args.model_name)
    print(f"[P8-caption] model={mn} tp={tp} num_gpus={num_gpus} -> col={args.caption_col}")

    run_column_op_on_subset(
        args, QwenVLVideoUnderstandingVLLM,
        predicate=lambda r: bool(r.get("clip")),
        default_row_value={args.caption_col: None},
        construct_args={
            "video_src_type": "video_url",
            "prompt": args.caption_prompt,
            "model_path": mp,
            "model_name": mn,
            "tensor_parallel_size": tp,
            "dtype": args.dtype,
            "quantization": args.quantization,
            "gpu_memory_utilization": args.gpu_memory_utilization,
            "max_model_len": args.max_model_len,
            "enforce_eager": args.enforce_eager,
            "max_pixels": args.max_pixels,
            "fps": args.fps,
            "max_tokens": args.max_tokens,
            "backend": args.backend,
            "fail_on_error": args.fail_on_error,
        },
        in_cols=["clip"],
        out_col=args.caption_col,
        num_cpus=args.num_cpus, num_gpus=num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size,
        use_process=False,
    )


if __name__ == "__main__":
    main()
