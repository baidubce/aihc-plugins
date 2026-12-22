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

"""P2 · 算子1 按场景切分（VideoSplitByScene，CPU）+ 注入 task 列 → explode.

独立运行：
    python <path>/steps/p2_1_split_scene.py --input input_data/p2/manifest.json \\
        --output tmp_data/p2/s1_clips.jsonl --tmp-dir tmp_data/p2 --task "pick and place the object"
输入列：video。输出新增列：clip（片段路径，已 explode）、task（任务描述）。``--no-split`` 时 clip=video。
"""

from __future__ import annotations

import os

from daft.aihc.common.pipeline import (base_parser, init_runtime, partitions_for,
                                        read_rows, to_pydict, write_rows)


def main() -> None:
    """解析命令行参数并执行算子。"""
    ap = base_parser(__doc__)
    ap.add_argument("--task", default="pick and place the object")
    ap.add_argument("--no-split", action="store_true")
    args = ap.parse_args()

    rows = read_rows(args.input)
    for r in rows:
        r["task"] = args.task

    init_runtime()
    import daft
    from daft import col
    from daft.aihc.common.udf import aihc_udf
    from daft.aihc.functions.video.video_split_by_scene import VideoSplitByScene

    if not rows:
        write_rows(args.output, [])
        return

    n = partitions_for(len(rows))
    ds = daft.from_pydict(to_pydict(rows, ["video", "task"])).into_partitions(n)

    if args.no_split:
        ds = ds.with_column("clip", col("video"))
    else:
        ds = ds.with_column(
            "clip",
            aihc_udf(VideoSplitByScene,
                     construct_args={"output_dir": os.path.join(args.tmp_dir, "clips"),
                                     "fail_on_error": True},
                     num_cpus=1, num_gpus=0, batch_size=1, concurrency=n, use_process=True)(col("video")),
        )
        ds = ds.explode("clip")

    result = ds.collect().to_pylist()
    write_rows(args.output, result)
    print(f"[P2-split] {len(rows)} videos -> {len(result)} clips -> {args.output}")


if __name__ == "__main__":
    main()