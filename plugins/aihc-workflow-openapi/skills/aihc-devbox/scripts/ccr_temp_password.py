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

"""用 AK/SK 为 CCR 企业版实例校验运行状态或签发临时密码，写入权限 0600 的本地 env 文件。

仅在用户明确同意使用 AK/SK 签发临时密码后调用；临时密码签出后不能提前吊销，到期自动失效。
兼容环境变量 BCE_AK / BCE_SK 或 AIHC_AK / AIHC_SK，不打印任何密钥或密码。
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

REGISTRY_RE = re.compile(r"^(ccr-[a-z0-9]+)-(?:vpc|pub)\.cnc\.([a-z0-9]+)\.baidubce\.com$")


def uri_encode(text: str, encode_slash: bool = True) -> str:
    """按 BCE 规范执行 URI 编码。

    Args:
        text: 待编码字符串
        encode_slash: 是否对斜杠进行编码

    Returns:
        编码后的字符串
    """
    return urllib.parse.quote(text, safe="-_.~" if encode_slash else "-_.~/")


def sign(ak: str, sk: str, method: str, host: str, path: str, params: dict,
         timestamp: str, expire: int = 1800) -> str:
    """生成 BCE v1 Authorization 签名头。

    Args:
        ak: Access Key
        sk: Secret Key
        method: HTTP 方法
        host: 服务域名
        path: 请求路径
        params: 查询参数字典
        timestamp: UTC 时间串
        expire: 签名有效秒数

    Returns:
        Authorization 请求头字符串
    """
    auth_prefix = f"bce-auth-v1/{ak}/{timestamp}/{expire}"
    signing_key = hmac.new(sk.encode(), auth_prefix.encode(), hashlib.sha256).hexdigest()
    canonical_query = "&".join(sorted(f"{uri_encode(k)}={uri_encode(v)}" for k, v in params.items()))
    canonical_headers = "\n".join(sorted([
        "host:" + uri_encode(host.strip()),
        "x-bce-date:" + uri_encode(timestamp),
    ]))
    canonical_request = "\n".join([method, uri_encode(path, False), canonical_query, canonical_headers])
    signature = hmac.new(signing_key.encode(), canonical_request.encode(), hashlib.sha256).hexdigest()
    return f"{auth_prefix}/host;x-bce-date/{signature}"


def resolve_aksk() -> tuple[str, str] | None:
    """从环境变量读取 BCE_AK/BCE_SK 或 AIHC_AK/AIHC_SK。

    Returns:
        (ak, sk) 元组；缺失时返回 None
    """
    for ak_k, sk_k in (("BCE_AK", "BCE_SK"), ("AIHC_AK", "AIHC_SK")):
        if os.environ.get(ak_k) and os.environ.get(sk_k):
            return os.environ[ak_k], os.environ[sk_k]
    return None


def call_ccr(ak: str, sk: str, method: str, host: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """调用 CCR 控制面 OpenAPI。

    Args:
        ak: Access Key
        sk: Secret Key
        method: HTTP 方法
        host: CCR 服务域名
        path: 接口路径
        body: 请求体字典

    Returns:
        (HTTP 状态码, 解析后的返回体)
    """
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    headers = {
        "Host": host,
        "x-bce-date": timestamp,
        "Content-Type": "application/json",
        "Authorization": sign(ak, sk, method, host, path, {}, timestamp),
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"https://{host}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode("utf-8", errors="replace")[:300]


def api_error(what: str, status: int, out: object) -> int:
    """输出脱敏后的接口错误摘要并返回退出码 1。

    Args:
        what: 当前步骤描述
        status: HTTP 状态码
        out: 响应体

    Returns:
        固定退出码 1
    """
    detail = {k: out.get(k) for k in ("code", "message", "requestId") if k in out} if isinstance(out, dict) else out
    print(f"{what}失败：HTTP {status} {detail}", file=sys.stderr)
    return 1


def write_env(path: str, values: list[tuple[str, str]], force: bool) -> bool:
    """将临时凭证变量写入权限为 0600 的文件。

    Args:
        path: 输出文件路径
        values: (变量名, 变量值) 列表
        force: 文件已存在时是否允许覆盖

    Returns:
        写入成功返回 True，文件已存在且未传 force 返回 False
    """
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for k, v in values:
            escaped = v.replace("'", "'\\''")
            f.write(f"export {k}='{escaped}'\n")
    os.chmod(path, 0o600)
    return True


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Returns:
        ArgumentParser 实例
    """
    ap = argparse.ArgumentParser(description="给 CCR 企业版实例校验或签发临时密码，写入 0600 权限 env 文件")
    ap.add_argument("--registry", required=True, help="实例的 VPC 或公网域名")
    ap.add_argument("--check", action="store_true", help="只读：确认实例运行中并可取到登录用户名，不签发")
    ap.add_argument("--hours", type=int, help="临时密码有效期（小时，正整数）")
    ap.add_argument("--out", help="输出 env 文件路径")
    ap.add_argument("--force", action="store_true", help="输出文件已存在时覆盖")
    ap.add_argument("--confirm", action="store_true",
                    help="签发会生成不能提前吊销的临时密码；先不带本参数预览，用户确认后再加")
    return ap


