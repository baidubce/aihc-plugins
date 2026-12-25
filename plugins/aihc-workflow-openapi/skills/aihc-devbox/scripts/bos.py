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

"""BOS 查询与建桶：列出当前 AK/SK 所属账号的 Bucket、确认 Bucket 地域与访问权限、按前缀列举对象、
汇总并抽查结果文件，以及为工作流中间产物新建一个空 Bucket。

复用 aihc_api 的 bce-auth-v1 签名与凭证读取顺序。buckets / head / ls / peek 只发 GET / HEAD 请求；
create 先预览，带上预览给出的 --confirm 指纹后才发 PutBucket，不修改或删除已有资源。
输出去掉 owner 信息，32 位十六进制标识按 aihc_api 规则打码。
"""
import argparse
import hashlib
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


def create_fingerprint(bucket: str, region: str) -> str:
    """计算建桶预览指纹，绑定桶名和地域。

    Args:
        bucket: Bucket 名
        region: 地域缩写

    Returns:
        16 位十六进制指纹
    """
    return hashlib.sha256(f"PutBucket\n{region}\n{bucket}".encode()).hexdigest()[:16]


def cmd_create(args: argparse.Namespace) -> dict:
    """新建空 Bucket：未带 --confirm 时只预览，带上匹配的指纹才调 PutBucket，随后回读地域。

    Args:
        args: 命令行参数，使用 bucket、region、confirm

    Returns:
        输出字典；preview 为 True 时未发写请求
    """
    fp = create_fingerprint(args.bucket, args.region)
    host = endpoint(args.region, args.bucket)
    code, _ = aihc_api.bce("HEAD", host, "/")
    if code != 404:
        notes = {200: "bucket already exists and this identity can access it; reuse it instead of creating",
                 403: "bucket name is taken (by another account, or in another region); choose another name"}
        return {"ok": False, "bucket": args.bucket, "region": args.region, "http": code,
                "note": notes.get(code, "unexpected HeadBucket status; not creating")}
    out = {"bucket": args.bucket, "region": args.region,
           "mount": {"sourcePath": args.bucket,
                     "note": "mount the bucket root; a prefix must already contain objects before it can be mounted"}}
    if args.confirm != fp:
        return {**out, "ok": False, "preview": True, "fingerprint": fp,
                "note": "creates an empty private bucket in the account; empty buckets incur no storage charge. "
                        "Re-run with --confirm <fingerprint> after the user approves"}
    code, obj = aihc_api.bce("PUT", host, "/", body={})
    if code != 200:
        note = "name already taken" if code == 409 else "PutBucket failed; check the result with head before retrying"
        return {**out, "ok": False, "http": code, "error": obj, "note": note}
    region, source = bucket_location(args.bucket)
    return {**out, "ok": region == args.region, "http": code, "created": True,
            "readBackRegion": region, "regionSource": source}


TEXT_EXT = (".jsonl", ".json", ".csv", ".tsv", ".txt", ".md", ".log", ".yaml", ".yml")
MAGIC = ((b"PAR1", 0, "parquet"), (b"ftyp", 4, "mp4/mov"), (b"\x89PNG", 0, "png"), (b"\xff\xd8\xff", 0, "jpeg"),
         (b"ustar", 257, "tar"), (b"PK\x03\x04", 0, "zip"), (b"\x1f\x8b", 0, "gzip"), (b"\x89HDF", 0, "hdf5"),
         (b"\x93NUMPY", 0, "npy"), (b"RIFF", 0, "riff(wav/avi/webp)"))


def ext_of(key: str) -> str:
    """取对象键的扩展名（小写），没有时返回空串。

    Args:
        key: 对象键

    Returns:
        扩展名，如 .jsonl
    """
    name = key.rsplit("/", 1)[-1]
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def sniff(head: bytes, key: str) -> str:
    """按文件头和扩展名判断文件类型。

    Args:
        head: 文件开头的字节
        key: 对象键

    Returns:
        类型说明，如 parquet、mp4/mov、text
    """
    for magic, offset, kind in MAGIC:
        if head[offset:offset + len(magic)] == magic:
            return kind
    if ext_of(key) in TEXT_EXT:
        return "text"
    try:
        head[:4096].decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


def preview_text(key: str, head: bytes, lines: int) -> dict:
    """解析文本文件开头：前几行，JSONL 第一行的字段，JSON 的顶层键。

    Args:
        key: 对象键
        head: 文件开头的字节
        lines: 最多显示几行

    Returns:
        预览字典
    """
    text = head.decode("utf-8", errors="replace")
    rows = text.splitlines()
    out = {"lines": [r[:300] for r in rows[:lines]]}
    if ext_of(key) == ".jsonl" and rows:
        try:
            first = json.loads(rows[0])
            out["firstRowKeys"] = sorted(first)[:50] if isinstance(first, dict) else type(first).__name__
        except json.JSONDecodeError:
            out["firstRowKeys"] = "first line is not valid JSON"
    elif ext_of(key) == ".json":
        try:
            obj = json.loads(text)
            out["topLevel"] = sorted(obj)[:50] if isinstance(obj, dict) else f"{type(obj).__name__}[{len(obj)}]"
        except json.JSONDecodeError:
            out["topLevel"] = "not fully loaded or not valid JSON"
    return out


