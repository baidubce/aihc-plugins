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

"""P8 · 算子3 打分 + 交付输出（Ensemble 投票 + 打包人工评审包）— CPU only.

输入列：clip, caption_<模型 slug 1>, caption_<模型 slug 2>, ...
输出：
    <output>                    # ensemble result.jsonl（含 annotation + 各模型 raw + _sources）
    <deliver-dir>/index.html    # 人工评审 HTML（视频 + 各模型对比 + 打分复选框）
    <deliver-dir>/clips/*.mp4   # 切分好的 clip 视频拷贝（供 HTML <video src> 访问）
    <deliver-dir>/README.md     # 交付说明

Ensemble 策略：字段级投票（task_id / manipulated_object / target_object_or_location /
description_zh / execution_status），多数决；平票时选最详细（最长）的那个；
Parse 失败的模型跳过（不参与投票）。

**资源控制**：本 step 是纯 pandas / 纯 IO（读 jsonl → 字段级投票 → 写 jsonl + HTML + 拷贝 mp4），
**没有 Ray/Daft actor**。``--num-cpus`` / ``--num-gpus`` / ``--concurrency`` / ``--batch-size``
4 个参数**全部 no-op**，仅为跨 step 接口统一而暴露（与 p6_01_ingest.py 一致）。

独立运行：
    python <path>/steps/p8/p8_3_ensemble_writeout.py \\
        --input   tmp_data/p8/s2_captions.jsonl \\
        --output  output_data/p8/deliverable/result.jsonl \\
        --tmp-dir tmp_data/p8 \\
        --deliver-dir output_data/p8/deliverable

若 ``--input`` 里只有单个 caption 列，也能跑通（ensemble 结果 = 该列 parse 结果）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path

from daft.aihc.common.pipeline import base_parser, read_rows, write_rows


_JSON_FIELDS = ("instruction", "description_zh", "description_en", "task_id",
                "manipulated_object", "target_object_or_location",
                "execution_status", "clip_quality_flags", "confidence")


def _parse_annotation(raw: str) -> dict:
    """解析参数 raw 中的 JSON，返回带 _parse_ok 标志的标注字典；失败时保留截断的原文。"""
    if not raw:
        return {"_parse_ok": False, "_raw": ""}
    s = str(raw).strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.DOTALL)
    if m:
        s = m.group(1)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            obj["_parse_ok"] = True
            return obj
    except Exception:
        pass
    return {"_parse_ok": False, "_raw": s[:500], "description_zh": s[:300]}


def _vote_field(vals: list) -> str:
    """对参数 vals 中的非空值投票，返回最常见的值；没有重复值时选最长值，无候选时返回空串。"""
    vals = [str(v).strip() for v in vals if v not in (None, "", [])]
    if not vals:
        return ""
    ctr = Counter(vals)
    top_val, top_ct = ctr.most_common(1)[0]
    if top_ct >= 2:
        return top_val
    return max(vals, key=len)


def _ensemble_row(annotations: dict) -> dict:
    """对参数 annotations 中解析成功的模型标注逐字段投票，返回合并结果或解析失败标记。"""
    valid = {k: v for k, v in annotations.items() if v.get("_parse_ok")}
    if not valid:
        return {"_parse_ok": False, "_reason": "all models failed to parse"}
    out = {}
    for fld in _JSON_FIELDS:
        vals = [ann.get(fld) for ann in valid.values()]
        if fld == "confidence":
            nums = [float(v) for v in vals if isinstance(v, (int, float))]
            out[fld] = round(sum(nums) / len(nums), 3) if nums else 0.5
        elif fld == "clip_quality_flags":
            merged = []
            for v in vals:
                if isinstance(v, list):
                    merged.extend(v)
            out[fld] = sorted(set(merged))
        else:
            out[fld] = _vote_field(vals)
    out["_parse_ok"] = True
    out["_ensemble_from"] = sorted(valid.keys())
    return out


def _find_caption_cols(rows: list[dict]) -> list[str]:
    """扫描参数 rows 的前十行，返回排序后的 caption 和 caption_* 列名。"""
    if not rows:
        return []
    keys = set()
    for r in rows[:10]:
        for k in r.keys():
            if k == "caption" or k.startswith("caption_"):
                keys.add(k)
    return sorted(keys)


def _make_html(deliverable: list, out_html: Path, clips_url_prefix: str = "./clips/") -> None:
    """将参数 deliverable 中的标注及模型对照写到 out_html，视频链接使用前缀 clips_url_prefix。"""
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8"><title>P8 视频理解交付评审</title>',
             '<style>body{font-family:sans-serif;max-width:1300px;margin:auto;padding:20px;line-height:1.5}',
             '.clip{border-bottom:1px solid #ccc;padding:20px 0;display:grid;grid-template-columns:400px 1fr;gap:20px}',
             'video{width:100%;max-width:400px}.info{font-size:14px}',
             'table{border-collapse:collapse;width:100%}td{padding:6px 10px;border:1px solid #ddd;vertical-align:top}',
             'td:first-child{background:#f5f5f5;font-weight:bold;white-space:nowrap;width:140px}',
             'h3{margin:0 0 10px}',
             '.ensemble{background:#e6f7ff;border-left:4px solid #1890ff;padding:8px;margin:8px 0}',
             '.model-src{font-size:12px;color:#666;background:#fafafa;padding:6px;'
             'margin:4px 0;border-left:2px solid #ddd}',
             '.eval{margin-top:8px;padding:10px;background:#fffbe6;border:1px solid #ffe58f;border-radius:4px}',
             '</style></head><body>',
             f'<h1>P8 视频理解交付评审 · {len(deliverable)} clips</h1>',
             '<p>请对每条 clip 从两个维度评审：<b>切分边界</b>准确性、<b>Caption</b>内容准确性。</p>',
             '<p>本页含 <b>Ensemble（投票）结果</b> 与各单模型对照。评审可直接打勾或写在批注框内。</p>']

    for i, r in enumerate(deliverable):
        clip = r.get("clip", "")
        clip_name = os.path.basename(clip)
        ens = r.get("annotation") or {}
        srcs = r.get("_sources") or {}

        parts.append(f'<div class="clip"><div><h3>#{i + 1} {clip_name}</h3>'
                     f'<video controls src="{clips_url_prefix}{clip_name}"></video></div>')
        parts.append('<div class="info"><div class="ensemble"><b>Ensemble 结果</b></div><table>')
        for k, label in [("task_id", "任务类别 task_id"),
                         ("manipulated_object", "被操作物体（颜色+材质）"),
                         ("target_object_or_location", "目标位置"),
                         ("execution_status", "执行状态"),
                         ("instruction", "简短指令"),
                         ("description_zh", "中文描述"),
                         ("description_en", "English")]:
            v = ens.get(k, "")
            parts.append(f'<tr><td>{label}</td><td>{v}</td></tr>')
        if "_ensemble_from" in ens:
            parts.append(f'<tr><td>ensemble sources</td><td>{", ".join(ens["_ensemble_from"])}</td></tr>')
        parts.append('</table>')

        if srcs:
            parts.append('<div style="margin-top:12px"><b>各模型 raw caption 对照：</b></div>')
            for name, ann in srcs.items():
                ok = "OK" if ann.get("_parse_ok") else "FAIL"
                parts.append(f'<div class="model-src">[{ok} {name}] task_id={ann.get("task_id", "")}'
                             f' | desc={ann.get("description_zh", "")[:100]}</div>')

        parts.append('<div class="eval">人工评审：<br>'
                     '边界 ☐ 准确  ☐ 早了  ☐ 晚了  ☐ 完全错<br>'
                     'task_id ☐ 完全对  ☐ 类别对细节错  ☐ 完全错<br>'
                     'manipulated_object ☐ 颜色材质对  ☐ 只对物体  ☐ 错<br>'
                     '备注：_______________________________________________________</div>')
        parts.append('</div></div>')

    parts.append('</body></html>')
    out_html.write_text("\n".join(parts), encoding="utf-8")


def _copy_clips(rows: list[dict], deliver_dir: Path) -> int:
    """将参数 rows 引用的本地视频复制到 deliver_dir 下的 clips 目录，返回新增文件数。"""
    clips_dir = deliver_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    for r in rows:
        clip = r.get("clip")
        if not clip or not os.path.exists(clip):
            continue
        dst = clips_dir / os.path.basename(clip)
        if not dst.exists():
            shutil.copy(clip, dst)
            n += 1
    return n


def _write_readme(deliver_dir: Path, n_clips: int, model_slugs: list[str]) -> None:
    """在参数 deliver_dir 下写交付说明，列出片段数 n_clips 和模型标识列表 model_slugs。"""
    md = [f"# P8 交付包（共 {n_clips} clips）\n",
          "## 内容\n",
          "- `result.jsonl`：每行含 clip 路径 + ensemble annotation + 各模型 raw caption\n",
          "- `index.html`：可视化评审页面（浏览器打开，含视频 + 各模型对比 + 评审复选框）\n",
          "- `clips/*.mp4`：切分后的短视频片段\n",
          "\n## 使用方式\n",
          "1. 解压交付包到本地\n",
          "2. 浏览器打开 `index.html`\n",
          "3. 逐 clip 人工评审：勾选切分/caption 各字段准确性，或写批注\n",
          "\n## 生成时使用的模型\n"]
    for slug in model_slugs:
        md.append(f"- `{slug}`\n")
    (deliver_dir / "README.md").write_text("".join(md), encoding="utf-8")


def main() -> None:
    """CLI 入口：多模型 caption 投票 ensemble，产出交付包（jsonl+html+clips）。找不到 caption 或 caption_* 列时抛出 RuntimeError。"""
    ap = base_parser(__doc__)
    ap.add_argument("--deliver-dir", default=None,
                    help="交付包目录（含 clips/ 和 index.html）；不填默认 output 所在目录")
    ap.add_argument("--caption-cols", nargs="*", default=None,
                    help="显式指定要 ensemble 的 caption 列名；不填自动扫描 caption* 列")
    ap.add_argument("--skip-html", action="store_true", help="跳过 HTML 生成")
    ap.add_argument("--skip-copy-clips", action="store_true", help="跳过 clips mp4 拷贝到交付目录")
    # Ray/Daft actor 资源控制（本 step 是纯 IO，四个参数全部 no-op，仅为接口统一）
    ap.add_argument("--num-cpus", type=float, default=1.0, help="no-op（纯 IO step）")
    ap.add_argument("--num-gpus", type=float, default=0.0, help="no-op（纯 IO step）")
    ap.add_argument("--concurrency", type=int, default=None, help="no-op（纯 IO step）")
    ap.add_argument("--batch-size", type=int, default=None, help="no-op（纯 IO step）")
    args = ap.parse_args()

    rows = read_rows(args.input)
    if not rows:
        write_rows(args.output, [])
        print("[P8-writeout] empty input, nothing to do")
        return

    caption_cols = args.caption_cols or _find_caption_cols(rows)
    if not caption_cols:
        raise RuntimeError("no caption columns found in input; expected 'caption' or 'caption_*'")
    print(f"[P8-writeout] {len(rows)} rows, caption cols: {caption_cols}")

    out_rows = []
    n_ok = 0
    for r in rows:
        sources = {}
        for c in caption_cols:
            sources[c] = _parse_annotation(r.get(c, ""))
        ensemble = _ensemble_row(sources)
        if ensemble.get("_parse_ok"):
            n_ok += 1
        out_rows.append({
            "clip": r.get("clip"),
            "video": r.get("video"),
            "annotation": ensemble,
            "_sources": sources,
        })

    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    write_rows(args.output, out_rows)
    print(f"[P8-writeout] {n_ok}/{len(out_rows)} ensemble parse OK -> {args.output}")

    deliver_dir = Path(args.deliver_dir) if args.deliver_dir else Path(args.output).parent
    deliver_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_copy_clips:
        n_copied = _copy_clips(out_rows, deliver_dir)
        print(f"[P8-writeout] copied {n_copied} clips -> {deliver_dir}/clips/")

    if not args.skip_html:
        html_path = deliver_dir / "index.html"
        _make_html(out_rows, html_path)
        print(f"[P8-writeout] HTML report -> {html_path}")

    _write_readme(deliver_dir, len(out_rows), caption_cols)
    print(f"[P8-writeout] deliverable ready at {deliver_dir}")


if __name__ == "__main__":
    main()