def main() -> int:
    """命令行主入口。

    Returns:
        退出码（0 成功，1 接口异常，2 参数或凭证缺失或仅预览，3 网络错误）
    """
    args = build_parser().parse_args()
    m = REGISTRY_RE.match(args.registry.strip().split("/")[0])
    if not m:
        print(f"--registry 须为企业版实例域名：{args.registry}", file=sys.stderr)
        return 2
    if not args.check and (not args.hours or args.hours < 1 or not args.out):
        print("签发须同时指定 --hours（≥1）和 --out；仅核对请加 --check", file=sys.stderr)
        return 2
    pair = resolve_aksk()
    if pair is None:
        print("缺少环境变量 BCE_AK/BCE_SK 或 AIHC_AK/AIHC_SK", file=sys.stderr)
        return 2
    if not args.check and os.path.exists(args.out) and not args.force:
        print(f"{args.out} 已存在，未签发（如需覆盖请加 --force）", file=sys.stderr)
        return 2
    ak, sk = pair
    instance_id, region = m.group(1), m.group(2)
    host = f"ccr.{region}.baidubce.com"
    try:
        status, out = call_ccr(ak, sk, "GET", host, f"/v1/instances/{instance_id}")
        if not 200 <= status < 300 or not isinstance(out, dict):
            return api_error("查实例", status, out)
        info = out.get("info") or {}
        if info.get("status") != "running":
            print(f"实例状态为 {info.get('status')}（非 running），停止签发", file=sys.stderr)
            return 1
        status, profile = call_ccr(ak, sk, "GET", host, "/v1/users/profile")
        if not 200 <= status < 300 or not isinstance(profile, dict) or not profile.get("name"):
            return api_error("取登录用户名", status, profile)
        if args.check:
            print(f"实例运行正常；登录用户名已确认；保存镜像请填 VPC 域名：{info.get('privateURL')}")
            return 0
        if not args.confirm:
            print(f"预览：将为实例 {instance_id}（{region}）签发有效期 {args.hours} 小时的临时密码，写入 {args.out}；"
                  "签出后不能提前吊销，到期自动失效。用户确认后加 --confirm 重新执行。")
            return 2
        issued = datetime.datetime.now(datetime.timezone.utc)
        status, cred = call_ccr(ak, sk, "POST", host, f"/v1/instances/{instance_id}/credential",
                                {"duration": args.hours})
        if not 200 <= status < 300 or not isinstance(cred, dict) or not cred.get("password"):
            return api_error("签临时密码", status, cred)
    except (urllib.error.URLError, OSError) as e:
        print(f"网络错误（{e}）：查询可直接重试；签发重试前请确认上次请求是否已生效", file=sys.stderr)
        return 3

    expires = (issued + datetime.timedelta(hours=args.hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    values = [
        ("CCR_EE_REGISTRY", info.get("privateURL") or ""),
        ("CCR_EE_PUBLIC_REGISTRY", info.get("publicURL") or ""),
        ("CCR_EE_USERNAME", profile["name"]),
        ("CCR_EE_PASSWORD", cred["password"]),
        ("CCR_EE_EXPIRES_AT", expires),
    ]
    if not write_env(args.out, values, args.force):
        print(f"{args.out} 已存在，未覆盖", file=sys.stderr)
        return 2
    print(f"临时密码有效期 {args.hours} 小时，至 {expires}（UTC）过期；已写入 {args.out}（权限 0600）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
