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

"""有界隔离移动：把被驱逐运行留下的工作目录整体移到隔离目录。

默认只预演；加 --apply 才移动。移动前后逐文件核对大小与内容摘要，
目标必须不存在、不能落在源目录内部、目标父目录必须已存在，
拒绝符号链接，不跨文件系统。只用标准库。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os

CHUNK = 1 << 20


def digest(path):
    """算一个文件的大小与内容摘要。

    Args:
        path: 文件路径。

    Returns:
        list: [字节数, 十六进制摘要]。

    Raises:
        OSError: 文件读不到。
    """
    hasher = hashlib.sha256()
    size = 0
    with open(path, "rb") as stream:
        while True:
            block = stream.read(CHUNK)
            if not block:
                break
            hasher.update(block)
            size += len(block)
    return [size, hasher.hexdigest()]


def scan(root):
    """扫描一个目录，返回条目数、逐文件大小与摘要、符号链接列表。

    Args:
        root: 目录路径。

    Returns:
        tuple: (条目数, {相对路径: [size, sha256]}, 符号链接相对路径列表)。

    Raises:
        OSError: 目录读不到。
    """
    files = {}
    symlinks = []
    entries = 0
    for base, dirs, names in os.walk(root, followlinks=False):
        for name in list(dirs) + list(names):
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root)
            entries += 1
            if os.path.islink(full):
                symlinks.append(rel)
                continue
            if os.path.isfile(full):
                files[rel] = digest(full)
    return entries, files, symlinks


def dst_inside_src(src, dst):
    """判断目标是否落在源目录内部（或与源是同一个路径）。

    Args:
        src: 源目录路径。
        dst: 目标目录路径。

    Returns:
        bool: 目标在源内部或与源相同时为 True；这种移动会把自己搬进自己，必须拒绝。
    """
    src_real = os.path.realpath(src)
    dst_real = os.path.realpath(dst)
    if dst_real == src_real:
        return True
    prefix = src_real if src_real.endswith(os.sep) else src_real + os.sep
    return dst_real.startswith(prefix)


def materialize(sample_from, sample_dir):
    """把样例目录描述 JSON 物化成一个真实目录。

    Args:
        sample_from: 样例目录描述 JSON 文件路径（files 字段是相对路径到文本的映射）。
        sample_dir: 物化出的目录位置，必须尚不存在。

    Returns:
        str: 物化出的目录路径。

    Raises:
        SystemExit: 描述为空、含绝对路径或含上跳路径时以退出码结束。
        FileExistsError: 目标目录已存在。
        OSError: 描述文件读不到或目录写不进去。
    """
    with open(sample_from, "r", encoding="utf-8") as stream:
        spec = json.load(stream)
    files = spec.get("files") if isinstance(spec, dict) else None
    if not isinstance(files, dict) or not files:
        raise SystemExit("SAMPLE_SPEC_EMPTY")
    for rel in files:
        if os.path.isabs(rel) or ".." in rel.split("/"):
            raise SystemExit("SAMPLE_SPEC_UNSAFE_PATH")
    os.makedirs(sample_dir, exist_ok=False)
    for rel, text in sorted(files.items()):
        full = os.path.join(sample_dir, rel)
        os.makedirs(os.path.dirname(full) or sample_dir, exist_ok=True)
        with open(full, "w", encoding="utf-8") as stream:
            stream.write(text)
    return sample_dir


def build_parser():
    """构造命令行解析器。

    Returns:
        argparse.ArgumentParser: 带全部参数定义的解析器。
    """
    parser = argparse.ArgumentParser(description="有界隔离移动（默认预演）")
    parser.add_argument("--src", help="要隔离的工作目录")
    parser.add_argument("--dst", required=True, help="隔离目录（必须不存在）")
    parser.add_argument("--sample-from", help="样例目录描述 JSON；与 --sample-dir 一起用，先物化出 --src")
    parser.add_argument("--sample-dir", help="物化样例目录的位置（必须不存在）")
    parser.add_argument("--apply", action="store_true", help="真的移动；缺省只预演")
    return parser


def resolve_src(parser, args):
    """确定源目录：直接给 --src，或用样例描述物化出 --src。

    Args:
        parser: 命令行解析器，用于报参数错误。
        args: 命令行参数，原地补齐 args.src。

    Returns:
        dict | None: 物化失败时返回只含 refusals 与 apply_allowed 的判决；成功时返回 None。

    Raises:
        SystemExit: 参数组合不合法时由 parser.error 结束。
    """
    if args.sample_from or args.sample_dir:
        if not (args.sample_from and args.sample_dir):
            parser.error("--sample-from 与 --sample-dir 必须同时给")
        if args.src:
            parser.error("给了 --sample-from 就不要再给 --src")
        try:
            args.src = materialize(args.sample_from, args.sample_dir)
        except SystemExit as exc:
            return {"refusals": [str(exc)], "apply_allowed": False}
        except FileExistsError:
            return {"refusals": ["SAMPLE_DIR_ALREADY_EXISTS"], "apply_allowed": False}
    if not args.src:
        parser.error("需要 --src，或 --sample-from 加 --sample-dir")
    return None


def collect_refusals(src, dst):
    """检查移动前提，把所有不满足的条件列出来。

    Args:
        src: 源目录绝对路径。
        dst: 目标目录绝对路径。

    Returns:
        list: 拒绝原因列表；为空表示前提全部满足。
    """
    refusals = []
    if not os.path.isdir(src):
        refusals.append("SRC_NOT_A_DIRECTORY")
    if os.path.exists(dst) or os.path.islink(dst):
        refusals.append("DST_ALREADY_EXISTS")
    if os.path.islink(src):
        refusals.append("SRC_IS_SYMLINK")
    if os.path.isdir(src) and dst_inside_src(src, dst):
        refusals.append("DST_INSIDE_SRC")
    if not os.path.isdir(os.path.dirname(dst) or "."):
        refusals.append("DST_PARENT_MISSING")
    return refusals


def inspect(src, dst, refusals):
    """在前提满足时扫描源目录并判断是否跨文件系统。

    Args:
        src: 源目录绝对路径。
        dst: 目标目录绝对路径。
        refusals: 已有拒绝原因列表，有内容时不再扫描。

    Returns:
        dict: 含 entries（条目数）、files（逐文件摘要）、symlinks（符号链接列表）、
            same_fs（是否同一文件系统，未知时为 None）四个键。
    """
    if refusals:
        return {"entries": 0, "files": {}, "symlinks": [], "same_fs": None}
    entries, files, symlinks = scan(src)
    if symlinks:
        refusals.append("SYMLINK_FOUND")
    same_fs = os.stat(src).st_dev == os.stat(os.path.dirname(dst) or ".").st_dev
    if not same_fs:
        refusals.append("CROSS_FILESYSTEM")
    return {"entries": entries, "files": files, "symlinks": symlinks, "same_fs": same_fs}


def build_plan(args, src, dst, entries, files, symlinks, same_fs, refusals):
    """组装移动计划对象。

    Args:
        args: 命令行参数。
        src: 源目录绝对路径。
        dst: 目标目录绝对路径。
        entries: 源目录条目数。
        files: 源目录逐文件摘要。
        symlinks: 源目录符号链接列表。
        same_fs: 是否同一文件系统；未知时为 None。
        refusals: 拒绝原因列表。

    Returns:
        dict: 移动计划；apply_allowed 为 False 时不得移动。
    """
    return {
        "mode": "apply" if args.apply else "dry-run",
        "src": src,
        "dst": dst,
        "entry_count": entries,
        "file_count": len(files),
        "no_symlinks": not symlinks,
        "same_filesystem": same_fs,
        "digests": {name: files[name] for name in sorted(files)},
        "refusals": refusals,
        "apply_allowed": not refusals,
        "moved": False,
        "verified": False,
        "no_deletion": True,
    }


def move_and_verify(src, dst, plan, entries, files):
    """执行移动并复核；复核不过时原样移回。

    Args:
        src: 源目录绝对路径。
        dst: 目标目录绝对路径。
        plan: 移动计划，原地补充 moved / verified / restored 等字段。
        entries: 移动前的条目数。
        files: 移动前的逐文件摘要。

    Returns:
        int: 0 表示已移动且复核通过；3 表示复核不过（已尝试移回，或因源已被重建而未移回）。
    """
    os.rename(src, dst)
    plan["moved"] = True
    after_entries, after_files, after_symlinks = scan(dst)
    plan["after_entry_count"] = after_entries
    plan["verified"] = (
        after_entries == entries and after_files == files and not after_symlinks
        and not os.path.exists(src)
    )
    if plan["verified"]:
        return 0
    # 复核不过：原样移回，不留半路状态。只有真的移回成功才报 restored=true。
    plan["restored"] = False
    if os.path.exists(src):
        plan["restore_skipped_reason"] = "SRC_RECREATED_BY_OTHER"
    else:
        try:
            os.rename(dst, src)
        except OSError as exc:
            plan["restore_skipped_reason"] = "RESTORE_FAILED_%s" % type(exc).__name__
        else:
            plan["restored"] = True
    return 3


def main() -> int:
    """命令行入口：预演或执行有界隔离移动。

    Returns:
        int: 0 表示预演通过或已移动并复核通过；2 表示前提不满足被拒绝；3 表示复核不过。
    """
    parser = build_parser()
    args = parser.parse_args()
    failure = resolve_src(parser, args)
    if failure is not None:
        print(json.dumps(failure, ensure_ascii=False, sort_keys=True))
        return 2

    src = os.path.abspath(args.src)
    dst = os.path.abspath(args.dst)
    refusals = collect_refusals(src, dst)
    found = inspect(src, dst, refusals)
    entries = found["entries"]
    files = found["files"]
    plan = build_plan(args, src, dst, entries, files, found["symlinks"], found["same_fs"], refusals)

    if refusals:
        print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
        return 2
    if not args.apply:
        print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
        return 0

    code = move_and_verify(src, dst, plan, entries, files)
    print(json.dumps(plan, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
