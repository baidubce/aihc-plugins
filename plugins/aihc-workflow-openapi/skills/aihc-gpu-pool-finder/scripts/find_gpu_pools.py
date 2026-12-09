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

"""按卡型查找账号下有空闲卡的资源池与队列（自运维 common + 全托管 dedicatedV2），只读，走百舸公开 OpenAPI。

输出 markdown 报告（缺省）或 JSON（--format json），资源量都是「余量 / 总量」。
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from aihc_openapi import AihcApiError, AihcClient, load_aksk, normalize_region

POOL_TYPE_NAMES = {"common": "自运维", "dedicatedV2": "全托管"}
READY_PHASES = ("running", "ready")
SPEC_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")
WORKERS = 8


def normalize_spec(text: str | None) -> str:
    """统一完整资源名与短规格标识，不解释或转换商品名称。

    Args:
        text: 接口规格标识，可含 baidu.com/ 前缀

    Returns:
        短规格标识；字段不符合接口规格格式时返回空字符串
    """
    value = (text or "").strip().lower()
    if value.startswith("baidu.com/"):
        value = value[len("baidu.com/"):]
    return value if SPEC_PATTERN.fullmatch(value) else ""


def to_num(value, default: float | None = 0) -> float | None:
    """把接口返回的数值字段（可能是 str / None）转成数字。

    Args:
        value: 原始值
        default: 无法解析时的返回值

    Returns:
        数字，无法解析时为 default
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt(value: float | None) -> str:
    """数字格式化：整数不带小数点，None 显示为 -。

    Args:
        value: 数字

    Returns:
        格式化字符串
    """
    if value is None:
        return "-"
    return str(int(value)) if float(value).is_integer() else f"{value:.1f}"


def short_error(error: Exception) -> str:
    """异常转成一行摘要。

    Args:
        error: 异常

    Returns:
        不超过 200 字的一行
    """
    return type(error).__name__ + "：查询失败，请检查地域、权限及网络后重试"


def list_pools(client: AihcClient) -> list[dict]:
    """列出地域内 phase 为 running 的自运维与全托管资源池（DescribeResourcePools）。

    Args:
        client: 该地域的客户端

    Returns:
        资源池列表，元素含 region / id / name / type
    """
    pools = []
    for pool_type in POOL_TYPE_NAMES:
        for pool in client.list_all("DescribeResourcePools", "resourcePools", {"resourcePoolType": pool_type}):
            if pool.get("phase") == "running":
                pools.append({"region": client.region, "id": pool.get("resourcePoolId"),
                              "name": pool.get("resourcePoolId"), "type": pool_type})
    return pools


def overview_stats(client: AihcClient) -> dict[str, dict]:
    """取各资源池的节点资源统计（DescribeResourcePoolOverview 的 nodeResourceStatistic）。

    全托管池的 DescribeNodes 不返回余量，余量只能从这里按节点名取。

    Args:
        client: 该地域的客户端

    Returns:
        资源池 ID -> {节点名: 节点资源统计}
    """
    body = client.call("DescribeResourcePoolOverview")
    stats = {}
    for group in body.get("resourcePoolsStatisticWithType") or []:
        for pool in group.get("resourcePoolStatistics") or []:
            stats[pool.get("resourcePoolId")] = pool.get("nodeResourceStatistic") or {}
    return stats


