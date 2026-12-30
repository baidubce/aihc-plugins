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

"""P1 视觉清洗 · 编排脚本（把 6 个独立算子按 DAG 串起来跑通）.

链路：去畸变 → 按场景切分 → 元数据 → 清晰度 → 运动分 → 质量过滤 → 高质量片段清单
数据流走 PFS/BOS 挂载点：input_data/p1 -> tmp_data/p1（各算子接力）-> output_data/p1。
公共依赖来自 aihc 算子库（平台镜像自带），因此本编排脚本与各算子在**任意目录**都能跑通。

运行：
    DAFT_RUNNER=native python <path>/pipelines/p1_visual_clean.py --no-undistort
    # 或指定：--manifest ... --out ... --tmp-dir ...
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import run_step, workflow_dirs


def main() -> None:
    """解析命令行参数并按 DAG 编排执行。由各步骤写出产物，不返回数据。"""
    steps, in_dir, tmp_dir_default, out_dir = workflow_dirs(__file__, "p1")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", default=os.path.join(in_dir, "manifest.json"))
    ap.add_argument("--out", default=os.path.join(out_dir, "clips.jsonl"))
    ap.add_argument("--tmp-dir", default=tmp_dir_default)
    ap.add_argument("--clarity-min", type=float, default=20.0)
    ap.add_argument("--motion-min", type=float, default=0.05)
    ap.add_argument("--min-duration", type=float, default=0.5)
    ap.add_argument("--no-undistort", action="store_true")
    args = ap.parse_args()

    t = args.tmp_dir

    def S(name: str) -> str:
        """参数 name 为算子脚本文件名，返回它在步骤目录下的绝对路径。"""
        return os.path.join(steps, name)

    if args.no_undistort:
        split_in, video_col = args.manifest, "video"
    else:
        s1 = os.path.join(t, "s1_undistort.jsonl")
        run_step(S("p1_1_undistort.py"), "--input", args.manifest, "--output", s1, "--tmp-dir", t)
        split_in, video_col = s1, "undistorted"

    s2 = os.path.join(t, "s2_clips.jsonl")
    run_step(S("p1_2_split_scene.py"), "--input", split_in, "--output", s2, "--tmp-dir", t,
             "--video-col", video_col)

    s3 = os.path.join(t, "s3_meta.jsonl")
    run_step(S("p1_3_metadata.py"), "--input", s2, "--output", s3, "--tmp-dir", t)

    s4 = os.path.join(t, "s4_clarity.jsonl")
    run_step(S("p1_4_sharpness.py"), "--input", s3, "--output", s4, "--tmp-dir", t)

    s5 = os.path.join(t, "s5_motion.jsonl")
    run_step(S("p1_5_motion.py"), "--input", s4, "--output", s5, "--tmp-dir", t)

    run_step(S("p1_6_filter.py"), "--input", s5, "--output", args.out, "--tmp-dir", t,
             "--clarity-min", str(args.clarity_min), "--motion-min", str(args.motion_min),
             "--min-duration", str(args.min_duration))

    print(f"\n[P1] done -> {args.out}")


if __name__ == "__main__":
    main()