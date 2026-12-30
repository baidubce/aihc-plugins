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

"""P2 人类视频 → LeRobot v3.0 · 编排脚本（6 个独立算子按 DAG 串起来跑通）.

链路：按场景切分 → 3D手部重建(HaWoR,GPU) → 动作解算 → 轨迹平滑 → 原子动作切分 → 导出 v3.0
数据流：input_data/p2 -> tmp_data/p2（接力）-> output_data/p2/lerobot（v3.0 数据集，最终产物）。

依赖 & 环境（与本管线的逐步运行方式一致，百舸 GPU 必需）：
    - aihc-daft（平台镜像自带，含算子库）+ GPU（HaWoR 手部重建）
    - HaWoR / MoGe / MANO 模型权重（默认从 ``$AIHC_MODEL_DIR`` 拉；可用对应 --xxx 参数覆盖具体路径）
    - Python 环境 var：``DAFT_RUNNER=ray``（默认；GPU actor 只能走 Ray）
    - libstdc++ >= CXXABI_1.3.15：需要把 conda ``lib/`` 前置到 LD_LIBRARY_PATH

输入：
    input_data/p2/manifest_real.json —— 每行 ``{video: "<abs_path>", task: "..."}``（可选 task）
    ``P2_MANIFEST`` env 可覆盖。真实手部视频，无合成 fallback。

产物：
    output_data/p2/lerobot/ —— LeRobot v3.0 数据集根目录（parquet + meta + videos）
    重要文件：meta/info.json 里 codebase_version=v3.0，total_frames>0

step-by-step 各算子（共 6 步）：
    [1/6] VideoSplitByScene（p2_1_split_scene.py）    --task "pick and place the object"（默认注入 task）
    [2/6] VideoHandReconstructionHawor（p2_2_hand_recon.py，GPU）
                                                     可选 --mano-right/--hawor-ckpt/--hawor-config/
                                                     --hawor-detector/--moge-model/--hawor-repo-dir（默认走 $AIHC_MODEL_DIR）
    [3/6] HandActionCompute（p2_3_hand_action.py）
    [4/6] TrajectorySmooth（p2_4_traj_smooth.py）
    [5/6] AtomicActionSegment（p2_5_atomic_segment.py）
    [6/6] ExportToLeRobotV30（p2_6_export_lerobot.py，路 C：分片写 + 主进程 merge）
                                                     --repo-id --fps --vcodec [--use-videos] [--encoder-threads]
                                                     默认 repo_id=human_demo_v3, fps=30, vcodec=h264

运行（百舸 GPU）：
    DAFT_RUNNER=ray python <path>/pipelines/p2_human_video_to_lerobot.py --repo-id human_demo_v3
模型路径默认走 $AIHC_MODEL_DIR（各算子内置默认），如需覆盖用对应 --xxx 传入。
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import opt, run_step, workflow_dirs


def main() -> None:
    """解析命令行参数并按 DAG 编排运行 P2 全流程。由各步骤写出产物，不返回数据。"""
    steps, in_dir, tmp_dir_default, out_dir = workflow_dirs(__file__, "p2")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", default=os.path.join(in_dir, "manifest.json"))
    ap.add_argument("--out", default=os.path.join(out_dir, "lerobot"))
    ap.add_argument("--tmp-dir", default=tmp_dir_default)
    ap.add_argument("--repo-id", default="human_demo_v3")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--task", default="pick and place the object")
    ap.add_argument("--use-videos", action="store_true")
    ap.add_argument("--vcodec", default="h264")
    ap.add_argument("--encoder-threads", type=int, default=None)
    ap.add_argument("--no-split", action="store_true")
    # HaWoR/MoGe/MANO 模型路径（None 时用算子内置默认，即 $AIHC_MODEL_DIR）
    ap.add_argument("--mano-right", default=None)
    ap.add_argument("--hawor-ckpt", default=None)
    ap.add_argument("--hawor-config", default=None)
    ap.add_argument("--hawor-detector", default=None)
    ap.add_argument("--moge-model", default=None)
    ap.add_argument("--hawor-repo-dir", default=None)
    args = ap.parse_args()

    t = args.tmp_dir

    def S(name: str) -> str:
        """参数 name 为算子脚本文件名，返回它在步骤目录下的绝对路径。"""
        return os.path.join(steps, name)

    s1 = os.path.join(t, "s1_clips.jsonl")
    run_step(S("p2_1_split_scene.py"), "--input", args.manifest, "--output", s1, "--tmp-dir", t,
             "--task", args.task, *opt("--no-split", args.no_split))

    s2 = os.path.join(t, "s2_recon.jsonl")
    run_step(S("p2_2_hand_recon.py"), "--input", s1, "--output", s2, "--tmp-dir", t,
             *opt("--mano-right", args.mano_right), *opt("--hawor-ckpt", args.hawor_ckpt),
             *opt("--hawor-config", args.hawor_config), *opt("--hawor-detector", args.hawor_detector),
             *opt("--moge-model", args.moge_model), *opt("--hawor-repo-dir", args.hawor_repo_dir))

    s3 = os.path.join(t, "s3_action.jsonl")
    run_step(S("p2_3_hand_action.py"), "--input", s2, "--output", s3, "--tmp-dir", t)

    s4 = os.path.join(t, "s4_smooth.jsonl")
    run_step(S("p2_4_traj_smooth.py"), "--input", s3, "--output", s4, "--tmp-dir", t)

    s5 = os.path.join(t, "s5_segments.jsonl")
    run_step(S("p2_5_atomic_segment.py"), "--input", s4, "--output", s5, "--tmp-dir", t)

    s6 = os.path.join(t, "s6_export.jsonl")
    run_step(S("p2_6_export_lerobot.py"), "--input", s5, "--out", args.out, "--output", s6,
             "--repo-id", args.repo_id, "--fps", str(args.fps), "--vcodec", args.vcodec,
             *opt("--encoder-threads", args.encoder_threads), *opt("--use-videos", args.use_videos))

    print(f"\n[P2] done -> {args.out}")


if __name__ == "__main__":
    main()