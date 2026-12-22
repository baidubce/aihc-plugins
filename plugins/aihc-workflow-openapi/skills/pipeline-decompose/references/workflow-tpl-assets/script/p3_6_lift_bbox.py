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

"""P3 · 算子6 2D→3D 目标框提升（SuccessLabelEval lift_bbox_3d，CPU）+ glue.

先用原生 apply 从 yolo 取首框 xyxy、从 cam 展平内参，再调 SuccessLabelEval 提升 3D 框。
独立运行：
    python <path>/steps/p3_6_lift_bbox.py --input tmp_data/p3/s5_pose.jsonl \\
        --output tmp_data/p3/s6_lift.jsonl
输入列：yolo, cam。输出新增列：bbox_xyxy, intr9, lift（含 bbox_3d 8×3）。
"""

from __future__ import annotations

from daft.aihc.common.pipeline import (base_parser, init_runtime, partitions_for,
                                        read_rows, to_pydict, write_rows)


def _first_bbox_xyxy(yolo: dict) -> list:
    """取 YOLO 第一个框(xywh 中心格式)→[x1,y1,x2,y2]；无框返回 [0,0,0,0]。"""
    boxes = (yolo or {}).get("bbox") or []
    if not boxes:
        return [0.0, 0.0, 0.0, 0.0]
    x, y, w, h = boxes[0][:4]
    return [x - w / 2, y - h / 2, x + w / 2, y + h / 2]


def _flatten_intrinsics(cam: dict) -> list:
    """相机标定 struct → 内参 3x3 展平为 9；无内参返回单位阵。"""
    K = (cam or {}).get("intrinsics") or []
    if not K:
        return [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]
    flat = []
    for row in K:
        flat.extend(row)
    return flat[:9] if len(flat) >= 9 else [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0]


def main() -> None:
    """解析命令行参数并执行算子。"""
    args = base_parser(__doc__).parse_args()

    rows = read_rows(args.input)
    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.embodied.success_label_eval import SuccessLabelEval

    if not rows:
        write_rows(args.output, [])
        return

    f64_list = daft.DataType.list(daft.DataType.float64())
    keys = list(rows[0].keys())
    n = partitions_for(len(rows))
    ds = daft.from_pydict(to_pydict(rows, keys)).into_partitions(n)

    ds = ds.with_column("bbox_xyxy", col("yolo").apply(_first_bbox_xyxy, return_dtype=f64_list))
    ds = ds.with_column("intr9", col("cam").apply(_flatten_intrinsics, return_dtype=f64_list))
    ds = ds.with_column(
        "lift",
        aihc_udf(SuccessLabelEval, construct_args={"mode": "lift_bbox_3d"},
                 num_cpus=1, num_gpus=0, batch_size=1, concurrency=n, use_process=True)(
            col("bbox_xyxy"), col("intr9")),
    )

    result = ds.collect().to_pylist()
    write_rows(args.output, result)
    print(f"[P3-lift] {len(result)} clips -> {args.output}")


if __name__ == "__main__":
    main()