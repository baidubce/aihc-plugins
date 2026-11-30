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

"""只读：查一个镜像引用在仓库里存不存在，打印 digest（多架构时逐个平台列出）。

用法：
  python3 image_ref.py <registry>/<repo>:<tag> [<registry>/<repo>:<tag> ...]
  python3 image_ref.py nvcr.io/nvidia/cuda:12.8.1-devel-ubuntu24.04

默认匿名拉取（公开仓库）。私有仓库时设环境变量 REG_USERNAME / REG_PASSWORD，脚本不打印它们。
只调 Docker Registry v2 的 GET 接口，不写任何东西。只依赖 Python 3 标准库。
退出码：0 全部存在；1 至少一个不存在（404）；2 参数错误；3 网络或鉴权错误。
"""
import base64
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
])


def parse(ref):
    """把镜像引用拆成 (registry, repo, tag)；tag 也可以是 digest，缺省为 latest。"""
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


def token(reg, repo, header):
    """按 WWW-Authenticate 头取 pull 用的 Bearer token；头里没有 realm 时返回 None。"""
    m = dict(re.findall(r'(\w+)="([^"]*)"', header))
    if "realm" not in m:
        return None
    url = f"{m['realm']}?service={m.get('service', '')}&scope=repository:{repo}:pull"
    req = urllib.request.Request(url)
    user, pwd = os.environ.get("REG_USERNAME"), os.environ.get("REG_PASSWORD")
    if user and pwd:
        auth = base64.b64encode(f"{user}:{pwd}".encode()).decode()
        req.add_header("Authorization", "Basic " + auth)
    body = json.loads(urllib.request.urlopen(req, timeout=30).read())
    return body.get("token") or body.get("access_token")


def fetch(reg, repo, tag):
    """GET 镜像 manifest，返回 (digest, manifest)；遇到 401 先取 token 再重试一次。"""
    url = f"https://{reg}/v2/{repo}/manifests/{tag}"
    req = urllib.request.Request(url, headers={"Accept": ACCEPT})
    try:
        r = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        tok = token(reg, repo, e.headers.get("WWW-Authenticate", ""))
        req = urllib.request.Request(url, headers={"Accept": ACCEPT, "Authorization": "Bearer " + tok})
        r = urllib.request.urlopen(req, timeout=30)
    body = r.read()
    digest = r.headers.get("Docker-Content-Digest") or "sha256:" + hashlib.sha256(body).hexdigest()
    return digest, json.loads(body)


def main(argv):
    """逐个查询参数里的镜像引用并打印结果，返回退出码。"""
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    rc = 0
    for ref in argv:
        try:
            reg, repo, tag = parse(ref)
            digest, man = fetch(reg, repo, tag)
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
            for m in man.get("manifests", []):
                p = m.get("platform", {})
                print(f"  {p.get('os')}/{p.get('architecture')}\t{m.get('digest')}\t{m.get('size')}")
        else:
            layers = man.get("layers", [])
            size = sum(x.get("size", 0) for x in layers)
            print(f"{ref}\tMANIFEST\t{digest}\t{len(layers)} layers\t{size / 1e9:.2f} GB")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