def parse_node(node: dict, stat: dict | None, managed: bool) -> dict | None:
    """把 DescribeNodes 的一个节点转成统计用的条目，不是 GPU 节点时返回 None。

    Args:
        node: DescribeNodes 返回的节点
        stat: 总览里同名节点的统计，可为 None
        managed: 是否全托管池

    Returns:
        节点条目，含卡型、可用性、GPU / CPU / 内存的总量与余量
    """
    spec, status = node.get("nodeSpec") or {}, node.get("nodeStatus") or {}
    res = status.get("nodeResource") or {}
    capacity = res.get("capacity") or {}
    if not res.get("isAcclerator") and not to_num(capacity.get("gpuNum")):
        return None
    source = res if res.get("remaining") is not None else (stat or {})
    remaining = source.get("remaining")
    known = remaining is not None
    available = bool(known and status.get("statusPhase") in READY_PHASES and source.get("nodeHealth")
                     and not source.get("cordon"))
    free = remaining if available else {}
    return {
        "descriptor": res.get("accleratorDescriptor"),
        "card_type": (normalize_spec(res.get("accleratorDescriptor"))
                      or normalize_spec(res.get("acceleratorDescriptor"))
                      or normalize_spec(res.get("accleratorType"))
                      or normalize_spec(res.get("acceleratorType"))),
        "zone": spec.get("zone"),
        "phase": status.get("statusPhase"),
        "known": known,
        "available": available,
        "unqueued": managed and available and not status.get("resourceQueueId"),
        "gpu_cap": to_num(capacity.get("gpuNum")),
        "gpu_free": to_num(free.get("gpuNum")),
        "cpu_cap": to_num(capacity.get("cpuCores")),
        "cpu_free": to_num(free.get("cpuCores")),
        "mem_cap": to_num(capacity.get("memoryGi")),
        "mem_free": to_num(free.get("memoryGi")),
    }


def accelerator_counts(resource: dict | None) -> dict[str, float]:
    """解析队列资源字段里的 acceleratorCardList。

    Args:
        resource: 队列的 capability / remaining / allocated，可为 None

    Returns:
        descriptor -> 卡数
    """
    counts = {}
    for card in (resource or {}).get("acceleratorCardList") or []:
        desc = card.get("acceleratorDescription")
        counts[desc] = counts.get(desc, 0) + to_num(card.get("acceleratorCount"))
    return counts


def list_queues(client: AihcClient, pool_id: str, managed: bool) -> list[dict]:
    """列出资源池的顶层队列及其资源（DescribeQueues）。

    全托管池的物理队列资源挂在顶层，提交作业用它下面的 Elastic 子队列 ID，所以 id 取子队列（有的话）。

    Args:
        client: 该地域的客户端
        pool_id: 资源池 ID
        managed: 是否全托管池

    Returns:
        队列列表，元素含 id / name / type / opened 及 GPU（按 descriptor）/ CPU / 内存的总量与余量
    """
    result = []
    for queue in client.list_all("DescribeQueues", "queues", {"resourcePoolId": pool_id}):
        children = queue.get("children") or []
        queue_id = children[0].get("queueId") if managed and children else queue.get("queueId")
        cap, remaining = queue.get("capability") or {}, queue.get("remaining") or {}
        result.append({
            "id": queue_id,
            "name": queue_id,
            "type": queue.get("queueType"),
            "opened": bool(queue.get("opened")),
            "gpu_cap": accelerator_counts(cap),
            "gpu_free": accelerator_counts(remaining),
            "gpu_alloc": accelerator_counts(queue.get("allocated")),
            "cpu_cap": to_num(cap.get("cpuCores")),
            "cpu_free": to_num(remaining.get("cpuCores"), None),
            "mem_cap": to_num(cap.get("memoryGi")),
            "mem_free": to_num(remaining.get("memoryGi"), None),
        })
    return result


def scan_pool(client: AihcClient, pool: dict, stats: dict[str, dict]) -> dict:
    """扫描单个资源池的 GPU 节点与队列，异常不中断整体流程。

    Args:
        client: 资源池所在地域的客户端
        pool: list_pools 返回的条目
        stats: overview_stats 的结果

    Returns:
        资源池条目附加 nodes / queues / error 字段
    """
    managed = pool["type"] != "common"
    pool_stats = stats.get(pool["id"]) or {}
    try:
        nodes = []
        for node in client.list_all("DescribeNodes", "nodes", {"resourcePoolId": pool["id"]}):
            item = parse_node(node, pool_stats.get((node.get("nodeSpec") or {}).get("nodeName")), managed)
            if item:
                nodes.append(item)
        queues = list_queues(client, pool["id"], managed) if nodes else []
        return {**pool, "nodes": nodes, "queues": queues, "error": None}
    except AihcApiError as e:
        return {**pool, "nodes": [], "queues": [], "error": short_error(e)}


