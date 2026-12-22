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

"""镜像引用只读核验与零拉取 KubeRay wget 探针兼容层追加工具（纯 Python 标准库）。

用法：
  1) 只读校验镜像存在性与 digest（公开仓库匿名，私有仓库读取 REGISTRY_USERNAME/REGISTRY_PASSWORD 或 REG_USERNAME/REG_PASSWORD）：
     python3 image_ref.py <registry>/<repo>:<tag> [<registry>/<repo>:<tag> ...]
  2) 零拉取追加 1KB Python3 wget 兼容层推送为新 tag（采用 Docker V2 Schema 2 manifest，规避 OCI 兼容限制）：
     python3 image_ref.py --patch-wget <src_registry>/<repo>:<src_tag> <dst_registry>/<repo>:<dst_tag>
"""
import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request

DOCKER_V2_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
DOCKER_V2_CONFIG = "application/vnd.docker.container.image.v1+json"
DOCKER_V2_LAYER = "application/vnd.docker.image.rootfs.diff.tar.gzip"
ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    DOCKER_V2_MANIFEST,
    "application/vnd.oci.image.manifest.v1+json",
])
WGET_SHIM = b"""#!/usr/bin/env python3
import sys, urllib.request
args = sys.argv[1:]
out, quiet, timeout, url = None, False, 15, None
i = 0
while i < len(args):
    a = args[i]
    if a == "-O" and i + 1 < len(args):
        out, i = args[i + 1], i + 2
    elif a.startswith("-O") and len(a) > 2:
        out, i = a[2:], i + 1
    elif a in ("-q", "--quiet"):
        quiet, i = True, i + 1
    elif a.startswith("--timeout="):
        timeout, i = float(a.split("=", 1)[1]), i + 1
    elif a in ("-T", "--timeout") and i + 1 < len(args):
        timeout, i = float(args[i + 1]), i + 2
    elif a.startswith("-"):
        if "O-" in a:
            out = "-"
        i += 1
    else:
        url, i = a, i + 1
if not url:
    sys.exit(2)
data = urllib.request.urlopen(url, timeout=timeout).read()
if out in (None, "-"):
    sys.stdout.buffer.write(data if out == "-" else b"")
    if out is None:
        open(url.rstrip("/").split("/")[-1] or "index.html", "wb").write(data)
else:
    open(out, "wb").write(data)
"""


def parse_ref(ref: str) -> tuple[str, str, str]:
    """将镜像地址解析为 (registry, repo, tag_or_digest)。

    Args:
        ref: 完整镜像引用

    Returns:
        (registry, repo, tag) 三元组

    Raises:
        ValueError: 缺少仓库域名斜杠时抛出
    """
    if "/" not in ref:
        raise ValueError(f"缺仓库地址：{ref}")
    reg, rest = ref.split("/", 1)
    if "@" in rest:
        repo, tag = rest.split("@", 1)
    elif ":" in rest:
        repo, tag = rest.rsplit(":", 1)
    else:
        repo, tag = rest, "latest"
    return reg, repo, tag


def _creds() -> tuple[str | None, str | None]:
    """读取镜像仓库用户名与密码环境变量，不打印明文。

    Returns:
        (username, password) 元组
    """
    user = os.environ.get("REGISTRY_USERNAME") or os.environ.get("REG_USERNAME")
    pwd = os.environ.get("REGISTRY_PASSWORD") or os.environ.get("REG_PASSWORD")
    return user, pwd


def bearer_token(header: str, scope_override: str | None = None) -> str | None:
    """根据 WWW-Authenticate 响应头换取 Registry V2 Bearer Token。

    Args:
        header: WWW-Authenticate 头文本
        scope_override: 显式指定的权限 scope（如 pull,push）

    Returns:
        Token 字符串；无 realm 时返回 None
    """
    fields = dict(re.findall(r'(\w+)="([^"]*)"', header))
    if "realm" not in fields:
        return None
    scope = scope_override or fields.get("scope", "")
    qs = urllib.parse.urlencode({"service": fields.get("service", ""), "scope": scope})
    req = urllib.request.Request(f"{fields['realm']}?{qs}")
    user, pwd = _creds()
    if user and pwd:
        auth = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        req.add_header("Authorization", "Basic " + auth)
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read())
    return body.get("token") or body.get("access_token")


