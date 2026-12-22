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

"""BOS 只读查询：列出当前 AK/SK 所属账号的 Bucket、确认 Bucket 地域与访问权限、按前缀列举对象。

复用 aihc_api 的 bce-auth-v1 签名与凭证读取顺序，只发 GET / HEAD 请求，不创建、修改或删除任何 BOS 资源。
输出去掉 owner 信息，32 位十六进制标识按 aihc_api 规则打码。
"""
import argparse
import json
import re
import sys

import aihc_api

BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
REGIONS = ("bj", "bd", "gz", "su", "yq", "cd", "hkg", "fwh")
LOOKUP_ENDPOINT = "bj"


def endpoint(region: str, bucket: str | None = None) -> str:
    """拼接 BOS 地域域名。

    Args:
        region: BOS 地域缩写，如 bj
        bucket: Bucket 名，给出时使用 virtual-hosted 寻址

    Returns:
        BOS 请求域名

    Raises:
        ValueError: 地域不在已知列表中
    """
    if region not in REGIONS:
        raise ValueError(f"unknown BOS region {region!r}; expected one of {', '.join(REGIONS)}")
    host = f"{region}.bcebos.com"
    return f"{bucket}.{host}" if bucket else host


def check_bucket(name: str) -> str:
    """校验 Bucket 名称，拒绝 URL、路径或大写字母。

    Args:
        name: 用户传入的 Bucket 名

    Returns:
        原样的 Bucket 名

    Raises:
        argparse.ArgumentTypeError: 名称不符合 BOS 命名规则
    """
    if not BUCKET_RE.match(name):
        raise argparse.ArgumentTypeError(
            f"invalid bucket name {name!r}: use 3-63 chars of a-z, 0-9 and '-', without scheme, region or prefix")
    return name


def list_buckets(region: str = LOOKUP_ENDPOINT) -> tuple[int, object]:
    """调用 ListBuckets。

    Args:
        region: 发请求使用的地域域名；返回内容不随地域变化

    Returns:
        (HTTP 状态码, 响应对象)
    """
    return aihc_api.bce("GET", endpoint(region), "/")


def bucket_location(bucket: str) -> tuple[str | None, str]:
    """确定 Bucket 所在地域：先看 ListBuckets，再用 bj 域名调 GetBucketLocation。

    Args:
        bucket: Bucket 名

    Returns:
        (地域缩写或 None, 结论来源说明)
    """
    code, obj = list_buckets()
    if code == 200 and isinstance(obj, dict):
        for row in obj.get("buckets") or []:
            if row.get("name") == bucket and row.get("location"):
                return row["location"], "ListBuckets"
    code, obj = aihc_api.bce("GET", endpoint(LOOKUP_ENDPOINT, bucket), "/", {"location": ""})
    if code == 200 and isinstance(obj, dict) and obj.get("locationConstraint"):
        return obj["locationConstraint"], "GetBucketLocation"
    return None, f"GetBucketLocation HTTP {code}"


def resolve_region(bucket: str, region: str | None) -> tuple[str | None, str]:
    """优先使用显式地域，否则自动查找。

    Args:
        bucket: Bucket 名
        region: 命令行给出的地域，可为 None

    Returns:
        (地域缩写或 None, 来源说明)
    """
    if region:
        return region, "--region"
    return bucket_location(bucket)


def cmd_buckets(args: argparse.Namespace) -> dict:
    """列出当前账号拥有的 Bucket，可按地域和名称关键字过滤。

    Args:
        args: 命令行参数，使用 region、name

    Returns:
        输出字典；ok 为 False 时查询失败
    """
    code, obj = list_buckets()
    if code != 200 or not isinstance(obj, dict):
        return {"ok": False, "http": code, "error": obj}
    rows = obj.get("buckets") or []
    items = [{k: r[k] for k in ("name", "location", "creationDate", "enableMultiAz") if k in r}
             for r in rows
             if (not args.region or r.get("location") == args.region)
             and (not args.name or args.name in r.get("name", ""))]
    return {"ok": True, "http": code, "total": len(rows), "count": len(items), "items": items}


def cmd_head(args: argparse.Namespace) -> dict:
    """用 HeadBucket 确认 Bucket 是否存在、当前身份能否访问，可选核对是否与挂载目标同地域。

    Args:
        args: 命令行参数，使用 bucket、region、expect_region

    Returns:
        输出字典，含 http、accessible 与解读
    """
    region, source = resolve_region(args.bucket, args.region)
    if not region:
        return {"ok": False, "bucket": args.bucket, "region": None, "regionSource": source,
                "note": "location unknown: pass --region, or the bucket is missing or not visible to this identity"}
    if args.expect_region and region != args.expect_region:
        return {"ok": False, "bucket": args.bucket, "region": region, "regionSource": source,
                "expectRegion": args.expect_region, "sameRegion": False,
                "note": f"bucket is in {region}; devboxes and workflows can only mount buckets in their own region"}
    code, _ = aihc_api.bce("HEAD", endpoint(region, args.bucket), "/")
    notes = {200: "exists and accessible", 403: "exists but access denied (or wrong region)",
             404: "not found in this region"}
    out = {"ok": code == 200, "bucket": args.bucket, "region": region, "regionSource": source,
           "http": code, "accessible": code == 200, "note": notes.get(code, "unexpected status")}
    if args.expect_region:
        out.update(expectRegion=args.expect_region, sameRegion=True)
    return out


