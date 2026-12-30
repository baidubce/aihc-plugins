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

"""AIHC OpenAPI 本地直调客户端（bce-auth-v1 签名，HTTPS，仅依赖 Python 标准库）。

凭证依次从环境变量读取：BCE_AK / BCE_SK、AIHC_AK / AIHC_SK、BCE_ACCESS_KEY / BCE_SECRET_KEY；
环境变量均未设置时，读取 $AIHC_DEVBOX_ENV（默认 ~/.aihc-devbox/aksk.env，权限须为 0600）。
输出中的 32 位十六进制账号标识自动脱敏。
"""
import argparse
import datetime
import hashlib
import hmac
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HOSTS = {r: f"aihc.{r}.baidubce.com" for r in ("bj", "bd", "gz", "su", "yq", "cd", "hkg", "fwh")}
ID32 = re.compile(r"\b([0-9a-f]{4})[0-9a-f]{28}\b")
# 分布式训练任务接口要求 X-API-Version: v2，缺少时网关返回 HTML 404（路由未命中）。
TRAINING_JOB_ACTIONS = frozenset({
    "CreateJob", "DescribeJobs", "DescribeJob", "DeleteJob", "ModifyJob", "StopJob", "BatchStopJobs",
    "DescribeJobEvents", "DescribeJobLogs", "DescribePodEvents", "DescribeJobMetrics", "DescribeJobNodes",
    "DescribeJobWebterminal",
})
ENV_KEY_PAIRS = (
    ("BCE_AK", "BCE_SK"),
    ("AIHC_AK", "AIHC_SK"),
    ("BCE_ACCESS_KEY", "BCE_SECRET_KEY"),
)


def _q(value: str, safe: str = "-_.~") -> str:
    """按 BCE 签名规范执行 URI 编码。

    Args:
        value: 待编码字符串
        safe: 不编码的保留字符集合

    Returns:
        URI 编码后的字符串
    """
    return urllib.parse.quote(str(value), safe=safe)


def _load_env_file() -> None:
    """从权限为 0600 的本地 env 文件补充加载 AK/SK 到当前进程环境变量。

    Raises:
        SystemExit: 文件权限宽于 0600 时终止运行
    """
    path = os.path.expanduser(os.getenv("AIHC_DEVBOX_ENV", "~/.aihc-devbox/aksk.env"))
    if not os.path.exists(path):
        return
    if os.stat(path).st_mode & 0o077:
        sys.exit(f"{path} must be chmod 600")
    allowed = {k for pair in ENV_KEY_PAIRS for k in pair}
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=['\"]?([^'\"\n]*)", line)
            if m and m.group(1) in allowed:
                os.environ.setdefault(m.group(1), m.group(2).strip())


def creds() -> tuple[str, str]:
    """获取当前可用的百度智能云 AK/SK 凭证对。

    Returns:
        (ak, sk) 元组

    Raises:
        SystemExit: 未找到完整 AK/SK 时退出并提示配置方式
    """
    for ak_key, sk_key in ENV_KEY_PAIRS:
        if os.getenv(ak_key) and os.getenv(sk_key):
            return os.environ[ak_key], os.environ[sk_key]
    _load_env_file()
    for ak_key, sk_key in ENV_KEY_PAIRS:
        if os.getenv(ak_key) and os.getenv(sk_key):
            return os.environ[ak_key], os.environ[sk_key]
    sys.exit("missing AK/SK: export BCE_AK/BCE_SK or AIHC_AK/AIHC_SK, or write ~/.aihc-devbox/aksk.env (0600)")


def redact(text: str) -> str:
    """将文本中的 32 位十六进制标识打码处理。

    Args:
        text: 原始输出文本

    Returns:
        脱敏后的文本
    """
    return ID32.sub(r"\1…<id32>", text)


def bce(method: str, host: str, path: str = "/", params: dict | None = None,
        body: object | None = None, extra_headers: dict | None = None, timeout: int = 60) -> tuple[int, object]:
    """发起通用 BCE v1 签名 HTTPS 请求。

    Args:
        method: HTTP 方法，如 GET 或 POST
        host: 目标服务域名
        path: 请求路径
        params: URL 查询参数字典
        body: JSON 请求体对象，无请求体时为 None
        extra_headers: 附加请求头字典
        timeout: 超时秒数

    Returns:
        (HTTP 状态码, 解析后的 JSON 对象或原始文本)
    """
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    code, raw, _ = bce_raw(method, host, path, params, data, extra_headers, timeout)
    text = raw.decode("utf-8", errors="replace")
    try:
        return code, json.loads(text) if text.strip() else {}
    except json.JSONDecodeError:
        return code, text


