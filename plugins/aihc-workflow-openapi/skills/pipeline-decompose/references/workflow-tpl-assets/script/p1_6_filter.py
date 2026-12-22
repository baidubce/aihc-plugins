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

"""P1 · 算子6 质量过滤 + 产物整理（纯 CPU glue，非模型算子）.

按阈值筛掉模糊/静止/过短片段，输出高质量片段清单（pipeline P1 最终产物）。
独立运行：
    python <path>/steps/p1_6_filter.py --input tmp_data/p1/s5_motion.jsonl \\
        --output output_data/p1/clips.jsonl \\
        --clarity-min 20 --motion-min 0.05 --min-duration 0.5
输入列：clip, meta, clarity, motion。输出列：clip, duration, clarity, motion。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--clarity-min", type=float, default=20.0)
    ap.add_argument("--motion-min", type=float, default=0.05)
    ap.add_argument("--min-duration", type=float, default=0.5)
    args = ap.parse_args()

    rows = read_rows(args.input)
    kept = []
    for r in rows:
        clarity = (r.get("clarity") or {}).get("mean")
        motion = (r.get("motion") or {}).get("standardized_score")
        duration = (r.get("meta") or {}).get("duration")
        if clarity is None or motion is None or duration is None:
            continue
        if clarity > args.clarity_min and motion > args.motion_min and duration > args.min_duration:
            kept.append({"clip": r.get("clip"), "duration": duration,
                         "clarity": clarity, "motion": motion})

    write_rows(args.output, kept)
    print(f"[P1-filter] kept {len(kept)}/{len(rows)} high-quality clips -> {args.output}")


if __name__ == "__main__":
    main()