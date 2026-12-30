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

"""把 Lance 表登记为 AIHC 数据湖元数据（直接调用数据湖 OpenAPI）。

直接调用数据湖控制面的 catalog / database / table 接口完成登记，不依赖镜像内模块：

    POST /catalog/v1/catalog/list    -> POST /catalog/v1/catalog/create
    POST /catalog/v1/database/list   -> POST /catalog/v1/database/create
    POST /catalog/v1/table/list      -> POST /catalog/v1/table/create（managedMode=2）
    POST /catalog/v1/table/get       -> 轮询 currentVersion，等待首扫完成

同名资源已存在时复用（表已存在且指向不同路径时报错，不覆盖）。
默认只输出登记计划（退出码 2），确认目标和参数后用 --confirm <fingerprint>
执行。凭据只从环境变量或 --lake-env-file 读取，不写入输出、命令参数或日志。

仅依赖 Python 标准库；BOS ListObjects 用于发现 `--root` 下的 `*.lance` 表。
"""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


LAKE_KEYS = ("LAKE_ENDPOINT", "LAKE_ACCESS_KEY", "LAKE_SECRET_KEY", "LAKE_SESSION_TOKEN")
SECRET_KEYS = ("LAKE_ACCESS_KEY", "LAKE_SECRET_KEY", "LAKE_SESSION_TOKEN")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
API_PREFIX = "/catalog/v1"
BOS_REGIONS = ("bj", "bd", "gz", "su", "yq", "cd", "hkg", "fwh")
DATA_LAKE_REGIONS = ("bj",)
DEFAULT_LAKE_ENDPOINT = "http://aihc-dl.bj.baidubce.com"