def card_match(card: str, *names: str | None) -> bool:
    """按接口规格精确匹配，不匹配商品描述字段。

    Args:
        card: 用户给的接口规格标识
        names: 接口返回的规格标识

    Returns:
        是否命中
    """
    spec = normalize_spec(card)
    return bool(spec) and any(spec == normalize_spec(name) for name in names if name)


def queue_gpu(queue: dict, descriptors: set[str]) -> tuple[float, float]:
    """计算队列在指定 descriptor 上的 GPU 余量与总量。

    Args:
        queue: list_queues 返回的条目
        descriptors: 命中卡型的 descriptor 集合

    Returns:
        (空闲卡, 总卡)
    """
    free = cap = 0
    for desc in descriptors:
        desc_alloc = queue["gpu_alloc"].get(desc, 0)
        if desc in queue["gpu_free"]:
            desc_free = queue["gpu_free"][desc]
            desc_cap = queue["gpu_cap"].get(desc, desc_free + desc_alloc)
        else:
            desc_cap = queue["gpu_cap"].get(desc, 0)
            desc_free = max(desc_cap - desc_alloc, 0)
        free += desc_free
        cap += desc_cap
    return free, cap


def sum_nodes(nodes: list[dict]) -> dict:
    """汇总节点的 GPU / CPU / 内存总量与余量。

    Args:
        nodes: 节点条目

    Returns:
        gpu_free / gpu_total / cpu_free / cpu_total / mem_free / mem_total
    """
    return {f"{k}_{t}": sum(n[f"{k}_{'free' if t == 'free' else 'cap'}"] for n in nodes)
            for k in ("gpu", "cpu", "mem") for t in ("free", "total")}


def extract_cpu_queues(pool: dict, threshold: float) -> list[dict]:
    """提取资源池内的纯 CPU 队列（无任何加速器卡），用于同池异构工作流配对。

    Args:
        pool: scan_pool 结果
        threshold: 大于 0 时只保留开放且有 CPU 余量的队列

    Returns:
        纯 CPU 队列列表，按空闲 CPU 降序排列
    """
    rows = []
    for queue in pool["queues"]:
        has_gpu = any(queue[k] for k in ("gpu_cap", "gpu_free", "gpu_alloc"))
        if has_gpu or not (queue["cpu_cap"] or queue["cpu_free"]):
            continue
        if threshold and (not queue["opened"] or (queue["cpu_free"] or 0) <= 0):
            continue
        rows.append({"queue_id": queue["id"], "queue_name": queue["id"], "queue_type": queue["type"],
                     "opened": queue["opened"], "cpu_free": queue["cpu_free"], "cpu_total": queue["cpu_cap"],
                     "mem_free": queue["mem_free"], "mem_total": queue["mem_cap"]})
    return sorted(rows, key=lambda q: -(q["cpu_free"] or 0))


def pool_entry(pool: dict, nodes: list[dict], threshold: float, include_cpu: bool = False) -> dict:
    """生成单个资源池在某卡型下的条目：资源池汇总、队列、可选同池 CPU 队列与未入队节点。

    Args:
        pool: scan_pool 结果
        nodes: 该池命中卡型的节点
        threshold: 队列至少要有几张空闲卡才列出（0 表示都列，含关闭的队列）
        include_cpu: 是否附带同资源池下的纯 CPU 队列

    Returns:
        资源池条目
    """
    descriptors = {n["descriptor"] for n in nodes}
    queues = []
    for queue in pool["queues"]:
        q_free, q_cap = queue_gpu(queue, descriptors)
        if not (q_cap or q_free) or (threshold and (q_free < threshold or not queue["opened"])):
            continue
        queues.append({"queue_id": queue["id"], "queue_name": queue["id"], "queue_type": queue["type"],
                       "opened": queue["opened"], "gpu_free": q_free, "gpu_total": q_cap,
                       "cpu_free": queue["cpu_free"], "cpu_total": queue["cpu_cap"],
                       "mem_free": queue["mem_free"], "mem_total": queue["mem_cap"]})
    unqueued = [n for n in nodes if n["unqueued"]]
    entry = {
        "region": pool["region"], "pool_type": POOL_TYPE_NAMES[pool["type"]], "pool_id": pool["id"],
        "pool_name": pool["id"], "zones": sorted({n["zone"] or "-" for n in nodes}),
        "nodes_available": sum(n["available"] for n in nodes), "nodes_total": len(nodes),
        "nodes_unknown": sum(not n["known"] for n in nodes),
        "max_node_free": max(n["gpu_free"] for n in nodes),
        **sum_nodes(nodes),
        "queues": sorted(queues, key=lambda q: -q["gpu_free"]),
        "unqueued": {"nodes": len(unqueued), "zones": sorted({n["zone"] or "-" for n in unqueued}),
                     **sum_nodes(unqueued)} if unqueued else None,
    }
    if include_cpu:
        entry["cpu_queues"] = extract_cpu_queues(pool, threshold)
    return entry


