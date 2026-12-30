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

"""P6 · 算子08 语义去重（SemanticDedupByCosine，全局单次）—— keep 布尔标签.

**资源控制**：global 单次算子，Ray 层强制 concurrency=1、batch_size=全量，
CLI 的 ``--concurrency`` / ``--batch-size`` **不生效**，仅为跨 step 接口统一而暴露；
只有 ``--num-cpus`` / ``--num-gpus`` 生效。
"""

from __future__ import annotations

import os
import sys

from daft.aihc.common.pipeline import base_parser
from daft.aihc.functions.cluster.semantic_dedup_by_cosine import SemanticDedupByCosine
from daft.aihc.common.pipeline import run_column_op_global
from daft.aihc.common.pipeline import add_ray_args


def main() -> None:
    """CLI 入口：基于 embedding 相似度在簇内去重，标记 duplicate 行。"""
    ap = base_parser(__doc__)
    ap.add_argument("--threshold", type=float, default=0.95)
    add_ray_args(ap, default_num_cpus=4.0, default_num_gpus=0.0,
                 default_concurrency=None, default_batch_size=None)
    args = ap.parse_args()

    run_column_op_global(
        args, SemanticDedupByCosine,
        construct_args={"threshold": args.threshold, "fail_on_error": True},
        in_cols=["embed", "cluster_id"],
        out_col="dedup_keep",
        predicate=lambda r: r.get("embed") is not None,
        default_row_value={"dedup_keep": True},
        num_cpus=args.num_cpus, num_gpus=args.num_gpus,
    )


if __name__ == "__main__":
    main()
