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

"""P6 · 算子23 结构化 Caption（StructuredCaptionPipeline，GPU）.

- 仅对 keep=True 的行跑 caption；视频/图像双分支。
"""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.multimodal.structured_caption_pipeline import StructuredCaptionPipeline
from daft.aihc.common.pipeline import is_image, is_video, keep_true, run_column_op_on_subset
from daft.aihc.common.pipeline import resolve_model_dir
from daft.aihc.common.pipeline import add_ray_args


def _auto_detect_gpu() -> tuple[str, int, int]:
    """检测本机 GPU 情况，返回 (推荐 backend, tp, max_model_len)。

    策略（按 vLLM 显存需求经验值）：
    - 有卡显存 ≥ 40 GB → vllm tp=1, max_model_len=32000（40 GB 及以上显存的卡）
    - 有 ≥ 2 张卡且单卡 20~40 GB → transformers tp=N（走 accelerate 分卡，绕开 vllm 多进程冲突）
    - 只有 1 张小卡（<20 GB）→ transformers tp=1（vllm 也塞不下）
    - 完全没卡 → transformers tp=1 走 CPU 兜底
    """
    try:
        import torch
        if not torch.cuda.is_available():
            return "transformers", 1, 8192
        n = torch.cuda.device_count()
        min_gb = min(
            torch.cuda.get_device_properties(i).total_memory / (1024 ** 3)
            for i in range(n)
        )
        # Qwen2.5-VL-7B bf16 权重 ~15GB, 加 kv cache 单卡 ≥ 22GB 才够 vllm 顺畅
        if min_gb >= 40:
            return "vllm", 1, 32000
        if n >= 2:
            # 单卡显存不足时用 transformers 分卡（accelerate 无子进程 spawn 问题）
            return "transformers", n, 8192
        return "transformers", 1, 8192
    except Exception as e:
        print(f"[p6_09] GPU auto-detect 失败，兜底 transformers/1/8192: {e}")
        return "transformers", 1, 8192



def _src(r: dict) -> str:
    """从行参数 r 返回媒体路径；视频优先使用处理后的路径，其他模态取 url 或空串。"""
    if is_video(r):
        return r.get("compressed") or r.get("cropped") or r.get("clip") or r.get("url")
    return r.get("url") or ""


def _make_pred(modality_check):
    """参数 modality_check 为模态判定函数，返回同时检查保留标记、模态和媒体来源的行过滤器。"""
    def _pred(r: dict) -> bool:
        """返回行参数 r 是否已保留、模态匹配且有可用媒体路径。"""
        return keep_true(r) and modality_check(r) and bool(_src(r))
    return _pred


def main() -> None:
    """CLI 入口：对通过筛选的视频/图像用 VL 模型生成 caption。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-path", default="/opt/aihc/models",
                    help="模型 root（若 --model-name 是绝对路径则忽略）")
    ap.add_argument("--model-name", default="Qwen/Qwen2.5-VL-7B-Instruct",
                    help="HF 前缀（拼在 --model-path 后）或绝对路径（直接用，忽略 --model-path）")
    ap.add_argument("--lora-path", default=None)
    ap.add_argument("--backend", default="auto", choices=["auto", "vllm", "transformers"],
                    help="'auto' 会根据本机 GPU 自动选择 backend 和 tp（详见 _auto_detect_gpu）")
    # vLLM 后端专用参数（--backend transformers 时忽略）
    ap.add_argument("--tensor-parallel-size", type=int, default=-1,
                    help="tp 分卡数；-1 表示 --backend=auto 时自动检测（1 卡 tp=1，2 卡 tp=2 走 accelerate）")
    ap.add_argument("--gpu-memory-utilization", type=float, default=0.85,
                    help="vLLM 每卡显存占用比例")
    ap.add_argument("--max-model-len", type=int, default=-1,
                    help="vLLM max_model_len；-1 表示自动（≥40G 显存用 32000，24G 卡用 8192）")
    ap.add_argument("--enforce-eager", action="store_true",
                    help="vLLM 禁用 CUDA graphs（新卡兼容性差时打开）")
    add_ray_args(ap, default_num_cpus=2.0, default_num_gpus=1.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    # 自动检测 GPU 情况（当 backend=auto 或 tp/max_model_len 未指定时）
    if args.backend == "auto" or args.tensor_parallel_size < 0 or args.max_model_len < 0:
        auto_backend, auto_tp, auto_mml = _auto_detect_gpu()
        if args.backend == "auto":
            args.backend = auto_backend
        if args.tensor_parallel_size < 0:
            args.tensor_parallel_size = auto_tp
        if args.max_model_len < 0:
            args.max_model_len = auto_mml
        print(
            f"[p6_09] auto-detect result: backend={args.backend} "
            f"tp={args.tensor_parallel_size} max_model_len={args.max_model_len}"
        )

    mp, mn = resolve_model_dir(args.model_path, args.model_name)

    # vLLM 后端专用 kwargs（transformers 后端里算子会忽略这些字段）
    vllm_kwargs = {
        "tensor_parallel_size": args.tensor_parallel_size,
        "gpu_memory_utilization": args.gpu_memory_utilization,
        "max_model_len": args.max_model_len,
        "enforce_eager": args.enforce_eager,
    }

    # 视频分支
    args_video_out = args.output + ".video_stage.jsonl"
    orig_output = args.output

    # 先跑视频
    from daft.aihc.common.pipeline import read_rows, write_rows

    rows = read_rows(args.input)
    for r in rows:
        r["caption_input"] = _src(r) if (is_video(r) or is_image(r)) else None
    write_rows(args.input, rows)

    args.output = args_video_out
    run_column_op_on_subset(
        args, StructuredCaptionPipeline,
        predicate=_make_pred(is_video),
        default_row_value={"caption": None},
        construct_args={
            "content_src_type": "video_url",
            "model_path": mp, "model_name": mn,
            "lora_path": args.lora_path, "backend": args.backend,
            "fail_on_error": False,
            **vllm_kwargs,
        },
        in_cols=["caption_input"],
        out_col="caption",
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
        use_process=False,
    )

    # 再跑图像（以视频结果为输入）
    args.input = args_video_out
    args.output = orig_output
    run_column_op_on_subset(
        args, StructuredCaptionPipeline,
        predicate=_make_pred(is_image),
        default_row_value={"caption": None},
        construct_args={
            "content_src_type": "image_url",
            "model_path": mp, "model_name": mn,
            "lora_path": args.lora_path, "backend": args.backend,
            "fail_on_error": False,
            **vllm_kwargs,
        },
        in_cols=["caption_input"],
        out_col="caption",
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
        concurrency=args.concurrency,
        batch_size=args.batch_size if args.batch_size is not None else 1,
        use_process=False,
    )


if __name__ == "__main__":
    main()
