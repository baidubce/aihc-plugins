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

"""按一次工作流运行的实际资源使用率，给出每个节点的资源申请量与并发调整建议（只读）。

读取运行的 manifest（按运行参数和默认值解析出每个节点、每个角色申请的 CPU、内存、GPU 和副本数），
再按节点的 jobId 查 DescribeJobMetrics 的 CpuUsage、MemoryUsage、GpuUsage、GpuMemoryUsage（按 Pod 统计的使用率，百分比），
汇总每个角色的峰值和均值，对照阈值给出调整方向和建议值。

只调用查询接口，不修改模板、不触发运行。建议经用户确认后，按 SKILL 3c 用 UpdatePipeline 修改模板，
再用同一批样本复跑核对产物。仅支持全托管资源池（训练任务接口的 resourcePoolId 传 aihc-serverless）。
"""
import argparse
import base64
import binascii
import datetime
import importlib.util
import json
import math
import os
import re
import sys
from pathlib import Path

AIHC_API = Path(__file__).resolve().parents[2] / "aihc-devbox" / "scripts" / "aihc_api.py"
_SPEC = importlib.util.spec_from_file_location("aihc_api", AIHC_API)
aihc_api = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(aihc_api)

try:
    import yaml
except ImportError:  # pragma: no cover - 运行环境缺依赖时给出明确提示
    yaml = None

METRICS = ("CpuUsage", "MemoryUsage", "GpuUsage", "GpuMemoryUsage")
PARAM = re.compile(r"\{\{\s*(pipeline\.parameters|pipeline\.inputs\.parameters|inputs\.parameters)\.([\w-]+)\s*\}\}")
LOW, HIGH = 30.0, 85.0          # 使用率低于 LOW 视为申请过多，高于 HIGH 视为接近上限
GPU_LOW = 30.0                  # GPU 均值低于该值视为卡没吃满
GPU_IDLE = 5.0                  # GPU 峰值低于该值视为卡基本没用上
HEADROOM = 1.5                  # 下调时按峰值乘以余量
SHORT_SECONDS = 150             # 节点总时长低于该值，提示考虑合并
MIN_POINTS = 3                  # 采样点少于该值时结论不可靠