def reg_request(method: str, url: str, *, headers: dict | None = None,
                data: bytes | None = None, scope: str | None = None) -> tuple[int, dict, bytes]:
    """向 Docker Registry V2 发起带自动 Bearer 鉴权重试的 HTTP 请求。

    Args:
        method: HTTP 方法
        url: 完整请求 URL
        headers: 请求头字典
        data: 请求字节流
        scope: 401 时换取 token 使用的 scope

    Returns:
        (状态码, 响应头字典, 响应字节流)

    Raises:
        urllib.error.HTTPError: 非 401 错误或鉴权重试后仍失败时抛出
    """
    hdrs = dict(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        tok = bearer_token(e.headers.get("WWW-Authenticate", ""), scope_override=scope)
        if not tok:
            raise
        hdrs["Authorization"] = "Bearer " + tok
        req2 = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        with urllib.request.urlopen(req2, timeout=60) as resp2:
            return resp2.status, dict(resp2.headers.items()), resp2.read()


def fetch_manifest(reg: str, repo: str, tag: str, accept: str = ACCEPT) -> tuple[str, dict]:
    """获取镜像 manifest 及其内容寻址 digest。

    Args:
        reg: 仓库域名
        repo: 镜像路径
        tag: 标签或 digest
        accept: Accept 请求头

    Returns:
        (digest, manifest_dict)
    """
    _, hdrs, raw = reg_request("GET", f"https://{reg}/v2/{repo}/manifests/{tag}",
                               headers={"Accept": accept}, scope=f"repository:{repo}:pull")
    digest = (hdrs.get("Docker-Content-Digest") or hdrs.get("docker-content-digest")
              or "sha256:" + hashlib.sha256(raw).hexdigest())
    return digest, json.loads(raw)


def build_wget_layer() -> tuple[bytes, str, str]:
    """在内存中构造包含 /usr/local/bin/wget 与 /usr/bin/wget 的压缩层。

    Returns:
        (gzip_bytes, compressed_sha256_digest, uncompressed_diff_id)
    """
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tf:
        for rel in ("usr/local/bin/wget", "usr/bin/wget"):
            ti = tarfile.TarInfo(name=rel)
            ti.size = len(WGET_SHIM)
            ti.mode = 0o755
            ti.uid = 0
            ti.gid = 0
            tf.addfile(ti, io.BytesIO(WGET_SHIM))
    raw_tar = tar_buf.getvalue()
    diff_id = "sha256:" + hashlib.sha256(raw_tar).hexdigest()
    gz_buf = io.BytesIO()
    with gzip.GzipFile(fileobj=gz_buf, mode="wb", mtime=0) as gz:
        gz.write(raw_tar)
    gz_bytes = gz_buf.getvalue()
    blob_digest = "sha256:" + hashlib.sha256(gz_bytes).hexdigest()
    return gz_bytes, blob_digest, diff_id


def upload_blob(reg: str, repo: str, digest: str, data: bytes, scope: str) -> None:
    """检查目标仓库是否已有指定 blob，不存在则执行上传。

    Args:
        reg: 目标仓库域名
        repo: 镜像仓库路径
        digest: sha256:... 摘要
        data: 二进制内容
        scope: 鉴权 scope

    Raises:
        urllib.error.HTTPError: HEAD 校验返回非 404 错误或上传失败时抛出
    """
    try:
        reg_request("HEAD", f"https://{reg}/v2/{repo}/blobs/{digest}", scope=scope)
        return
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    _, hdrs, _ = reg_request("POST", f"https://{reg}/v2/{repo}/blobs/uploads/", data=b"", scope=scope)
    loc = hdrs.get("Location") or hdrs.get("location")
    if not loc.startswith("http"):
        loc = f"https://{reg}{loc}"
    sep = "&" if "?" in loc else "?"
    put_url = f"{loc}{sep}digest={urllib.parse.quote(digest)}"
    reg_request("PUT", put_url, headers={"Content-Type": "application/octet-stream"}, data=data, scope=scope)


def patch_wget_image(src_ref: str, dst_ref: str) -> int:
    """在源镜像之上零拉取追加 Python3 wget 兼容层并推送至同仓库新 tag。

    Args:
        src_ref: 源镜像引用
        dst_ref: 目标新镜像引用（须在同一 registry 且 tag 不同）

    Returns:
        退出码（0 成功，2 参数不合法）
    """
    s_reg, s_repo, s_tag = parse_ref(src_ref)
    d_reg, d_repo, d_tag = parse_ref(dst_ref)
    if s_reg != d_reg or s_repo != d_repo or s_tag == d_tag:
        print("--patch-wget 要求源与目标位于同一仓库路径且使用新 tag（不覆盖原 tag）", file=sys.stderr)
        return 2
    scope = f"repository:{d_repo}:pull,push"
    _, man = fetch_manifest(s_reg, s_repo, s_tag, accept=DOCKER_V2_MANIFEST)
    cfg_digest = man["config"]["digest"]
    _, _, cfg_raw = reg_request("GET", f"https://{s_reg}/v2/{s_repo}/blobs/{cfg_digest}", scope=scope)
    cfg = json.loads(cfg_raw)
    gz_bytes, layer_digest, diff_id = build_wget_layer()
    cfg.setdefault("rootfs", {}).setdefault("diff_ids", []).append(diff_id)
    cfg.setdefault("history", []).append({"created_by": "aihc-devbox patch-wget (kuberay probe shim)"})
    new_cfg_raw = json.dumps(cfg, separators=(",", ":")).encode("utf-8")
    new_cfg_digest = "sha256:" + hashlib.sha256(new_cfg_raw).hexdigest()
    upload_blob(d_reg, d_repo, layer_digest, gz_bytes, scope)
    upload_blob(d_reg, d_repo, new_cfg_digest, new_cfg_raw, scope)
    new_man = {
        "schemaVersion": 2,
        "mediaType": DOCKER_V2_MANIFEST,
        "config": {"mediaType": DOCKER_V2_CONFIG, "size": len(new_cfg_raw), "digest": new_cfg_digest},
        "layers": list(man["layers"]) + [{"mediaType": DOCKER_V2_LAYER, "size": len(gz_bytes),
                                          "digest": layer_digest}],
    }
    man_bytes = json.dumps(new_man, indent=2).encode("utf-8")
    _, hdrs, _ = reg_request("PUT", f"https://{d_reg}/v2/{d_repo}/manifests/{d_tag}",
                             headers={"Content-Type": DOCKER_V2_MANIFEST}, data=man_bytes, scope=scope)
    out_dig = hdrs.get("Docker-Content-Digest") or hdrs.get("docker-content-digest") or (
        "sha256:" + hashlib.sha256(man_bytes).hexdigest())
    print(f"{dst_ref}\tPATCHED_WGET\t{out_dig}\t+{len(gz_bytes)}B")
    return 0


def check_refs(refs: list[str]) -> int:
    """只读检查一组镜像引用的存在性与 digest。

    Args:
        refs: 镜像引用列表

    Returns:
        退出码（0 全部存在，1 存在 404，2 参数错误，3 网络或鉴权错误）
    """
    rc = 0
    for ref in refs:
        try:
            reg, repo, tag = parse_ref(ref)
            digest, man = fetch_manifest(reg, repo, tag)
        except ValueError as e:
            print(f"{ref}\tERROR\t{e}")
            return 2
        except urllib.error.HTTPError as e:
            print(f"{ref}\t{'MISSING' if e.code == 404 else 'HTTP ' + str(e.code)}")
            rc = max(rc, 1 if e.code == 404 else 3)
            continue
        except (urllib.error.URLError, OSError) as e:
            print(f"{ref}\tNETWORK\t{e}")
            rc = 3
            continue
        mt = man.get("mediaType", "")
        if "index" in mt or "list" in mt:
            print(f"{ref}\tINDEX\t{digest}")
            for item in man.get("manifests", []):
                plat = item.get("platform", {})
                print(f"  {plat.get('os')}/{plat.get('architecture')}\t{item.get('digest')}\t{item.get('size')}")
        else:
            layers = man.get("layers", [])
            size = sum(x.get("size", 0) for x in layers)
            print(f"{ref}\tMANIFEST\t{digest}\t{len(layers)} layers\t{size / 1e9:.2f} GB")
    return rc


def main(argv: list[str] | None = None) -> int:
    """命令行主入口。

    Args:
        argv: 参数列表

    Returns:
        退出码
    """
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--patch-wget", nargs=2, metavar=("SRC_REF", "DST_REF"),
                    help="在源镜像上零拉取追加 1KB Python3 wget 层并推送到同仓库新 tag")
    ap.add_argument("--confirm", action="store_true",
                    help="--patch-wget 会推送新 tag；先不带本参数预览，用户确认后再加")
    ap.add_argument("refs", nargs="*", help="待只读校验的镜像引用列表")
    args = ap.parse_args(argv)
    if args.patch_wget:
        if not args.confirm:
            src, dst = args.patch_wget
            print(json.dumps({"preview": True, "action": "push image tag", "source": src, "target": dst,
                              "note": "appends a wget layer and pushes a new tag; re-run with --confirm "
                                      "after user confirmation"}, ensure_ascii=False))
            return 2
        return patch_wget_image(args.patch_wget[0], args.patch_wget[1])
    if not args.refs:
        ap.print_help()
        return 2
    return check_refs(args.refs)


if __name__ == "__main__":
    sys.exit(main())
