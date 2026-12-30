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

"""P5 异构多格式统一合并 · 编排脚本（独立算子按 DAG 串起来跑通）.

链路：递归解压 → 源格式路由 → RLDS分支转换 / v2.1分支转换 →（可选 跨本体对齐）→ 统一合并。
数据流：input_data/p5/archive（tar）-> tmp_data/p5（解压+接力）-> output_data/p5/unified（最终产物）。
合成冒烟数据里 tar 内无真实数据集：解压+路由验证后跳过转换/合并。

- 默认（同构）：直接扫描 out 下 v3.0 子集合并（要求 fps/robot_type/features 一致）。
- --align（异构）：合并前先做跨本体对齐（统一 fps/robot_type/features）再合并。

依赖 & 环境（与本管线的逐步运行方式一致）：
    - aihc-daft（平台镜像自带，含算子库）+ 真实 RLDS tar/v2.1 目录（无合成 fallback）
    - Python 环境 var：``DAFT_RUNNER=native``（默认；分片间 daft 就地并行）
    - libstdc++ >= CXXABI_1.3.15：需要在启动前 ``LD_LIBRARY_PATH`` 前置 conda ``lib/``
    - 软件编码（默认 h264）会 export ``CUDA_VISIBLE_DEVICES=""``；显式 nvenc 才启用硬件编码
    - **可选开关**（默认关闭）：
      * ``P5_RLDS_ALLOWLIST=cmu_stretch,pusht`` —— 仅纳入指定 RLDS 数据集（tar 前缀匹配）
      * ``P5_WARM_DIR=/path`` —— 两段式运行：无 marker → prewarm 完整跑；有 marker → live 模式只跑 s5+s6
      * ``AIHC_CONCAT_VERIFY=1`` —— 打开 concat 内部 ffprobe 帧数校验（默认关闭，merge 外层校验始终生效）

输入：
    input_data/p5/archive_real/*.tar  —— RLDS 归档；``P5_RLDS_ARCHIVE_DIR`` env 可覆盖
    input_data/p5/v21/<数据集>/       —— LeRobot v2.1 目录（逐步运行时先打包成 tar 再送 s1）
    逐步运行时会把两者合并到 tmp_data/p5/benchmark_archive/ 一次性喂给 s1

产物：
    output_data/p5/unified/unified_v3/ —— 单一 v3.0 数据集根目录（parquet + meta + videos）
    中间产物：output_data/p5/benchmark_unified/<子集名>/（s3/s4 转换）+ _aligned/（s5 对齐）

step-by-step 各算子（共 6 步）：
    [1/6] RecursiveTarUncompress（p5_1_extract.py）
                                --input <tar 归档目录> --output <s1 handoff jsonl> --tmp-dir <解压根>
    [2/6] detect_format（p5_2_route.py，源格式路由 rlds/v21）
                                --input --output --tmp-dir
    [3/6] ConvertRldsToLerobot（p5_3_convert_rlds.py，RLDS 分支）
                                --input <s2 jsonl> --output <s3 jsonl> --tmp-dir <v3 产物根>
                                --num-splits <N> --vcodec <h264|auto|nvenc> [--encoder-threads <N>]
    [4/6] ConvertDatasetV21ToV30（p5_4_convert_v21.py，v2.1 分支）
                                --input <s2 jsonl> --output <s4 jsonl> --tmp-dir <v3 产物根>
    [5/6] AlignLeRobotV30（p5_5_align.py，跨本体对齐；fan-in s3+s4；--align 时才启用）
                                --input <s3.jsonl> <s4.jsonl> --output <s5 jsonl> --tmp-dir <_aligned 根>
                                --normalize <none|meanstd|minmax> [--target-fps <N>]
                                [--target-robot-type <str>] [--vcodec <str>] [--encoder-threads <N>]
    [6/6] merge_datasets（p5_6_merge.py，统一合并 → 最终产物）
                                --input <s5.jsonl>（或直接 s3+s4）--output <最终 unified_v3 目录> --tmp-dir <scratch>
                                [--aggr-repo-id <str>]

运行：
    DAFT_RUNNER=native python <path>/pipelines/p5_unify_merge.py
    DAFT_RUNNER=native python <path>/pipelines/p5_unify_merge.py --align --normalize meanstd
"""