def ts(text: str | None) -> int | None:
    """把 ISO 时间转成 Unix 秒。

    Args:
        text: ISO 8601 时间字符串

    Returns:
        Unix 秒；输入为空时为 None
    """
    if not text:
        return None
    return int(datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def decode_manifest(raw: object) -> dict:
    """解析运行快照里的 manifest：可能是 YAML 原文，也可能是 Base64 编码的 YAML。

    Args:
        raw: DescribePipelineRun 返回的 manifest 字段

    Returns:
        解析后的模板字典

    Raises:
        ValueError: 无法解析为模板
    """
    if yaml is None:
        raise ValueError("需要 PyYAML：pip install pyyaml")
    if isinstance(raw, dict):
        return raw
    text = str(raw or "")
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        doc = None
    if not isinstance(doc, dict):
        try:
            doc = yaml.safe_load(base64.b64decode(text, validate=True).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise ValueError("manifest 不是 YAML 也不是 Base64 编码的 YAML") from exc
    if not isinstance(doc, dict):
        raise ValueError("manifest 解析结果不是对象")
    return doc


def param_rows(block: object) -> list:
    """取参数列表，兼容 inputs 为列表或 {parameters: [...]} 两种写法。

    Args:
        block: inputs 字段

    Returns:
        参数字典列表
    """
    rows = block if isinstance(block, list) else (block or {}).get("parameters", []) if isinstance(block, dict) else []
    return [r for r in rows if isinstance(r, dict) and r.get("name")]


def resolver(pipeline: dict, local: dict):
    """生成占位符替换函数：pipeline 级参数与任务级参数分开取值。

    Args:
        pipeline: pipeline.parameters 的取值
        local: inputs.parameters 的取值

    Returns:
        把字符串中的占位符替换为取值的函数
    """
    def lookup(match: re.Match) -> str:
        """取一个占位符的值，找不到时保留原样。

        Args:
            match: 占位符的匹配结果

        Returns:
            替换后的文本
        """
        scope = local if match.group(1) == "inputs.parameters" else pipeline
        return str(scope.get(match.group(2), match.group(0)))

    def resolve(value):
        """替换字符串里的占位符，最多展开三层；非字符串原样返回。

        Args:
            value: 待替换的值

        Returns:
            替换后的值
        """
        if not isinstance(value, str):
            return value
        for _ in range(3):
            new = PARAM.sub(lookup, value)
            if new == value:
                break
            value = new
        return value
    return resolve


def number(value) -> float | None:
    """把资源数量转成数字，转不了返回 None。

    Args:
        value: 资源数量

    Returns:
        浮点数或 None
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def requested(manifest: dict, run_params: dict) -> dict:
    """按任务名解析每个节点各角色的申请量。

    Args:
        manifest: 运行快照的模板
        run_params: 本次运行覆盖的参数

    Returns:
        {任务名: {"queue": 队列, "roles": {角色: {"replicas", "cpu", "memory", "gpu", "gpuName"}}}}
    """
    pipeline = {p["name"]: p.get("value", p.get("defaultValue")) for p in param_rows(manifest.get("inputs"))}
    pipeline.update(run_params or {})
    templates = {t.get("name"): t for t in manifest.get("taskTemplates") or [] if isinstance(t, dict)}
    out = {}
    for task in manifest.get("tasks") or []:
        tpl = templates.get(task.get("taskTemplateName"))
        if not isinstance(tpl, dict):
            continue
        local = {p["name"]: p.get("value", p.get("defaultValue")) for p in param_rows(tpl.get("inputs"))}
        local.update({p["name"]: p.get("value") for p in param_rows(task.get("inputs"))})
        resolve = resolver(pipeline, local)
        spec = tpl.get("spec") or {}
        roles = {}
        for role, body in (spec.get("jobSpec") or {}).items():
            if not isinstance(body, dict) or "resources" not in body:
                continue
            res = {"replicas": number(resolve(body.get("replicas", 1))) or 0,
                   "cpu": None, "memory": None, "gpu": None, "gpuName": None}
            for item in body.get("resources") or []:
                name, qty = resolve(item.get("name")), number(resolve(item.get("quantity")))
                if name in ("cpu", "memory"):
                    res[name] = qty
                elif name not in ("sharedMemory",) and qty:
                    res["gpu"], res["gpuName"] = qty, name
            roles[role] = res
        out[task.get("name")] = {"queue": resolve(spec.get("queue")), "roles": roles}
    return out


def role_of(pod: str) -> str | None:
    """从 Pod 名判断角色；Submitter 等其他 Pod 返回 None。

    Args:
        pod: Pod 名

    Returns:
        "Head"、"Worker" 或 None
    """
    if "-head-" in pod:
        return "Head"
    if "-worker-" in pod:
        return "Worker"
    return None


def fetch_metrics(job_id: str, queue: str, start: int, end: int, step: int, *, region: str) -> dict:
    """查一个作业四类指标，按角色汇总峰值、均值和采样点数。

    Args:
        job_id: 作业 ID
        queue: 作业所属队列 ID
        start: 起始 Unix 秒
        end: 结束 Unix 秒
        step: 采样间隔秒
        region: 作业所在的工作流地域

    Returns:
        {角色: {指标: {"peak", "avg", "points", "pods"}}}，以及可能的 "_errors"
    """
    out, errors = {}, []
    for metric in METRICS:
        code, body = aihc_api.call("DescribeJobMetrics", region=region, method="POST",
                                   params={"resourcePoolId": "aihc-serverless", "queueID": queue},
                                   body={"jobId": job_id, "metricType": metric, "startTime": str(start),
                                         "endTime": str(end), "timeStep": str(step)})
        if code != 200 or not isinstance(body, dict):
            errors.append(f"{metric}: HTTP {code}")
            continue
        per_role = {}
        for series in body.get("metrics") or []:
            role = role_of(series.get("podName", ""))
            if not role:
                continue
            values = [v for v in (number(p.get("value")) for p in series.get("metrics") or []) if v is not None]
            per_role.setdefault(role, []).append(values)
        for role, lists in per_role.items():
            flat = [v for vals in lists for v in vals]
            if not flat:
                continue
            out.setdefault(role, {})[metric] = {"peak": max(flat), "avg": sum(flat) / len(flat),
                                                "points": min(len(v) for v in lists), "pods": len(lists)}
    if errors:
        out["_errors"] = errors
    return out


def suggest(role: str, req: dict, usage: dict) -> list[dict]:
    """按一个角色的申请量和使用率给出建议。

    Args:
        role: 角色名
        req: 申请量（cpu、memory、gpu、replicas）
        usage: 该角色的指标汇总

    Returns:
        建议列表，每条含 item、action、detail，以及可能的 value
    """
    tips = []
    cpu, mem, gpu = usage.get("CpuUsage"), usage.get("MemoryUsage"), usage.get("GpuUsage")
    gmem = usage.get("GpuMemoryUsage")
    thin = [m for m, u in usage.items() if u["points"] < MIN_POINTS]
    if thin:
        tips.append({"item": "采样", "action": "复核", "detail": f"{'、'.join(thin)} 采样点少于 {MIN_POINTS} 个（节点太短），"
                                                                  "建议用更大的样本再跑一次后再调"})
    bound = "；这个角色带卡，CPU 和内存常受队列资源模板约束（如按每卡固定比例），下调前先确认模板允许" if req.get("gpu") else ""
    if cpu and req.get("cpu"):
        if cpu["peak"] < LOW:
            value = max(1, math.ceil(req["cpu"] * cpu["peak"] / 100 * HEADROOM))
            if value < req["cpu"]:
                tips.append({"item": "CPU", "action": "下调", "value": value,
                             "detail": f"峰值 {cpu['peak']:.0f}%，申请 {req['cpu']:g} 核，"
                                       f"建议 {value} 核（峰值 × {HEADROOM}）{bound}"})
        elif cpu["avg"] > HIGH:
            tips.append({"item": "CPU", "action": "上调或加并发",
                         "detail": f"均值 {cpu['avg']:.0f}%，CPU 一直吃满；数据量大时增加 Worker 副本或 Ray 并发，否则上调 CPU"})
    if mem and req.get("memory"):
        if mem["peak"] > HIGH:
            value = math.ceil(req["memory"] * 1.5)
            tips.append({"item": "内存", "action": "上调", "value": value,
                         "detail": f"峰值 {mem['peak']:.0f}%，接近上限有 OOM 风险；先看是否单条数据过大或并发过高，否则调到约 {value} GiB"})
        elif mem["peak"] < LOW:
            value = max(4, math.ceil(req["memory"] * mem["peak"] / 100 * HEADROOM))
            if value < req["memory"]:
                tips.append({"item": "内存", "action": "下调", "value": value,
                             "detail": f"峰值 {mem['peak']:.0f}%，申请 {req['memory']:g} GiB，"
                                       f"建议 {value} GiB（峰值 × {HEADROOM}，不低于 4）{bound}"})
    if req.get("gpu"):
        if not gpu:
            tips.append({"item": "GPU", "action": "复核", "detail": "申请了卡但没有 GPU 使用率数据，确认计算确实派发到了这个角色"})
        elif gpu["peak"] < GPU_IDLE:
            tips.append({"item": "GPU", "action": "复核",
                         "detail": f"申请了卡但 GPU 峰值只有 {gpu['peak']:.0f}%，确认计算是否真的派发到了带卡 Worker；"
                                   "这一步不需要卡时改到 CPU 队列或并进相邻 CPU 节点"})
        elif gpu["avg"] < GPU_LOW:
            gm = f"、显存峰值 {gmem['peak']:.0f}%" if gmem else ""
            tips.append({"item": "GPU", "action": "加并发或合并",
                         "detail": f"GPU 均值 {gpu['avg']:.0f}%{gm}，卡没吃满；显存有余量时提高每卡并发（如每卡多个 actor、调大 batch），"
                                   "或把相邻 GPU 步骤并进同一节点"})
    return tips


def analyze(run_id: str, step: int, *, region: str = "bj") -> dict:
    """对一次运行逐节点分析。

    Args:
        run_id: 完整 runId
        step: 采样间隔秒
        region: 工作流运行所在地域，默认北京

    Returns:
        分析结果字典

    Raises:
        ValueError: 运行或节点查询失败，或 manifest 无法解析
    """
    code, run = aihc_api.call("DescribePipelineRun", region=region, params={"runId": run_id})
    if code != 200 or not isinstance(run, dict):
        raise ValueError(f"DescribePipelineRun HTTP {code}: {aihc_api.biz_error(code, run) or ''}")
    run_params = run.get("inputParameters")
    if isinstance(run_params, str):
        run_params = json.loads(run_params or "{}")
    reqs = requested(decode_manifest(run.get("manifest")), run_params or {})
    code, body = aihc_api.call("DescribePipelineRunNodes", region=region, params={"runId": run_id})
    if code != 200 or not isinstance(body, dict):
        raise ValueError(f"DescribePipelineRunNodes HTTP {code}")
    nodes = []
    for node in body.get("nodes") or []:
        if not node.get("jobId"):
            continue
        start, end = ts(node.get("startedAt")), ts(node.get("finishedAt"))
        entry = {"name": node.get("name"), "status": node.get("status"), "jobId": node["jobId"],
                 "queue": node.get("queueId"), "seconds": (end - start) if start and end else None, "roles": {}}
        req = reqs.get(node.get("name"), {}).get("roles", {})
        usage = {}
        if start:
            usage = fetch_metrics(node["jobId"], entry["queue"], start, (end or start) + 60, step, region=region)
        entry["errors"] = usage.pop("_errors", [])
        for role in sorted(set(req) | set(usage)):
            r, u = req.get(role, {}), usage.get(role, {})
            entry["roles"][role] = {"requested": r, "usage": u, "tips": suggest(role, r, u) if u else []}
        if entry["seconds"] is not None and entry["seconds"] < SHORT_SECONDS:
            entry["merge"] = f"节点总时长 {entry['seconds']} 秒，其中约 1 分钟是固定开销；没有并行或断点续跑需要时，考虑并进相邻节点"
        nodes.append(entry)
    return {"runId": run_id, "region": region, "status": run.get("status"), "nodes": nodes,
            "note": "建议是方向和起点，调整后的规格还要命中队列资源模板；改模板前经用户确认，改后用同一批样本复跑核对产物"}


def fmt(value) -> str:
    """格式化数字。

    Args:
        value: 数字或 None

    Returns:
        字符串
    """
    return "-" if value is None else f"{value:g}"


def render(result: dict) -> str:
    """输出 Markdown 报告。

    Args:
        result: analyze 的结果

    Returns:
        Markdown 文本
    """
    lines = [f"# 资源使用率与调整建议：运行 `{result['runId']}`（{result['status']}）", "",
             f"地域：`{result['region']}`", "",
             "使用率是 DescribeJobMetrics 按 Pod 统计的百分比；同一角色有多个副本时，峰值取最大，均值取全部采样点的平均。", "",
             "| 节点 | 时长 | 角色 | 副本 | 申请 CPU / 内存 / GPU | CPU 峰值 / 均值 | 内存峰值 / 均值 | GPU 峰值 / 均值 | 显存峰值 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    pct = lambda u, k: f"{u[k]['peak']:.0f}% / {u[k]['avg']:.0f}%" if k in u else "-"
    for node in result["nodes"]:
        for role, info in node["roles"].items():
            r, u = info["requested"], info["usage"]
            gpu = fmt(r.get("gpu")) if r.get("gpu") else "-"
            gmem = f"{u['GpuMemoryUsage']['peak']:.0f}%" if "GpuMemoryUsage" in u else "-"
            lines.append(f"| {node['name']} | {fmt(node['seconds'])} 秒 | {role} | {fmt(r.get('replicas'))} | "
                         f"{fmt(r.get('cpu'))} / {fmt(r.get('memory'))} / {gpu} | {pct(u, 'CpuUsage')} | "
                         f"{pct(u, 'MemoryUsage')} | {pct(u, 'GpuUsage')} | {gmem} |")
    lines += ["", "## 建议", ""]
    any_tip = False
    for node in result["nodes"]:
        items = [f"- **{role}**：{t['item']} {t['action']}。{t['detail']}"
                 for role, info in node["roles"].items() for t in info["tips"]]
        if node.get("merge"):
            items.append(f"- **节点**：{node['merge']}")
        items += [f"- 查询失败：{e}" for e in node.get("errors", [])]
        if items:
            any_tip = True
            lines += [f"### {node['name']}", *items, ""]
    if not any_tip:
        lines += ["各节点使用率都在合理范围内，没有调整建议。", ""]
    lines += [f"> {result['note']}"]
    return "\n".join(lines)


def main() -> int:
    """命令行入口。

    Returns:
        退出码：0 成功，1 查询失败
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-id", required=True, help="完整的 36 位 runId")
    ap.add_argument("--region", choices=tuple(aihc_api.HOSTS), default="bj", help="工作流运行所在地域，默认 bj（北京）")
    ap.add_argument("--step", type=int, default=15, help="指标采样间隔秒，默认 15")
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--output", help="输出文件路径，缺省写到标准输出")
    args = ap.parse_args()
    try:
        result = analyze(args.run_id, args.step, region=args.region)
    except (ValueError, OSError) as exc:
        print(f"查询失败（地域 {args.region}）：{exc}", file=sys.stderr)
        return 1
    text = json.dumps(result, ensure_ascii=False, indent=2) if args.format == "json" else render(result)
    text = aihc_api.redact(text)
    if args.output:
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print(f"已写入 {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
