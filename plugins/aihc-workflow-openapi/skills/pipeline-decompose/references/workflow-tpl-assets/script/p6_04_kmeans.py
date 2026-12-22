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

"""P6 · 算子07 K-Means 聚类（GpuKMeansCluster，全局单次）.

- 合并 video_embed / image_embed 到统一 embedding 列，跑一次 KMeans，输出 cluster_id。
- 未产 embedding 的行 cluster_id=-1，透传。

**资源控制**：本 step 是 global 单次算子（``run_column_op_global``），
Ray 层强制 concurrency=1、batch_size=全量，因此 CLI 的 ``--concurrency`` /
``--batch-size`` **不生效**，仅为跨 step 接口统一而暴露；只有 ``--num-cpus`` /
``--num-gpus`` 会真实生效。
"""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows
from daft.aihc.functions.cluster.gpu_kmeans_cluster import GpuKMeansCluster
from daft.aihc.common.pipeline import run_column_op_global
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：对 embedding 列做 KMeans 聚类，为每行打上 cluster_id。"""
    ap = base_parser(__doc__)
    ap.add_argument("--n-clusters", type=int, default=1024)
    ap.add_argument("--backend", default="auto", choices=["auto", "cuml", "faiss", "sklearn"])
    ap.add_argument("--max-iter", type=int, default=20)
    add_ray_args(ap, default_num_cpus=4.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    rows = read_rows(args.input)
    for r in rows:
        r["embed"] = r.get("video_embed") or r.get("image_embed")
    write_rows(args.input, rows)

    run_column_op_global(
        args, GpuKMeansCluster,
        construct_args={
            "n_clusters": args.n_clusters, "backend": args.backend,
            "max_iter": args.max_iter, "fail_on_error": True,
        },
        in_cols=["embed"],
        out_col="cluster_id",
        predicate=lambda r: r.get("embed") is not None,
        default_row_value={"cluster_id": -1},
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
    )


if __name__ == "__main__":
    main()
