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

"""隔离移动脚本的自检：在系统临时目录里搭出各种形状，逐个预演并实跑。

覆盖：源不是目录、目标已存在、目标落在源内部、目标父目录不存在、跨文件系统、
源是符号链接、目录内有符号链接；以及 --apply 后的"已移动并复核"、
"复核失败后原样移回"和"源被并发重建时移回被跳过"。只在临时目录里写文件，
不动技能目录，也不碰任何真实工作目录。
退出码 0 表示每种形状的实际行为都与预期一致。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "quarantine_move.py")
SAMPLE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "workdir-sample.json"
)


def load_module():
    """把同目录的 quarantine_move.py 作为模块加载进来。

    Returns:
        module: 已执行完的模块对象。

    Raises:
        ImportError: 脚本路径不存在或无法加载。
    """
    spec = importlib.util.spec_from_file_location("quarantine_move_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse(text):
    """把脚本标准输出解析成对象。

    Args:
        text: 标准输出文本。

    Returns:
        dict: 解析出的 JSON 对象；不是合法 JSON 时返回带 _unparsed_stdout 的 dict。
    """
    try:
        return json.loads(text)
    except ValueError:
        return {"_unparsed_stdout": text}


def run_cli(argv):
    """以子进程方式跑一次 quarantine_move.py。

    Args:
        argv: 传给脚本的参数列表。

    Returns:
        tuple: (退出码, 解析后的判决对象)。
    """
    proc = subprocess.run([sys.executable, SCRIPT] + argv, capture_output=True, text=True)
    plan = parse(proc.stdout)
    if proc.stderr and proc.returncode not in (0, 2, 3):
        plan["_stderr"] = proc.stderr.strip()
    return proc.returncode, plan


def run_inprocess(module, argv):
    """在当前进程里跑一次 quarantine_move.main()，便于打桩。

    Args:
        module: 已加载的 quarantine_move 模块。
        argv: 传给脚本的参数列表。

    Returns:
        tuple: (退出码, 解析后的判决对象)。
    """
    buffer = io.StringIO()
    saved = sys.argv
    sys.argv = [SCRIPT] + argv
    try:
        with contextlib.redirect_stdout(buffer):
            code = module.main()
    finally:
        sys.argv = saved
    return code, parse(buffer.getvalue())


class StatWithDev(object):
    """只改 st_dev 的 stat 代理，用来模拟目标父目录在另一个文件系统上。"""

    def __init__(self, stat_result, dev):
        """保存真实 stat 结果并覆盖设备号。

        Args:
            stat_result: 真实的 os.stat 结果。
            dev: 要伪装成的设备号。
        """
        self._stat = stat_result
        self.st_dev = dev

    def __getattr__(self, name):
        """把未覆盖的属性转发给真实 stat 结果。

        Args:
            name: 属性名。

        Returns:
            object: 真实 stat 结果上的同名属性。
        """
        return getattr(self._stat, name)


def make_tree(root):
    """搭一个最小工作目录形状：一个 context.json 加一个 images 子目录。

    Args:
        root: 要创建的目录路径。

    Returns:
        str: 目录路径。

    Raises:
        OSError: 目录或文件写不进去。
    """
    os.makedirs(os.path.join(root, "images"), exist_ok=True)
    with open(os.path.join(root, "context.json"), "w", encoding="utf-8") as stream:
        stream.write("{\"row_count\": 2}\n")
    with open(os.path.join(root, "images", "note.txt"), "w", encoding="utf-8") as stream:
        stream.write("placeholder\n")
    return root


def dry_case(name, code, plan, expected_refusals):
    """把一次「应当被拒绝」的预演结果整理成自检条目。

    Args:
        name: 自检条目名。
        code: 实际退出码。
        plan: 解析后的判决对象。
        expected_refusals: 预期出现的拒绝原因。

    Returns:
        dict: 自检条目，含 as_expected 字段。
    """
    refusals = plan.get("refusals") or []
    as_expected = (
        code == 2
        and all(item in refusals for item in expected_refusals)
        and plan.get("apply_allowed") is False
        and plan.get("moved") is False
    )
    return {
        "name": name,
        "mode": "dry-run",
        "expected_exit": 2,
        "exit_code": code,
        "expected_refusals": list(expected_refusals),
        "refusals": refusals,
        "as_expected": as_expected,
    }


def case_src_not_directory(base):
    """源不是目录时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    not_dir = os.path.join(base, "not-a-directory.txt")
    with open(not_dir, "w", encoding="utf-8") as stream:
        stream.write("x\n")
    code, plan = run_cli(["--src", not_dir, "--dst", os.path.join(base, "dst-not-dir")])
    return dry_case("src_not_a_directory", code, plan, ["SRC_NOT_A_DIRECTORY"])


def case_dst_exists(base):
    """目标已存在时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    good = make_tree(os.path.join(base, "src-good"))
    dst_exists = os.path.join(base, "dst-exists")
    os.makedirs(dst_exists)
    code, plan = run_cli(["--src", good, "--dst", dst_exists])
    return dry_case("dst_already_exists", code, plan, ["DST_ALREADY_EXISTS"])


def case_dst_inside_src(base):
    """目标落在源目录内部时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    src_inside = make_tree(os.path.join(base, "src-inside"))
    code, plan = run_cli(["--src", src_inside, "--dst", os.path.join(src_inside, "images", "quarantine")])
    return dry_case("dst_inside_src", code, plan, ["DST_INSIDE_SRC"])


