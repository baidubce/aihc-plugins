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

"""P4 RLDS/OXE → LeRobot v3.0 · 编排脚本（2 个独立算子按 DAG 串起来跑通）.

链路：分片转换(ConvertRldsToLerobot) → 合并(merge_splits)。
数据流：input_data/p4/oxe（真实 OXE）-> output_data/p4/<dataset>（v3.0 数据集，最终产物）。

依赖 & 环境（与本管线的逐步运行方式一致）：
    - aihc-daft（平台镜像自带，含算子库）+ 真实 OXE 数据集（P4 无合成 fallback）
    - Python 环境 var：``DAFT_RUNNER=native``（默认，单机足够；分片间 daft 就地并行）
    - libstdc++ >= CXXABI_1.3.15：需要在启动前 ``LD_LIBRARY_PATH`` 前置 conda ``lib/``
    - 软件编码（vcodec=h264，默认）会 export ``CUDA_VISIBLE_DEVICES=""`` 隐藏 GPU
      避免 TensorFlow PTX JIT 和显存预分配；显式 auto/h264_nvenc/hevc_nvenc 才启用硬件编码

输入：
    input_data/p4/oxe/<dataset>/<version>/  —— 真实 OXE 数据集（如 cmu_play_fusion）
    环境变量 override：``OXE_DIR``（默认 input_data/p4/oxe）、``OXE_DATASET``（默认 cmu_play_fusion）、
    ``NUM_SPLITS``（默认 2）、``VCODEC``（默认 h264）

产物：
    output_data/p4/<dataset>/ —— LeRobot v3.0 数据集根目录（parquet + meta + videos）
    校验：meta/info.json.codebase_version=v3.0，total_frames>0；merge 结尾会 ffprobe fail-loud

step-by-step 各算子（共 2 步）：
    [1/2] ConvertRldsToLerobot（p4_1_convert.py，分片转换）
                                --input <oxe_root_parent> --output <handoff jsonl> --tmp-dir <shard_root>
                                --dataset <name> --num-splits <N> --vcodec <h264|auto|libsvtav1>
                                [--no-videos] [--encoder-threads <N>]
    [2/2] merge_splits（p4_2_merge.py，合并分片 → 最终产物）
                                --input <handoff jsonl> --output <最终 v3.0 数据集目录> --tmp-dir <scratch>
                                --repo-id <name> --num-splits <N> [--no-cleanup]
                                （内部有 _verify_merged_video_frame_counts，mp4 帧数 vs parquet 行数 fail-loud）

运行：
    DAFT_RUNNER=native python <path>/pipelines/p4_rlds_to_lerobot.py \\
        --dataset cmu_play_fusion --num-splits 2
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import opt, run_step, workflow_dirs


def main() -> None:
    """解析命令行参数并按 DAG 编排运行 P4 全流程。由各步骤写出产物，不返回数据。"""
    steps, in_dir, _tmp_dir, out_dir = workflow_dirs(__file__, "p4")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", required=True, help="OXE 数据集名，如 cmu_play_fusion")
    ap.add_argument("--data-dir", default=os.path.join(in_dir, "oxe"))
    ap.add_argument("--out", default=None, help="默认 output_data/p4/<dataset>")
    ap.add_argument("--num-splits", type=int, default=5)
    ap.add_argument("--no-videos", action="store_true")
    ap.add_argument("--vcodec", default="h264",
                    help="视频编码器：h264(默认,快)/auto(自动选硬件编码)/libsvtav1(慢,高压缩)")
    ap.add_argument("--encoder-threads", type=int, default=None,
                    help="每个编码器实例的线程数")
    args = ap.parse_args()

    out = args.out or os.path.join(out_dir, args.dataset)
    ns = str(args.num_splits)

    def S(name: str) -> str:
        """参数 name 为算子脚本文件名，返回它在步骤目录下的绝对路径。"""
        return os.path.join(steps, name)

    run_step(S("p4_1_convert.py"), "--dataset", args.dataset, "--data-dir", args.data_dir,
             "--out", out, "--num-splits", ns, *opt("--no-videos", args.no_videos),
             "--vcodec", args.vcodec, *opt("--encoder-threads", args.encoder_threads))

    run_step(S("p4_2_merge.py"), "--out", out, "--repo-id", args.dataset, "--num-splits", ns)

    print(f"\n[P4] done -> {out}")


if __name__ == "__main__":
    main()