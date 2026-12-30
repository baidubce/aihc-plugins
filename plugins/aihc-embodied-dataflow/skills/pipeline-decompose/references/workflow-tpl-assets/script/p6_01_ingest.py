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

"""P6 · 算子01 数据接入（无外部算子，纯 IO）：读 manifest.jsonl 校验并落 s1_ingested.jsonl.

输入 manifest 每行至少含：
  - sample_id (str)
  - modality (str, "video"|"image")
  - url (str，本地/BOS/HTTP)

透传所有额外列（如 category、tags 预标注等）。

**资源控制**：本 step 是纯 IO（读/写 jsonl 或 Lance），**没有 Ray/Daft actor**。
``--num-cpus`` / ``--num-gpus`` / ``--concurrency`` / ``--batch-size`` 4 个参数
**全部 no-op**，仅为跨 step 接口统一而暴露。
"""

from __future__ import annotations

import argparse
import os
import sys

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：读 manifest/JSONL 输入，规范化为下游可消费的 s1_ingested.jsonl。输入没有有效记录时抛出 RuntimeError。"""
    ap = base_parser(__doc__)
    ap.add_argument("--manifest", default=None,
                    help="备用参数：等价于 --input（保留兼容 pipeline 直传 manifest）")
    ap.add_argument("--allow-empty", action="store_true", help="允许空输入不报错")
    add_ray_args(ap, default_num_cpus=1.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    src = args.manifest or args.input
    rows = read_rows(src)
    valid: list[dict] = []
    for i, r in enumerate(rows):
        sid = r.get("sample_id")
        modality = r.get("modality")
        url = r.get("url") or r.get("video") or r.get("image")
        if not sid or modality not in ("video", "image") or not url:
            print(f"[ingest] SKIP row {i}: bad fields {r}")
            continue
        r["sample_id"] = str(sid)
        r["modality"] = modality
        r["url"] = url
        r.setdefault("keep", True)
        valid.append(r)

    if not valid and not args.allow_empty:
        raise RuntimeError(f"[ingest] no valid rows in {src}")

    os.makedirs(args.tmp_dir, exist_ok=True)
    write_rows(args.output, valid)
    print(f"[ingest] {len(rows)} in -> {len(valid)} valid -> {args.output}")


if __name__ == "__main__":
    main()