def case_dst_parent_missing(base):
    """目标父目录不存在时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    good = make_tree(os.path.join(base, "src-parent-missing"))
    code, plan = run_cli(["--src", good, "--dst", os.path.join(base, "no-such-parent", "quarantine")])
    return dry_case("dst_parent_missing", code, plan, ["DST_PARENT_MISSING"])


def case_cross_filesystem(base):
    """目标父目录在另一个文件系统上时应被拒绝（用 st_dev 代理模拟）。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    src_fs = make_tree(os.path.join(base, "src-crossfs"))
    dst_fs = os.path.join(base, "dst-crossfs")
    parent = os.path.dirname(os.path.abspath(dst_fs))
    module_fs = load_module()
    real_stat = os.stat

    def fake_stat(path, *stat_args, **stat_kwargs):
        """只对目标父目录伪装设备号，其余路径走真实 stat。

        Args:
            path: stat 的路径。
            *stat_args: 透传给 os.stat 的位置参数。
            **stat_kwargs: 透传给 os.stat 的关键字参数。

        Returns:
            object: 真实 stat 结果，或只改过 st_dev 的代理。
        """
        result = real_stat(path, *stat_args, **stat_kwargs)
        if os.path.abspath(os.fspath(path)) == parent:
            return StatWithDev(result, result.st_dev + 1)
        return result

    module_fs.os.stat = fake_stat
    try:
        code, plan = run_inprocess(module_fs, ["--src", src_fs, "--dst", dst_fs])
    finally:
        module_fs.os.stat = real_stat
    return dry_case("cross_filesystem", code, plan, ["CROSS_FILESYSTEM"])


def case_src_is_symlink(base):
    """源本身是符号链接时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    real_dir = make_tree(os.path.join(base, "src-real"))
    src_alias = os.path.join(base, "src-alias")
    os.symlink(real_dir, src_alias)
    code, plan = run_cli(["--src", src_alias, "--dst", os.path.join(base, "dst-alias")])
    return dry_case("src_is_symlink", code, plan, ["SRC_IS_SYMLINK"])


def case_symlink_found(base):
    """目录内有符号链接时应被拒绝。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    src_link = make_tree(os.path.join(base, "src-with-symlink"))
    os.symlink(os.path.join(src_link, "context.json"), os.path.join(src_link, "alias.json"))
    code, plan = run_cli(["--src", src_link, "--dst", os.path.join(base, "dst-with-symlink")])
    return dry_case("symlink_found", code, plan, ["SYMLINK_FOUND"])


def case_sample_dry_run(base):
    """用随附样例描述物化出源目录后预演，应允许移动且不产生目标。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目；样例文件不存在时记为跳过。
    """
    if not os.path.isfile(SAMPLE):
        return {
            "name": "sample_materialized_dry_run",
            "mode": "skipped",
            "as_expected": True,
            "note": "assets/workdir-sample.json 不存在，跳过",
        }
    sample_dir = os.path.join(base, "sample-src")
    code, plan = run_cli([
        "--sample-from", SAMPLE,
        "--sample-dir", sample_dir,
        "--dst", os.path.join(base, "sample-dst"),
    ])
    return {
        "name": "sample_materialized_dry_run",
        "mode": "dry-run",
        "expected_exit": 0,
        "exit_code": code,
        "sample_dir_written": os.path.isdir(sample_dir),
        "apply_allowed": plan.get("apply_allowed"),
        "as_expected": (
            code == 0
            and plan.get("apply_allowed") is True
            and os.path.isdir(sample_dir)
        ),
    }


def case_apply_moved(base):
    """预演通过后真正移动，应移动成功且复核通过。

    Args:
        base: 自检临时根目录。

    Returns:
        list: 两个自检条目（预演一条、实跑一条）。
    """
    src_apply = make_tree(os.path.join(base, "src-apply"))
    dst_apply = os.path.join(base, "dst-apply")
    code, plan = run_cli(["--src", src_apply, "--dst", dst_apply])
    results = [{
        "name": "apply_precheck_dry_run",
        "mode": "dry-run",
        "expected_exit": 0,
        "exit_code": code,
        "apply_allowed": plan.get("apply_allowed"),
        "same_filesystem": plan.get("same_filesystem"),
        "no_symlinks": plan.get("no_symlinks"),
        "file_count": plan.get("file_count"),
        "as_expected": (
            code == 0
            and plan.get("apply_allowed") is True
            and plan.get("same_filesystem") is True
            and plan.get("no_symlinks") is True
            and bool(plan.get("digests"))
        ),
    }]
    code, plan = run_cli(["--src", src_apply, "--dst", dst_apply, "--apply"])
    results.append({
        "name": "apply_moved_and_verified",
        "mode": "apply",
        "expected_exit": 0,
        "exit_code": code,
        "moved": plan.get("moved"),
        "verified": plan.get("verified"),
        "no_deletion": plan.get("no_deletion"),
        "src_gone": not os.path.exists(src_apply),
        "dst_present": os.path.isdir(dst_apply),
        "as_expected": (
            code == 0
            and plan.get("moved") is True
            and plan.get("verified") is True
            and plan.get("no_deletion") is True
            and not os.path.exists(src_apply)
            and os.path.isdir(dst_apply)
        ),
    })
    return results


