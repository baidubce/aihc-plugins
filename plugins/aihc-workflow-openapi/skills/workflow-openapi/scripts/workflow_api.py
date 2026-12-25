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

"""AIHC 工作流 OpenAPI。默认北京地域，其他地域用 --region 指定；用 --help 或 ACTION --help 查看该操作的入参。"""
import argparse
import base64
import binascii
import hashlib
import hmac
import http.client
import json
import os
import re
import sys
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

REGIONS = ("bj", "gz", "su", "bd", "yq", "cd", "hkg", "fwh")
HOST_TEMPLATE = "aihc.{region}.baidubce.com"
MAX_RESPONSE = 32 * 1024 * 1024
PreparedRequest = namedtuple("PreparedRequest", "method query data body")
PAGING = ("pageNumber", "pageSize")
TEMPLATE = ("name", "manifest", "description", "pipelineType", "cronExpression", "disabled",
            "resourcePoolId", "concurrencyPolicy")
# (query 参数, 必传 query 参数, JSON body 字段, 必传 body 字段)
ACTIONS = {
    "DescribePipelines": (PAGING + ("keyword", "pipelineId", "name", "pipelineType", "resourcePoolId"), (), (), ()),
    "DescribePipeline": (("pipelineId",), ("pipelineId",), (), ()),
    "DescribePipelineRuns": (PAGING + ("pipelineId", "status", "startTime", "endTime"), ("pipelineId",), (), ()),
    "DescribePipelineRun": (("runId",), ("runId",), (), ()),
    "DescribePipelineRunNodes": (("runId",), ("runId",), (), ()),
    "CreatePipeline": ((), (), TEMPLATE, ("name", "manifest")),
    "UpdatePipeline": (("pipelineId",), ("pipelineId",), TEMPLATE, ()),
    "CreatePipelineRun": ((), (), ("pipelineId", "isCronRunOnce"), ("pipelineId",)),
    "StopPipelineRun": (("runId",), ("runId",), ("terminate", "message"), ()),
    "RetryPipelineRun": (("runId",), ("runId",), ("mode",), ()),
    "DeletePipelineRun": (("runId",), ("runId",), (), ()),
}
CHOICES = {"pipelineType": ("normal", "cron"), "disabled": ("true", "false"),
           "mode": ("full", "breakpoint"), "concurrencyPolicy": ("Allow", "Forbid", "Replace")}
TEMPLATE_FIELDS = ("pipelineId", "name", "status", "pipelineType", "disabled", "version", "region",
                   "resourcePoolId", "concurrencyPolicy", "createdAt", "updatedAt")
RUN_FIELDS = ("runId", "pipelineId", "status", "runType", "argoPhase", "retryable",
              "createdAt", "startedAt", "finishedAt")
NODE_FIELDS = ("nodeId", "name", "nodeType", "status", "jobId", "jobType", "queueId",
               "resourcePoolId", "startedAt", "finishedAt")


class ApiError(ValueError):
    """只携带可公开的请求定位信息。"""


def flag_name(name):
    """将接口字段转换为命令行 flag。

    Args:
        name: 驼峰字段名。

    Returns:
        str: 带双横线的参数名。
    """
    return "--" + re.sub("[A-Z]", lambda m: "-" + m.group().lower(), name)


def parse_args():
    """创建每个 action 独立的入参列表并解析命令行。

    Returns:
        argparse.Namespace: 已选择的操作和字段。

    Raises:
        SystemExit: 参数缺失或不合法。
    """
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, (query, required, fields, required_fields) in ACTIONS.items():
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument("--region", choices=REGIONS, default="bj",
                             help="地域缩写，默认 bj（北京）；工作流、资源池和队列都要在同一地域")
        command.add_argument("--scheme", choices=("https", "http"), default="https",
                             help="传输协议，默认 HTTPS，不自动降级")
        command.add_argument("--allow-plaintext-http", action="store_true",
                             help="已获准使用明文 HTTP；只有 --scheme http 时需要")
        for key in query:
            command.add_argument(flag_name(key), dest=key, type=int if key in PAGING else str,
                                 required=key in required, choices=CHOICES.get(key))
        if fields:
            command.add_argument("--body", type=Path, required=bool(required_fields) or action == "UpdatePipeline",
                                 help="UTF-8 JSON 文件，允许的字段为 " + ", ".join(fields))
        if action in ("CreatePipeline", "UpdatePipeline"):
            command.add_argument("--manifest-input-format", choices=("base64", "yaml"), default="base64",
                                 help="输入 JSON 的 manifest 格式；默认 base64，解码后向接口发送原文")
        if not action.startswith("Describe"):
            command.add_argument("--confirm", help="核对目标、操作和请求内容并获授权后传入预览指纹")
    return parser.parse_args()