def _strip_quotes(value):
    """去掉环境文件中的一层单引号或双引号。

    Args:
        value: 等号右侧原始文本。

    Returns:
        去掉换行和成对引号后的值。
    """
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def load_lake_env(path):
    """读取数据湖环境文件，只解析规定的键，不执行其中的 Shell 代码。

    Args:
        path: lake.env 路径；为空时返回空字典。

    Returns:
        环境变量字典。

    Raises:
        SystemExit: 文件不可读或包含非法内容。
    """
    if not path:
        return {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise SystemExit("cannot read lake env file %s: %s" % (path, error)) from error
    values = {}
    for lineno, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_LINE_RE.match(line)
        if not match:
            raise SystemExit("invalid lake env line %s:%d" % (path, lineno))
        key, value = match.groups()
        if key not in LAKE_KEYS:
            continue
        value = _strip_quotes(value)
        if "\x00" in value or "\r" in value or "\n" in value:
            raise SystemExit("invalid lake env value at %s:%d" % (path, lineno))
        values[key] = value
    return values


def effective_env(env_file):
    """合并进程环境与环境文件，并补齐默认 endpoint 与复用的 AIHC 凭据。

    显式设置优先；未设置 LAKE_ENDPOINT 时默认使用 bj 控制面；未设置
    LAKE_ACCESS_KEY / LAKE_SECRET_KEY 时复用 AIHC_AK / AIHC_SK。

    Args:
        env_file: lake.env 路径。

    Returns:
        包含 LAKE_* 配置的环境变量字典。
    """
    values = load_lake_env(env_file)
    for key in LAKE_KEYS:
        if os.environ.get(key):
            values[key] = os.environ[key]
    values.setdefault("LAKE_ENDPOINT", DEFAULT_LAKE_ENDPOINT)
    values["LAKE_ENDPOINT"] = values.get("LAKE_ENDPOINT") or DEFAULT_LAKE_ENDPOINT
    if not values.get("LAKE_ACCESS_KEY") and os.environ.get("AIHC_AK"):
        values["LAKE_ACCESS_KEY"] = os.environ["AIHC_AK"]
    if not values.get("LAKE_SECRET_KEY") and os.environ.get("AIHC_SK"):
        values["LAKE_SECRET_KEY"] = os.environ["AIHC_SK"]
    return values


def endpoint_host(endpoint):
    """提取控制面地址的 scheme 和主机，不输出可能含密钥的 query。

    Args:
        endpoint: 数据湖控制面地址。

    Returns:
        scheme://host 形式的地址；无法解析时返回空字符串。
    """
    if not endpoint:
        return ""
    parsed = urllib.parse.urlsplit(endpoint)
    return "%s://%s" % (parsed.scheme, parsed.netloc) if parsed.scheme and parsed.netloc else ""


def validate_target(args):
    """校验登记目标参数。

    Args:
        args: 命令行参数。

    Raises:
        SystemExit: 目标缺少必填字段或包含不合法值。
    """
    if not isinstance(args.root, str) or not args.root.strip() or any(c in args.root for c in "\r\n\x00"):
        raise SystemExit("--root must be a non-empty Lance URI or path")
    for label, value in (("--catalog", args.catalog), ("--database", args.database),
                         ("--name-prefix", args.name_prefix)):
        if not isinstance(value, str) or not NAME_RE.match(value):
            raise SystemExit("%s must match [A-Za-z0-9][A-Za-z0-9_.-]{0,127}" % label)
    if args.wait < 0 or args.wait > 86400:
        raise SystemExit("--wait must be between 0 and 86400 seconds")


def _uri_encode(text, encode_slash):
    """按 bce-auth-v1 规则做 URI 编码。

    Args:
        text: 待编码字符串。
        encode_slash: 是否编码 "/"。

    Returns:
        编码后的字符串。
    """
    out = []
    for byte in text.encode("utf-8"):
        ch = chr(byte)
        if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch in "-_.~":
            out.append(ch)
        elif ch == "/" and not encode_slash:
            out.append("/")
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def _hmac_hex(key, msg):
    """计算 HMAC-SHA256 十六进制摘要。

    Args:
        key: HMAC 密钥。
        msg: 待签名消息。

    Returns:
        十六进制摘要字符串。
    """
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def sign_headers(method, host, path, ak, sk, query=None, session_token=None, headers=None, expire=1800):
    """生成 bce-auth-v1 签名请求头。

    Args:
        method: HTTP 方法。
        host: 请求主机（host[:port]）。
        path: 请求路径（不含 query）。
        ak: Access Key。
        sk: Secret Key。
        query: 查询参数字典。
        session_token: STS 临时凭证 token，可为空。
        headers: 需要一并发送并参与签名的头（host / x-bce-date 会自动补上）。
        expire: 签名有效期（秒）。

    Returns:
        包含 Host / x-bce-date / Authorization 的请求头字典。
    """
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    all_headers = {"host": host, "x-bce-date": ts, **(headers or {})}
    signed_names = sorted(all_headers)
    canonical_headers = "\n".join(
        "%s:%s" % (name, _uri_encode(all_headers[name].strip(), True)) for name in signed_names)
    canonical_query = "&".join(
        "%s=%s" % (_uri_encode(k, True), _uri_encode(str(v), True)) for k, v in sorted((query or {}).items()))
    canonical = "\n".join([method.upper(), _uri_encode(path, False), canonical_query, canonical_headers])
    sign_key = _hmac_hex(sk, "bce-auth-v1/%s/%s/%d" % (ak, ts, expire))
    auth = "bce-auth-v1/%s/%s/%d/%s/%s" % (
        ak, ts, expire, ";".join(signed_names), _hmac_hex(sign_key, canonical))
    out = {"Host": host, "x-bce-date": ts, "Authorization": auth}
    for name in signed_names:
        if name not in ("host", "x-bce-date"):
            out[name] = all_headers[name]
    if session_token:
        out["x-bce-security-token"] = session_token
    return out


def post_json(endpoint, path, body, creds, timeout=30):
    """向数据湖控制面发送一次签名 POST 请求。

    Args:
        endpoint: 数据湖控制面地址。
        path: 接口路径，如 /catalog/v1/catalog/list。
        body: 请求体。
        creds: 含 ak / sk / session_token 的凭据。
        timeout: 超时秒数。

    Returns:
        (HTTP 状态码, 解析后的 JSON 字典)。
    """
    host = endpoint.split("://", 1)[-1].split("/", 1)[0]
    base = endpoint.split("://", 1)[0] if "://" in endpoint else "http"
    headers = sign_headers("POST", host, path, creds["ak"], creds["sk"],
                           session_token=creds.get("session_token"),
                           headers={"content-type": "application/json", "x-catalog-source": "openapi"})
    req = urllib.request.Request("%s://%s%s" % (base, host, path),
                                 data=json.dumps(body or {}).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code, raw = resp.getcode(), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        code, raw = error.code, error.read().decode("utf-8", errors="replace")
    try:
        return code, json.loads(raw) if raw.strip() else {}
    except ValueError:
        return code, {"raw": raw}


def _find(obj, key):
    """在嵌套 dict/list 里找第一个名为 key 的标量字段。

    Args:
        obj: 待搜索的响应对象。
        key: 字段名。

    Returns:
        找到的标量值；未找到时返回 None。
    """
    if isinstance(obj, dict):
        if key in obj and not isinstance(obj[key], (dict, list)):
            return obj[key]
        values = obj.values()
    elif isinstance(obj, list):
        values = obj
    else:
        return None
    for value in values:
        got = _find(value, key)
        if got is not None:
            return got
    return None


def _unwrap(response):
    """openapi 裸响应或 console 外壳（{result: ...}）都拆出业务体。

    Args:
        response: 响应字典。

    Returns:
        业务体字典。
    """
    if isinstance(response, dict) and isinstance(response.get("result"), dict):
        return response["result"]
    return response


def _list_items(response, list_key):
    """从列表接口响应里取列表字段。

    Args:
        response: 列表接口响应。
        list_key: 列表字段名，如 catalogs / databases / tables。

    Returns:
        列表；缺失时返回空列表。
    """
    body = _unwrap(response)
    if isinstance(body, dict) and isinstance(body.get(list_key), list):
        return body[list_key]
    found = _find(body, list_key)
    return found if isinstance(found, list) else []


class LakeApi(object):
    """数据湖 OpenAPI 的幂等封装：同名资源已存在就复用。"""

    def __init__(self, endpoint, creds):
        """记录控制面地址与凭据。

        Args:
            endpoint: 数据湖控制面地址。
            creds: 含 ak / sk / session_token 的凭据字典。
        """
        self.endpoint = endpoint.rstrip("/")
        self.creds = creds

    def _post(self, path, body):
        """发送控制面 POST 请求。

        Args:
            path: 去掉 /catalog/v1 前缀的接口路径。
            body: 请求体。

        Returns:
            (HTTP 状态码, JSON 字典)。
        """
        return post_json(self.endpoint, API_PREFIX + "/" + path.lstrip("/"), body, self.creds)

    def _ensure(self, create, body, list_path, list_body, list_key, id_key):
        """先尝试创建，失败时按名称从列表接口复用已存在的资源。

        Args:
            create: 创建接口路径。
            body: 创建请求体。
            list_path: 列表接口路径。
            list_body: 列表请求体。
            list_key: 列表响应中的列表字段名。
            id_key: 资源 ID 字段名。

        Returns:
            资源 ID。

        Raises:
            RuntimeError: 创建失败且列表中找不到同名资源，或同名表指向不同路径。
        """
        code, response = self._post(create, body)
        if code == 200:
            return _find(response, id_key)
        code_list, listed = self._post(list_path, list_body)
        if code_list == 200:
            for item in _list_items(listed, list_key):
                if item.get("name") == body["name"]:
                    if id_key == "tableId" and "path" in body and \
                            item.get("path", "").rstrip("/") != body["path"].rstrip("/"):
                        raise RuntimeError(
                            "表 %s 已存在且指向 %s，与 %s 不同" % (body["name"], item.get("path"), body["path"]))
                    return item[id_key]
        raise RuntimeError("%s -> %s %s" % (create, code, json.dumps(response, ensure_ascii=False)[:300]))

    def catalog(self, name, path):
        """确保 catalog 存在并返回 catalogId。

        Args:
            name: catalog 名称。
            path: 新建 catalog 时使用的 BOS 路径。

        Returns:
            catalogId 字符串。
        """
        return self._ensure("catalog/create", {"name": name, "path": path.rstrip("/") + "/"},
                            "catalog/list", {"pageNo": 1, "pageSize": 200}, "catalogs", "catalogId")

    def database(self, catalog_id, name):
        """确保 database 存在并返回 databaseId。

        Args:
            catalog_id: 所属 catalog 的 ID。
            name: database 名称。

        Returns:
            databaseId 字符串。
        """
        return self._ensure("database/create", {"catalogId": catalog_id, "name": name},
                            "database/list", {"catalogId": catalog_id, "pageNo": 1, "pageSize": 200},
                            "databases", "databaseId")

    def table(self, catalog_id, database_id, name, path, comment):
        """确保表元数据存在并返回 tableId。

        Args:
            catalog_id: 所属 catalog 的 ID。
            database_id: 所属 database 的 ID。
            name: 表名。
            path: Lance 表的 bos:// 路径。
            comment: 表注释。

        Returns:
            tableId 字符串。
        """
        # managedMode=2：登记已经写好的 Lance 表；建表后服务端自动首扫
        return self._ensure("table/create",
                            {"catalogId": catalog_id, "databaseId": database_id, "name": name,
                             "path": path, "format": 1, "managedMode": 2, "comment": comment},
                            "table/list", {"databaseId": database_id, "pageNo": 1, "pageSize": 200},
                            "tables", "tableId")

    def version(self, table_id):
        """查询表当前扫描版本号。

        Args:
            table_id: 表 ID。

        Returns:
            currentVersion 整数；查询失败时返回 0。
        """
        code, response = self._post("table/get", {"tableId": table_id})
        return int(_find(response, "currentVersion") or 0) if code == 200 else 0

    def wait_scanned(self, table_ids, wait_s):
        """轮询等待表首扫完成（currentVersion >= 1）。

        Args:
            table_ids: 表 ID 列表。
            wait_s: 最长等待秒数。

        Returns:
            仍未完成首扫的表 ID 列表。
        """
        deadline, pending = time.time() + wait_s, set(table_ids)
        while pending and time.time() < deadline:
            pending = {t for t in pending if self.version(t) < 1}
            if pending:
                time.sleep(5)
        return sorted(pending)


def _s3_uri(uri):
    """把 URI 转成 s3:// 形式并去掉末尾斜杠。

    Args:
        uri: bos:// 或 s3:// URI。

    Returns:
        s3:// 形式的 URI。
    """
    return "s3://" + uri.split("://", 1)[1].rstrip("/") if "://" in uri else uri.rstrip("/")


def _bos_uri(uri):
    """把 URI 转成 bos:// 形式。

    Args:
        uri: bos:// 或 s3:// URI。

    Returns:
        bos:// 形式的 URI。
    """
    return "bos://" + uri.split("://", 1)[1] if "://" in uri else uri


def _name(*parts):
    """把名称片段拼成合法的表名（小写、非字母数字替换为下划线）。

    Args:
        *parts: 名称片段。

    Returns:
        拼接后的表名。
    """
    return re.sub(r"[^A-Za-z0-9_]+", "_", "__".join(p for p in parts if p)).strip("_").lower()


def parse_bos_uri(uri):
    """把 bos:// 或 s3:// 地址解析成 (bucket, key)。

    Args:
        uri: BOS 地址。

    Returns:
        (bucket, key) 二元组。

    Raises:
        SystemExit: 地址不是 URI 或缺少 bucket。
    """
    if "://" not in uri:
        raise SystemExit("--root must be a bos:// or s3:// URI: %s" % uri)
    rest = uri.split("://", 1)[1]
    bucket, _, key = rest.partition("/")
    if not bucket:
        raise SystemExit("--root has no bucket: %s" % uri)
    return bucket, key.strip("/")


def detect_endpoint_region(endpoint):
    """从数据湖 endpoint 主机名中识别地域标记。

    Args:
        endpoint: 数据湖控制面地址。

    Returns:
        识别到的地域缩写（如 bj）；无法识别时返回空字符串。
    """
    host = urllib.parse.urlsplit(endpoint or "").netloc
    for part in host.split("."):
        if part in BOS_REGIONS:
            return part
    return ""


def validate_endpoint_region(endpoint):
    """校验数据湖 endpoint 地域是否符合当前服务支持范围（目前仅 bj）。

    Args:
        endpoint: 数据湖控制面地址。

    Raises:
        SystemExit: endpoint 的地域标记存在且不在 DATA_LAKE_REGIONS 内。
    """
    region = detect_endpoint_region(endpoint)
    if region and region not in DATA_LAKE_REGIONS:
        raise SystemExit(
            "data lake currently only supports region bj (%s); got endpoint region %r: %s"
            % (DEFAULT_LAKE_ENDPOINT, region, endpoint_host(endpoint)))


def bos_region(endpoint, override=None):
    """推断 BOS 地域：优先 --bos-region，其次环境变量，再从数据湖 endpoint 主机名中取地域。

    Args:
        endpoint: 数据湖控制面地址。
        override: 显式指定的 BOS 地域。

    Returns:
        地域缩写，默认 bj。
    """
    if override:
        return override
    if os.environ.get("BOS_REGION"):
        return os.environ["BOS_REGION"].strip()
    region = detect_endpoint_region(endpoint)
    return region or "bj"


def bos_list(host, prefix, delimiter, creds, timeout=30):
    """调用 BOS ListObjects 列举一层前缀，返回 (对象 key 列表, 子前缀列表)。

    Args:
        host: BOS 访问域名。
        prefix: 列举前缀。
        delimiter: 分隔符。
        creds: 含 ak / sk / session_token 的凭据字典。
        timeout: 超时秒数。

    Returns:
        (对象 key 列表, 子前缀列表)。

    Raises:
        SystemExit: BOS 返回非 2xx 响应。
    """
    keys, prefixes, marker = [], [], ""
    while True:
        query = {"prefix": prefix, "delimiter": delimiter, "max-keys": "1000"}
        if marker:
            query["marker"] = marker
        headers = sign_headers("GET", host, "/", creds["ak"], creds["sk"], query=query,
                               session_token=creds.get("session_token"),
                               headers={"content-type": "application/json"})
        url = "https://%s/?%s" % (host, urllib.parse.urlencode(query))
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:200]
            raise SystemExit("BOS ListObjects failed: HTTP %s %s" % (error.code, detail))
        next_marker = ""
        if raw.lstrip().startswith("{"):
            data = json.loads(raw)
            keys += [c.get("key", "") for c in data.get("contents") or [] if c.get("key")]
            prefixes += [c.get("prefix", "") for c in data.get("commonPrefixes") or [] if c.get("prefix")]
            truncated = bool(data.get("isTruncated"))
            next_marker = data.get("nextMarker") or ""
        else:
            keys += re.findall(r"<Key>(.*?)</Key>", raw)
            prefixes += re.findall(r"<CommonPrefixes>.*?<Prefix>(.*?)</Prefix>.*?</CommonPrefixes>", raw, re.S)
            truncated = re.search(r"<IsTruncated>true</IsTruncated>", raw) is not None
            found = re.search(r"<NextMarker>(.*?)</NextMarker>", raw)
            next_marker = found.group(1) if found else ""
        if not truncated:
            break
        if next_marker:
            marker = next_marker
        elif keys:
            marker = keys[-1]
        else:
            break
    return keys, prefixes


def discover_tables(root, creds, region):
    """发现 root 下所有 Lance 表，返回相对 root 的路径列表。

    Args:
        root: Lance 表或目录的 bos:// / s3:// 地址。
        creds: 含 ak / sk / session_token 的凭据字典。
        region: BOS 地域缩写。

    Returns:
        相对 root 的 Lance 表路径列表；root 本身是表时返回 [""]。
    """
    s3_root = _s3_uri(root)
    if s3_root.endswith(".lance"):
        return [""]
    bucket, key = parse_bos_uri(s3_root)
    host = "%s.%s.bcebos.com" % (bucket, region)
    base = key + "/" if key else ""
    found, queue = [], [base]
    while queue:
        prefix = queue.pop(0)
        _, sub_prefixes = bos_list(host, prefix, "/", creds)
        for sub in sub_prefixes:
            name = sub.rstrip("/")
            if name.endswith(".lance"):
                found.append(name[len(base):] if base and name.startswith(base) else name)
            elif name.count("/") - base.count("/") < 4:
                queue.append(sub)
    return sorted(set(found))


def table_name(name_prefix, root, relative):
    """按「前缀 + 相对路径各段」生成表名。

    Args:
        name_prefix: 表名前缀。
        root: 登记根路径。
        relative: 相对 root 的表路径（root 本身是表时为空字符串）。

    Returns:
        规范化后的表名。
    """
    if relative:
        parts = [p[:-len(".lance")] if p.endswith(".lance") else p for p in relative.split("/") if p]
    else:
        parts = [_s3_uri(root).rsplit("/", 1)[-1][:-len(".lance")]]
    return _name(name_prefix, *parts)


def fingerprint(args, env_values):
    """计算绑定目标和控制面地址的确认指纹。

    Args:
        args: 已校验的命令行参数。
        env_values: 当前 LAKE_* 环境配置。

    Returns:
        SHA-256 前 16 位指纹。
    """
    payload = {
        "root": args.root,
        "catalog": args.catalog,
        "database": args.database,
        "namePrefix": args.name_prefix,
        "wait": args.wait,
        "action": "lake-register.tables.v2",
        "endpoint": endpoint_host(env_values.get("LAKE_ENDPOINT", "")),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def preview(args, env_values):
    """构造不含凭据的登记预览。

    Args:
        args: 命令行参数。
        env_values: 当前 LAKE_* 环境配置。

    Returns:
        可输出给用户确认的预览字典。
    """
    missing = ["LAKE_ENDPOINT", "LAKE_ACCESS_KEY", "LAKE_SECRET_KEY"]
    missing = [key for key in missing if not env_values.get(key)]
    return {
        "preview": True,
        "action": "lake-register.tables",
        "api": ["/catalog/v1/catalog/create|list", "/catalog/v1/database/create|list",
                "/catalog/v1/table/create|list|get"],
        "root": args.root,
        "catalog": args.catalog,
        "database": args.database,
        "namePrefix": args.name_prefix,
        "waitSeconds": args.wait,
        "endpointHost": endpoint_host(env_values.get("LAKE_ENDPOINT", "")),
        "endpointRegion": detect_endpoint_region(env_values.get("LAKE_ENDPOINT", "")) or "bj",
        "supportedRegions": list(DATA_LAKE_REGIONS),
        "endpointHint": ("data lake currently only supports bj; default endpoint " + DEFAULT_LAKE_ENDPOINT),
        "hasAccessKey": bool(env_values.get("LAKE_ACCESS_KEY")),
        "hasSecretKey": bool(env_values.get("LAKE_SECRET_KEY")),
        "missing": missing,
        "ready": not missing,
        "fingerprint": fingerprint(args, env_values),
        "note": "creating catalog/database/table metadata is a data-lake write; use --confirm <fingerprint>",
    }


def run_register(args, env_values):
    """执行登记并打印结果 JSON。

    Args:
        args: 已确认的命令行参数。
        env_values: 完整的数据湖环境配置。

    Returns:
        0 表示登记成功。

    Raises:
        SystemExit: 找不到 Lance 表。
        RuntimeError: 数据湖接口返回错误或同名表指向不同路径。
    """
    endpoint = env_values["LAKE_ENDPOINT"]
    creds = {"ak": env_values["LAKE_ACCESS_KEY"], "sk": env_values["LAKE_SECRET_KEY"],
             "session_token": env_values.get("LAKE_SESSION_TOKEN")}
    region = bos_region(endpoint, getattr(args, "bos_region", None))
    root_s3 = _s3_uri(args.root)
    tables_found = discover_tables(args.root, creds, region)
    if not tables_found:
        raise SystemExit("%s: no *.lance tables" % root_s3)

    api = LakeApi(endpoint, creds)
    catalog_id = api.catalog(args.catalog, args.catalog_path or root_s3.rsplit("/", 1)[0])
    database_id = api.database(catalog_id, args.database)
    tables = {}
    for relative in tables_found:
        uri_s3 = "%s/%s" % (root_s3, relative) if relative else root_s3
        uri_bos = _bos_uri(uri_s3)
        name = table_name(args.name_prefix, args.root, relative)
        table_id = api.table(catalog_id, database_id, name, uri_bos, args.comment or relative or name)
        tables[uri_bos] = {"tableId": table_id, "name": name, "database": args.database}

    unscanned = api.wait_scanned([t["tableId"] for t in tables.values()], args.wait)
    result = {"catalog": args.catalog, "catalogId": catalog_id, "database": args.database,
              "databaseId": database_id, "tables": tables, "unscanned": unscanned}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def build_parser():
    """构造命令行参数解析器。

    Returns:
        配置好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="register Lance tables into an AIHC data lake catalog")
    parser.add_argument("--root", required=True, help="Lance table URI or directory to scan")
    parser.add_argument("--catalog", required=True, help="data lake catalog name; created if absent")
    parser.add_argument("--database", required=True, help="database name; created if absent")
    parser.add_argument("--name-prefix", required=True, help="table name prefix for scanned Lance tables")
    parser.add_argument("--wait", type=int, default=120, help="seconds to wait for the initial scan (default 120)")
    parser.add_argument("--catalog-path", default=None,
                        help="BOS path when creating the catalog; defaults to parent of root")
    parser.add_argument("--comment", default="", help="table comment")
    parser.add_argument("--bos-region", default=None,
                        help="BOS region for listing Lance tables (default: from LAKE_ENDPOINT)")
    parser.add_argument("--lake-env-file", help="path to lake.env containing LAKE_ENDPOINT/AK/SK")
    parser.add_argument("--confirm", metavar="FINGERPRINT",
                        help="execute only if this matches the preview fingerprint")
    return parser


def main(argv=None):
    """输出登记预览，或在确认指纹匹配后执行登记。

    Args:
        argv: 可选命令行参数；省略时读取 sys.argv。

    Returns:
        预览返回 2；执行返回 0。

    Raises:
        SystemExit: 参数非法、凭据缺失或确认指纹不匹配。
    """
    args = build_parser().parse_args(argv)
    validate_target(args)
    env_values = effective_env(args.lake_env_file)
    validate_endpoint_region(env_values.get("LAKE_ENDPOINT", ""))
    plan = preview(args, env_values)
    if not args.confirm:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 2
    if args.confirm != plan["fingerprint"]:
        raise SystemExit("confirmation fingerprint does not match the current registration plan")
    if not plan["ready"]:
        raise SystemExit("missing lake credentials: %s" % ", ".join(plan["missing"]))
    return run_register(args, env_values)


if __name__ == "__main__":
    sys.exit(main())