def build_result(regions: list[str], cards: list[str], results: list[dict], min_free: float,
                 errors: list[str], include_cpu: bool = False) -> dict:
    """把扫描结果整理成按卡型分组的结构，markdown 和 JSON 都从这里渲染。

    Args:
        regions: 地域列表
        cards: 卡型关键字
        results: scan_pool 结果
        min_free: 至少几张空闲卡才算命中（0 表示全部列出）
        errors: 地域级失败
        include_cpu: 是否附带同池纯 CPU 队列

    Returns:
        结果字典：cards（每卡型的 summary 与 pools）、matches（满足空闲卡要求的开放队列）、card_types、errors
    """
    order = {r: i for i, r in enumerate(regions)}
    out_cards, matches = [], []
    visible_specs = sorted({n["card_type"] for p in results for n in p["nodes"] if n["card_type"]})
    cards = list(dict.fromkeys(normalize_spec(c) for c in cards)) if cards else visible_specs
    for card in cards:
        summary = {r: {"pools": 0, "gpu_free": 0, "gpu_total": 0, "nodes_unknown": 0} for r in regions}
        pools = []
        for pool in results:
            nodes = [n for n in pool["nodes"] if card_match(card, n["card_type"])]
            if not nodes:
                continue
            entry = pool_entry(pool, nodes, min_free, include_cpu=include_cpu)
            stat = summary[pool["region"]]
            stat["pools"] += 1
            stat["gpu_free"] += entry["gpu_free"]
            stat["gpu_total"] += entry["gpu_total"]
            stat["nodes_unknown"] += entry["nodes_unknown"]
            if not min_free or entry["gpu_free"] >= min_free or entry["queues"]:
                pools.append(entry)
            for q in entry["queues"]:
                if q["opened"] and q["gpu_free"] >= max(min_free, 1):
                    matches.append({"card": card, "region": entry["region"], "pool_type": entry["pool_type"],
                                    "pool_id": entry["pool_id"], "pool_name": entry["pool_name"],
                                    "queue_id": q["queue_id"], "queue_name": q["queue_name"],
                                    "gpu_free": q["gpu_free"], "gpu_total": q["gpu_total"]})
        pools.sort(key=lambda p: (order[p["region"]], -p["gpu_free"]))
        out_cards.append({"card": card, "summary": summary, "pools": pools})
    card_types = []
    for region in regions:
        seen = sorted({n["card_type"] for p in results if p["region"] == region
                       for n in p["nodes"] if n["card_type"]})
        card_types += [{"region": region, "spec": spec} for spec in seen]
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "regions": regions, "cards": out_cards, "min_free": min_free,
        "pools_scanned": len(results),
        "matches": sorted(matches, key=lambda m: -m["gpu_free"]),
        "card_types": card_types,
        "errors": errors + [f"{p['region']} {p['id']}: {p['error']}" for p in results if p["error"]],
    }


def ratio(free: float | None, cap: float | None) -> str:
    """格式化为「余量/总量」。

    Args:
        free: 余量
        cap: 总量

    Returns:
        格式化字符串
    """
    return f"{fmt(free)}/{fmt(cap)}"


def md_table(header: list[str], rows: list[list]) -> list[str]:
    """生成 markdown 表格，转义单元格里的竖线。

    Args:
        header: 表头
        rows: 数据行

    Returns:
        markdown 行列表
    """
    return [md_row(header), md_row(["---"] * len(header))] + [md_row(r) for r in rows]


