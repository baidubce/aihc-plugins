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

"""提交并轮询 AIHC 在线算子，把结果保存为工作流共享目录中的交接文件。

脚本只依赖 Python 标准库。API Key 仅从运行时环境变量 AIHC_OPERATOR_API_KEY
读取，不写入状态文件、结果或日志。提交前持久化幂等状态；同一状态文件对应
同一请求和 clientToken，重试时不会重复购买或创建新的计费任务。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid


HOSTS = {region: f"aihc.{region}.baidubce.com" for region in
         ("bj", "bd", "gz", "su", "yq", "cd", "hkg", "fwh")}
TERMINAL = {"Succeeded", "Failed", "Timeout"}
SPECS = {
    "aihc_embodied_caption": {
        "kind": "semantic",
        "templates": {
            "embodied_action_captioning_atomic@v1",
            "embodied_action_captioning_hierarchical@v1",
            "embodied_action_captioning_hierarchical_precision@v1",
        },
    },
    "aihc_handpose_estimation": {
        "kind": "handpose",
        "templates": {"mono_video@v1", "stereo_video@v1", "stereo_world_video@v1"},
    },
    "aihc_embodied_data_inspection": {
        "kind": "inspection",
        "templates": {"data_inspect@v1"},
    },
}
SECRET_KEYS = {"authorization", "api_key", "apikey", "operator_api_key", "password", "secret", "bearer"}


def read_key() -> str:
    """读取在线算子 Bearer API Key。

    Returns:
        去除首尾空白的 API Key。

    Raises:
        SystemExit: 未设置 API Key 或 Key 为空。
    """
    key = os.getenv("AIHC_OPERATOR_API_KEY", "").strip()
    if not key:
        raise SystemExit("missing AIHC_OPERATOR_API_KEY; inject it through the runtime, not the manifest")
    return key


def _build_request(method: str, url: str, key: str, body: object | None) -> urllib.request.Request:
    """构造带 Bearer 鉴权的 HTTPS 请求。

    Args:
        method: HTTP 方法。
        url: 完整 HTTPS URL。
        key: Bearer API Key。
        body: 可选 JSON 请求体。

    Returns:
        可用于 urllib 的 Request 对象。

    Raises:
        SystemExit: URL 不是 HTTPS。
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise SystemExit("online operator endpoints and artifact URLs must use HTTPS")
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    return urllib.request.Request(url, data=data, headers=headers, method=method)


def request(method: str, url: str, key: str, body: object | None = None,
            timeout: int = 60) -> tuple[int, object]:
    """向在线算子 REST API 发请求并解析 JSON 响应。

    Args:
        method: HTTP 方法。
        url: 完整 HTTPS URL。
        key: Bearer API Key。
        body: 可选 JSON 请求体。
        timeout: HTTP 超时时间（秒）。

    Returns:
        HTTP 状态码和解析后的响应对象。

    Raises:
        SystemExit: 请求失败或响应不是 JSON。
    """
    req = _build_request(method, url, key, body)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        raw = error.read()
        status = error.code
    except (urllib.error.URLError, TimeoutError) as error:
        reason = getattr(error, "reason", str(error))
        raise SystemExit(f"online operator HTTP service unavailable: {reason}") from error
    try:
        return status, json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        return status, {"message": "response is not valid UTF-8 JSON"}


def endpoint(region: str, task_id: str | None = None) -> str:
    """构造地域对应的任务提交或查询 URL。

    Args:
        region: AIHC 地域缩写。
        task_id: 查询时的完整任务 ID；提交时省略。

    Returns:
        HTTPS API URL。

    Raises:
        SystemExit: 地域不受支持。
    """
    if region not in HOSTS:
        raise SystemExit(f"unsupported region {region}; choose one of {', '.join(HOSTS)}")
    suffix = f"/{urllib.parse.quote(task_id, safe='')}" if task_id else ""
    return f"https://{HOSTS[region]}/v1/tasks{suffix}"