def validate_body(action, body):
    """检查请求体的键、字段类型、枚举及必填条件。

    Args:
        action: 固定 action 名。
        body: 待发送的 JSON 对象。

    Raises:
        ValueError: 字段、编码或枚举不合法。
    """
    _, _, allowed, required = ACTIONS[action]
    if not isinstance(body, dict) or set(body) - set(allowed) or set(required) - set(body):
        raise ValueError("请求体字段与 action 不匹配，请核对帮助和接口表")
    for key, value in body.items():
        expected = bool if key in ("terminate", "isCronRunOnce") else str
        if type(value) is not expected or (key in CHOICES and value not in CHOICES[key]):
            raise ValueError(f"字段类型或枚举错误：{key}")
        if key in ("pipelineId", "resourcePoolId") and not value.strip():
            raise ValueError(f"字段为空：{key}")
    if "name" in body and not 1 <= len(body["name"].strip()) <= 255:
        raise ValueError("name 须为 1 至 255 个字符")
    if action == "UpdatePipeline" and not body:
        raise ValueError("更新需要至少一个字段")
    if "manifest" in body and not body["manifest"].strip():
        raise ValueError("manifest 为空")
    if action == "CreatePipeline" and body.get("pipelineType") == "cron" and "cronExpression" not in body:
        raise ValueError("cron 模板需要 cronExpression")
    if "cronExpression" in body and len(body["cronExpression"].split()) != 5:
        raise ValueError("cronExpression 采用五段表达式")


def unique_object(pairs):
    """拒绝含重复键的 JSON，避免预览与实际值不一致。

    Args:
        pairs: 解析 JSON 得到的键值对。

    Returns:
        dict: 唯一键构成的对象。

    Raises:
        ValueError: 存在重复键。
    """
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段")
    return obj


def manifest_text(value, input_format):
    """将 CLI 输入转换成接口需要的原文，不声称已解析 YAML。

    Args:
        value: 输入 JSON 中的 manifest 字符串。
        input_format: base64 或 yaml。

    Returns:
        str: 非空 UTF-8 模板原文。

    Raises:
        ValueError: 格式未知、输入类型不对、编码不合法或原文为空。
    """
    if not isinstance(value, str) or input_format not in ("base64", "yaml"):
        raise ValueError("manifest 输入需要字符串和 base64 或 yaml 格式")
    if input_format == "base64":
        try:
            value = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeError, ValueError) as exc:
            raise ValueError("manifest 需要是原始 UTF-8 模板的合法 Base64") from exc
    if not value.strip():
        raise ValueError("manifest 原文为空")
    return value


def prepare(args):
    """将已解析参数转为编码后的固定 action 请求，尚未读取凭据。

    Args:
        args: parse_args 返回的参数。

    Returns:
        PreparedRequest: 方法、查询串、发送字节及对应的请求体。

    Raises:
        ValueError: 入参、正文编码或分页值有误。
        OSError: 不能打开请求体文件。
    """
    action = args.action
    query = {key: getattr(args, key) for key in ACTIONS[action][0] if getattr(args, key) is not None}
    for key, value in query.items():
        if key in PAGING and value < 1:
            raise ValueError(f"{key} 从 1 开始")
        if isinstance(value, str) and not value.strip():
            raise ValueError(f"查询值为空：{key}")
    body_path = getattr(args, "body", None)
    body = json.loads(body_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object) if body_path else {}
    validate_body(action, body)
    if "manifest" in body:
        body["manifest"] = manifest_text(body["manifest"], getattr(args, "manifest_input_format", "base64"))
    query["action"] = action
    canonical = "&".join(sorted(f"{quote(k, safe='')}={quote(str(v), safe='')}" for k, v in query.items()))
    data = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode() if body_path else None
    method = "GET" if action.startswith("Describe") else "POST"
    return PreparedRequest(method, canonical, data, body)


def validate_transport(scheme, allow_plaintext_http=False):
    """要求明文 HTTP 的显式选择和使用许可，不做自动降级。

    Args:
        scheme: https 或 http。
        allow_plaintext_http: 操作人已明确允许本次明文 HTTP。

    Raises:
        ValueError: 协议未知或明文 HTTP 缺少许可。
    """
    if scheme not in ("https", "http"):
        raise ValueError("只允许 https 或 http")
    if scheme == "http" and not allow_plaintext_http:
        raise ValueError("HTTP 会明文传输签名；获授权后须同时给 --allow-plaintext-http")


