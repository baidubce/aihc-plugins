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

"""用 AK/SK 给 CCR 企业版实例签一个临时密码，写进本机 env 文件（权限 600），不打印密码。只依赖 Python 3 标准库。

只在用户选了「用 AK/SK 签临时密码」之后用（SKILL.md 步 9a 第 4 条）。临时密码签出后不能吊销，只能等过期。
同一路径的 PUT 是重置永久密码，本脚本不调用。

用法：
    export BCE_AK=<AccessKeyId> BCE_SK=<SecretAccessKey>
    python3 ccr_temp_password.py --registry <实例的 VPC 或公网域名> --check
    python3 ccr_temp_password.py --registry <实例的 VPC 或公网域名> --hours 2 --out <env 文件>

--check 只读：确认实例在运行、取到 docker 登录用户名，不签发。
--hours 是有效期（小时，整数）。
--out 已存在时不覆盖，要覆盖加 --force。

写进 env 文件的变量：
    CCR_EE_REGISTRY         实例的 VPC 域名，保存镜像和评测拉取都写它
    CCR_EE_PUBLIC_REGISTRY  实例的公网域名，只用于在本机核对 manifest
    CCR_EE_USERNAME / CCR_EE_PASSWORD
    CCR_EE_EXPIRES_AT       UTC 时间，按请求时间加有效期算（接口不返回过期时间）
标准输出只有有效期和文件路径。
退出码：0 成功；1 接口返回非 2xx 或实例不在运行；2 参数不全或缺少 BCE_AK / BCE_SK；3 网络错误（可重试）。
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


def uri_encode(s, encode_slash=True):
    """按 BCE 规范做 URI 编码：只保留 A-Z a-z 0-9 - _ . ~。

    Args:
        s: 待编码的字符串。
        encode_slash: 是否把 `/` 也编码，路径部分传 False。

    Returns:
        str: 编码后的字符串。
    """
    return urllib.parse.quote(s, safe="-_.~" if encode_slash else "-_.~/")


def sign(ak, sk, method, host, path, params, timestamp, expire=1800):
    """生成 Authorization 头，签名 host 和 x-bce-date 两个请求头（与 call_eval.py 相同）。

    Args:
        ak: AccessKeyId。
        sk: SecretAccessKey。
        method: HTTP 方法，大写。
        host: 服务域名。
        path: 请求路径。
        params: query 参数字典。
        timestamp: UTC 时间，格式 YYYY-MM-DDThh:mm:ssZ，与 x-bce-date 头相同。
        expire: 签名有效期，单位秒。

    Returns:
        str: Authorization 头的值。
    """
    auth_prefix = "bce-auth-v1/%s/%s/%d" % (ak, timestamp, expire)
    signing_key = hmac.new(sk.encode(), auth_prefix.encode(), hashlib.sha256).hexdigest()
    canonical_query = "&".join(sorted("%s=%s" % (uri_encode(k), uri_encode(v)) for k, v in params.items()))
    canonical_headers = "\n".join(sorted([
        "host:" + uri_encode(host.strip()),
        "x-bce-date:" + uri_encode(timestamp),
    ]))
    canonical_request = "\n".join([method, uri_encode(path, False), canonical_query, canonical_headers])
    signature = hmac.new(signing_key.encode(), canonical_request.encode(), hashlib.sha256).hexdigest()
    return "%s/host;x-bce-date/%s" % (auth_prefix, signature)


def call(method, host, path, body=None):
    """调用一个 CCR 接口。凭据从环境变量 BCE_AK / BCE_SK 读取。

    Args:
        method: HTTP 方法，GET 或 POST。
        host: CCR 服务域名，如 ccr.bj.baidubce.com。
        path: 请求路径。
        body: 请求体（dict），GET 时不传。

    Returns:
        tuple: (HTTP 状态码, 返回体)。返回体是 JSON 时为 dict，否则为原始文本。

    Raises:
        urllib.error.URLError: 网络不通或域名解析失败。
    """
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    headers = {
        "Host": host,
        "x-bce-date": timestamp,
        "Content-Type": "application/json",
        "Authorization": sign(os.environ["BCE_AK"], os.environ["BCE_SK"], method, host, path, {}, timestamp),
    }
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("https://%s%s" % (host, path), data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode(errors="replace")[:300]


def api_error(what, status, out):
    """打印接口失败的原因（只取 code / message，不带返回体里的其他字段）。

    Args:
        what: 正在做的事，如「查实例」。
        status: HTTP 状态码。
        out: 返回体。

    Returns:
        int: 退出码 1。
    """
    detail = {k: out.get(k) for k in ("code", "message", "requestId") if k in out} if isinstance(out, dict) else out
    print("%s失败：HTTP %s %s" % (what, status, detail), file=sys.stderr)
    return 1


def write_env(path, values, force):
    """把变量写进 env 文件，权限 600。

    Args:
        path: 文件路径。
        values: 有序的 (变量名, 值) 列表。
        force: 文件已存在时是否覆盖。

    Returns:
        bool: 写成功为 True；文件已存在且没给 force 时为 False。
    """
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as f:
        for k, v in values:
            f.write("export %s='%s'\n" % (k, v.replace("'", "'\\''")))
    os.chmod(path, 0o600)
    return True


def main():
    """命令行入口，参数见模块说明。

    Returns:
        int: 退出码。
    """
    ap = argparse.ArgumentParser(description="给 CCR 企业版实例签临时密码，写进 600 权限的 env 文件")
    ap.add_argument("--registry", required=True, help="实例的 VPC 或公网域名，如 ccr-<实例>-vpc.cnc.bj.baidubce.com")
    ap.add_argument("--check", action="store_true", help="只读：确认实例在运行、取到登录用户名，不签发")
    ap.add_argument("--hours", type=int, help="有效期，小时")
    ap.add_argument("--out", help="写入的 env 文件路径")
    ap.add_argument("--force", action="store_true", help="--out 已存在时覆盖")
    args = ap.parse_args()

    m = REGISTRY_RE.match(args.registry.strip().split("/")[0])
    if not m:
        print("--registry 要写企业版实例域名（ccr-<实例>-vpc|pub.cnc.<地域>.baidubce.com）：%s" % args.registry, file=sys.stderr)
        return 2
    if not args.check and (not args.hours or args.hours < 1 or not args.out):
        print("签发要给 --hours（≥1 的整数）和 --out；只想核对用 --check", file=sys.stderr)
        return 2
    if not os.environ.get("BCE_AK") or not os.environ.get("BCE_SK"):
        print("缺少环境变量 BCE_AK / BCE_SK（百度智能云 Access Key）", file=sys.stderr)
        return 2
    if not args.check and os.path.exists(args.out) and not args.force:
        print("%s 已存在，先不签发（要覆盖加 --force）" % args.out, file=sys.stderr)
        return 2
    instance_id, region = m.group(1), m.group(2)
    host = "ccr.%s.baidubce.com" % region

    try:
        status, out = call("GET", host, "/v1/instances/%s" % instance_id)
        if not 200 <= status < 300:
            return api_error("查实例", status, out)
        info = out.get("info") or {}
        if info.get("status") != "running":
            print("实例状态是 %s，不是 running，先不签发" % info.get("status"), file=sys.stderr)
            return 1
        status, profile = call("GET", host, "/v1/users/profile")
        if not 200 <= status < 300 or not profile.get("name"):
            return api_error("取登录用户名", status, profile)
        if args.check:
            print("实例在运行；登录用户名已取到；保存镜像写 VPC 域名：%s" % info.get("privateURL"))
            return 0
        issued = datetime.datetime.now(datetime.timezone.utc)
        status, cred = call("POST", host, "/v1/instances/%s/credential" % instance_id, {"duration": args.hours})
        if not 200 <= status < 300 or not cred.get("password"):
            return api_error("签临时密码", status, cred)
    except (urllib.error.URLError, OSError) as e:
        print("网络错误（%s）：查询类请求可以直接重试；签发请求重试前先确认上一次是否已经签出" % e, file=sys.stderr)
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
        print("%s 已存在，没有覆盖（要覆盖加 --force）。这次签出的临时密码没有保存，会在 %s 自动过期" % (args.out, expires),
              file=sys.stderr)
        return 2
    print("临时密码有效期 %d 小时，到 %s（UTC）过期；已写入 %s（权限 600）" % (args.hours, expires, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
