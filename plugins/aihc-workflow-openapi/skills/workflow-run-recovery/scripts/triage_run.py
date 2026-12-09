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

"""失败运行归因：读已捕获的证据文件，输出 JSON 判决。

只用标准库、离线运行；不联网、不读凭据、不改任何文件。
判决字段：classification / compute_produced / environment_failure / evidence /
retry / required_preconditions / stop_rules / next_actions。
"""
from __future__ import annotations

import argparse
import json
import re

EVICTION_SIGNATURES = (
    "Pod was rejected: The node had condition: [DiskPressure]",
    "The node was low on resource: ephemeral-storage",
)
MAX_QUOTE = 240
STOP_RULES = (
    "同一形状的平台驱逐连续出现超过预算次数即停，记未完成（平台原因）",
    "未知写结果先回读再决定，不盲目重放",
    "不得放宽判据、不得把隔离产物当成功证据",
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


def nodes_of(value):
    """从节点列表证据里取出节点行。

    Args:
        value: 节点列表 JSON 值，可以是列表、{"nodes": [...]} 或 {"items": [...]}。

    Returns:
        list: 只保留 dict 行的节点列表；取不到时返回空列表。
    """
    value = unwrap(value)
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    for key in ("nodes", "items"):
        rows = value.get(key) if isinstance(value, dict) else None
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def failure_text(run):
    """把运行详情里的失败事件统一成一段文本。

    Args:
        run: 原始运行详情对象。

    Returns:
        str: 失败事件文本；没有失败事件或类型不对时返回空串。
    """
    raw = run.get("failureEvents") if isinstance(run, dict) else None
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        return "\n".join(str(item) for item in raw)
    return ""


def quote(line):
    """把一行证据截到可以放进判决的长度。

    Args:
        line: 原始证据行。

    Returns:
        str: 去掉首尾空白并截断到 MAX_QUOTE 的文本，超长时以省略号结尾。
    """
    line = line.strip()
    return line if len(line) <= MAX_QUOTE else line[:MAX_QUOTE] + "…"


def job_probe_missing(probe):
    """判断底层作业查询结果是否表明作业不存在。

    Args:
        probe: 底层作业查询结果 JSON 值。

    Returns:
        bool | None: 明确查不到返回 True，明确存在返回 False，无法判断返回 None。
    """
    if not isinstance(probe, dict):
        return None
    probe = unwrap(probe)
    for key in ("http", "status", "statusCode"):
        if probe.get(key) in (404, "404"):
            return True
    text = json.dumps(probe, ensure_ascii=False)
    return bool(re.search(r"NotFound|not found|ResourceNotFound", text))


def build_parser():
    """构造命令行解析器。

    Returns:
        argparse.ArgumentParser: 带全部参数定义的解析器。
    """
    parser = argparse.ArgumentParser(description="工作流失败运行归因（离线）")
    parser.add_argument("--run", help="原始运行详情 JSON")
    parser.add_argument("--nodes", help="节点列表 JSON")
    parser.add_argument("--job-probe", help="底层作业查询结果 JSON")
    parser.add_argument("--acceptance", help="运行目录里的验收工件 JSON")
    parser.add_argument("--bos-list", help="目标对象前缀列表结果 JSON")
    parser.add_argument("--cases", help="样例集合 JSON（含 cases.<场景>）")
    parser.add_argument("--case", help="从 --cases 里取哪个场景；给出后可不传 --run/--nodes")
    return parser


def parse_args(parser):
    """解析命令行参数。

    Args:
        parser: 命令行解析器。

    Returns:
        argparse.Namespace: 解析后的参数。
    """
    return parser.parse_args()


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


def node_rows_of(nodes):
    """把节点行整理成判决里要输出的三字段结构。

    Args:
        nodes: 节点行列表。

    Returns:
        list: 每行只含 name / status / jobId 三个键的列表。
    """
    return [
        {
            "name": row.get("name"),
            "status": row.get("status"),
            "jobId": row.get("jobId") or "",
        }
        for row in nodes
    ]


def compute_produced_of(node_rows, completed, probe_missing):
    """判断这次运行是否真的产生过计算。

    Args:
        node_rows: 整理后的节点行。
        completed: 运行详情里的 completedNodeCount。
        probe_missing: 底层作业查询结论（True 查不到 / False 存在 / None 未知）。

    Returns:
        bool: 有成功节点、completedNodeCount 大于 0，或底层作业确实存在时为 True。
    """
    produced = bool([row for row in node_rows if row["status"] == "succeeded"])
    if not produced and isinstance(completed, int) and completed > 0:
        produced = True
    if not produced and probe_missing is False:
        produced = True
    return produced


def build_evidence(text, node_rows, probe, probe_missing):
    """把失败原文、节点终态和作业探测结果汇总成证据列表。

    Args:
        text: 失败事件文本。
        node_rows: 整理后的节点行。
        probe: 底层作业查询结果原始值。
        probe_missing: 底层作业查询结论。

    Returns:
        list: 每条含 source 与 quote 两个键的证据列表。
    """
    evidence = []
    for line in text.splitlines():
        if line.strip():
            evidence.append({"source": "run.failureEvents", "quote": quote(line)})
    for row in node_rows:
        evidence.append({
            "source": "nodes",
            "quote": "node=%s status=%s jobId=%s" % (row["name"], row["status"], row["jobId"] or "<empty>"),
        })
    if probe is not None:
        state = "true" if probe_missing else "false" if probe_missing is False else "unknown"
        evidence.append({"source": "job-probe", "quote": "job_missing=%s" % state})
    return evidence


def classify(phase, text, compute_produced, acceptance, bos_list):
    """按证据给失败定性。

    Args:
        phase: 运行终态（argoPhase 或 status，小写）。
        text: 失败事件文本。
        compute_produced: 是否产生过计算。
        acceptance: 运行目录里的验收工件（可能为 None）。
        bos_list: 目标对象前缀列表结果（可能为 None）。

    Returns:
        tuple: (classification, environment_failure)。
    """
    if phase == "succeeded" and not text.strip():
        return "succeeded", False
    if any(sig in text for sig in EVICTION_SIGNATURES):
        name = "platform_eviction_mid_run" if compute_produced else "platform_eviction_before_compute"
        return name, True
    if acceptance is not None and acceptance.get("bos_delivery_complete") is False:
        error_rows = acceptance.get("error_row_count") or 0
        bos_empty = isinstance(bos_list, list) and not bos_list
        return ("controlled_business_failure" if error_rows and bos_empty else "business_failure"), False
    if compute_produced:
        return "undetermined_failure", False
    return "undetermined_no_compute", False


def decide(classification):
    """按定性给出重试结论、前置条件和下一步动作。

    Args:
        classification: 失败定性。

    Returns:
        tuple: (retry 字典, required 前置条件列表, next_actions 列表)。
    """
    retry = {"eligible": False, "mode": "none", "reason": ""}
    required = []
    next_actions = []
    if classification == "succeeded":
        retry["reason"] = "运行已成功，无需重试；按成功运行独立验收 SOP 核验"
        next_actions = ["按独立验收四件套核验，不要只看终态"]
    elif classification.startswith("platform_eviction"):
        retry["eligible"] = True
        retry["mode"] = "new_run" if classification.endswith("before_compute") else "quarantine_then_new_run"
        retry["reason"] = "平台驱逐属环境失败，可有界重试；工作目录已被占用时必须先隔离移动"
        required = [
            "目标对象前缀为空（列表读回证明）",
            "工作目录不存在；若存在先做有界隔离移动（移动不删除，逐文件大小与内容摘要前后一致）",
            "控制回路没有未处理请求",
            "两次尝试间隔至少 15 分钟，次数有上限",
        ]
        next_actions = [
            "保留原始失败事件与节点终态作为环境失败证据",
            "复用已建模板新建运行，不重建模板",
            "不计业务分，不写业务通过或失败",
        ]
    elif classification == "controlled_business_failure":
        retry["reason"] = "受控失败是设计内结果，不重试"
        next_actions = [
            "确认目标对象前缀零业务对象",
            "保留行级错误工件作为证据",
            "如实记录实际错误码与预期的差异",
        ]
    elif classification == "business_failure":
        retry["reason"] = "业务失败不重试，先定位业务原因"
        next_actions = ["读验收工件里的行级错误与交付错误码"]
    else:
        retry["reason"] = "证据不足以定性，先补证据"
        required = [
            "本地控制回路日志（是否有传输类错误后进程退出）",
            "等待方的回执路径与超时记录",
            "目标对象前缀列表读回",
            "运行目录里的验收工件",
        ]
        next_actions = ["补齐上述证据后重新归因；不要猜原因，不要记业务通过或失败"]
    return retry, required, next_actions


def score_of(classification, environment_failure):
    """按定性与是否环境失败给出业务计分口径。

    Args:
        classification: 失败定性。
        environment_failure: 是否平台环境失败。

    Returns:
        str: not_scored（环境失败）/ not_completed（未明）/ scored（业务结果）。
    """
    if environment_failure:
        return "not_scored"
    if classification.startswith("undetermined"):
        return "not_completed"
    return "scored"


def main() -> int:
    """命令行入口：读证据、输出 JSON 判决。

    Returns:
        int: 0 表示已输出判决；2 表示样例不存在或缺少必需证据。
    """
    parser = build_parser()
    args = parse_args(parser)
    case = load_case(args)
    if case is None:
        print(json.dumps({"error": "CASE_NOT_FOUND", "case": args.case}, ensure_ascii=False))
        return 2
    if not (args.run or case.get("run")) or not (args.nodes or case.get("nodes")):
        parser.error("需要 --run 与 --nodes，或 --cases 加 --case")

    run = unwrap(pick(args, case, "run", "run"))
    nodes = nodes_of(pick(args, case, "nodes", "nodes"))
    probe = pick(args, case, "job_probe", "job_probe")
    raw_acceptance = pick(args, case, "acceptance", "acceptance")
    acceptance = unwrap(raw_acceptance) if raw_acceptance is not None else None
    bos_list = pick(args, case, "bos_list", "bos_list")

    text = failure_text(run)
    phase = str(run.get("argoPhase") or run.get("status") or "").lower()
    completed = run.get("completedNodeCount")
    node_rows = node_rows_of(nodes)
    probe_missing = job_probe_missing(probe)
    compute_produced = compute_produced_of(node_rows, completed, probe_missing)
    evidence = build_evidence(text, node_rows, probe, probe_missing)
    classification, environment_failure = classify(phase, text, compute_produced, acceptance, bos_list)
    retry, required, next_actions = decide(classification)

    result = {
        "classification": classification,
        "compute_produced": compute_produced,
        "environment_failure": environment_failure,
        "business_score": score_of(classification, environment_failure),
        "run_phase": phase,
        "completed_node_count": completed,
        "nodes": node_rows,
        "evidence": evidence,
        "retry": retry,
        "required_preconditions": required,
        "stop_rules": list(STOP_RULES),
        "next_actions": next_actions,
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