def fail_response(status: int, obj: object) -> None:
    """把 HTTP 或业务失败转换成不包含密钥的安全错误。

    Args:
        status: HTTP 状态码。
        obj: 服务端响应对象。

    Raises:
        SystemExit: 响应不是成功响应。
    """
    if status >= 300:
        detail = obj if isinstance(obj, dict) else {"response": str(obj)[:400]}
        raise SystemExit(f"online operator HTTP {status}: {json.dumps(detail, ensure_ascii=False)[:800]}")
    if isinstance(obj, dict) and obj.get("code") not in (None, "", 0, 200, "200", "Success", "success"):
        raise SystemExit(f"online operator error {obj.get('code')}: {obj.get('message', '')}")


def atomic_write(path: str, data: bytes) -> None:
    """在同目录写临时文件后原子替换目标文件。

    Args:
        path: 目标文件路径。
        data: 要写入的原始字节。

    Raises:
        SystemExit: 目录创建或文件写入失败。
    """
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=".operator-", dir=target.parent)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, target)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
    except OSError as error:
        raise SystemExit(f"cannot write {target}: {error}") from error


def save_state(path: str | None, state: dict) -> None:
    """持久化安全任务状态，不写入 API Key 或预签名 URL。

    Args:
        path: 状态文件路径；为空时不落盘。
        state: 任务状态字典。
    """
    if path:
        payload = (json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        atomic_write(path, payload)


def load_state(path: str | None) -> dict:
    """读取已有任务状态，文件不存在时返回空字典。

    Args:
        path: 状态文件路径；为空时返回空字典。

    Returns:
        状态字典。

    Raises:
        SystemExit: 状态文件不是合法 JSON 对象。
    """
    if not path or not Path(path).exists():
        return {}
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SystemExit(f"invalid state file {path}: {error}") from error
    if not isinstance(state, dict):
        raise SystemExit(f"invalid state file {path}: expected a JSON object")
    return state


def _check_uri(uri: object, label: str) -> None:
    """核对在线算子输入地址为支持的 BOS 或 HTTPS 地址。

    Args:
        uri: 待检查地址。
        label: 错误信息中的字段名称。

    Raises:
        SystemExit: 地址不是字符串或协议不受支持。
    """
    if not isinstance(uri, str) or not re.match(r"^(bos://[^/\s]+/\S+|https://\S+)$", uri):
        raise SystemExit(f"{label} must be a bos://bucket/key or https:// resource URI")


def _validate_handpose(operator: dict, template: str) -> None:
    """检查手部姿态请求的视角数量、外参和世界坐标前提。

    Args:
        operator: 在线算子请求体。
        template: 已匹配的任务模板。

    Raises:
        SystemExit: 视角、IMU 或相机内参不完整。
    """
    data = operator["data"]
    inputs = data.get("input")
    if not isinstance(inputs, dict) or inputs.get("mediaType") != "video":
        raise SystemExit("handpose data.input must be a video input object")
    views = inputs.get("views")
    expected = 1 if template == "mono_video@v1" else 2
    if not isinstance(views, list) or len(views) != expected:
        raise SystemExit(f"{template} requires exactly {expected} input.views entries")
    names = set()
    for view in views:
        if not isinstance(view, dict):
            raise SystemExit("handpose input.views entries must be objects")
        _check_uri(view.get("uri"), "views[].uri")
        camera = view.get("camera")
        if not isinstance(camera, dict) or camera.get("model") != "pinhole":
            raise SystemExit("handpose views[].camera must use the pinhole model")
        missing = [key for key in ("width", "height", "fx", "fy", "cx", "cy") if key not in camera]
        if missing:
            raise SystemExit(f"handpose views[].camera missing fields: {', '.join(missing)}")
        name = view.get("name")
        if not isinstance(name, str) or name in names:
            raise SystemExit("handpose views[].name must be unique")
        names.add(name)
    if template == "stereo_world_video@v1" and not inputs.get("imu"):
        raise SystemExit("stereo_world_video@v1 requires data.input.imu")


def _validate_inspection(operator: dict) -> None:
    """检查具身数据质检请求的流、数据源和名称约束。

    Args:
        operator: 在线算子请求体。

    Raises:
        SystemExit: 流或数据源结构不符合接口约束。
    """
    inputs = operator["data"].get("input")
    if not isinstance(inputs, dict) or not isinstance(inputs.get("streams"), list):
        raise SystemExit("inspection data.input.streams must be a non-empty list")
    streams = inputs["streams"]
    if not 1 <= len(streams) <= 16:
        raise SystemExit("inspection supports 1 to 16 streams")
    names = set()
    counts = {"video": 0, "imu": 0}
    for stream in streams:
        if not isinstance(stream, dict):
            raise SystemExit("inspection streams entries must be objects")
        name = stream.get("name")
        if not isinstance(name, str) or name in names:
            raise SystemExit("inspection stream names must be unique")
        names.add(name)
        media = stream.get("mediaType")
        if media not in counts:
            raise SystemExit("inspection stream mediaType must be video or imu")
        counts[media] += 1
        has_file = "uri" in stream
        has_mcap = "source" in stream or "topic" in stream
        if has_file == has_mcap:
            raise SystemExit("inspection stream requires either uri or both source and topic")
        if has_mcap and not (stream.get("source") and stream.get("topic")):
            raise SystemExit("inspection MCAP stream requires both source and topic")
    if counts["video"] > 8 or counts["imu"] > 8:
        raise SystemExit("inspection supports at most 8 video and 8 IMU streams")
    sources = inputs.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 4:
        raise SystemExit("inspection supports at most 4 input.sources entries")


def _walk_strings(value: object, path: str = "data"):
    """递归遍历请求体，生成字段路径和字符串值。

    Args:
        value: 当前 JSON 值。
        path: 当前字段路径。

    Yields:
        字段路径和字符串值。
    """
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_strings(item, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


def validate_body(body: object) -> dict:
    """校验本地请求体，避免把明显错误或凭据发送给计费接口。

    Args:
        body: 解析后的 JSON 请求体。

    Returns:
        校验通过的请求体字典。

    Raises:
        SystemExit: 缺少字段、算子/模板不匹配、URI 非法或包含疑似凭据字段。
    """
    if not isinstance(body, dict) or not {"operatorId", "operatorVersion", "data"}.issubset(body):
        raise SystemExit("request JSON must contain operatorId, operatorVersion and data")
    if not isinstance(body.get("operatorVersion"), str) or not body["operatorVersion"]:
        raise SystemExit("operatorVersion must be a non-empty string")
    operator_id = body["operatorId"]
    spec = SPECS.get(operator_id)
    if not spec:
        raise SystemExit(f"unsupported operatorId {operator_id}")
    data = body.get("data")
    if not isinstance(data, dict):
        raise SystemExit("request JSON data must be an object")
    template = data.get("taskTemplate")
    if template not in spec["templates"]:
        raise SystemExit(f"taskTemplate {template!r} is not valid for {operator_id}")
    for path, value in _walk_strings(body):
        leaf = path.rsplit(".", 1)[-1].lower()
        if leaf in SECRET_KEYS:
            raise SystemExit(f"request JSON must not contain credential field: {path}")
        if leaf == "uri":
            _check_uri(value, path)
    output = data.get("output")
    if output is not None:
        destination = output.get("destination") if isinstance(output, dict) else None
        if destination is not None and not (isinstance(destination, str)
                                             and destination.startswith("bos://")
                                             and destination.endswith("/")):
            raise SystemExit("data.output.destination must be a bos://bucket/prefix/ directory")
    if spec["kind"] == "semantic":
        inputs = data.get("input")
        if not isinstance(inputs, dict) or inputs.get("mediaType") != "video" or not inputs.get("uri"):
            raise SystemExit("semantic data.input requires mediaType=video and one uri")
    elif spec["kind"] == "handpose":
        _validate_handpose(body, template)
    else:
        _validate_inspection(body)
    return body


def _request_digest(body: dict) -> str:
    """计算规范化请求体哈希，用于检测复用状态时的请求变化。

    Args:
        body: 请求体字典。

    Returns:
        SHA-256 十六进制摘要。
    """
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _validate_token(token: str) -> str:
    """验证 clientToken 服务端约束。

    Args:
        token: 幂等标识。

    Returns:
        合法的 token。

    Raises:
        SystemExit: 长度不是 1 到 64 或含控制字符。
    """
    if not 1 <= len(token) <= 64 or any(ord(char) < 32 or ord(char) == 127 for char in token):
        raise SystemExit("clientToken must contain 1 to 64 printable characters")
    return token


def _submit_response(args: argparse.Namespace, body: dict, state: dict) -> tuple[str, dict]:
    """提交任务并返回 taskId 和更新后的状态。

    Args:
        args: CLI 参数。
        body: 已校验的请求体。
        state: 已持久化的状态。

    Returns:
        taskId 和更新后的状态。

    Raises:
        SystemExit: 提交失败或响应缺少 taskId。
    """
    query = f"?clientToken={urllib.parse.quote(state['clientToken'], safe='')}"
    status, obj = request("POST", endpoint(args.region) + query, read_key(), body, args.timeout)
    fail_response(status, obj)
    task_id = obj.get("taskId") if isinstance(obj, dict) else None
    if not task_id:
        raise SystemExit("submit response has no taskId")
    state.update({"taskId": task_id, "requestId": obj.get("requestId"),
                  "taskStatus": obj.get("taskStatus", "Pending")})
    save_state(args.state_file, state)
    print(json.dumps({"taskId": task_id, "requestId": state["requestId"],
                      "taskStatus": state["taskStatus"]}, ensure_ascii=False), flush=True)
    return task_id, state


def prepare_task(args: argparse.Namespace) -> tuple[str, dict]:
    """恢复已有任务或提交新任务，确保同一状态文件不会重复提交。

    Args:
        args: CLI 参数。
        body: 若从请求文件提交，已校验的请求体。

    Returns:
        taskId 和最新状态字典。

    Raises:
        SystemExit: 状态与请求不匹配、token 冲突或提交失败。
    """
    body = None
    if args.request:
        try:
            raw_body = json.loads(Path(args.request).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise SystemExit(f"invalid request JSON: {error}") from error
        body = validate_body(raw_body)
    if args.task_id:
        state = load_state(args.state_file)
        state.update({"schemaVersion": "1", "region": args.region, "taskId": args.task_id})
        if body:
            state["requestSha256"] = _request_digest(body)
            state["operatorId"] = body["operatorId"]
        save_state(args.state_file, state)
        return args.task_id, state
    if not body:
        raise SystemExit("provide --request or --task-id")
    digest = _request_digest(body)
    state = load_state(args.state_file)
    if state:
        if state.get("requestSha256") not in (None, digest) or state.get("region") not in (None, args.region):
            raise SystemExit("state file belongs to a different request or region; use a new state file")
        if args.client_token and state.get("clientToken") not in (None, args.client_token):
            raise SystemExit("clientToken differs from the token stored in the state file")
        state.setdefault("requestSha256", digest)
        state.setdefault("region", args.region)
        state.setdefault("operatorId", body["operatorId"])
        if state.get("taskId"):
            save_state(args.state_file, state)
            return state["taskId"], state
        request_key = state.get("clientToken")
    else:
        request_key = args.client_token
    request_key = _validate_token(request_key or f"op-{uuid.uuid4().hex}")
    state.update({
        "schemaVersion": "1",
        "region": args.region,
        "operatorId": body["operatorId"],
        "requestSha256": digest,
        "clientToken": request_key,
        "taskStatus": "Submitting",
    })
    save_state(args.state_file, state)
    return _submit_response(args, body, state)


def poll_task(args: argparse.Namespace, task_id: str, state: dict) -> dict:
    """轮询在线算子任务，直到成功、失败、超时或达到本地等待上限。

    Args:
        args: CLI 参数。
        task_id: 提交接口返回的完整任务 ID。
        state: 用于持久化状态的任务状态字典。

    Returns:
        终态响应。

    Raises:
        SystemExit: 任务失败、超时、响应异常或等待上限到达。
    """
    started = time.monotonic()
    transient = 0
    last_status = None
    while True:
        status, obj = request("GET", endpoint(args.region, task_id), read_key(), timeout=args.timeout)
        if status == 429 or status >= 500:
            transient += 1
            print(json.dumps({"taskId": task_id, "httpStatus": status, "retry": transient},
                             ensure_ascii=False), flush=True)
            if transient > 5:
                fail_response(status, obj)
            time.sleep(args.interval)
            continue
        transient = 0
        fail_response(status, obj)
        task_status = obj.get("taskStatus") if isinstance(obj, dict) else None
        if isinstance(obj, dict) and obj.get("taskId") and obj["taskId"] != task_id:
            raise SystemExit("query returned a different taskId")
        if task_status != last_status:
            print(json.dumps({"taskId": task_id, "taskStatus": task_status}, ensure_ascii=False), flush=True)
            last_status = task_status
        state.update({"taskId": task_id, "taskStatus": task_status,
                      "taskTemplate": obj.get("taskTemplate") if isinstance(obj, dict) else None})
        save_state(args.state_file, state)
        if task_status in TERMINAL:
            if task_status != "Succeeded":
                raise SystemExit(f"online operator task {task_id} ended with {task_status}: "
                                 f"{obj.get('message', '')}")
            return obj
        if not task_status:
            raise SystemExit("query response has no taskStatus")
        if time.monotonic() - started >= args.max_wait:
            raise SystemExit(f"task {task_id} is still {task_status}; resume with --task-id or the same state file")
        time.sleep(args.interval)


def _stream_download(url: str, target_path: str, timeout: int) -> tuple[int, str]:
    """把预签名结果链接流式下载到同目录临时文件并原子替换。

    Args:
        url: 结果文件 HTTPS 预签名链接。
        target_path: 下载目标路径。
        timeout: 网络超时时间（秒）。

    Returns:
        下载字节数和 SHA-256 摘要。

    Raises:
        SystemExit: 链接不是 HTTPS、请求失败或写入失败。
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise SystemExit("artifact URL must use HTTPS")
    temporary = None
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as response:
            target = Path(target_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(prefix=".artifact-", dir=target.parent)
            total = 0
            with os.fdopen(handle, "wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    digest.update(chunk)
                    total += len(chunk)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, target)
            temporary = None
            return total, digest.hexdigest()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", str(error))
        raise SystemExit(f"artifact download failed: {reason}") from error
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _operator_kind(state: dict, result: dict) -> str:
    """确定任务对应的算子类型。

    Args:
        state: 任务状态。
        result: 查询接口响应。

    Returns:
        semantic、handpose 或 inspection。

    Raises:
        SystemExit: 无法从状态或模板判断算子类型。
    """
    operator_id = state.get("operatorId")
    if operator_id in SPECS:
        return SPECS[operator_id]["kind"]
    for spec in SPECS.values():
        if result.get("taskTemplate") in spec["templates"]:
            return spec["kind"]
    raise SystemExit("cannot identify operator kind; pass --state-file from the original submit")


def save_result(args: argparse.Namespace, state: dict, result: dict) -> None:
    """保存成功任务的结果并更新状态中的安全摘要。

    Args:
        args: CLI 参数。
        state: 任务状态。
        result: 成功的任务查询响应。

    Raises:
        SystemExit: 结果缺失、下载失败或写出失败。
    """
    state["taskStatus"] = "Succeeded"
    state["taskTemplate"] = result.get("taskTemplate", state.get("taskTemplate"))
    state["finishedAt"] = result.get("finishedAt")
    state["usage"] = result.get("usage")
    kind = _operator_kind(state, result)
    payload = result.get("result")
    if not isinstance(payload, dict):
        raise SystemExit("successful task has no result object")
    if kind == "semantic":
        raw = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
        state["resultKind"] = "inline-response"
        state["resultSha256"] = hashlib.sha256(raw).hexdigest()
        if args.result_file:
            atomic_write(args.result_file, raw)
            state["resultFile"] = args.result_file
            state["resultBytes"] = len(raw)
    else:
        artifacts = payload.get("artifacts", [])
        url = artifacts[0].get("url") if isinstance(artifacts, list) and artifacts else None
        if not url:
            raise SystemExit("successful task has no artifact URL; configure data.output.destination or retry query")
        state["resultKind"] = "artifact"
        if args.result_file:
            size, digest = _stream_download(url, args.result_file, args.timeout)
            state.update({"resultFile": args.result_file, "resultBytes": size, "resultSha256": digest})
        else:
            state["resultRemoteUrlPresent"] = True
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    if kind == "inspection":
        state["inspectionSummary"] = {
            "complete": summary.get("complete"),
            "conclusion": summary.get("conclusion"),
            "streamCount": summary.get("streamCount"),
            "failedStreamCount": summary.get("failedStreamCount"),
        }
    save_state(args.state_file, state)


def _sanitized_result(result: dict) -> dict:
    """移除响应里的预签名 URL，避免泄漏到日志。

    Args:
        result: 查询接口响应。

    Returns:
        移除 artifact URL 后的副本。
    """
    copied = json.loads(json.dumps(result, ensure_ascii=False))
    artifacts = copied.get("result", {}).get("artifacts", []) if isinstance(copied.get("result"), dict) else []
    for artifact in artifacts:
        if isinstance(artifact, dict) and "url" in artifact:
            artifact["url"] = "<presigned-url-omitted>"
    return copied


def check_inspection_gate(args: argparse.Namespace, state: dict, result: dict) -> None:
    """按质检放行策略决定工作流节点是否继续。

    Args:
        args: CLI 参数。
        state: 任务状态。
        result: 成功的任务查询响应。

    Raises:
        SystemExit: 质检不完整或结论未达到放行策略。
    """
    kind = _operator_kind(state, result)
    if kind != "inspection":
        return
    summary = result.get("result", {}).get("summary", {})
    complete = summary.get("complete") is True
    conclusion = summary.get("conclusion")
    allowed = {"pass"} if args.inspection_gate == "pass" else {"pass", "warn"}
    passed = complete and conclusion in allowed
    state["inspectionGate"] = {
        "policy": args.inspection_gate,
        "complete": complete,
        "conclusion": conclusion,
        "allowed": passed,
    }
    save_state(args.state_file, state)
    if not passed:
        raise SystemExit(f"inspection gate blocked output: complete={complete}, conclusion={conclusion}, "
                         f"policy={args.inspection_gate}; report retained for triage")


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。

    Returns:
        配置好的 ArgumentParser。
    """
    parser = argparse.ArgumentParser(description="submit, resume and collect an AIHC online operator task")
    parser.add_argument("--region", choices=sorted(HOSTS), default="bj")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--request", help="JSON request body; submits a new task")
    source.add_argument("--task-id", help="existing full taskId to resume polling")
    parser.add_argument("--state-file", help="task state file; makes retries idempotent")
    parser.add_argument("--client-token", default=None, help="stable idempotency token for a new request")
    parser.add_argument("--result-file", help="handoff path for the artifact or inline response")
    parser.add_argument("--inspection-gate", choices=("pass", "warn"), default="pass",
                        help="allowed final QC conclusion; incomplete reports always block")
    parser.add_argument("--interval", type=float, default=15, help="poll and transient retry interval (seconds)")
    parser.add_argument("--max-wait", type=int, default=3600, help="maximum polling time (seconds)")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout (seconds)")
    return parser


def main(argv: list[str] | None = None) -> int:
    """执行提交或恢复、轮询、结果落盘和质检放行。

    Args:
        argv: 可选命令行参数；省略时读取 sys.argv。

    Returns:
        成功返回 0。

    Raises:
        SystemExit: 参数不合法、任务失败、质检阻断或文件错误。
    """
    args = build_parser().parse_args(argv)
    if args.interval <= 0 or args.max_wait < 0 or args.timeout <= 0:
        raise SystemExit("--interval and --timeout must be positive; --max-wait must be non-negative")
    task_id, state = prepare_task(args)
    result = poll_task(args, task_id, state)
    save_result(args, state, result)
    check_inspection_gate(args, state, result)
    if not args.result_file:
        print(json.dumps(_sanitized_result(result), ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"taskId": task_id, "taskStatus": "Succeeded", "resultFile": args.result_file,
                          "resultKind": state.get("resultKind"), "resultSha256": state.get("resultSha256")},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
