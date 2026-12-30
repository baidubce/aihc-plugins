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

"""P2 · 算子2 3D 手部重建（VideoHandReconstructionHawor，GPU：HaWoR+MoGe+MANO）.

独立运行（百舸 GPU）：
    DAFT_RUNNER=ray python <path>/steps/p2_2_hand_recon.py --input tmp_data/p2/s1_clips.jsonl \\
        --output tmp_data/p2/s2_recon.jsonl
输入列：clip。输出新增列：recon（重建结果）、hand_pose_seq（摊平，可直接喂 HandActionCompute）。
模型路径默认走 PFS ``$AIHC_MODEL_DIR``（未设置时需显式传入模型路径参数），可用 --xxx 覆盖。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, read_rows, run_column_op
from daft.aihc.functions.video.video_hand_reconstruction_hawor import VideoHandReconstructionHawor


def main() -> None:
    """解析命令行参数并执行算子。HaWoR 未生成重建记录或手部结果为空时抛出 RuntimeError。"""
    ap = base_parser(__doc__)
    ap.add_argument("--model-dir", required=True, help="模型根目录")
    ap.add_argument("--mano-right", default=None)
    ap.add_argument("--hawor-ckpt", default=None)
    ap.add_argument("--hawor-config", default=None)
    ap.add_argument("--hawor-detector", default=None)
    ap.add_argument("--moge-model", default=None)
    ap.add_argument("--hawor-repo-dir", default=None)
    ap.add_argument("--concurrency", type=int, default=1, help="GPU 算子并发；单卡=1 避免抢显存")
    args = ap.parse_args()

    md = args.model_dir
    if args.mano_right is None:
        args.mano_right = f"{md}/mano_v1_2/models/MANO_RIGHT.pkl"
    if args.hawor_ckpt is None:
        args.hawor_ckpt = f"{md}/HaWoR-weights/hawor/checkpoints/hawor.ckpt"
    if args.hawor_config is None:
        args.hawor_config = f"{md}/HaWoR-weights/hawor/model_config.yaml"
    if args.hawor_detector is None:
        args.hawor_detector = f"{md}/HaWoR-weights/external/detector.pt"
    if args.moge_model is None:
        args.moge_model = f"{md}/moge-2-vitl/model.pt"
    if args.hawor_repo_dir is None:
        args.hawor_repo_dir = f"{md}/HaWoR-repo"

    run_column_op(
        args, VideoHandReconstructionHawor,
        construct_args={
            "hawor_model_path": args.hawor_ckpt,
            "hawor_config_path": args.hawor_config,
            "hawor_detector_path": args.hawor_detector,
            "mano_right_path": args.mano_right,
            "moge_model_path": args.moge_model,
            "hawor_repo_dir": args.hawor_repo_dir,
            "fail_on_error": True,
        },
        in_cols=["clip"],
        out_col="recon",
        num_cpus=2, num_gpus=1, concurrency=args.concurrency, use_process=False,
        struct_fields=[("hand_pose_seq", "hand_pose_seq")],
    )

    rows = read_rows(args.output)
    if not rows:
        raise RuntimeError("HaWoR produced no reconstruction rows")
    empty = [row.get("clip", "<unknown>") for row in rows if not row.get("hand_pose_seq")]
    if empty:
        raise RuntimeError(
            f"HaWoR produced empty hand trajectories for {len(empty)}/{len(rows)} clips: "
            + ", ".join(map(str, empty[:3]))
        )


if __name__ == "__main__":
    main()