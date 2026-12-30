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

"""P3 · 算子8 产物整理（纯 CPU glue，非模型算子）：输出富标签 JSONL.

pipeline P3 最终产物：每行含 task_description / bbox_2d / bbox_3d_target(8×3) / pose_frames。
独立运行：
    python <path>/steps/p3_8_writeout.py --input tmp_data/p3/s7_caption.jsonl \\
        --output output_data/p3/labeled.jsonl
输入列：clip, task_description, yolo, lift, pose。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows


def main() -> None:
    """解析命令行参数并执行算子。上游未产生有效输出行时抛出 RuntimeError。"""
    args = base_parser(__doc__).parse_args()

    rows = read_rows(args.input)
    out_rows = []
    for r in rows:
        out_rows.append({
            "clip": r.get("clip"),
            "task_description": r.get("task_description"),
            "bbox_2d": (r.get("yolo") or {}).get("bbox"),
            "bbox_3d_target": (r.get("lift") or {}).get("bbox_3d"),
            "pose_frames": (r.get("pose") or {}).get("num_frames"),
        })

    if not out_rows:
        raise RuntimeError("P3 writeout received no rows; upstream operators did not produce effective output")
    write_rows(args.output, out_rows)
    print(f"[P3-writeout] wrote {len(out_rows)} labeled clips -> {args.output}")


if __name__ == "__main__":
    main()