def host_of(region):
    """按地域拼出工作流接口域名。

    Args:
        region: 地域缩写。

    Returns:
        str: 接口域名。

    Raises:
        ValueError: 地域不在已知列表中。
    """
    if region not in REGIONS:
        raise ValueError(f"未知地域 {region}，可选：{', '.join(REGIONS)}")
    return HOST_TEMPLATE.format(region=region)


def signature(ak, sk, method, query, timestamp, expire=1800, host=None):
    """使用 BCE auth-v1 签署固定根路径、query、host 和 UTC 时间。

    Args:
        ak: 访问标识。
        sk: 签名密钥。
        method: GET 或 POST。
        query: 已规范编码的查询串。
        timestamp: UTC 时间头的值。
        expire: 签名有效秒数；明文 HTTP 使用 60 秒。
        host: 接口域名，缺省为北京。

    Returns:
        str: Authorization 头。
    """
    host = host or host_of("bj")
    prefix = f"bce-auth-v1/{ak}/{timestamp}/{expire}"
    signing_key = hmac.new(sk.encode(), prefix.encode(), hashlib.sha256).hexdigest().encode()
    canonical = f"{method}\n/\n{query}\nhost:{host}\nx-bce-date:{quote(timestamp, safe='')}"
    digest = hmac.new(signing_key, canonical.encode(), hashlib.sha256).hexdigest()
    return f"{prefix}/host;x-bce-date/{digest}"


def safe_token(value):
    """仅用于 requestId、业务错误类别。其他错误内容不进日志。

    Args:
        value: 上游请求标识或业务错误码。

    Returns:
        str: 可记录的标识，非法值为 unknown。
    """
    text = str(value or "")
    return text if re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", text) else "unknown"