def cmd_ls(args: argparse.Namespace) -> dict:
    """用 ListObjects 按前缀列举对象，按 nextMarker 翻页到上限为止。

    Args:
        args: 命令行参数，使用 bucket、prefix、delimiter、max_keys、max_pages、marker、region

    Returns:
        输出字典，complete 为 False 表示还有未列出的对象
    """
    region, source = resolve_region(args.bucket, args.region)
    if not region:
        return {"ok": False, "bucket": args.bucket, "region": None, "regionSource": source}
    params = {"maxKeys": args.max_keys}
    if args.prefix:
        params["prefix"] = args.prefix
    if args.delimiter:
        params["delimiter"] = args.delimiter
    marker, contents, prefixes = args.marker, [], []
    out = {"bucket": args.bucket, "region": region, "regionSource": source, "prefix": args.prefix,
           "delimiter": args.delimiter}
    for page in range(1, args.max_pages + 1):
        query = {**params, **({"marker": marker} if marker else {})}
        code, obj = aihc_api.bce("GET", endpoint(region, args.bucket), "/", query)
        if code != 200 or not isinstance(obj, dict):
            return {**out, "ok": False, "http": code, "error": obj, "pages": page - 1,
                    "contents": contents, "commonPrefixes": prefixes}
        contents += [{k: c[k] for k in ("key", "size", "lastModified", "storageClass") if k in c}
                     for c in obj.get("contents") or []]
        prefixes += [p["prefix"] for p in obj.get("commonPrefixes") or [] if "prefix" in p]
        marker = obj.get("nextMarker")
        if not obj.get("isTruncated"):
            return {**out, "ok": True, "http": code, "pages": page, "complete": True,
                    "contents": contents, "commonPrefixes": prefixes, "mount": mount_hint(args)}
        if not marker:
            break
    return {**out, "ok": True, "http": 200, "pages": args.max_pages, "complete": False, "nextMarker": marker,
            "contents": contents, "commonPrefixes": prefixes, "mount": mount_hint(args)}


def mount_hint(args: argparse.Namespace) -> dict:
    """给出可填入开发机 spec 或工作流 datasources 的 BOS sourcePath。

    Args:
        args: 命令行参数，使用 bucket、prefix

    Returns:
        含 sourcePath 的字典
    """
    prefix = (args.prefix or "").strip("/")
    return {"sourcePath": f"{args.bucket}/{prefix}" if prefix else args.bucket}


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。

    Returns:
        ArgumentParser 实例
    """
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    bp = sub.add_parser("buckets", help="ListBuckets：当前账号拥有的 Bucket")
    bp.add_argument("--region", choices=REGIONS, help="只保留该地域的 Bucket")
    bp.add_argument("--name", help="名称关键字")
    bp.set_defaults(fn=cmd_buckets)
    hp = sub.add_parser("head", help="HeadBucket：是否存在、能否访问")
    hp.add_argument("bucket", type=check_bucket)
    hp.add_argument("--region", choices=REGIONS, help="已知地域；缺省时自动查找")
    hp.add_argument("--expect-region", choices=REGIONS,
                    help="挂载目标（开发机或工作流）所在地域；桶不在该地域时判为不可挂载")
    hp.set_defaults(fn=cmd_head)
    lp = sub.add_parser("ls", help="ListObjects：按前缀列举对象")
    lp.add_argument("bucket", type=check_bucket)
    lp.add_argument("--prefix", default="", help="对象键前缀，如 project/data/")
    lp.add_argument("--delimiter", default="/", help="目录分隔符，传空字符串则递归列举")
    lp.add_argument("--max-keys", type=int, default=100, choices=range(1, 1001), metavar="1-1000")
    lp.add_argument("--max-pages", type=int, default=1, help="最多翻几页，默认 1")
    lp.add_argument("--marker", default="", help="从该键之后开始列举（上次输出的 nextMarker）")
    lp.add_argument("--region", choices=REGIONS, help="已知地域；缺省时自动查找")
    lp.set_defaults(fn=cmd_ls)
    return ap


def main() -> int:
    """命令行主入口。

    Returns:
        退出码（0 成功，1 查询失败或无权访问）
    """
    parser = build_parser()
    args = parser.parse_args()
    if getattr(args, "prefix", "").startswith(("http://", "https://", "bos://", "/")):
        parser.error("--prefix is an object key prefix inside the bucket, not a URL or container path")
    result = args.fn(args)
    print(aihc_api.redact(json.dumps(result, ensure_ascii=False)))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
