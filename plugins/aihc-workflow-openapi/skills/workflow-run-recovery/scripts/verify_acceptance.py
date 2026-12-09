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

"""成功运行独立验收：汇总四类证据逐条判定，缺证据即失败。

只用标准库、离线运行；不联网、不读凭据、不改任何文件。
四类证据：原始运行回读、节点终态、交付对象独立读回记录、业务验收器输出。
"""
from __future__ import annotations

import argparse
import json

REQUIRED_EVIDENCE = (
    ("--run", "run"),
    ("--nodes", "nodes"),
    ("--bos", "bos"),
    ("--validator", "validator"),
)


def load(path):
    """读一个 JSON 文件并返回解析后的值。

    Args:
        path: JSON 文件路径。

    Returns:
        object: 解析后的 JSON 值。

    Raises:
        OSError: 文件不存在或读不到。
        ValueError: 文件内容不是合法 JSON。
    """
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


def unwrap(value):
    """剥掉 result / body 外壳，返回最内层的对象。

    Args:
        value: 原始 JSON 值，可能是直接对象，也可能包在 {"result": ...} 或 {"body": ...} 里。

    Returns:
        object: 去掉外壳后的值；不是 dict 时原样返回。
    """
    seen = 0
    while isinstance(value, dict) and seen < 4:
        for key in ("result", "body"):
            inner = value.get(key)
            if isinstance(inner, dict):
                value = inner
                seen += 1
                break
        else:
            break
    return value


def rows_under(value, keys):
    """从一个可能带外壳的容器里按候选键名取出 dict 行列表。

    Args:
        value: 原始 JSON 值，可以是列表或 dict。
        keys: 依次尝试的键名。

    Returns:
        list: 只保留 dict 行的列表；取不到时返回空列表。
    """
    value = unwrap(value)
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    for key in keys:
        rows = value.get(key) if isinstance(value, dict) else None
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def nodes_of(value):
    """从节点列表证据里取出节点行。

    Args:
        value: 节点列表 JSON 值。

    Returns:
        list: 节点行列表；取不到时返回空列表。
    """
    return rows_under(value, ("nodes", "items"))


def records_of(value):
    """从交付对象读回记录里取出每一行。

    Args:
        value: 读回记录 JSON 值。

    Returns:
        list: 读回记录行列表；取不到时返回空列表。
    """
    return rows_under(value, ("records", "objects", "readbacks", "items"))


def build_parser():
    """构造命令行解析器。

    Returns:
        argparse.ArgumentParser: 带全部参数定义的解析器。
    """
    parser = argparse.ArgumentParser(description="成功运行独立验收（离线）")
    parser.add_argument("--run", help="原始运行详情 JSON")
    parser.add_argument("--nodes", help="节点列表 JSON")
    parser.add_argument("--bos", help="交付对象独立读回记录 JSON")
    parser.add_argument("--validator", help="业务验收器输出 JSON")
    parser.add_argument("--expect-rows", type=int, help="预期输出行数")
    parser.add_argument("--expect-nodes", type=int, default=4, help="预期必要节点数")
    parser.add_argument("--expect-objects", type=int, help="预期交付对象数")
    parser.add_argument("--cases", help="样例集合 JSON（含 cases.<场景>）")
    parser.add_argument("--case", help="从 --cases 里取哪个场景；给出后可不传 --run/--nodes/--bos/--validator")
    return parser


def load_case(args):
    """从 --cases 里取出 --case 指定的场景。

    Args:
        args: 命令行参数。

    Returns:
        dict: 场景内容；没给 --cases/--case 时为空 dict，场景不存在时为 None。
    """
    if not (args.cases and args.case):
        return {}
    with open(args.cases, "r", encoding="utf-8") as stream:
        return (json.load(stream).get("cases") or {}).get(args.case) or None


def pick(args, case, path_attr, key):
    """按「命令行优先、样例兜底」取一份证据。

    Args:
        args: 命令行参数。
        case: 样例场景内容。
        path_attr: 命令行参数名（不含前缀）。
        key: 样例里的字段名。

    Returns:
        object: 命令行给了路径就返回文件内容，否则返回样例里的值（可能为 None）。
    """
    path = getattr(args, path_attr)
    if path:
        return load(path)
    return case.get(key)


def missing_evidence(args, case):
    """列出既没给命令行路径、样例里也没有的必需证据。

    Args:
        args: 命令行参数。
        case: 样例场景内容。

    Returns:
        list: 缺失的证据标志列表；全齐时为空。
    """
    return [flag for flag, key in REQUIRED_EVIDENCE
            if not (getattr(args, flag[2:].replace("-", "_")) or case.get(key))]


