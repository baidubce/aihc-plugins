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

"""P3 Caption/打标 · 编排脚本（8 个独立算子按 DAG 串起来跑通）.

链路：切分 → 代表帧 → YOLO检测 → 相机标定 → 全身位姿 → 2D→3D框提升 → QwenVL Caption → 富标签 JSONL
数据流：input_data/p3 -> tmp_data/p3（接力）-> output_data/p3/labeled.jsonl（最终产物）。

运行（百舸 GPU）：
    DAFT_RUNNER=ray python <path>/pipelines/p3_caption_labeling.py \\
        --perception-gpu-frac 0.3 --qwenvl-enforce-eager
模型路径默认走 $AIHC_MODEL_DIR（各算子内置默认），如需覆盖用对应 --xxx 传入。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import opt, run_step, workflow_dirs


def main() -> None:
    """解析命令行参数并按 DAG 编排执行。由各步骤写出产物，不返回数据。"""
    steps, in_dir, tmp_dir_default, out_dir = workflow_dirs(__file__, "p3")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", default=os.path.join(in_dir, "manifest.json"))
    ap.add_argument("--out", default=os.path.join(out_dir, "labeled.jsonl"))
    ap.add_argument("--tmp-dir", default=tmp_dir_default)
    ap.add_argument("--no-split", action="store_true")
    # 模型路径（必传，工作流场景由 YAML 注入）
    ap.add_argument("--model-dir", required=True, help="模型根目录")
    # 感知算子 GPU 调度 + 模型路径覆盖（None 则按 model-dir 拼接默认子路径）
    ap.add_argument("--gpu-concurrency", type=int, default=1)
    ap.add_argument("--perception-gpu-frac", type=float, default=1.0)
    ap.add_argument("--yolo-model", default=None)
    ap.add_argument("--moge-model", default=None)
    ap.add_argument("--dwpose-dir", default=None)
    # QwenVL 调优
    ap.add_argument("--caption-prompt", default=None)
    ap.add_argument("--qwenvl-model-path", default=None)
    ap.add_argument("--qwenvl-model-name", default=None)
    ap.add_argument("--qwenvl-tensor-parallel", type=int, default=None,
                    help="张量并行 GPU 数；7B=1，32B=2，72B=4")
    ap.add_argument("--qwenvl-dtype", default=None,
                    choices=["auto", "bfloat16", "float16", "float32"])
    ap.add_argument("--qwenvl-quantization", default=None)
    ap.add_argument("--qwenvl-gpu-mem", type=float, default=None)
    ap.add_argument("--qwenvl-max-model-len", type=int, default=None)
    ap.add_argument("--qwenvl-enforce-eager", action="store_true")
    ap.add_argument("--qwenvl-max-pixels", type=int, default=None)
    ap.add_argument("--qwenvl-fps", type=float, default=None)
    args = ap.parse_args()

    t = args.tmp_dir
    gc, pf = str(args.gpu_concurrency), str(args.perception_gpu_frac)

    def S(name: str) -> str:
        """参数 name 为算子脚本文件名，返回它在步骤目录下的绝对路径。"""
        return os.path.join(steps, name)

    s1 = os.path.join(t, "s1_clips.jsonl")
    run_step(S("p3_1_split_scene.py"), "--input", args.manifest, "--output", s1, "--tmp-dir", t,
             *opt("--no-split", args.no_split))

    s2 = os.path.join(t, "s2_frame.jsonl")
    run_step(S("p3_2_first_frame.py"), "--input", s1, "--output", s2, "--tmp-dir", t)

    s3 = os.path.join(t, "s3_yolo.jsonl")
    run_step(S("p3_3_yolo.py"), "--input", s2, "--output", s3, "--tmp-dir", t,
             "--model-dir", args.model_dir,
             "--gpu-concurrency", gc, "--perception-gpu-frac", pf, *opt("--yolo-model", args.yolo_model))

    s4 = os.path.join(t, "s4_cam.jsonl")
    run_step(S("p3_4_camera_calib.py"), "--input", s3, "--output", s4, "--tmp-dir", t,
             "--model-dir", args.model_dir,
             "--gpu-concurrency", gc, "--perception-gpu-frac", pf, *opt("--moge-model", args.moge_model))

    s5 = os.path.join(t, "s5_pose.jsonl")
    run_step(S("p3_5_pose.py"), "--input", s4, "--output", s5, "--tmp-dir", t,
             "--model-dir", args.model_dir,
             "--gpu-concurrency", gc, "--perception-gpu-frac", pf, *opt("--dwpose-dir", args.dwpose_dir))

    s6 = os.path.join(t, "s6_lift.jsonl")
    run_step(S("p3_6_lift_bbox.py"), "--input", s5, "--output", s6, "--tmp-dir", t)

    s7 = os.path.join(t, "s7_caption.jsonl")
    run_step(S("p3_7_caption.py"), "--input", s6, "--output", s7, "--tmp-dir", t,
             "--model-dir", args.model_dir,
             *opt("--caption-prompt", args.caption_prompt),
             *opt("--qwenvl-model-path", args.qwenvl_model_path),
             *opt("--qwenvl-model-name", args.qwenvl_model_name),
             *opt("--qwenvl-tensor-parallel", args.qwenvl_tensor_parallel),
             *opt("--qwenvl-dtype", args.qwenvl_dtype),
             *opt("--qwenvl-quantization", args.qwenvl_quantization),
             *opt("--qwenvl-gpu-mem", args.qwenvl_gpu_mem),
             *opt("--qwenvl-max-model-len", args.qwenvl_max_model_len),
             *opt("--qwenvl-enforce-eager", args.qwenvl_enforce_eager),
             *opt("--qwenvl-max-pixels", args.qwenvl_max_pixels),
             *opt("--qwenvl-fps", args.qwenvl_fps))

    run_step(S("p3_8_writeout.py"), "--input", s7, "--output", args.out, "--tmp-dir", t)

    print(f"\n[P3] done -> {args.out}")


if __name__ == "__main__":
    main()