def md_row(cells: list) -> str:
    """拼一行 markdown 表格，转义单元格里的竖线。

    Args:
        cells: 单元格内容

    Returns:
        markdown 表格行
    """
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


CARD_TABLE_HEADER = ["地域", "类型", "资源池ID", "资源池名", "行", "队列ID", "队列名", "队列类型", "开放", "可用区",
                     "可用节点/总", "GPU余/总", "单节点最多空闲", "CPU核余/总", "内存Gi余/总"]


def pool_rows(entry: dict) -> list[list]:
    """一个资源池条目的表格行：资源池行、GPU队列行、可选同池CPU队列行、未入队节点行。

    Args:
        entry: pool_entry 结果

    Returns:
        表格行，列与 CARD_TABLE_HEADER 对应
    """
    head = [entry["region"], entry["pool_type"], entry["pool_id"], entry["pool_name"]]
    nodes = f"{entry['nodes_available']}/{entry['nodes_total']}"
    if entry["nodes_unknown"]:
        nodes += f"（{entry['nodes_unknown']} 台余量未知）"
    rows = [head + ["**资源池**", "-", "-", "-", "-", ",".join(entry["zones"]), nodes,
                    ratio(entry["gpu_free"], entry["gpu_total"]), fmt(entry["max_node_free"]),
                    ratio(entry["cpu_free"], entry["cpu_total"]), ratio(entry["mem_free"], entry["mem_total"])]]
    for q in entry["queues"]:
        rows.append(head + ["队列", q["queue_id"], q["queue_name"], q["queue_type"], "开" if q["opened"] else "关",
                            "-", "-", ratio(q["gpu_free"], q["gpu_total"]), "-",
                            ratio(q["cpu_free"], q["cpu_total"]), ratio(q["mem_free"], q["mem_total"])])
    for cq in entry.get("cpu_queues") or []:
        rows.append(head + ["CPU队列", cq["queue_id"], cq["queue_name"], cq["queue_type"],
                            "开" if cq["opened"] else "关", "-", "-", "0/0", "-",
                            ratio(cq["cpu_free"], cq["cpu_total"]), ratio(cq["mem_free"], cq["mem_total"])])
    un = entry["unqueued"]
    if un is not None:
        rows.append(head + ["未入队节点", "-", "-", "-", "-", ",".join(un["zones"]), str(un["nodes"]),
                            ratio(un["gpu_free"], un["gpu_total"]), "-",
                            ratio(un["cpu_free"], un["cpu_total"]), ratio(un["mem_free"], un["mem_total"])])
    return rows