from __future__ import annotations

import argparse
import os

from daft.aihc.common.pipeline import opt, read_rows, run_step, workflow_dirs


def main() -> None:
    """解析命令行参数并按 DAG 编排运行 P5 全流程。由各步骤写出产物，不返回数据。"""
    steps, in_dir, tmp_dir_default, out_dir = workflow_dirs(__file__, "p5")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--archive-dir", default=os.path.join(in_dir, "archive"))
    ap.add_argument("--out", default=os.path.join(out_dir, "unified"))
    ap.add_argument("--tmp-dir", default=tmp_dir_default)
    ap.add_argument("--num-splits", type=int, default=3)
    # 异构合并：合并前跨本体对齐
    ap.add_argument("--align", action="store_true",
                    help="异构合并：合并前先做跨本体对齐（统一 fps/robot_type/features）")
    ap.add_argument("--target-fps", type=int, default=None,
                    help="对齐目标帧率；缺省取各数据集 fps 的最小值")
    ap.add_argument("--target-robot-type", default="aligned_generic",
                    help="对齐后统一的 robot_type 标签")
    ap.add_argument("--normalize", choices=["none", "meanstd", "minmax"], default="none",
                    help="动作/状态逐维归一化方式（用各数据集自身 stats）")
    ap.add_argument("--vcodec", default="h264",
                    help="对齐时视频编码器：h264(默认,快)/auto(自动选硬件编码)/libsvtav1(慢,高压缩)")
    ap.add_argument("--encoder-threads", type=int, default=None,
                    help="对齐时每个编码器实例的线程数")
    args = ap.parse_args()

    t = args.tmp_dir
    ns = str(args.num_splits)

    def S(name: str) -> str:
        """参数 name 为算子脚本文件名，返回它在步骤目录下的绝对路径。"""
        return os.path.join(steps, name)

    s1 = os.path.join(t, "s1_dirs.jsonl")
    run_step(S("p5_1_extract.py"), "--archive-dir", args.archive_dir,
             "--tmp-dir", os.path.join(t, "extracted"), "--output", s1)

    s2 = os.path.join(t, "s2_routed.jsonl")
    run_step(S("p5_2_route.py"), "--input", s1, "--output", s2, "--tmp-dir", t)

    routed = read_rows(s2)
    if not any(r.get("fmt") in ("rlds", "v21") for r in routed):
        print(f"\n[P5] no RLDS/v2.1 datasets under {args.archive_dir}; "
              f"extraction + routing validated, skip convert/merge")
        return

    run_step(S("p5_3_convert_rlds.py"), "--input", s2, "--out", args.out, "--num-splits", ns,
             "--vcodec", args.vcodec, *opt("--encoder-threads", args.encoder_threads),
             "--output", os.path.join(t, "s3_rlds.jsonl"))
    run_step(S("p5_4_convert_v21.py"), "--input", s2, "--out", args.out,
             "--output", os.path.join(t, "s4_v21.jsonl"))
    # 工作流契约：s5/s6 直接以 nargs 收多个上游产物 jsonl，DAG 上是 fan-in 节点。
    # 未来若新增转换分支（如 s3.5_xxx.jsonl），只需在下面追加到 --input 列表即可，不用改胶水。
    convert_jsonls = [os.path.join(t, "s3_rlds.jsonl"), os.path.join(t, "s4_v21.jsonl")]

    if args.align:
        s5 = os.path.join(t, "s5_aligned.jsonl")
        run_step(S("p5_5_align.py"), "--input", *convert_jsonls, "--out", args.out,
                 *opt("--target-fps", args.target_fps),
                 "--target-robot-type", args.target_robot_type, "--normalize", args.normalize,
                 "--vcodec", args.vcodec, *opt("--encoder-threads", args.encoder_threads),
                 "--output", s5)
        run_step(S("p5_6_merge.py"), "--input", s5, "--out", args.out,
                 "--base-path", os.path.join(args.out, "_aligned"))
    else:
        # 同构合并：跳过 align，s6 直接 fan-in s3/s4/... 所有转换分支
        run_step(S("p5_6_merge.py"), "--input", *convert_jsonls, "--out", args.out)

    print(f"\n[P5] done -> {os.path.join(args.out, 'unified_v3')}")


if __name__ == "__main__":
    main()