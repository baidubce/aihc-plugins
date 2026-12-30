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

"""AIHC 工作流只读原文查询：对 Describe* 发起签名 GET，向 stdout 输出完整响应 JSON。默认北京地域，其他地域用 --region 指定。

用法示例（默认 HTTPS；经确认改用明文 HTTP 时同时给出 --scheme http --allow-plaintext-http）：
  python3 describe_raw.py DescribePipeline --param pipelineId=<模板ID> \
    --decode > template_raw.json
  python3 describe_raw.py DescribePipelineRun --param runId=<运行ID> --region su \
    --decode > run_raw.json
凭据只从环境变量 AIHC_AK、AIHC_SK 读取。本脚本仅写 stdout（无 --output 参数），输出为上游原始 JSON（不含 scheme 字段）。
--decode 会把 manifest / originalManifest 做一次 Base64 解码，并把 inputParameters 与节点 inputs / outputs
的 JSON 字符串解析一次；解码一次后仍像 Base64 时写入 _decodeNotes（启发式判断）。
"""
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
from datetime import datetime, timezone
from urllib.parse import quote

REGIONS = ("bj", "gz", "su", "bd", "yq", "cd", "hkg", "fwh")
HOST_TEMPLATE = "aihc.{region}.baidubce.com"
MAX_RESPONSE = 32 * 1024 * 1024
PAGING = ("pageNumber", "pageSize")
ACTIONS = {
    "DescribePipelines": PAGING + ("keyword", "pipelineId", "name", "pipelineType", "resourcePoolId"),
    "DescribePipeline": ("pipelineId",),
    "DescribePipelineRuns": PAGING + ("pipelineId", "status", "startTime", "endTime"),
    "DescribePipelineRun": ("runId",),
    "DescribePipelineRunNodes": ("runId",),
}
REQUIRED = {
    "DescribePipeline": ("pipelineId",),
    "DescribePipelineRuns": ("pipelineId",),
    "DescribePipelineRun": ("runId",),
    "DescribePipelineRunNodes": ("runId",),
}
BASE64_FIELDS = ("manifest", "originalManifest")
JSON_FIELDS = ("inputParameters", "inputs", "outputs")
OK_CODES = (None, 0, "0", 200, "200", "Success", "success")


class ApiError(Exception):
    """只携带可公开的请求定位信息。"""


def parse_args():
    """解析命令行参数。

    Returns:
        argparse.Namespace: 操作名、query 参数、地域、协议与解码选项。
    """
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=sorted(ACTIONS), help="只读操作名")
    parser.add_argument("--param", action="append", default=[], metavar="KEY=VALUE",
                        help="query 参数，可重复给出")
    parser.add_argument("--region", choices=REGIONS, default="bj",
                        help="地域缩写，默认 bj（北京）")
    parser.add_argument("--scheme", choices=("https", "http"), default="https",
                        help="传输协议，默认 HTTPS，不自动降级")
    parser.add_argument("--allow-plaintext-http", action="store_true",
                        help="已获准使用明文 HTTP；只有 --scheme http 时需要")
    parser.add_argument("--decode", action="store_true",
                        help="Base64 字段解码一次，JSON 字符串字段解析一次")
    return parser.parse_args()


def build_query(action, params):
    """校验参数并生成规范化查询串。

    Args:
        action: 只读操作名。
        params: KEY=VALUE 形式的参数列表。

    Returns:
        str: 按键排序、百分号编码后的查询串（含 action）。

    Raises:
        ValueError: 参数不属于该操作、为空、重复或缺少必填项。
    """
    allowed = ACTIONS[action]
    query = {}
    for item in params:
        key, sep, value = item.partition("=")
        if not sep or key not in allowed:
            raise ValueError(f"参数不属于 {action}：{key or item}")
        if not value.strip():
            raise ValueError(f"查询值为空：{key}")
        if key in query:
            raise ValueError(f"参数重复：{key}")
        if key in PAGING and (not value.isdigit() or int(value) < 1):
            raise ValueError(f"{key} 须为从 1 开始的整数")
        query[key] = value
    missing = [key for key in REQUIRED.get(action, ()) if key not in query]
    if missing:
        raise ValueError("缺少必填参数：" + ", ".join(missing))
    query["action"] = action
    return "&".join(sorted(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in query.items()))


def signature(ak, sk, method, query, timestamp, expire, host):
    """使用 BCE auth-v1 签署固定根路径、query、host 和 UTC 时间。

    Args:
        ak: 访问标识。
        sk: 签名密钥。
        method: HTTP 方法。
        query: 规范化查询串。
        timestamp: x-bce-date 的值。
        expire: 签名有效秒数。
        host: 接口域名。

    Returns:
        str: Authorization 头。
    """
    prefix = f"bce-auth-v1/{ak}/{timestamp}/{expire}"
    signing_key = hmac.new(sk.encode(), prefix.encode(), hashlib.sha256).hexdigest().encode()
    canonical = f"{method}\n/\n{query}\nhost:{host}\nx-bce-date:{quote(timestamp, safe='')}"
    digest = hmac.new(signing_key, canonical.encode(), hashlib.sha256).hexdigest()
    return f"{prefix}/host;x-bce-date/{digest}"