def check_run(run, checks):
    """判定运行本身是否成功且没有失败事件。

    Args:
        run: 原始运行详情对象。
        checks: 逐条判定结果列表，判定结果追加到这里。
    """
    phase = str(run.get("argoPhase") or run.get("status") or "").lower()
    failure_text = run.get("failureEvents")
    if isinstance(failure_text, list):
        failure_text = "\n".join(str(item) for item in failure_text)
    empty = not (failure_text or "").strip()
    add(checks, "run_succeeded", phase == "succeeded" and empty,
        "argoPhase=%s failureEvents=%s" % (phase, "empty" if empty else "present"))


def check_nodes(nodes, expect_nodes, checks):
    """判定必要节点数量、终态与作业 ID 是否齐全。

    Args:
        nodes: 节点行列表。
        expect_nodes: 预期必要节点数。
        checks: 逐条判定结果列表，判定结果追加到这里。
    """
    statuses = [str(row.get("status")) for row in nodes]
    job_ids = [row.get("jobId") or "" for row in nodes]
    passed = (
        len(nodes) == expect_nodes
        and all(status == "succeeded" for status in statuses)
        and all(job_ids)
    )
    add(checks, "nodes_all_succeeded", passed,
        "nodes=%d expect=%d statuses=%s empty_job_ids=%d"
        % (len(nodes), expect_nodes, ",".join(statuses), sum(1 for item in job_ids if not item)))


def check_bos(bos, expect_objects, checks):
    """判定交付对象是否都独立读回成功且字节数与预期一致。

    Args:
        bos: 读回记录行列表。
        expect_objects: 预期交付对象数；None 表示不校验数量。
        checks: 逐条判定结果列表，判定结果追加到这里。
    """
    problems = []
    for row in bos:
        key = row.get("key") or ""
        http = row.get("http")
        length = row.get("content_length")
        expected = row.get("expected_bytes")
        if not key:
            problems.append("missing_key")
        if http != 200:
            problems.append("http=%s" % http)
        if not isinstance(length, int) or length <= 0:
            problems.append("bad_content_length")
        if expected is not None and str(expected) != str(length):
            problems.append("length_mismatch")
    if expect_objects is not None and len(bos) != expect_objects:
        problems.append("object_count=%d expect=%d" % (len(bos), expect_objects))
    add(checks, "bos_objects_readback", bool(bos) and not problems,
        "objects=%d problems=%s" % (len(bos), ",".join(problems) or "none"))


def check_validator(validator, expect_rows, checks):
    """判定业务验收器是否全绿且行数符合预期。

    Args:
        validator: 业务验收器输出对象。
        expect_rows: 预期输出行数；None 表示不校验行数。
        checks: 逐条判定结果列表，判定结果追加到这里。
    """
    results = validator.get("results") if isinstance(validator, dict) else None
    results = results if isinstance(results, list) else []
    failed_checks = []
    for row in results:
        for name, value in (row.get("checks") or {}).items():
            if value is not True:
                failed_checks.append("%s:%s" % (row.get("sample_id", "?"), name))
    row_ok = expect_rows is None or len(results) == expect_rows
    add(checks, "validator_all_passed",
        validator.get("all_passed") is True and row_ok and not failed_checks,
        "all_passed=%s rows=%d expect_rows=%s failed_checks=%s"
        % (validator.get("all_passed"), len(results), expect_rows, ",".join(failed_checks) or "none"))


def add(checks, check_id, passed, detail):
    """追加一条判定结果。

    Args:
        checks: 逐条判定结果列表，原地追加。
        check_id: 判据编号。
        passed: 是否通过。
        detail: 给人看的判定依据。
    """
    checks.append({"id": check_id, "passed": bool(passed), "detail": detail})


def main() -> int:
    """命令行入口：汇总四类证据并输出逐条判定。

    Returns:
        int: 0 表示全部通过；1 表示有判据未通过；2 表示样例不存在或缺少必需证据。
    """
    args = build_parser().parse_args()
    case = load_case(args)
    if case is None:
        print(json.dumps({"error": "CASE_NOT_FOUND", "case": args.case}, ensure_ascii=False))
        return 2
    missing = missing_evidence(args, case)
    if missing:
        print(json.dumps({"passed": False, "checks": [], "missing_evidence": missing},
                         ensure_ascii=False, sort_keys=True))
        return 2

    checks = []
    run = unwrap(pick(args, case, "run", "run"))
    nodes = nodes_of(pick(args, case, "nodes", "nodes"))
    bos = records_of(pick(args, case, "bos", "bos"))
    validator = unwrap(pick(args, case, "validator", "validator"))
    check_run(run, checks)
    check_nodes(nodes, args.expect_nodes, checks)
    check_bos(bos, args.expect_objects, checks)
    check_validator(validator, args.expect_rows, checks)

    passed = all(item["passed"] for item in checks)
    print(json.dumps({"passed": passed, "checks": checks}, ensure_ascii=False, sort_keys=True))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