def cmd_peek(args: argparse.Namespace) -> dict:
    """汇总一个输出前缀下的结果文件并抽查内容：文件数、总大小、按扩展名统计，再读取几个文件的开头。

    只发 GET 请求；每个文件只读前 --max-bytes 字节，整份读完时才给出 sha256。

    Args:
        args: 命令行参数，使用 bucket、prefix、key、region、max_files、max_bytes、lines、max_keys

    Returns:
        输出字典
    """
    region, source = resolve_region(args.bucket, args.region)
    if not region:
        return {"ok": False, "bucket": args.bucket, "region": None, "regionSource": source}
    host = endpoint(region, args.bucket)
    contents, marker, complete = [], "", False
    for _ in range(10):
        query = {"maxKeys": 1000, "prefix": args.prefix, **({"marker": marker} if marker else {})}
        code, obj = aihc_api.bce("GET", host, "/", query)
        if code != 200 or not isinstance(obj, dict):
            return {"ok": False, "bucket": args.bucket, "region": region, "http": code, "error": obj}
        contents += [c for c in obj.get("contents") or [] if not c.get("key", "").endswith("/")]
        marker = obj.get("nextMarker")
        if not obj.get("isTruncated") or len(contents) >= args.max_keys:
            complete = not obj.get("isTruncated")
            break
    by_ext = {}
    for c in contents:
        row = by_ext.setdefault(ext_of(c["key"]) or "(none)", {"files": 0, "bytes": 0})
        row["files"] += 1
        row["bytes"] += int(c.get("size") or 0)
    if args.key:
        targets = [c for c in contents if c["key"] == args.key] or [{"key": args.key, "size": None}]
    else:
        ordered = sorted(contents, key=lambda c: (ext_of(c["key"]) not in TEXT_EXT, c["key"]))
        targets = ordered[:args.max_files]
    samples = []
    for c in targets:
        code, raw, _ = aihc_api.bce_raw("GET", host, "/" + c["key"],
                                        extra_headers={"range": f"bytes=0-{args.max_bytes - 1}"})
        if code not in (200, 206):
            samples.append({"key": c["key"], "http": code, "error": raw[:200].decode("utf-8", errors="replace")})
            continue
        size = c.get("size")
        whole = size is not None and len(raw) >= int(size)
        sample = {"key": c["key"], "size": size, "type": sniff(raw, c["key"]), "readBytes": len(raw),
                  "sha256": hashlib.sha256(raw).hexdigest() if whole else None}
        if sample["type"] == "text":
            sample.update(preview_text(c["key"], raw, args.lines))
            if whole and ext_of(c["key"]) in (".jsonl", ".csv", ".tsv", ".txt", ".log"):
                sample["lineCount"] = raw.count(b"\n") + (0 if raw.endswith(b"\n") or not raw else 1)
        samples.append(sample)
    return {"ok": True, "bucket": args.bucket, "region": region, "prefix": args.prefix,
            "files": len(contents), "bytes": sum(int(c.get("size") or 0) for c in contents),
            "complete": complete, "byExtension": by_ext, "samples": samples,
            "note": "samples read only the first --max-bytes of each file; sha256 and lineCount are given "
                    "only when the whole file was read"}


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
    pp = sub.add_parser("peek", help="汇总输出前缀下的结果文件并抽查内容（只读）")
    pp.add_argument("bucket", type=check_bucket)
    pp.add_argument("--prefix", required=True, help="输出目录对应的对象键前缀，如 project/runs/run-01/")
    pp.add_argument("--key", default="", help="只看这一个对象")
    pp.add_argument("--max-files", type=int, default=5, help="抽查几个文件，默认 5（文本文件优先）")
    pp.add_argument("--max-bytes", type=int, default=65536, help="每个文件最多读多少字节，默认 64 KiB")
    pp.add_argument("--lines", type=int, default=5, help="文本文件显示前几行，默认 5")
    pp.add_argument("--max-keys", type=int, default=5000, help="最多统计多少个对象，默认 5000")
    pp.add_argument("--region", choices=REGIONS, help="已知地域；缺省时自动查找")
    pp.set_defaults(fn=cmd_peek)
    cp = sub.add_parser("create", help="PutBucket：新建空 Bucket（先预览，确认后执行）")
    cp.add_argument("bucket", type=check_bucket)
    cp.add_argument("--region", choices=REGIONS, required=True, help="Bucket 地域；挂载时须与工作流或开发机同地域")
    cp.add_argument("--confirm", default="", help="预览输出的 fingerprint")
    cp.set_defaults(fn=cmd_create)
    return ap


def main() -> int:
    """命令行主入口。

    Returns:
        退出码（0 成功，1 查询失败或无权访问，2 仅预览未执行）
    """
    parser = build_parser()
    args = parser.parse_args()
    if getattr(args, "prefix", "").startswith(("http://", "https://", "bos://", "/")):
        parser.error("--prefix is an object key prefix inside the bucket, not a URL or container path")
    result = args.fn(args)
    print(aihc_api.redact(json.dumps(result, ensure_ascii=False)))
    if result.get("preview"):
        return 2
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