def render_md(result: dict) -> str:
    """把 build_result 的结果渲染成 markdown 报告。

    Args:
        result: build_result 结果

    Returns:
        markdown 文本
    """
    regions, min_free = result["regions"], result["min_free"]
    scope = f"只列空闲卡不少于 {fmt(min_free)} 张的资源池与开放队列" if min_free else "含没有空闲卡的资源池与关闭的队列"
    lines = [
        "# GPU 资源池与队列报告", "",
        f"- 生成时间：{result['generated_at']}；地域：{', '.join(regions)}；扫描 running 资源池 {result['pools_scanned']} 个",
        f"- 范围：{scope}；资源量都是「余/总」，数据来自百舸公开 OpenAPI",
        "", "## 汇总（GPU 余/总）", "",
    ]
    summary_rows, sections, unknown = [], [], []
    for card in result["cards"]:
        cells = []
        for region in regions:
            s = card["summary"][region]
            cell = f"{ratio(s['gpu_free'], s['gpu_total'])}（{s['pools']} 池）" if s["pools"] else "-"
            if s["nodes_unknown"]:
                cell += f"，{s['nodes_unknown']} 台余量未知"
            cells.append(cell)
        summary_rows.append([card["card"]] + cells)
        sections += ["", f"## {card['card']}", ""]
        rows = [row for entry in card["pools"] for row in pool_rows(entry)]
        sections += md_table(CARD_TABLE_HEADER, rows) if rows else ["无匹配资源池"]
        unknown += [f"- {card['card']}：{p['region']} {p['pool_name']} 有 {p['nodes_unknown']} 台节点余量未知"
                    for p in card["pools"] if p["nodes_unknown"]]
    lines += md_table(["卡型"] + regions, summary_rows) + sections
    if min_free:
        lines += ["", f"## 空闲卡不少于 {fmt(min_free)} 张的开放队列", ""]
        lines += md_table(["卡型", "地域", "资源池名", "队列ID", "队列名", "GPU余/总"],
                          [[m["card"], m["region"], m["pool_name"], m["queue_id"], m["queue_name"],
                            ratio(m["gpu_free"], m["gpu_total"])] for m in result["matches"]]) \
            if result["matches"] else ["没有"]
    if unknown:
        lines += ["", "## 余量未知的节点", "",
                  "公开接口没给这些节点的余量（通常是创建中或未就绪），没有计入空闲，也没有估算。", ""] + unknown
    lines += ["", "## 各地域出现的 GPU 卡型", ""]
    lines += md_table(["地域", "接口规格标识"],
                      [[t["region"], t["spec"]] for t in result["card_types"]])
    if result["errors"]:
        lines += ["", "## 扫描失败", ""] + [f"- {e}" for e in result["errors"]]
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。

    Returns:
        ArgumentParser 实例
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", default="bj", help="地域，逗号分隔，如 bj,su（也认 suzhou / 苏州）")
    parser.add_argument("--card", default="", help="接口规格标识，逗号分隔，如 rtx_rpbzzz6_96g_cgpu；"
                                                   "可带 baidu.com/ 前缀；省略时列出所有可见规格")
    parser.add_argument("--min-free", type=float, default=0, help="只列空闲卡不少于这个数的资源池与开放队列")
    parser.add_argument("--free-only", action="store_true", help="只列有空闲卡的资源池与开放队列（同 --min-free 1）")
    parser.add_argument("--include-cpu-queues", action="store_true",
                        help="附带列出命中资源池内的纯 CPU 队列，便于工作流同池配对")
    parser.add_argument("--aksk", help="~/.aihc/aksk.yaml 格式的凭证文件；不传时依次用 BCE_AK/BCE_SK、AIHC_AK/AIHC_SK")
    parser.add_argument("--account", help="凭证文件里的顶层账号 key（文件里只有一个账号时可不传）")
    parser.add_argument("--format", choices=("md", "json"), default="md", help="输出格式")
    parser.add_argument("--output", help="输出文件路径，不传则打印到标准输出")
    return parser


def main() -> int:
    """命令行入口：扫描资源池并输出报告。

    Returns:
        退出码：0 正常；1 所有地域都没能列出资源池

    Raises:
        SystemExit: 地域写法不对或找不到凭证
    """
    parser = build_parser()
    args = parser.parse_args()
    cards = [normalize_spec(c) for c in args.card.split(",")] if args.card else []
    if any(not c for c in cards):
        parser.error("--card 只接受接口规格标识，请先省略该参数查询可见规格")
    try:
        regions = list(dict.fromkeys(normalize_region(r) for r in args.region.split(",") if r.strip()))
        ak, sk = load_aksk(args.aksk, args.account)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    min_free = max(args.min_free, 1 if args.free_only else 0)

    pools, stats, errors = [], {}, []
    clients = {r: AihcClient(r, ak, sk) for r in regions}
    for region, client in clients.items():
        try:
            pools.extend(list_pools(client))
        except AihcApiError as e:
            errors.append(f"{region}: 列资源池失败 {short_error(e)}")
            continue
        try:
            stats[region] = overview_stats(client)
        except AihcApiError as e:
            stats[region] = {}
            errors.append(f"{region}: 取资源池总览失败，全托管池节点余量未知 {short_error(e)}")
    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        results = list(executor.map(lambda p: scan_pool(clients[p["region"]], p, stats[p["region"]]), pools))

    result = build_result(regions, cards, results, min_free, errors, include_cpu=args.include_cpu_queues)
    text = json.dumps(result, ensure_ascii=False, indent=1) + "\n" if args.format == "json" else render_md(result)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"报告已写入 {os.path.abspath(args.output)}")
    else:
        print(text, end="")
    return 1 if errors and not pools else 0


if __name__ == "__main__":
    sys.exit(main())