def bce_raw(method: str, host: str, path: str = "/", params: dict | None = None, data: bytes | None = None,
            extra_headers: dict | None = None, timeout: int = 60) -> tuple[int, bytes, dict]:
    """发起 BCE v1 签名 HTTPS 请求，返回原始字节和响应头，用于下载对象等非 JSON 响应。

    Args:
        method: HTTP 方法
        host: 目标服务域名
        path: 请求路径
        params: URL 查询参数字典
        data: 请求体字节，无请求体时为 None
        extra_headers: 附加请求头字典，参与签名
        timeout: 超时秒数

    Returns:
        (HTTP 状态码, 响应体字节, 小写键的响应头字典)
    """
    ak, sk = creds()
    query = {k: str(v) for k, v in (params or {}).items()}
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    headers = {"host": host, "content-type": "application/json", "x-bce-date": ts, **(extra_headers or {})}
    prefix = f"bce-auth-v1/{ak}/{ts}/1800"
    skey = hmac.new(sk.encode(), prefix.encode(), hashlib.sha256).hexdigest()
    canon_qs = "&".join(sorted(f"{_q(k)}={_q(v)}" for k, v in query.items()))
    names = sorted(headers)
    canon_h = "\n".join(f"{_q(k)}:{_q(headers[k].strip())}" for k in names)
    creq = "\n".join([method, _q(path, safe="/-_.~"), canon_qs, canon_h])
    sig = hmac.new(skey.encode(), creq.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = f"{prefix}/{';'.join(names)}/{sig}"
    url = f"https://{host}{_q(path, safe='/-_.~')}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, e.read(), {k.lower(): v for k, v in (e.headers or {}).items()}


def call(action: str, *, region: str = "bj", method: str = "GET", params: dict | None = None,
         body: object | None = None, timeout: int = 60) -> tuple[int, object]:
    """调用百舸 AIHC Action 接口。

    Args:
        action: OpenAPI Action 名称
        region: 地域缩写，默认 bj
        method: HTTP 方法
        params: 查询参数字典
        body: 请求体对象
        timeout: 超时秒数

    Returns:
        (HTTP 状态码, 响应对象)
    """
    hdr = {"version": "v2"}
    if action in TRAINING_JOB_ACTIONS:
        hdr["x-api-version"] = "v2"
    return bce(method, HOSTS[region], "/", {"action": action, **(params or {})}, body, hdr, timeout)


def biz_error(code: int, obj: object) -> str | None:
    """判定响应是否包含 HTTP 错误或 HTTP 200 下的业务错误码。

    Args:
        code: HTTP 状态码
        obj: 解析后的响应体

    Returns:
        错误摘要字符串；无错误时返回 None
    """
    if code >= 300:
        return f"HTTP {code}: {str(obj)[:400]}"
    ok_codes = (None, "", 0, 200, "200", "Success", "success")
    if isinstance(obj, dict) and "code" in obj and obj.get("code") not in ok_codes:
        return f"HTTP {code} + code={obj.get('code')}: {obj.get('message') or obj.get('msg')}"
    return None


def _dig(obj: object, key: str) -> list:
    """在嵌套字典中递归提取指定列表键。

    Args:
        obj: 响应体字典
        key: 目标列表键名

    Returns:
        匹配到的列表；未命中时返回空列表
    """
    if isinstance(obj, dict):
        if isinstance(obj.get(key), list):
            return obj[key]
        for val in obj.values():
            found = _dig(val, key)
            if found:
                return found
    return []


def list_all(action: str, key: str, *, region: str = "bj", params: dict | None = None,
             page_param: str = "pageNumber", page_size: int = 100, max_pages: int = 200) -> tuple[list, bool]:
    """逐页查询直至返回空页，不依赖 totalCount 或短页作为终止条件。

    Args:
        action: 列表类 Action 名
        key: 响应体中承载列表数据的键名
        region: 地域缩写
        params: 附加查询参数
        page_param: 页码参数名（如 pageNumber 或 pageNo）
        page_size: 单页请求大小
        max_pages: 最大翻页上限

    Returns:
        (全部条目列表, 是否确认完整取全)

    Raises:
        RuntimeError: 某页请求返回错误时抛出
    """
    out: list = []
    seen: set = set()
    for page in range(1, max_pages + 1):
        query = {**(params or {}), page_param: page, "pageSize": page_size}
        code, obj = call(action, region=region, params=query)
        err = biz_error(code, obj)
        if err is not None:
            raise RuntimeError(f"{action} page {page}: {err}")
        rows = _dig(obj, key)
        if not rows:
            return out, True
        sig = json.dumps(rows[:1], sort_keys=True)
        if sig in seen:
            return out, False
        seen.add(sig)
        out.extend(rows)
    return out, False


def _kv(items: list[str]) -> dict:
    """将 k=v 字符串列表转为字典。

    Args:
        items: k=v 形式的命令行参数列表

    Returns:
        解析后的键值字典
    """
    return dict(item.split("=", 1) for item in items)


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Returns:
        ArgumentParser 实例
    """
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("call")
    c.add_argument("action")
    c.add_argument("--method", default="GET")
    c.add_argument("--param", action="append", default=[])
    c.add_argument("--body")
    c.add_argument("--region", default="bj")
    c.add_argument("--confirm", action="store_true",
                   help="非 Describe* 的写操作必须带：先不带本参数预览，用户确认后再加")
    lp = sub.add_parser("list")
    lp.add_argument("action")
    lp.add_argument("--key", required=True)
    lp.add_argument("--param", action="append", default=[])
    lp.add_argument("--page-param", default="pageNumber")
    lp.add_argument("--page-size", type=int, default=100)
    lp.add_argument("--region", default="bj")
    rp = sub.add_parser("rest")
    rp.add_argument("method")
    rp.add_argument("host")
    rp.add_argument("path")
    rp.add_argument("--param", action="append", default=[])
    rp.add_argument("--body")
    rp.add_argument("--confirm", action="store_true", help="GET/HEAD 以外的请求必须带：先预览，用户确认后再加")
    return ap


def is_read_only(action: str) -> bool:
    """判断 Action 是否为只读查询。

    Args:
        action: OpenAPI Action 名称

    Returns:
        以 Describe 开头时为 True
    """
    return action.startswith("Describe")


def preview(target: str, method: str, params: dict, body: object) -> int:
    """打印写操作预览并返回退出码 2，不发请求。

    Args:
        target: Action 名或请求路径
        method: HTTP 方法
        params: 查询参数
        body: 请求体

    Returns:
        退出码 2
    """
    print(redact(json.dumps({"preview": True, "target": target, "method": method, "params": params, "body": body,
                             "note": "write operation not sent; re-run with --confirm after user confirmation"},
                            ensure_ascii=False)))
    return 2


def main() -> int:
    """命令行主入口。

    Returns:
        退出码（0 成功，1 失败，2 写操作仅预览）
    """
    args = build_parser().parse_args()
    if args.cmd == "rest":
        body = json.loads(args.body) if args.body else None
        if args.method.upper() not in ("GET", "HEAD") and not args.confirm:
            return preview(f"{args.host}{args.path}", args.method.upper(), _kv(args.param), body)
        code, obj = bce(args.method, args.host, args.path, _kv(args.param), body)
        print(redact(json.dumps({"http": code, "body": obj}, ensure_ascii=False)))
        return 0 if code < 300 else 1
    if args.cmd == "call":
        body = None
        if args.body:
            if args.body.startswith("@"):
                with open(args.body[1:], encoding="utf-8") as f:
                    body = json.load(f)
            else:
                body = json.loads(args.body)
        if not is_read_only(args.action) and not args.confirm:
            return preview(args.action, args.method.upper(), _kv(args.param), body)
        code, obj = call(args.action, region=args.region, method=args.method, params=_kv(args.param), body=body)
        err = biz_error(code, obj)
        print(redact(json.dumps({"http": code, "error": err, "body": obj}, ensure_ascii=False)))
        return 0 if err is None else 1
    rows, complete = list_all(args.action, args.key, region=args.region, params=_kv(args.param),
                              page_param=args.page_param, page_size=args.page_size)
    print(redact(json.dumps({"count": len(rows), "complete": complete, "items": rows}, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
