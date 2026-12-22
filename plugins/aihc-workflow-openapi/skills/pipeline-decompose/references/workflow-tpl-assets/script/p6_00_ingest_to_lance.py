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

"""P6 · 算子00 IngestVideoToLance —— 原始视频/图像数据初始化到 Lance 宽表.

**仅 Lance 模式使用**。将 manifest.jsonl（或 LeRobot v3.0 根目录，未来扩展）
初始化到 ``lance://.../episodes.lance``，作为 P6 数据面的"事实源"。

Schema：
    sample_id       str    [PK]
    modality        str    {video | image}
    url             str    BOS/PFS/HTTP URL
    source          str    {raw_video | manifest | lerobot_v3 | rlds}
    source_dataset  str    源数据集名称/路径（默认 basename）
    ingest_time     str    ISO8601 时间戳
    keep            bool   初始 True（后续 s22 会覆盖）
    meta            struct 视频/图像元数据（默认空 struct，后续算子填充）
    +透传 manifest 里其它列

**幂等**：若目标 Lance 已存在，diff sample_id 集合，只 append 增量行；已存在行不覆盖。
使用 --force 覆盖整表重建。

**资源控制**：本 step 是纯 IO（读 manifest.jsonl → 写 Lance），**没有 Ray/Daft actor**。
``--num-cpus`` / ``--num-gpus`` / ``--concurrency`` / ``--batch-size`` 4 个参数
**全部 no-op**，仅为跨 step 接口统一而暴露。

用法：
    python p6_00_ingest_to_lance.py \\
        --manifest input_data/p6/manifest.jsonl \\
        --output lance://output_data/p6/lance/episodes.lance
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import sys

from daft.aihc.common.pipeline import read_rows, write_rows
from daft.aihc.common.pipeline.io import existing_lance_ids, is_lance_uri, lance_path
from daft.aihc.common.pipeline import add_ray_args


def _iso_now() -> str:
    """返回 UTC 当前时间的 ISO8601 字符串（秒级，末尾 Z）。"""
    return _dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _default_source_dataset(manifest_path: str) -> str:
    """从 manifest 文件路径推断 source_dataset 名（父目录名，缺省 ``manifest``）。"""
    return os.path.basename(os.path.dirname(os.path.abspath(manifest_path))) or "manifest"


def main() -> None:
    """CLI 入口：把 manifest.jsonl ingest 成 Lance 数据集（episodes.lance）。"""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", required=True, help="输入 manifest.jsonl（含 sample_id/modality/url）")
    ap.add_argument("--output", required=True, help="输出 Lance URI，如 lance://.../episodes.lance")
    ap.add_argument("--source", default="manifest", help="source 标签，默认 manifest")
    ap.add_argument("--source-dataset", default=None, help="source_dataset 标签，默认取 manifest 父目录名")
    ap.add_argument("--force", action="store_true", help="强制覆盖已有 Lance 表（丢弃旧数据）")
    ap.add_argument("--tmp-dir", default=".", help="临时目录（未使用，保持接口一致）")
    add_ray_args(ap, default_num_cpus=1.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    if not is_lance_uri(args.output):
        raise ValueError(
            f"p6_00 只应写 Lance URI；got --output={args.output!r}。"
            f"通用模式请跳过 s00，直接从 s01 起步。",
        )

    rows_in = read_rows(args.manifest)
    if not rows_in:
        print(f"[ingest_to_lance] empty manifest {args.manifest}; nothing to ingest")
        write_rows(args.output, [])  # 创建空表以便下游可继续
        return

    if args.force:
        existing: set[str] = set()
    else:
        existing = existing_lance_ids(args.output, id_col="sample_id")

    src = args.source
    src_ds = args.source_dataset or _default_source_dataset(args.manifest)
    now = _iso_now()

    seen: set[str] = set()
    rows_out: list[dict] = []
    skipped_dup = 0
    skipped_bad = 0
    for i, r in enumerate(rows_in):
        sid = r.get("sample_id")
        modality = r.get("modality")
        url = r.get("url") or r.get("video") or r.get("image")
        if not sid or modality not in ("video", "image") or not url:
            skipped_bad += 1
            print(f"[ingest_to_lance] SKIP row {i}: bad fields {r}")
            continue
        sid = str(sid)
        if sid in existing or sid in seen:
            skipped_dup += 1
            continue
        seen.add(sid)

        row = dict(r)  # 透传原始字段
        row.update({
            "sample_id": sid,
            "modality": modality,
            "url": url,
            "source": src,
            "source_dataset": src_ds,
            "ingest_time": now,
            "keep": True,
            # meta 用带字段的 struct 占位，避免空 struct 在 daft broadcast 时报错
            "meta": row.get("meta") or {"_init": True},
        })
        rows_out.append(row)

    if args.force:
        import pyarrow as pa
        import lance as _lance
        from daft.aihc.common.pipeline.io import _normalize_lance_uri, _lance_kwargs, _lance_write_extras
        real = _normalize_lance_uri(args.output)
        kw = _lance_kwargs(args.output)
        extras = _lance_write_extras()
        tbl = pa.Table.from_pylist(rows_out)
        _lance.write_dataset(tbl, real, mode="overwrite", **kw, **extras)
    else:
        write_rows(args.output, rows_out)
    print(
        f"[ingest_to_lance] {len(rows_in)} in -> {len(rows_out)} new ("
        f"dup skipped={skipped_dup}, bad skipped={skipped_bad}) -> {args.output}",
    )


if __name__ == "__main__":
    main()
