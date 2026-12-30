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

"""P6 · 算子10 物化 WebDataset shards（ExportToWebDataset，CPU）—— 10-step 视频精简版.

- 仅对 keep=True 的行写入 tar shard。不使用 judge_faith 阈值。
- 输出 shard 路径落 output_data/p6/shards/ 下。
- meta_json 用 ``row.get(..., None)`` 容错——未启用的字段（如 aesthetic_score / image_nsfw /
  category / dover_technical / vtss / judge_* 等）取到 None 不会 fail。

**资源控制**：本 step 走 ``run_column_op_global``（tar 打包需要保序 & 单 actor 累计
shard size），Ray 层强制 concurrency=1、batch_size=全量。CLI 的 ``--concurrency`` /
``--batch-size`` **不生效**，仅为跨 step 接口统一而暴露；只有 ``--num-cpus`` /
``--num-gpus`` 生效。
"""

from __future__ import annotations

import json
import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.export.export_to_web_dataset import ExportToWebDataset
from daft.aihc.common.pipeline import is_image, is_video, keep_true, run_column_op_global
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：把通过筛选的行按文件大小/条数分 shard 写出。结果写入指定输出，不返回数据。"""
    ap = base_parser(__doc__)
    ap.add_argument("--output-dir", required=True, help="shard 输出目录（PFS/BOS 挂载）")
    ap.add_argument("--shard-prefix", default="shard")
    ap.add_argument("--max-shard-size-mb", type=float, default=512.0)
    ap.add_argument("--max-samples-per-shard", type=int, default=10000)
    add_ray_args(ap, default_num_cpus=2.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    def _pred(r: dict) -> bool:
        """返回行参数 r 是否应写入分片，即已保留且含 url 或 clip。"""
        if not keep_true(r):
            return False
        # 未启用 s03 crop / s04 reencode 时，媒体源退化到 clip / url
        return bool(r.get("url") or r.get("clip"))

    from daft.aihc.common.pipeline import read_rows, write_rows

    rows = read_rows(args.input)
    for r in rows:
        r["shard_key"] = str(r.get("sample_id", ""))
        if is_video(r):
            # 没有 compressed / cropped 时，直接用 clip / url
            r["shard_media"] = r.get("clip") or r.get("url")
        elif is_image(r):
            r["shard_media"] = r.get("url")
        else:
            r["shard_media"] = None
        # meta_json：启用字段 = dover_aesthetic / video_nsfw / caption。
        # 其它未启用字段全部 get 后为 None（缺失容错，不会 fail）。
        meta = {
            "modality": r.get("modality"),
            "caption": r.get("caption"),
            # 启用的质量分
            "scores": {
                "dover_aesthetic": r.get("dover_aesthetic"),
                "video_nsfw": r.get("video_nsfw"),
            },
            "drop_reasons": r.get("drop_reasons") or [],
        }
        r["shard_meta"] = json.dumps(meta, ensure_ascii=False, default=str)
    write_rows(args.input, rows)

    os.makedirs(args.output_dir, exist_ok=True)
    run_column_op_global(
        args, ExportToWebDataset,
        construct_args={
            "output_dir": args.output_dir,
            "shard_prefix": args.shard_prefix,
            "max_shard_size_mb": args.max_shard_size_mb,
            "max_samples_per_shard": args.max_samples_per_shard,
            "include_media": True,
            "fail_on_error": False,
        },
        in_cols=["shard_key", "shard_media", "shard_meta"],
        out_col="shard_path",
        predicate=_pred,
        default_row_value={"shard_path": ""},
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
    )


if __name__ == "__main__":
    main()
