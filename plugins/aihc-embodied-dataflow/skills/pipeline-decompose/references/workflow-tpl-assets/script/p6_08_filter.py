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

"""P6 · 算子08 综合过滤（10-step 视频精简版，纯 pandas/pyarrow 逻辑）.

**启用的 3 个质量维度**：
    - ``dedup_keep``          （s05 语义去重结果）
    - ``dover_aesthetic``     （s06 视频美学）
    - ``video_nsfw``          （s07 视频 NSFW，概率或 bool）

阈值可通过 CLI 覆写；未过滤维度（对应 step 未启用时）字段为 None，视为通过。
不包含图像相关维度（aesthetic_score / image_nsfw / realism / collage / watermark 等）。

**资源控制**：本 step 是纯 pandas / pyarrow 逐行判断，**没有 Ray/Daft actor**。
``--num-cpus`` / ``--num-gpus`` / ``--concurrency`` / ``--batch-size`` 4 个参数
**全部 no-op**，仅为跨 step 接口统一而暴露，方便 pipeline 编排层做一致的资源模板。
"""

from __future__ import annotations

import os
import sys
from typing import Any

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows
from daft.aihc.common.pipeline import add_ray_args


def _is_true(v: Any) -> bool:
    """仅当参数 v 是布尔值 True 时返回 True。"""
    return v is True


def _score_pass(v: Any, threshold: float) -> bool:
    """参数 v 为评分，threshold 为下限；返回是否达标，缺失或无法转换的评分视为通过。"""
    if v is None:
        return True
    try:
        return float(v) >= threshold
    except Exception:
        return True


def _nsfw_hit(v: Any, threshold: float) -> bool:
    """参数 v 为概率或布尔标记，threshold 为命中阈值；返回是否命中，缺失时返回 False。"""
    if v is None:
        return False
    try:
        return float(v) >= threshold
    except Exception:
        return _is_true(v)


def main() -> None:
    """CLI 入口：根据前序步骤评分列对行做阈值过滤，标记 keep=True/False。"""
    ap = base_parser(__doc__)
    ap.add_argument("--dover-aesthetic-min", type=float, default=3.0,
                    help="s06 dover_aesthetic 阈值")
    ap.add_argument("--nsfw-threshold", type=float, default=0.5,
                    help="s07 video_nsfw 概率超过该阈值视为不良")
    add_ray_args(ap, default_num_cpus=1.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    rows = read_rows(args.input)
    kept = 0
    dropped = 0
    for r in rows:
        reasons: list[str] = []

        # 1. 语义去重（s05）
        if r.get("dedup_keep") is False:
            reasons.append("dedup")

        # 2. 视频美学（s06 DOVER）
        if not _score_pass(r.get("dover_aesthetic"), args.dover_aesthetic_min):
            reasons.append("dover_aes_low")

        # 3. 视频 NSFW（s07）
        if _nsfw_hit(r.get("video_nsfw"), args.nsfw_threshold):
            reasons.append("video_nsfw")

        r["keep"] = not reasons
        r["drop_reasons"] = reasons
        if r["keep"]:
            kept += 1
        else:
            dropped += 1

    write_rows(args.output, rows)
    print(f"[filter] total={len(rows)} kept={kept} dropped={dropped} -> {args.output}")


if __name__ == "__main__":
    main()