def call(method, query, data, scheme="https", allow_plaintext_http=False, region="bj"):
    """向指定地域的工作流入口单次发送，不跟随重定向，响应只在内存处理。

    Args:
        method: HTTP 方法。
        query: 已编码查询串。
        data: 请求体字节或 None。
        scheme: 传输协议，默认 https。
        allow_plaintext_http: 操作人已明确允许本次明文 HTTP。
        region: 地域缩写，默认 bj。

    Returns:
        tuple: HTTP 状态、请求 ID 和响应对象。

    Raises:
        ValueError: 凭据不完整。
        ApiError: 上游返回异常或响应无效。
        OSError: 传输失败。
    """
    validate_transport(scheme, allow_plaintext_http)
    host = host_of(region)
    ak, sk = os.getenv("AIHC_AK"), os.getenv("AIHC_SK")
    if not ak or not sk:
        raise ValueError("请从受信密钥管理器成对注入 AIHC_AK、AIHC_SK")
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expiry = 60 if scheme == "http" else 1800
    headers = {"Host": host, "Version": "v2", "x-bce-date": timestamp,
               "Authorization": signature(ak, sk, method, query, timestamp, expire=expiry, host=host)}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    connection_type = http.client.HTTPConnection if scheme == "http" else http.client.HTTPSConnection
    conn = connection_type(host, timeout=30)
    try:
        conn.request(method, "/?" + query, body=data, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        status = response.status
        request_id = safe_token(response.getheader("x-bce-request-id"))
    finally:
        conn.close()
    if len(raw) > MAX_RESPONSE:
        raise ApiError(f"HTTP {status} 响应超过 32 MiB，列表请降低每页条数。requestId={request_id}")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ApiError(f"HTTP {status} 响应不是 JSON 对象，requestId={request_id}") from exc
    if not isinstance(body, dict):
        raise ApiError(f"HTTP {status} 顶层需要对象，requestId={request_id}")
    request_id = safe_token(body.get("requestId") or request_id)
    if not 200 <= status < 300 or body.get("code") not in (None, 0, "0", 200, "200", "Success", "success"):
        raise ApiError(f"HTTP {status} code={safe_token(body.get('code'))} requestId={request_id}")
    if request_id == "unknown":
        raise ApiError(f"HTTP {status} 缺有效 requestId")
    return status, request_id, body


def select(row, fields):
    """只保留面向使用者的标识、状态、时间和标量。

    Args:
        row: 源记录。
        fields: 可展示的字段。

    Returns:
        dict: 投影后的记录。
    """
    return {key: row[key] for key in fields if key in row and isinstance(row[key], (str, bool, int))}


def require_id(row, field, expected=None):
    """校验对象标识存在，查询对象与响应一致。

    Args:
        row: 响应记录。
        field: 标识字段。
        expected: 非空时须等于返回值。

    Raises:
        ApiError: 标识缺失或不匹配。
    """
    value = row.get(field)
    if not isinstance(value, str) or not value.strip() or (expected is not None and value != expected):
        raise ApiError(f"响应中的 {field} 缺失或与请求对象不一致")


def project(args, submitted, result):
    """按 action 校验业务响应形状和对象关联，过滤自由文本与运行载荷。

    Args:
        args: 已解析的操作和查询参数。
        submitted: 已发送的正文。
        result: 响应对象。

    Returns:
        dict: 可展示的操作结果。

    Raises:
        ApiError: 响应形状、页码或目标错误。
    """
    action = args.action
    if action in ("DescribePipelineRuns", "DescribePipelines"):
        listing = action == "DescribePipelines"
        rows = result.get("items")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ApiError("期望 items 为对象列表")
        for key in ("pageNumber", "pageSize", "total"):
            if type(result.get(key)) is not int or result[key] < (0 if key == "total" else 1):
                raise ApiError(f"分页字段不合法：{key}")
        if result["pageNumber"] != (args.pageNumber or 1):
            raise ApiError("返回页码与请求不匹配")
        if args.pageSize is not None and result["pageSize"] != args.pageSize:
            raise ApiError("返回的每页条数与请求不匹配")
        for row in rows:
            require_id(row, "pipelineId", None if listing else args.pipelineId)
            if not listing:
                require_id(row, "runId")
        return {**select(result, PAGING + ("total",)),
                "items": [select(row, TEMPLATE_FIELDS if listing else RUN_FIELDS) for row in rows]}
    if action in ("CreatePipeline", "DescribePipeline", "UpdatePipeline"):
        require_id(result, "pipelineId", getattr(args, "pipelineId", None))
        return select(result, TEMPLATE_FIELDS)
    expected = getattr(args, "runId", None)
    if action == "RetryPipelineRun" and submitted.get("mode", "full") == "full":
        if result.get("runId") == expected:
            raise ApiError("全量重试未返回新的 runId，请先查运行列表核对")
        expected = None
    require_id(result, "runId", expected)
    if action == "CreatePipelineRun" and "pipelineId" in result:
        require_id(result, "pipelineId", submitted["pipelineId"])
    if action == "DescribePipelineRunNodes":
        rows = result.get("nodes")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ApiError("期望 nodes 为对象列表")
        for row in rows:
            require_id(row, "nodeId")
        return {"runId": expected, "nodes": [select(row, NODE_FIELDS) for row in rows]}
    if action == "DescribePipelineRun":
        require_id(result, "pipelineId")
        require_id(result, "status")
    projected = select(result, RUN_FIELDS)
    if action == "DescribePipelineRun":
        projected["hasFailureEvents"] = bool(result.get("failureEvents"))
    return projected


def main():
    """请求预览或执行。写操作的授权指纹绑定实际传输内容。

    Returns:
        int: 成功为 0，预览为 2。

    Raises:
        ApiError: 接口调用或响应校验失败。
        ValueError: 参数不合法。
        OSError: 文件或网络操作失败。
    """
    args = parse_args()
    validate_transport(args.scheme, args.allow_plaintext_http)
    method, query, data, submitted = prepare(args)
    if method == "POST":
        data_hash = hashlib.sha256(data or b"").hexdigest()
        preview = f"{method}\n{args.scheme}\n{host_of(args.region)}\n{query}\n{data_hash}"
        fingerprint = hashlib.sha256(preview.encode()).hexdigest()
        if getattr(args, "confirm", None) != fingerprint:
            target = getattr(args, "runId", None) or getattr(args, "pipelineId", None)
            target = target or submitted.get("pipelineId") or submitted.get("name")
            print(json.dumps({"preview": True, "action": args.action, "region": args.region, "scheme": args.scheme,
                              "target": target, "bodyFields": sorted(submitted), "fingerprint": fingerprint},
                             ensure_ascii=False))
            return 2
    status, request_id, result = call(method, query, data, scheme=args.scheme,
                                    allow_plaintext_http=args.allow_plaintext_http, region=args.region)
    try:
        view = project(args, submitted, result)
    except ApiError as exc:
        raise ApiError(f"{exc}，HTTP {status} requestId={request_id}") from exc
    print(json.dumps({"action": args.action, "region": args.region, "scheme": args.scheme, "httpStatus": status,
                      "requestId": request_id, **view}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as err:
        sys.exit(str(err))
    except (OSError, http.client.HTTPException) as err:
        sys.exit(f"文件或传输错误 ({type(err).__name__})，写操作请先查询实际状态")
    except ValueError as err:
        sys.exit(str(err))
