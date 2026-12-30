#!/usr/bin/env python3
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

"""给 PipelineTemplate 的任务模板追加一条 BOS 数据源，输出新的 YAML 文件。

只在本地改写 manifest，不调用任何接口；提交仍走 workflow-openapi 的 CreatePipeline / UpdatePipeline 预览与确认。
默认把源路径和挂载点声明为顶层 inputs 参数，并在 datasources 中用 {{pipeline.parameters.<名>}} 引用，
与官方发布态模板写法一致。需要 PyYAML。
"""
import argparse
import json
import os
import re
import sys

import yaml

SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9](/[^\s?#:]*)?$")
PARAM_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def check_source(value: str) -> str:
    """校验 BOS 源路径为 bucket 或 bucket/prefix。

    Args:
        value: 命令行传入的源路径

    Returns:
        去掉末尾斜杠后的源路径

    Raises:
        argparse.ArgumentTypeError: 含协议、域名、上级目录或非法桶名
    """
    source = value.rstrip("/")
    if not SOURCE_RE.match(source) or ".." in source.split("/"):
        raise argparse.ArgumentTypeError(f"invalid BOS source {value!r}: use bucket or bucket/prefix, not a URL")
    return source


def check_mount(value: str) -> str:
    """校验容器挂载点为非根绝对路径。

    Args:
        value: 命令行传入的挂载点

    Returns:
        规范化后的挂载点

    Raises:
        argparse.ArgumentTypeError: 不是绝对路径、是根目录或含上级目录
    """
    if not value.startswith("/") or ".." in value.split("/") or os.path.normpath(value) in {"/", "//"}:
        raise argparse.ArgumentTypeError(f"invalid mountPath {value!r}: use a non-root absolute path")
    return os.path.normpath("/" + value.lstrip("/"))


def add_inputs(doc: dict, param: str, source: str, mount: str) -> dict:
    """在顶层 inputs 中声明源路径和挂载点参数。

    Args:
        doc: manifest 字典
        param: 参数名前缀
        source: BOS 源路径
        mount: 挂载点

    Returns:
        datasources 条目里使用的 sourcePath、mountPath 引用

    Raises:
        ValueError: 同名参数已存在
    """
    inputs = doc.setdefault("inputs", [])
    if not isinstance(inputs, list):
        raise ValueError("top-level inputs must be a list")
    names = {f"{param}_source_path": source, f"{param}_mount_path": mount}
    taken = sorted(n for n in names if any(isinstance(i, dict) and i.get("name") == n for i in inputs))
    if taken:
        raise ValueError(f"inputs already define {taken}; choose another --param")
    for name, value in names.items():
        inputs.append({"name": name, "type": "string", "defaultValue": value})
    return {"sourcePath": f"{{{{pipeline.parameters.{param}_source_path}}}}",
            "mountPath": f"{{{{pipeline.parameters.{param}_mount_path}}}}"}


def select_templates(doc: dict, templates: list[str]) -> list[dict]:
    """选出要修改的任务模板。

    Args:
        doc: manifest 字典
        templates: 任务模板名列表；为空时选择全部任务模板

    Returns:
        任务模板字典列表

    Raises:
        ValueError: manifest 没有任务模板，或指定的模板不存在
    """
    rows = doc.get("taskTemplates")
    if not isinstance(rows, list) or not rows:
        raise ValueError("manifest has no taskTemplates")
    known = [t.get("name") for t in rows if isinstance(t, dict)]
    missing = sorted(set(templates) - set(known))
    if missing:
        raise ValueError(f"taskTemplates not found: {missing}; available: {known}")
    return [t for t in rows if isinstance(t, dict) and (not templates or t.get("name") in templates)]


def _defaults(items: object) -> dict:
    """取出参数列表的默认值。

    Args:
        items: inputs 列表

    Returns:
        参数名到默认值的字典
    """
    rows = items if isinstance(items, list) else []
    return {i["name"]: i.get("defaultValue") for i in rows if isinstance(i, dict) and "name" in i}


def resolve(value: object, pipeline: dict, local: dict) -> str:
    """把 {{pipeline.parameters.x}} / {{inputs.parameters.x}} 替换为默认值，用于挂载点查重。

    Args:
        value: datasources 中的取值
        pipeline: 顶层 inputs 默认值
        local: 任务模板 inputs 默认值

    Returns:
        替换后的字符串；无法解析的引用保留原样
    """
    def sub(match: re.Match) -> str:
        """替换单个参数引用。

        Args:
            match: 参数引用的正则匹配

        Returns:
            默认值；找不到时保留原引用
        """
        scope, name = match.group(1), match.group(2)
        found = (pipeline if scope == "pipeline" else local).get(name)
        return match.group(0) if found is None else str(found)
    return re.sub(r"\{\{\s*(pipeline|inputs)\.parameters\.([A-Za-z0-9_]+)\s*\}\}", sub, str(value))


def check_conflicts(doc: dict, targets: list[dict], mount: str) -> None:
    """确认选定的任务模板都没有占用该挂载点（参数引用按默认值解析）。

    Args:
        doc: manifest 字典
        targets: select_templates 选出的任务模板
        mount: 要新增的挂载点

    Raises:
        ValueError: 挂载点已被占用
    """
    pipeline = _defaults(doc.get("inputs"))
    for tpl in targets:
        local = _defaults(tpl.get("inputs"))
        sources = (tpl.get("spec") or {}).get("datasources") or []
        used = {os.path.normpath(resolve(d.get("mountPath"), pipeline, local))
                for d in sources if isinstance(d, dict)}
        if mount in used:
            raise ValueError(f"taskTemplate {tpl.get('name')} already mounts {mount}")


def add_datasource(targets: list[dict], entry: dict) -> list[str]:
    """把 BOS 数据源追加到选定的任务模板。

    Args:
        targets: select_templates 选出的任务模板
        entry: sourcePath、mountPath 的取值（字面量或参数引用）

    Returns:
        被修改的任务模板名列表
    """
    for tpl in targets:
        tpl.setdefault("spec", {}).setdefault("datasources", []).append({"type": "bos", "name": "", **entry})
    return [t.get("name") for t in targets]


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Returns:
        ArgumentParser 实例
    """
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", help="PipelineTemplate YAML 原文文件")
    ap.add_argument("--out", required=True, help="输出的新 YAML 文件，不能与输入相同")
    ap.add_argument("--source", required=True, type=check_source, help="bucket 或 bucket/prefix")
    ap.add_argument("--mount", required=True, type=check_mount, help="容器内挂载点，如 /mnt/bos")
    ap.add_argument("--template", action="append", default=[], help="只改这个任务模板，可重复；缺省改全部")
    ap.add_argument("--param", default="bos_extra",
                    help="inputs 参数名前缀，生成 <前缀>_source_path / <前缀>_mount_path；传空字符串则写字面量")
    return ap


def main() -> int:
    """命令行主入口。

    Returns:
        退出码（0 成功，1 manifest 无法修改，2 参数错误）
    """
    parser = build_parser()
    args = parser.parse_args()
    if os.path.abspath(args.out) == os.path.abspath(args.manifest):
        parser.error("--out must be a new file; keep the original manifest unchanged")
    if args.param and not PARAM_RE.match(args.param):
        parser.error("--param must match [a-z][a-z0-9_]*")
    with open(args.manifest, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    if not isinstance(doc, dict) or doc.get("kind") != "PipelineTemplate":
        print("input is not a PipelineTemplate YAML (decode Base64 manifest first)", file=sys.stderr)
        return 1
    try:
        targets = select_templates(doc, args.template)
        check_conflicts(doc, targets, args.mount)
        entry = add_inputs(doc, args.param, args.source, args.mount) if args.param else \
            {"sourcePath": args.source, "mountPath": args.mount}
        changed = add_datasource(targets, entry)
    except ValueError as exc:
        print(f"cannot add BOS datasource: {exc}", file=sys.stderr)
        return 1
    with open(args.out, "x", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False, default_flow_style=False, width=1 << 20)
    print(json.dumps({"out": args.out, "taskTemplates": changed, "sourcePath": args.source,
                      "mountPath": args.mount, "datasource": entry}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