def case_apply_restored(base):
    """复核失败且源未被重建时，应原样移回并报 restored=true。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    src_restore = make_tree(os.path.join(base, "src-restore"))
    dst_restore = os.path.join(base, "dst-restore")
    module = load_module()
    real_scan = module.scan
    calls = {"count": 0}

    def flaky_scan(root):
        """第二次扫描时多报一个文件，让复核失败。

        Args:
            root: 被扫描的目录。

        Returns:
            tuple: 与真实 scan 相同形状的结果，第二次起多一项。
        """
        calls["count"] += 1
        entries, files, symlinks = real_scan(root)
        if calls["count"] >= 2:
            files = dict(files)
            files["__unexpected__"] = [0, "0" * 64]
            entries += 1
        return entries, files, symlinks

    module.scan = flaky_scan
    try:
        code, plan = run_inprocess(module, ["--src", src_restore, "--dst", dst_restore, "--apply"])
    finally:
        module.scan = real_scan
    return {
        "name": "apply_verification_failed_then_restored",
        "mode": "apply",
        "expected_exit": 3,
        "exit_code": code,
        "verified": plan.get("verified"),
        "restored": plan.get("restored"),
        "src_back": os.path.isdir(src_restore),
        "dst_gone": not os.path.exists(dst_restore),
        "as_expected": (
            code == 3
            and plan.get("verified") is False
            and plan.get("restored") is True
            and os.path.isdir(src_restore)
            and not os.path.exists(dst_restore)
        ),
    }


def case_restore_skipped(base):
    """复核失败但源已被并发重建时，不得移回，也不得报 restored=true。

    Args:
        base: 自检临时根目录。

    Returns:
        dict: 自检条目。
    """
    src_skip = make_tree(os.path.join(base, "src-skip"))
    dst_skip = os.path.join(base, "dst-skip")
    module = load_module()
    real_scan = module.scan
    calls = {"count": 0}

    def recreating_scan(root):
        """第二次扫描时重建源目录并多报一个文件，让复核失败且源已存在。

        Args:
            root: 被扫描的目录。

        Returns:
            tuple: 与真实 scan 相同形状的结果，第二次起多一项。
        """
        calls["count"] += 1
        entries, files, symlinks = real_scan(root)
        if calls["count"] >= 2:
            os.makedirs(src_skip, exist_ok=True)
            files = dict(files)
            files["__unexpected__"] = [0, "0" * 64]
            entries += 1
        return entries, files, symlinks

    module.scan = recreating_scan
    try:
        code, plan = run_inprocess(module, ["--src", src_skip, "--dst", dst_skip, "--apply"])
    finally:
        module.scan = real_scan
    return {
        "name": "apply_verification_failed_restore_skipped",
        "mode": "apply",
        "expected_exit": 3,
        "exit_code": code,
        "verified": plan.get("verified"),
        "restored": plan.get("restored"),
        "restore_skipped_reason": plan.get("restore_skipped_reason"),
        "src_back": os.path.isdir(src_skip),
        "dst_present": os.path.isdir(dst_skip),
        "as_expected": (
            code == 3
            and plan.get("verified") is False
            and plan.get("restored") is False
            and bool(plan.get("restore_skipped_reason"))
            and os.path.isdir(src_skip)
            and os.path.isdir(dst_skip)
        ),
    }


def main() -> int:
    """命令行入口：在临时目录里跑完所有形状并输出逐条结果。

    Returns:
        int: 0 表示每种形状都符合预期；1 表示有形状不符合预期。
    """
    parser = argparse.ArgumentParser(description="隔离移动脚本自检（只在系统临时目录里写）")
    parser.add_argument("--keep", action="store_true", help="保留自检用的临时目录，便于人工查看")
    args = parser.parse_args()

    base = tempfile.mkdtemp(prefix="quarantine-selftest-")
    results = []
    try:
        results.append(case_src_not_directory(base))
        results.append(case_dst_exists(base))
        results.append(case_dst_inside_src(base))
        results.append(case_dst_parent_missing(base))
        results.append(case_cross_filesystem(base))
        results.append(case_src_is_symlink(base))
        results.append(case_symlink_found(base))
        results.append(case_sample_dry_run(base))
        results.extend(case_apply_moved(base))
        results.append(case_apply_restored(base))
        results.append(case_restore_skipped(base))
    finally:
        if not args.keep:
            shutil.rmtree(base, ignore_errors=True)

    all_ok = all(item.get("as_expected") for item in results)
    print(json.dumps(
        {"all_as_expected": all_ok, "temp_root": base, "kept": bool(args.keep), "results": results},
        ensure_ascii=False, sort_keys=True, indent=2,
    ))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
