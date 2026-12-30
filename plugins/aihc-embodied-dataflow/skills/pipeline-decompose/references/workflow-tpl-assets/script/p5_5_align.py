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

"""P5 · 算子5 跨本体对齐（AlignLeRobotV30，CPU）—— 异构合并前置（可选）.

把上游 v3.0 子集统一到同一 fps/robot_type/features，输出到 ``{tmp_dir}/_aligned/``。

**Ray/Daft 工作流标准 3 参**：
    --input <jsonl> [<jsonl> ...]  : 一个或多个上游产物清单（p5_3/p5_4，支持 fan-in）
    --output <jsonl>               : 对齐后子集目录清单 JSONL（每行含 ``dir``）
    --tmp-dir <dir>                : 对齐产物根目录（``{tmp_dir}/_aligned/{name}``）

独立运行（fan-in 两个上游）：
    python <path>/steps/p5_5_align.py --input tmp_data/p5/s3_rlds.jsonl tmp_data/p5/s4_v21.jsonl \\
        --output tmp_data/p5/s5_aligned.jsonl --tmp-dir tmp_data/p5/converted --normalize meanstd

向后兼容：``--out`` 保留为 deprecated alias（转发到 --tmp-dir）。
"""

from __future__ import annotations

import argparse
import json
import os

from daft.aihc.common.pipeline import init_runtime, partitions_for, read_rows, write_rows


def main() -> None:
    """解析命令行参数并执行跨本体对齐。输入清单缺失时抛出 FileNotFoundError，数据集无效时抛出 ValueError，对齐失败时抛出 RuntimeError。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", dest="input", nargs="+", default=None,
                    help="一个或多个上游产物 JSONL（fan-in），每行含 dir")
    ap.add_argument("--output", dest="output", required=True,
                    help="对齐后子集清单 JSONL")
    ap.add_argument("--tmp-dir", dest="tmp_dir", default=None,
                    help="对齐产物根目录；对齐结果落在 ``{tmp_dir}/_aligned/{name}``")
    ap.add_argument("--target-fps", type=int, default=None, help="对齐目标帧率；缺省取各集 fps 最小值")
    ap.add_argument("--target-robot-type", default="aligned_generic")
    ap.add_argument("--normalize", choices=["none", "meanstd", "minmax"], default="none")
    ap.add_argument("--vcodec", default="h264",
                    help="视频编码器：h264(默认,快)/auto(自动选硬件编码nvenc)/libsvtav1(慢,高压缩)")
    ap.add_argument("--encoder-threads", type=int, default=None,
                    help="每个编码器实例的线程数；多数据集并行对齐时可限制")
    # Deprecated aliases
    ap.add_argument("--out", dest="tmp_dir", help="[deprecated] alias of --tmp-dir")
    args = ap.parse_args()
    if not args.input or not args.tmp_dir:
        ap.error("--input and --tmp-dir are required (or --out alias)")
    if args.vcodec not in {"auto", "h264_nvenc", "hevc_nvenc"}:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.merge_lerobot_v30 import discover_v30_datasets
    from daft.aihc.functions.embodied.align_lerobot_v30 import plan_unification
    from daft.aihc.functions.embodied.align_lerobot_v30_udf import AlignLeRobotV30

    # 工作流契约：union 所有上游 jsonl 里列出的目录，去重后严格按此清单对齐
    listed: list[str] = []
    seen: set[str] = set()
    for jf in args.input:
        if not os.path.exists(jf):
            raise FileNotFoundError(f"[P5-align] --input jsonl 不存在: {jf}")
        for r in read_rows(jf):
            d = r.get("dir")
            if d and d not in seen:
                seen.add(d)
                listed.append(d)
    roots = [d for d in listed
             if os.path.isdir(d)
             and os.path.exists(os.path.join(d, "meta", "info.json"))
             and os.path.basename(d.rstrip("/")) not in ("unified_v3",)
             and "/_aligned/" not in (d.rstrip("/") + "/")]
    missing = [d for d in listed if d not in roots]
    if missing:
        raise ValueError(f"[P5-align] --input 列出的目录不存在或缺 meta/info.json: {missing}")
    if not roots:
        raise ValueError(f"[P5-align] --input {args.input} 未列出任何有效 v3.0 数据集")
    print(f"[P5-align] union {len(args.input)} 个上游 jsonl → {len(roots)} 个数据集待对齐")

    infos = []
    for r in roots:
        with open(os.path.join(r, "meta", "info.json")) as f:
            infos.append((os.path.basename(r.rstrip("/")), json.load(f)))
    spec = plan_unification(infos, target_fps=args.target_fps,
                            target_robot_type=args.target_robot_type)
    print(f"[P5-align] spec fps={spec['fps']} robot_type={spec['robot_type']} "
          f"state_dim={spec['state_dim']} action_dim={spec['action_dim']} "
          f"image_keys={spec['image_keys']} hw={spec['image_hw']}")

    aligned_root = os.path.join(args.tmp_dir, "_aligned")
    os.makedirs(aligned_root, exist_ok=True)
    out_paths = [os.path.join(aligned_root, os.path.basename(r.rstrip("/"))) for r in roots]

    n = partitions_for(len(roots))
    ads = daft.from_pydict({"src_path": roots, "out_path": out_paths}).into_partitions(n)
    ads = ads.with_column(
        "align_result",
        aihc_udf(AlignLeRobotV30,
                 construct_args={"spec": spec, "normalize": args.normalize,
                                 "vcodec": args.vcodec, "encoder_threads": args.encoder_threads},
                 num_cpus=1, num_gpus=0, batch_size=1, concurrency=n, use_process=True)(
            col("src_path"), col("out_path")),
    )
    result = ads.collect().to_pylist()
    for row in result:
        print("[P5-align]", row["align_result"])
    failed = [r["align_result"] for r in result
              if not str(r["align_result"]).startswith("SUCCESS:")]
    if failed:
        raise RuntimeError(f"{len(failed)}/{len(result)} dataset alignments failed")
    write_rows(args.output, [{"dir": p} for p in out_paths])
    print(f"[P5-align] aligned -> {aligned_root}")


if __name__ == "__main__":
    main()