def safe_token(value):
    """只放行形如请求 ID、错误码的短标识。

    Args:
        value: 上游请求 ID 或错误码。

    Returns:
        str: 合法标识，否则为 unknown。
    """
    text = str(value or "")
    return text if re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", text) else "unknown"


def fetch(query, scheme, allow_plaintext_http, region="bj"):
    """向指定地域的工作流入口发送一次签名 GET。

    Args:
        query: 规范化查询串。
        scheme: https 或 http。
        allow_plaintext_http: 是否已获准使用明文 HTTP。
        region: 地域缩写，默认 bj。

    Returns:
        dict: 响应 JSON 对象。

    Raises:
        ValueError: 协议许可或凭据缺失。
        ApiError: 上游返回错误或响应无效。
        OSError: 传输失败。
    """
    if scheme == "http" and not allow_plaintext_http:
        raise ValueError("HTTP 会明文传输签名；获授权后须同时给 --allow-plaintext-http")
    ak, sk = os.getenv("AIHC_AK"), os.getenv("AIHC_SK")
    if not ak or not sk:
        raise ValueError("请从受信密钥管理器成对注入 AIHC_AK、AIHC_SK")
    if region not in REGIONS:
        raise ValueError(f"未知地域 {region}，可选：{', '.join(REGIONS)}")
    host = HOST_TEMPLATE.format(region=region)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    expire = 60 if scheme == "http" else 1800
    headers = {"Host": host, "Version": "v2", "x-bce-date": timestamp,
               "Authorization": signature(ak, sk, "GET", query, timestamp, expire, host)}
    connection_type = http.client.HTTPConnection if scheme == "http" else http.client.HTTPSConnection
    conn = connection_type(host, timeout=30)
    try:
        conn.request("GET", "/?" + query, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE + 1)
        status = response.status
        header_id = response.getheader("x-bce-request-id")
    finally:
        conn.close()
    if len(raw) > MAX_RESPONSE:
        raise ApiError(f"HTTP {status} 响应超过 32 MiB，列表请降低每页条数 requestId={safe_token(header_id)}")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ApiError(f"HTTP {status} 响应不是 JSON requestId={safe_token(header_id)}") from None
    if not isinstance(body, dict):
        raise ApiError(f"HTTP {status} 顶层需要对象 requestId={safe_token(header_id)}")
    request_id = safe_token(body.get("requestId") or header_id)
    if not 200 <= status < 300 or body.get("code") not in OK_CODES:
        raise ApiError(f"HTTP {status} code={safe_token(body.get('code'))} requestId={request_id}")
    return body


def looks_base64(text):
    """启发式判断文本是否仍是一段 Base64。

    Args:
        text: 解码一次后的文本。

    Returns:
        bool: 仍像 Base64 时为 True。
    """
    compact = "".join(text.split())
    if not compact or len(compact) % 4 or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact):
        return False
    try:
        base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return False
    return True


def decode_fields(node, notes, path="$"):
    """递归解码 Base64 字段、解析 JSON 字符串字段。

    Args:
        node: 响应中的任意节点。
        notes: 收集解码提示的列表。
        path: 当前节点路径，用于提示定位。

    Returns:
        object: 解码后的节点副本。
    """
    if isinstance(node, list):
        return [decode_fields(item, notes, f"{path}[{index}]") for index, item in enumerate(node)]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        where = f"{path}.{key}"
        if key in BASE64_FIELDS and isinstance(value, str) and value:
            try:
                text = base64.b64decode(value, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeError, ValueError):
                notes.append(f"{where}：不是合法 Base64，保留原值")
                result[key] = value
                continue
            if looks_base64(text):
                notes.append(
                    f"{where}：解码一次后仍是 Base64，说明提交时用了 Base64，模板不可用，"
                    "需要用 YAML 原文重新提交或重建"
                )
            result[key] = text
        elif key in JSON_FIELDS and isinstance(value, str) and value:
            try:
                result[key] = json.loads(value)
            except ValueError:
                notes.append(f"{where}：不是合法 JSON 字符串，保留原值")
                result[key] = value
        else:
            result[key] = decode_fields(value, notes, where)
    return result


def main():
    """执行只读查询并输出响应。

    Returns:
        int: 成功为 0。
    """
    args = parse_args()
    query = build_query(args.action, args.param)
    body = fetch(query, args.scheme, args.allow_plaintext_http, args.region)
    if args.decode:
        notes = []
        body = decode_fields(body, notes)
        if notes:
            body["_decodeNotes"] = notes
    print(json.dumps(body, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as err:
        sys.exit(str(err))
    except (OSError, http.client.HTTPException) as err:
        sys.exit(f"传输错误 ({type(err).__name__})")
    except ValueError as err:
        sys.exit(str(err))
