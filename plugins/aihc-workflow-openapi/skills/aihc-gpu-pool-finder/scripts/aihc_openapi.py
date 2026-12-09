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

"""百舸（AIHC）公开 OpenAPI 的只读最小客户端：bce-auth-v1 签名 + urllib，只依赖标准库。

地址是 https://aihc.<region>.baidubce.com/?action=<Action>，凭证按 load_aksk 的顺序查找，不打印。
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HOST_TEMPLATE = "aihc.{region}.baidubce.com"
REGION_ALIASES = {"beijing": "bj", "北京": "bj", "suzhou": "su", "苏州": "su"}
REGION_PATTERN = re.compile(r"^[a-z]+$")
REQUEST_ID_PATTERN = re.compile(r"[;,]?\s*RequestId:\s*[0-9a-fA-F-]+", re.IGNORECASE)
DEFAULT_AKSK_PATH = "~/.aihc/aksk.yaml"
SIGN_EXPIRATION_SECONDS = 1800
REQUEST_TIMEOUT_SECONDS = 60
RETRIES = 3
RETRY_DELAY_SECONDS = 2
RETRY_HTTP_CODES = (429, 500, 502, 503, 504)
NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)


class AihcApiError(Exception):
    """接口返回非 2xx、业务错误码，或重试后网络仍不通。"""


def normalize_region(name: str) -> str:
    """把地域写法统一成接口用的缩写（bj、su 等）。

    Args:
        name: 用户给的地域，如 bj、su、suzhou、苏州

    Returns:
        地域缩写

    Raises:
        ValueError: 不是合法的地域写法
    """
    region = REGION_ALIASES.get(name.strip().lower(), name.strip().lower())
    if not REGION_PATTERN.match(region):
        raise ValueError(f"地域写法不对：{name}（例如 bj、su）")
    return region


def read_aksk_file(path: str, account: str | None) -> tuple[str, str]:
    """读 ~/.aihc/aksk.yaml 格式的凭证文件：顶层 `<账号>:`，下面缩进的 `ak:` / `sk:` 两行。

    只做最小解析，不依赖 PyYAML。没指定账号且文件里只有一个账号时用这一个。

    Args:
        path: 文件路径
        account: 顶层账号 key，可为 None

    Returns:
        (ak, sk)

    Raises:
        ValueError: 文件不存在、账号不唯一或缺 ak/sk
    """
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        raise ValueError(f"凭证文件不存在：{path}")
    entries, current = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if not line[0].isspace():
                current = line.split(":", 1)[0].strip()
                entries.setdefault(current, {})
            elif current and ":" in line:
                key, value = line.split(":", 1)
                entries[current][key.strip()] = value.split(" #", 1)[0].strip().strip("'\"")
    if account is None:
        if len(entries) != 1:
            raise ValueError(f"凭证文件 {path} 里有 {len(entries)} 个账号，用 --account 指定")
        account = next(iter(entries))
    entry = entries.get(account) or {}
    if not entry.get("ak") or not entry.get("sk"):
        raise ValueError(f"凭证文件 {path} 里没有账号 {account} 的 ak / sk")
    return entry["ak"], entry["sk"]


def load_aksk(aksk_path: str | None = None, account: str | None = None) -> tuple[str, str]:
    """查找凭证：--aksk 文件 > BCE_AK/BCE_SK > AIHC_AK/AIHC_SK > AIHC_AKSK_PATH 或 ~/.aihc/aksk.yaml。

    Args:
        aksk_path: 显式指定的凭证文件
        account: 凭证文件里的顶层账号 key

    Returns:
        (ak, sk)

    Raises:
        ValueError: 都找不到
    """
    if aksk_path:
        return read_aksk_file(aksk_path, account)
    for ak_name, sk_name in (("BCE_AK", "BCE_SK"), ("AIHC_AK", "AIHC_SK")):
        if os.environ.get(ak_name) and os.environ.get(sk_name):
            return os.environ[ak_name], os.environ[sk_name]
    path = os.environ.get("AIHC_AKSK_PATH") or DEFAULT_AKSK_PATH
    if os.path.isfile(os.path.expanduser(path)):
        return read_aksk_file(path, account)
    raise ValueError("没有找到凭证：设置环境变量 BCE_AK / BCE_SK 或 AIHC_AK / AIHC_SK，或用 --aksk 指定文件")


def uri_encode(value, safe: str = "-_.~") -> str:
    """BCE 规范编码：字母数字和 safe 里的字符不编码，其余按 UTF-8 字节 %XX。

    Args:
        value: 待编码值，非 str 先转成 str
        safe: 额外不编码的字符

    Returns:
        编码后的字符串
    """
    return urllib.parse.quote(str(value), safe=safe)


def sign(ak: str, sk: str, method: str, path: str, params: dict, headers: dict) -> str:
    """生成 bce-auth-v1 签名，签全部请求头。

    Args:
        ak: Access Key
        sk: Secret Key
        method: HTTP 方法
        path: 请求路径
        params: 查询参数
        headers: 小写键的请求头，须含 host 和 x-bce-date

    Returns:
        Authorization 头的值
    """
    prefix = f"bce-auth-v1/{ak}/{headers['x-bce-date']}/{SIGN_EXPIRATION_SECONDS}"
    sign_key = hmac.new(sk.encode(), prefix.encode(), hashlib.sha256).hexdigest()
    query = "&".join(sorted(f"{uri_encode(k)}={uri_encode(v)}" for k, v in params.items()))
    names = sorted(headers)
    canonical_headers = "\n".join(f"{uri_encode(k)}:{uri_encode(str(headers[k]).strip())}" for k in names)
    canonical_request = "\n".join([method, uri_encode(path, safe="/-_.~"), query, canonical_headers])
    signature = hmac.new(sign_key.encode(), canonical_request.encode(), hashlib.sha256).hexdigest()
    return f"{prefix}/{';'.join(names)}/{signature}"


def error_summary(code: int, text: str) -> str:
    """从错误返回里取 code 和 message，去掉 requestId。

    Args:
        code: HTTP 状态码
        text: 返回原文

    Returns:
        一行错误摘要
    """
    try:
        body = json.loads(text)
    except ValueError:
        return f"HTTP {code}: {text.strip()[:200]}"
    if isinstance(body, dict):
        message = REQUEST_ID_PATTERN.sub("", str(body.get("message") or body.get("msg") or ""))
        return f"HTTP {code}: {body.get('code')} {message}".strip()
    return f"HTTP {code}"


class AihcClient(object):
    """单个地域的公开 OpenAPI 客户端。"""

    def __init__(self, region: str, ak: str, sk: str) -> None:
        """初始化客户端。

        Args:
            region: 地域缩写
            ak: Access Key
            sk: Secret Key
        """
        self.region = region
        self.host = HOST_TEMPLATE.format(region=region)
        self.ak = ak
        self.sk = sk

    def _request(self, action: str, params: dict) -> tuple[int, str]:
        """发一次签名 GET 请求。

        Args:
            action: 接口名
            params: 查询参数（不含 action）

        Returns:
            (HTTP 状态码, 返回原文)
        """
        query = {"action": action, **{k: str(v) for k, v in params.items()}}
        headers = {
            "host": self.host,
            "content-type": "application/json",
            "x-bce-date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": "v2",
        }
        headers["authorization"] = sign(self.ak, self.sk, "GET", "/", query, headers)
        url = f"https://{self.host}/?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def call(self, action: str, params: dict | None = None) -> dict:
        """调一个只读接口；网络错误、429 和 5xx 重试，其余错误直接抛出。

        Args:
            action: 接口名，如 DescribeResourcePools
            params: 查询参数

        Returns:
            返回体 JSON

        Raises:
            AihcApiError: 非 2xx、返回体带业务错误码，或重试后仍失败
        """
        last = ""
        for attempt in range(1, RETRIES + 1):
            try:
                code, text = self._request(action, params or {})
            except NETWORK_ERRORS as e:
                code, text, last = 0, "", f"网络错误 {type(e).__name__}"
            if code and code not in RETRY_HTTP_CODES:
                break
            if code:
                last = error_summary(code, text)
            if attempt < RETRIES:
                time.sleep(RETRY_DELAY_SECONDS * attempt)
        else:
            raise AihcApiError(f"{action}: {last}（已重试 {RETRIES} 次）")
        if code >= 300:
            raise AihcApiError(f"{action}: {error_summary(code, text)}")
        body = json.loads(text) if text.strip() else {}
        if isinstance(body, dict) and body.get("code") not in (None, "", 0, 200, "200", "Success", "success"):
            raise AihcApiError(f"{action}: {error_summary(code, text)}")
        return body

    def list_all(self, action: str, key: str, params: dict | None = None, page_size: int = 100,
                 max_pages: int = 100) -> list:
        """按 pageNumber 翻页取完一个列表。

        取到空页、短页，或某页第一条和之前某页相同（页参数没生效）时停止。

        Args:
            action: 接口名
            key: 返回体里列表所在的键
            params: 其他查询参数
            page_size: 每页条数
            max_pages: 最多翻几页

        Returns:
            全部条目
        """
        items, seen = [], set()
        for page in range(1, max_pages + 1):
            body = self.call(action, {**(params or {}), "pageNumber": page, "pageSize": page_size})
            rows = body.get(key) or []
            if not rows:
                break
            first = json.dumps(rows[0], sort_keys=True)
            if first in seen:
                break
            seen.add(first)
            items.extend(rows)
            if len(rows) < page_size:
                break
        return items
