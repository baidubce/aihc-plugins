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

"""百舸（AIHC）开发机与保存镜像生命周期管理工具。

支持查询同 VPC 应用型 BLB 与空闲端口、生成本地 SSH 密钥、按 spec 创建开发机（支持挂载 PFS）、
等待运行就绪、写入本地 ~/.ssh/config.d/aihc-devbox、通过 OpenAPI 提交并轮询保存镜像任务、
以及按 ID 安全删除自建开发机并复核 404。
"""
import argparse
import collections
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

import aihc_api
import bos

HOME = pathlib.Path(os.path.expanduser(os.getenv("AIHC_DEVBOX_HOME", "~/.aihc-devbox")))
STATE = HOME / "state.json"
KEY = pathlib.Path.home() / ".ssh" / "aihc_devbox"
SSH_CONF = pathlib.Path.home() / ".ssh" / "config.d" / "aihc-devbox"
FAILED_DEV_STATES = {18, 19, 20}
VPC_REGISTRY_RE = re.compile(r"^ccr-[a-z0-9]+-vpc\.cnc\.[a-z0-9]+\.baidubce\.com$")
PACK_STATUS_LABELS = {1: "初始化", 2: "运行中", 3: "制作中", 4: "推送中", 5: "完成", 30: "失败"}


def load_state() -> dict:
    """读取本地开发机台账文件。

    Returns:
        台账字典，默认含 boxes 键
    """
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"boxes": {}}


def save_state(state: dict) -> None:
    """保存本地开发机台账文件，目录权限设为 0700。

    Args:
        state: 待持久化的台账字典
    """
    HOME.mkdir(mode=0o700, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_dev_id(target: str) -> tuple[str, str]:
    """将台账名称或 dv- 实例 ID 解析为 (实例 ID, 地域)。

    Args:
        target: 台账中的开发机名称或以 dv- 开头的实例 ID

    Returns:
        (dev_instance_id, region)

    Raises:
        SystemExit: 台账中找不到对应名称时退出
    """
    state = load_state()
    if target in state.get("boxes", {}):
        box = state["boxes"][target]
        return box["id"], box.get("spec", {}).get("region", "bj")
    if target.startswith("dv-"):
        return target, "bj"
    sys.exit(f"unknown devbox '{target}': not found in {STATE} and not a dv-* ID")


def account_id(region: str = "bj") -> str:
    """从账号下已有实例或环境变量获取 accountId，不打印明文。

    Args:
        region: 地域缩写

    Returns:
        账号 ID 字符串

    Raises:
        SystemExit: 无法推断账号 ID 时退出并提示通过 BCE_ACCOUNT_ID 提供
    """
    env_acct = os.getenv("BCE_ACCOUNT_ID") or os.getenv("AIHC_ACCOUNT_ID")
    if env_acct:
        return env_acct.strip()
    rows, _ = aihc_api.list_all("DescribeDevInstances", "devInstances", region=region, page_size=100, max_pages=3)
    counts = collections.Counter(r.get("accountId") for r in rows if r.get("accountId"))
    if not counts:
        sys.exit("cannot infer accountId from existing instances; export BCE_ACCOUNT_ID=<32-hex-id>")
    return counts.most_common(1)[0][0]


def get_instance(dev_id: str, region: str = "bj") -> dict:
    """调用 DescribeDevInstance 获取开发机详情。

    Args:
        dev_id: 开发机实例 ID
        region: 地域缩写

    Returns:
        开发机详情字典

    Raises:
        RuntimeError: 接口调用失败时抛出
    """
    code, obj = aihc_api.call("DescribeDevInstance", region=region, params={"devInstanceId": dev_id})
    err = aihc_api.biz_error(code, obj)
    if err is not None:
        raise RuntimeError(err)
    return obj.get("devInstance", obj) if isinstance(obj, dict) else {}


def _pool_vpc(pool_id: str, region: str = "bj") -> str:
    """查询资源池所属的 VPC ID。

    Args:
        pool_id: 资源池 ID
        region: 地域缩写

    Returns:
        VPC ID 字符串；未查到时返回空字符串
    """
    _, obj = aihc_api.call("DescribeResourcePool", region=region, params={"resourcePoolId": pool_id})
    rp = obj.get("resourcePool", obj) if isinstance(obj, dict) else {}
    net = rp.get("network") or {}
    return (net.get("master") or {}).get("vpcId") or (net.get("pods") or {}).get("vpcId") or net.get("vpcId") or ""


def cmd_blbs(args: argparse.Namespace) -> int:
    """列出与指定资源池同 VPC 且带公网 IP 的可用应用型 BLB（自动排除 CCE/ 系统 BLB）。

    Args:
        args: 命令行参数

    Returns:
        退出码 0
    """
    vpc = _pool_vpc(args.pool, args.region)
    _, obj = aihc_api.bce("GET", f"blb.{args.region}.baidubce.com", "/v1/appblb", {"maxKeys": 1000})
    blb_list = obj.get("blbList") if isinstance(obj, dict) else []
    rows = [b for b in (blb_list or []) if b.get("vpcId") == vpc and b.get("publicIp")
            and b.get("status") == "available" and not str(b.get("name", "")).startswith("CCE/")]
    print(f"pool {args.pool} vpc={vpc}: {len(rows)} available app BLBs with public IP")
    for b in rows:
        print(f"{b['blbId']}\t{b.get('publicIp')}\t{b.get('name')}")
    return 0


def cmd_ports(args: argparse.Namespace) -> int:
    """查询指定应用型 BLB 已占用的 TCP 监听端口并给出空闲建议端口。

    Args:
        args: 命令行参数

    Returns:
        退出码 0
    """
    _, obj = aihc_api.bce("GET", f"blb.{args.region}.baidubce.com",
                          f"/v1/appblb/{args.blb}/TCPlistener", {"maxKeys": 1000})
    listeners = (obj.get("listenerList") or []) if isinstance(obj, dict) else []
    used = {x["listenerPort"] for x in listeners}
    if isinstance(obj, dict) and obj.get("isTruncated"):
        print("WARNING: listener list truncated")
    mine = {b["spec"].get("accessPort") for b in load_state()["boxes"].values() if not b.get("deletedAt")}
    free = next(p for p in range(args.start, 65535) if p not in used and p not in mine)
    print(f"{args.blb}: {len(used)} TCP listeners in use; suggest accessPort={free}")
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    """列出本地台账中未删除的自建开发机。

    Args:
        _args: 命令行参数

    Returns:
        退出码 0
    """
    for name, box in load_state()["boxes"].items():
        if box.get("deletedAt"):
            continue
        ssh = box.get("ssh") or {}
        spec = box.get("spec") or {}
        print(f"{name}\t{box.get('id')}\t{spec.get('queue')}\t{spec.get('accelType')}\t"
              f"{ssh.get('host', '-')}:{ssh.get('port', '-')}")
    return 0


def discovery_view(row: dict) -> dict:
    """投影开发机状态、池队列、GPU 和共享挂载，不返回凭据或登录信息。

    Args:
        row: 开发机列表条目或详情

    Returns:
        用于资源勘察的字段；未回读挂载时 mounts 为 None
    """
    conf = row.get("conf") or {}
    pool = conf.get("resourcePool") or {}
    resources = conf.get("resources") or row.get("resources") or {}
    volumes = conf.get("volumnConfs")
    mounts = None
    if isinstance(volumes, list):
        mounts = []
        for volume in volumes:
            if not isinstance(volume, dict):
                continue
            kind = volume.get("volumnType") or volume.get("volumeType")
            if kind not in {"pfs", "bos"}:
                continue
            source = volume.get(kind) or {}
            if not isinstance(source, dict):
                continue
            path = source.get("sourcePath")
            if not isinstance(path, str) or ("://" in path and not path.startswith("bos://")):
                path = None  # 仅展示挂载路径，不展示可能带授权的 URL。
            mounts.append({"type": kind, "instanceId": source.get("instanceId"),
                           "sourcePath": re.split(r"[?#]", path, maxsplit=1)[0] if path else path,
                           "mountPath": volume.get("mountPath"), "readOnly": volume.get("readOnly")})
    return {"id": row.get("id") or row.get("devInstanceId"), "name": row.get("name") or row.get("devInstanceName"),
            "status": row.get("status"), "region": row.get("region"),
            "pool": pool.get("resourcePoolId") or row.get("resourcePoolId"),
            "queue": pool.get("queueName") or row.get("queueName"),
            "acceleratorType": resources.get("acceleratorType"),
            "acceleratorCount": resources.get("acceleratorCount"), "mounts": mounts}


def _inventory(args: argparse.Namespace) -> tuple[list, bool]:
    """按当前身份、池和可选名称查询开发机。

    Args:
        args: 查询条件

    Returns:
        开发机列表和分页完整标志
    """
    params = {"onlyMyDevs": "true"}
    if args.pool:
        params["resourcePoolId"] = args.pool
    if args.name:
        params.update(queryKey="devInstanceName", queryVal=args.name)
    return aihc_api.list_all("DescribeDevInstances", "devInstances", region=args.region, params=params)


def cmd_inventory(args: argparse.Namespace) -> int:
    """只读查询当前身份的开发机列表，不依赖本地台账。

    Args:
        args: 地域，可选资源池与名称关键字

    Returns:
        完整查询为 0，分页未取全为 1
    """
    try:
        rows, complete = _inventory(args)
    except (RuntimeError, OSError):
        print("DescribeDevInstances failed; check region, permissions and connectivity", file=sys.stderr)
        return 1
    result = {"complete": complete, "items": [discovery_view(row) for row in rows]}
    print(aihc_api.redact(json.dumps(result, ensure_ascii=False)))
    return 0 if complete else 1


def cmd_inspect(args: argparse.Namespace) -> int:
    """按实例 ID 只读查看开发机资源和共享挂载配置。

    Args:
        args: 地域和开发机实例 ID

    Returns:
        退出码 0
    """
    try:
        result = discovery_view(get_instance(args.id, args.region))
    except (RuntimeError, OSError):
        print("DescribeDevInstance failed; check instance ID, region and permissions", file=sys.stderr)
        return 1
    print(aihc_api.redact(json.dumps(result, ensure_ascii=False)))
    return 0


def _devbox_mounts(args: argparse.Namespace) -> dict:
    """从同池开发机回读共享卷，只提供候选，不执行复用。

    Args:
        args: 地域、资源池和可选的项目名称关键字

    Returns:
        含挂载的候选实例及查询完整性
    """
    try:
        rows, complete = _inventory(args)
    except (RuntimeError, OSError):
        return {"complete": False, "items": []}
    items = []
    for row in rows:
        view = discovery_view(row)
        if view["pool"] and view["pool"] != args.pool:
            continue
        if args.name and args.name.casefold() not in (view["name"] or "").casefold():
            continue
        if not view["id"]:
            complete = False
            continue
        try:
            detail = get_instance(view["id"], args.region)
        except (RuntimeError, OSError):
            complete = False
            continue
        current = discovery_view(detail or {})
        if (current["pool"] != args.pool or current["id"] != view["id"]
                or current["mounts"] is None):
            complete = False
            continue
        if current["mounts"]:
            items.append(current)
    return {"complete": complete, "items": items}


def cmd_pool_storage(args: argparse.Namespace) -> int:
    """只读查资源池存储；缺少 PFS 时可回查同池开发机。

    Args:
        args: 资源池、地域及回查选项

    Returns:
        查询成功为 0，接口失败或结果不完整为 1
    """
    try:
        code, body = aihc_api.call("DescribeResourcePool", region=args.region, params={"resourcePoolId": args.pool})
    except OSError:
        code, body = 503, {}
    pool = body.get("resourcePool", body) if isinstance(body, dict) else None
    if aihc_api.biz_error(code, body) or not isinstance(pool, dict) or not pool:
        print("DescribeResourcePool failed; check pool ID, region and permissions", file=sys.stderr)
        return 1
    bindings = pool.get("bindingStorages")
    if isinstance(bindings, list):
        bindings = [{k: item[k] for k in ("provider", "id", "type") if k in item}
                    for item in bindings if isinstance(item, dict)]
    else:
        bindings = None
    pfs_ids = [v["id"] for v in bindings or [] if v.get("provider") == "pfs" and v.get("id")]
    result = {"pool": pool.get("resourcePoolId", args.pool), "region": args.region,
              "phase": pool.get("phase"), "bindingStorages": bindings, "pfsIds": pfs_ids}
    if args.fallback_devboxes and not pfs_ids:
        result["devboxes"] = _devbox_mounts(args)
    print(aihc_api.redact(json.dumps(result, ensure_ascii=False)))
    return 0 if result.get("devboxes", {}).get("complete", True) else 1


def cmd_keygen(_args: argparse.Namespace) -> int:
    """生成或复用本地开发机专用 SSH 密钥对。

    Args:
        _args: 命令行参数

    Returns:
        退出码 0
    """
    if not KEY.exists():
        KEY.parent.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(["ssh-keygen", "-t", "rsa", "-b", "4096", "-N", "", "-C", "aihc-devbox", "-f", str(KEY)],
                       check=True, stdout=subprocess.DEVNULL)
    print(KEY.with_suffix(".pub"))
    return 0


def _build_volumes(spec: dict) -> list[dict]:
    """组装 CreateDevInstance 的存储配置（CDS 系统盘、可选 PFS 和 BOS）。

    Args:
        spec: 开发机配置字典

    Returns:
        volumnConfs 数组

    Raises:
        ValueError: BOS 配置不合法或目标挂载点重复
    """
    vols = [{"volumnType": "cds", "cds": {"capacity": int(spec["cdsGB"])},
             "mountPath": "/.rootfs", "readOnly": True}]
    pfs_cfg = spec.get("pfs")
    pfs_items = pfs_cfg if isinstance(pfs_cfg, list) else ([pfs_cfg] if isinstance(pfs_cfg, dict) else [])
    for item in pfs_items:
        pfs_id = item.get("pfsId") or item.get("instanceId")
        if not pfs_id:
            continue
        vols.append({
            "volumnType": "pfs",
            "pfs": {"instanceId": pfs_id, "sourcePath": item.get("sourcePath", "/")},
            "mountPath": item["mountPath"],
            "readOnly": bool(item.get("readOnly", False)),
        })
    bos = spec.get("bos", [])
    if isinstance(bos, dict):
        bos = [bos]
    if not isinstance(bos, list):
        raise ValueError("bos must be an object or a list of objects")
    targets = {_mount_target(v["mountPath"]) for v in vols}
    if len(targets) != len(vols):
        raise ValueError("duplicate mountPath in storage configuration")
    for item in bos:
        vol = _bos_volume(item, targets)
        targets.add(vol["mountPath"])
        vols.append(vol)
    return vols


def _mount_target(path: str) -> str:
    """把挂载点规范化为单个前导斜杠的绝对路径，用于查重。

    Args:
        path: 原始挂载点

    Returns:
        规范化后的挂载点
    """
    return os.path.normpath("/" + str(path).lstrip("/"))


def _bos_volume(item: object, targets: set) -> dict:
    """校验一条 BOS 挂载配置并转换为 volumnConfs 条目。

    Args:
        item: spec 中的 BOS 挂载对象（sourcePath、mountPath、可选 readOnly）
        targets: 已占用的规范化挂载点集合

    Returns:
        volumnConfs 中的 BOS 条目

    Raises:
        ValueError: 配置不合法或挂载点与已有存储冲突
    """
    if not isinstance(item, dict):
        raise ValueError("each BOS mount must be an object")
    source = item.get("sourcePath", "")
    mount = item.get("mountPath", "")
    read_only = item.get("readOnly", True)
    if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*(/[^\s?#:]*)?", source):
        raise ValueError("BOS sourcePath must be a bucket or bucket/prefix, not a URL")
    if not isinstance(mount, str) or not mount.startswith("/") or os.path.normpath(mount) in {"/", "//"}:
        raise ValueError("BOS mountPath must be a non-root absolute path")
    if ".." in mount.split("/") or ".." in source.split("/"):
        raise ValueError("BOS paths must not contain parent directory components")
    if not isinstance(read_only, bool):
        raise ValueError("BOS readOnly must be a JSON boolean")
    target = _mount_target(mount)
    if target in targets:
        raise ValueError("duplicate mountPath in storage configuration")
    return {"volumnType": "bos", "bos": {"sourcePath": source}, "mountPath": target, "readOnly": read_only}


def build_create_body(spec: dict, acct: str) -> dict:
    """构造 CreateDevInstance 请求体。

    Args:
        spec: 开发机配置字典
        acct: 账号 ID

    Returns:
        符合百舸 OpenAPI 规范的请求体字典
    """
    pub = KEY.with_suffix(".pub").read_text(encoding="utf-8").strip()
    pool_type = "serverless" if spec["pool"].startswith("aihc-") else ""
    return {
        "name": spec["name"],
        "creator": spec.get("creator", os.getenv("USER", "devbox")),
        "creatorId": acct,
        "conf": {
            "resourcePool": {"resourcePoolType": pool_type, "resourcePoolId": spec["pool"],
                             "queueName": spec["queue"]},
            "image": {"imageType": spec.get("imageType", 0), "imageUrl": spec["image"],
                      "username": spec.get("imageUsername", ""), "password": spec.get("imagePassword", "")},
            "resources": {"acceleratorType": spec.get("accelType", ""),
                          "acceleratorCount": int(spec.get("accelCount", 0)),
                          "cpus": int(spec["cpus"]), "memory": int(spec["memory"]),
                          "shmSize": int(spec.get("shm", 32))},
            "volumnConfs": _build_volumes(spec),
            "workspaceDir": spec.get("workspaceDir", "/root/workspace"),
            "startCmd": spec.get("startCmd", ""),
            "envs": spec.get("envs", {"AIHC_USE_EHCA": "true"}),
            "scheduleConf": {"cpuNodeAffinity": False, "priority": spec.get("priority", "high")},
            "access": {"sshEnable": True, "sshRSAPubKey": pub, "blbId": spec["blb"],
                       "portInfo": [{"name": "dev_ssh", "port": 22, "accessPort": int(spec["accessPort"])}]},
        },
    }


def _create_preview(spec: dict, body: dict, fp: str, mismatch: bool = False) -> dict:
    """生成建机预览：列出计费相关的规格、镜像、挂载与公网入口，不含密码。

    Args:
        spec: 开发机配置
        body: 将要提交的 CreateDevInstance 请求体
        fp: 请求体指纹
        mismatch: 是否因指纹不一致而重新预览

    Returns:
        预览字典
    """
    conf = body["conf"]
    out = {"preview": True, "action": "CreateDevInstance", "name": spec["name"], "region": spec.get("region", "bj"),
           "resourcePool": conf["resourcePool"], "resources": conf["resources"],
           "image": conf["image"]["imageUrl"], "volumes": [_volume_view(v) for v in conf["volumnConfs"]],
           "publicAccess": {"blbId": conf["access"]["blbId"],
                            "accessPort": conf["access"]["portInfo"][0]["accessPort"]},
           "billing": "creates a billable dev instance that keeps billing until stopped or deleted",
           "fingerprint": fp}
    if mismatch:
        out["error"] = "fingerprint mismatch: spec changed since preview, review again"
    return out


def cmd_create(args: argparse.Namespace) -> int:
    """按 spec.json 幂等创建开发机并写入本地台账：先预览，用户确认后带 --confirm 指纹执行。

    Args:
        args: 命令行参数，使用 spec、confirm

    Returns:
        退出码（0 成功，1 失败，2 仅预览）
    """
    spec = json.loads(pathlib.Path(args.spec).read_text(encoding="utf-8"))
    region = spec.get("region", "bj")
    state = load_state()
    box = state["boxes"].get(spec["name"])
    if box and box.get("id") and not box.get("deletedAt"):
        print(f"already created: {spec['name']} -> {box['id']}")
        return 0
    if box and box.get("deletedAt"):
        state.setdefault("history", []).append(box)
        box = None
    try:
        vols = _build_volumes(spec)
    except ValueError as exc:
        print(f"invalid storage configuration: {exc}", file=sys.stderr)
        return 1
    for vol in vols:
        if vol["volumnType"] != "bos":
            continue
        ok, info = _check_bucket(vol["bos"]["sourcePath"], region)
        if not ok:
            print(aihc_api.redact("BOS mount blocked: only buckets in the devbox region can be mounted and the "
                                  f"bucket must be accessible: {json.dumps(info, ensure_ascii=False)}"),
                  file=sys.stderr)
            return 1
    if not KEY.with_suffix(".pub").exists():
        cmd_keygen(args)
    body = build_create_body(spec, account_id(region))
    fp = _fingerprint(body)
    if args.confirm != fp:
        print(json.dumps(_create_preview(spec, body, fp, mismatch=bool(args.confirm)), ensure_ascii=False))
        return 1 if args.confirm else 2
    token = (box or {}).get("clientToken") or uuid.uuid4().hex
    clean_spec = {k: v for k, v in spec.items() if k != "imagePassword"}
    state["boxes"][spec["name"]] = {"spec": clean_spec, "clientToken": token, "submittedAt": time.strftime("%F %T")}
    save_state(state)
    code, obj = aihc_api.call("CreateDevInstance", region=region, method="POST", params={"clientToken": token},
                              body=body)
    err = aihc_api.biz_error(code, obj)
    if err is not None:
        print(aihc_api.redact(err))
        return 1
    dv = obj.get("devInstanceId") if isinstance(obj, dict) else None
    state["boxes"][spec["name"]]["id"] = dv
    save_state(state)
    print(f"created {spec['name']} -> {dv}")
    return 0 if dv else 1


def cmd_wait(args: argparse.Namespace) -> int:
    """轮询等待开发机进入运行中状态（status=3 且分配公网 IP）。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 运行中，1 失败，2 超时）
    """
    dev_id, region = resolve_dev_id(args.name)
    region = args.region or region
    t0, seq = time.time(), []
    while time.time() - t0 < args.budget:
        detail = get_instance(dev_id, region)
        sii = detail.get("serviceInstanceInfo") or {}
        st, pub, pod = detail.get("status"), sii.get("publicIP"), sii.get("podName")
        if not seq or seq[-1][1:] != (st, bool(pod)):
            seq.append((int(time.time() - t0), st, bool(pod)))
            print(f"t={seq[-1][0]}s status={st} pod={pod or '-'} node={sii.get('nodeIP') or '-'} "
                  f"reason={detail.get('statusReason') or ''}", flush=True)
        if st == 3 and pub:
            print(f"running, publicIP={pub}")
            return 0
        if st in FAILED_DEV_STATES:
            print(f"failed: status={st} reason={detail.get('statusReason')}")
            return 1
        time.sleep(15)
    print("timeout; last status", seq[-1] if seq else None)
    return 2


def cmd_ssh_config(args: argparse.Namespace) -> int:
    """将开发机 SSH 连接信息写入 ~/.ssh/config.d/aihc-devbox 并配置 Include。

    Args:
        args: 命令行参数

    Returns:
        退出码 0
    """
    state = load_state()
    box = state["boxes"][args.name]
    region = box.get("spec", {}).get("region", "bj")
    detail = get_instance(box["id"], region)
    ip = (detail.get("serviceInstanceInfo") or {}).get("publicIP")
    port = next(p["accessPort"] for p in detail["conf"]["access"]["portInfo"] if p.get("port") == 22)
    SSH_CONF.parent.mkdir(mode=0o700, exist_ok=True)
    blocks = {}
    if SSH_CONF.exists():
        for chunk in SSH_CONF.read_text(encoding="utf-8").split("\n\n"):
            if chunk.strip():
                blocks[chunk.split()[1]] = chunk.strip()
    blocks[args.name] = (f"Host {args.name}\n  HostName {ip}\n  Port {port}\n  User root\n"
                         f"  IdentityFile {KEY}\n  IdentitiesOnly yes\n  ServerAliveInterval 30")
    SSH_CONF.write_text("\n\n".join(blocks.values()) + "\n", encoding="utf-8")
    main_conf = pathlib.Path.home() / ".ssh" / "config"
    inc = "Include config.d/aihc-devbox"
    text = main_conf.read_text(encoding="utf-8") if main_conf.exists() else ""
    if inc not in text:
        main_conf.write_text(inc + "\n\n" + text, encoding="utf-8")
    box["ssh"] = {"host": ip, "port": port}
    save_state(state)
    print(f"ssh {args.name}   # {ip}:{port}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    """打印开发机当前状态、网络入口与资源规格摘要。

    Args:
        args: 命令行参数

    Returns:
        退出码 0
    """
    dev_id, region = resolve_dev_id(args.name)
    region = args.region or region
    detail = get_instance(dev_id, region)
    conf = detail.get("conf", {})
    (conf.get("access") or {}).pop("sshRSAPubKey", None)
    summary = {"id": dev_id, "status": detail.get("status"), "statusReason": detail.get("statusReason"),
               "sii": detail.get("serviceInstanceInfo"), "access": conf.get("access"),
               "resources": conf.get("resources"), "volumnConfs": conf.get("volumnConfs")}
    print(aihc_api.redact(json.dumps(summary, ensure_ascii=False)))
    return 0


def cmd_pack_image(args: argparse.Namespace) -> int:
    """前置校验运行状态与企业版 VPC 域名，预览后经 --confirm 指纹提交 CreateDevInstanceImagePackJob。

    Args:
        args: 命令行参数，使用 name、pack_spec、region、confirm

    Returns:
        退出码（0 成功，1 失败，2 参数校验不通过或仅预览）
    """
    dev_id, region = resolve_dev_id(args.name)
    region = args.region or region
    spec = json.loads(pathlib.Path(args.pack_spec).read_text(encoding="utf-8"))
    required = ("registry", "namespace", "imageName", "imageTag", "username", "password")
    missing = [k for k in required if not spec.get(k)]
    if missing:
        print(f"pack-spec missing required fields: {missing}", file=sys.stderr)
        return 2
    reg = spec["registry"].strip()
    if "-pub.cnc." in reg or (reg.startswith("ccr-") and not VPC_REGISTRY_RE.match(reg)):
        print(f"registry must use CCR Enterprise VPC domain (*-vpc.cnc.<region>.baidubce.com), got: {reg}",
              file=sys.stderr)
        return 2
    detail = get_instance(dev_id, region)
    if detail.get("status") != 3:
        print(f"devbox {dev_id} status={detail.get('status')} (must be 3=running before packing image)",
              file=sys.stderr)
        return 1
    body = {"devInstanceId": dev_id, **{k: spec[k] for k in required}}
    fp = _fingerprint(body)
    if args.confirm != fp:
        preview = {"preview": True, "action": "CreateDevInstanceImagePackJob", "devInstanceId": dev_id,
                   "region": region,
                   "targetImage": f"{reg}/{spec['namespace']}/{spec['imageName']}:{spec['imageTag']}",
                   "note": "packs the whole writable layer into a new image; run the cleanup first",
                   "fingerprint": fp}
        if args.confirm:
            preview["error"] = "fingerprint mismatch: pack spec changed since preview, review again"
        print(json.dumps(preview, ensure_ascii=False))
        return 1 if args.confirm else 2
    code, obj = aihc_api.call("CreateDevInstanceImagePackJob", region=region, method="POST", body=body)
    err = aihc_api.biz_error(code, obj)
    if err is not None:
        print(aihc_api.redact(err), file=sys.stderr)
        return 1
    pack_id = obj.get("imagePackJobId") if isinstance(obj, dict) else None
    target_ref = f"{reg}/{spec['namespace']}/{spec['imageName']}:{spec['imageTag']}"
    print(json.dumps({"devInstanceId": dev_id, "imagePackJobId": pack_id, "targetImage": target_ref},
                     ensure_ascii=False))
    return 0 if pack_id else 1


def cmd_wait_pack(args: argparse.Namespace) -> int:
    """轮询 DescribeDevInstanceImagePackJob 直至状态 5（完成）或 30（失败）。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 成功，1 失败，2 超时）
    """
    dev_id, region = resolve_dev_id(args.name)
    region = args.region or region
    t0, last_st = time.time(), None
    while time.time() - t0 < args.budget:
        code, obj = aihc_api.call("DescribeDevInstanceImagePackJob", region=region,
                                  params={"devInstanceId": dev_id, "imagePackJobId": args.pack_job_id})
        err = aihc_api.biz_error(code, obj)
        if err is not None:
            print(aihc_api.redact(err), file=sys.stderr)
            return 1
        job = (obj.get("devInstanceImagePackJob") or obj) if isinstance(obj, dict) else {}
        st = job.get("status")
        if st != last_st:
            last_st = st
            label = PACK_STATUS_LABELS.get(st, str(st))
            print(f"t={int(time.time() - t0)}s status={st}({label})", flush=True)
        if st == 5:
            ref = f"{job.get('registry')}/{job.get('namespace')}/{job.get('imageName')}:{job.get('imageTag')}"
            print(f"pack succeeded: {ref}")
            return 0
        if st == 30:
            print("pack failed (status=30): check 1) base private image pull credential expiry, "
                  "2) VPC vs -pub registry domain, 3) CCR temporary password expiry", file=sys.stderr)
            return 1
        time.sleep(30)
    print(f"timeout waiting for {args.pack_job_id}; last status={last_st}", file=sys.stderr)
    return 2


MODIFY_RESOURCE_KEYS = ("acceleratorType", "acceleratorCount", "cpus", "memory", "shmSize")
MODIFY_POOL_KEYS = ("resourcePoolType", "resourcePoolId", "resourcePoolName", "queueName")


def build_modify_body(detail: dict, extra_volume: dict) -> dict:
    """以 DescribeDevInstance 回读的现有配置为基础，追加一条存储并构造 ModifyDevInstance 请求体。

    Args:
        detail: 开发机详情
        extra_volume: 要追加的 volumnConfs 条目

    Returns:
        ModifyDevInstance 请求体（其余配置保持回读值）

    Raises:
        ValueError: 回读缺少必要字段，或新挂载点与已有存储冲突
    """
    conf = detail.get("conf") or {}
    vols = conf.get("volumnConfs") or []
    if not any(v.get("volumnType") == "cds" for v in vols):
        raise ValueError("current volumnConfs has no cds volume; refusing to build a partial configuration")
    if extra_volume["mountPath"] in {_mount_target(v.get("mountPath", "")) for v in vols}:
        raise ValueError(f"mountPath {extra_volume['mountPath']} is already used on this devbox")
    for key in ("name", "id", "creator", "creatorId"):
        if not detail.get(key):
            raise ValueError(f"DescribeDevInstance did not return {key}")
    pool, res, image = conf.get("resourcePool") or {}, conf.get("resources") or {}, conf.get("image") or {}
    new_conf = {
        "resourcePool": {k: pool[k] for k in MODIFY_POOL_KEYS if k in pool},
        "resources": {k: res[k] for k in MODIFY_RESOURCE_KEYS if k in res},
        "image": {k: image.get(k, "") for k in ("imageType", "imageUrl", "username", "password")},
        "volumnConfs": [*vols, extra_volume],
    }
    for key in ("access", "scheduleConf", "startCmd", "workspaceDir", "envs"):
        if key in conf:
            new_conf[key] = conf[key]
    body = {k: detail[k] for k in ("name", "id", "creator", "creatorId")}
    body["conf"] = new_conf
    for key in ("notify", "isPublicMgmt"):
        if key in detail:
            body[key] = detail[key]
    return body


def _fingerprint(body: dict) -> str:
    """计算请求体指纹，确认执行时的请求与预览一致。

    Args:
        body: 请求体

    Returns:
        16 位十六进制指纹
    """
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _volume_view(vol: dict) -> dict:
    """生成挂载条目的展示摘要。

    Args:
        vol: volumnConfs 条目

    Returns:
        只含类型、源、挂载点和读写方式的字典
    """
    kind = vol.get("volumnType")
    src = (vol.get(kind) or {}) if isinstance(vol.get(kind), dict) else {}
    return {"type": kind, "source": src.get("sourcePath") or src.get("instanceId") or src.get("capacity"),
            "mountPath": vol.get("mountPath"), "readOnly": vol.get("readOnly")}


def _check_bucket(source: str, region: str) -> tuple[bool, dict]:
    """确认 BOS 桶存在、本机身份可访问且与开发机同地域。

    Args:
        source: bucket 或 bucket/prefix
        region: 开发机地域

    Returns:
        (是否通过, 检查结果摘要)
    """
    bucket = source.split("/", 1)[0]
    location, how = bos.bucket_location(bucket)
    info = {"bucket": bucket, "bucketRegion": location, "regionSource": how, "devboxRegion": region}
    if location != region:
        info["note"] = ("bucket region unknown" if location is None else
                        "cross-region mount is not supported: devboxes can only mount buckets in their own region")
        return False, info
    code, _ = aihc_api.bce("HEAD", bos.endpoint(location, bucket), "/")
    info["headBucket"] = code
    return code == 200, info


def cmd_add_bos(args: argparse.Namespace) -> int:
    """给台账中的自建开发机追加一条 BOS 挂载：先预览并给出指纹，确认后带 --confirm 执行并回读。

    Args:
        args: 命令行参数，使用 name、source、mount、read_write、confirm

    Returns:
        退出码（0 已执行且回读到新挂载，1 校验或执行失败，2 仅预览）
    """
    state = load_state()
    box = state.get("boxes", {}).get(args.name)
    if not box or not box.get("id") or box.get("deletedAt"):
        sys.exit(f"refusing to modify '{args.name}': only self-created boxes in {STATE} can be modified")
    dev_id, region = box["id"], box.get("spec", {}).get("region", "bj")
    try:
        vol = _bos_volume({"sourcePath": args.source, "mountPath": args.mount, "readOnly": not args.read_write},
                          set())
        detail = get_instance(dev_id, region)
        body = build_modify_body(detail, vol)
    except (ValueError, RuntimeError) as exc:
        print(aihc_api.redact(f"cannot prepare ModifyDevInstance: {exc}"), file=sys.stderr)
        return 1
    ok, bucket = _check_bucket(args.source, region)
    fp = _fingerprint(body)
    preview = {"devInstanceId": dev_id, "name": detail.get("name"), "region": region,
               "status": detail.get("status"), "bucketCheck": bucket,
               "before": [_volume_view(v) for v in detail["conf"]["volumnConfs"]], "add": _volume_view(vol),
               "unchanged": "resourcePool, resources, image, access, scheduleConf, startCmd, workspaceDir, envs",
               "fingerprint": fp}
    if not ok:
        print(aihc_api.redact(json.dumps({**preview, "blocked": "bucket check failed"}, ensure_ascii=False)))
        return 1
    if args.confirm != fp:
        if args.confirm:
            preview["error"] = "fingerprint mismatch: configuration changed since preview, review again"
        print(aihc_api.redact(json.dumps({**preview, "preview": True}, ensure_ascii=False)))
        return 1 if args.confirm else 2
    code, obj = aihc_api.call("ModifyDevInstance", region=region, method="POST", body=body)
    err = aihc_api.biz_error(code, obj)
    if err is not None:
        print(aihc_api.redact(f"ModifyDevInstance failed or result unknown: {err}; "
                              f"read back with inspect before retrying"), file=sys.stderr)
        return 1
    after = get_instance(dev_id, region)
    mounted = any(_volume_view(v) == _volume_view(vol) for v in (after.get("conf") or {}).get("volumnConfs") or [])
    print(aihc_api.redact(json.dumps({"devInstanceId": dev_id, "modified": True, "readBackMounted": mounted,
                                      "status": after.get("status"), "statusReason": after.get("statusReason")},
                                     ensure_ascii=False)))
    return 0 if mounted else 1


def cmd_delete(args: argparse.Namespace) -> int:
    """删除本地台账中登记的自建开发机，并轮询 DescribeDevInstance 复核返回 404。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 已确认 404 删除完成，1 删除失败，2 未带 --yes 仅预览）
    """
    state = load_state()
    if args.name not in state.get("boxes", {}):
        sys.exit(f"refusing to delete '{args.name}': only self-created boxes in {STATE} can be deleted")
    box = state["boxes"][args.name]
    dev_id = box["id"]
    region = box.get("spec", {}).get("region", "bj")
    if not args.yes:
        print(json.dumps({"preview": True, "action": "DeleteDevInstance", "name": args.name, "devInstanceId": dev_id,
                          "region": region, "note": "irreversible; pass --yes after user confirmation"},
                         ensure_ascii=False))
        return 2
    code, obj = aihc_api.call("DeleteDevInstance", region=region, method="POST", params={"devInstanceId": dev_id})
    err = aihc_api.biz_error(code, obj)
    if err is not None and code != 404:
        print(aihc_api.redact(err), file=sys.stderr)
        return 1
    verified_404 = False
    for _ in range(12):
        d_code, d_obj = aihc_api.call("DescribeDevInstance", region=region, params={"devInstanceId": dev_id})
        if d_code == 404 or "NotFound" in str(d_obj):
            verified_404 = True
            break
        time.sleep(5)
    box["deletedAt"] = time.strftime("%F %T")
    box["verified404"] = verified_404
    save_state(state)
    print(f"deleted {dev_id} (verified_404={verified_404})")
    return 0 if verified_404 else 1


def build_parser() -> argparse.ArgumentParser:
    """构建命令行子命令解析器。

    Returns:
        ArgumentParser 实例
    """
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen").set_defaults(fn=cmd_keygen)
    p = sub.add_parser("blbs")
    p.add_argument("pool")
    p.add_argument("--region", default="bj")
    p.set_defaults(fn=cmd_blbs)
    p = sub.add_parser("ports")
    p.add_argument("blb")
    p.add_argument("--region", default="bj")
    p.add_argument("--from", dest="start", type=int, default=47100)
    p.set_defaults(fn=cmd_ports)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    p = sub.add_parser("inventory", help="只读列出当前身份的开发机")
    p.add_argument("--region", choices=tuple(aihc_api.HOSTS), default="bj")
    p.add_argument("--pool")
    p.add_argument("--name", help="开发机名称关键字")
    p.set_defaults(fn=cmd_inventory)
    p = sub.add_parser("inspect", help="只读查看资源和共享挂载")
    p.add_argument("id", metavar="DEV_INSTANCE_ID")
    p.add_argument("--region", choices=tuple(aihc_api.HOSTS), default="bj")
    p.set_defaults(fn=cmd_inspect)
    p = sub.add_parser("pool-storage", help="只读查看资源池绑定存储")
    p.add_argument("pool")
    p.add_argument("--region", choices=tuple(aihc_api.HOSTS), default="bj")
    p.add_argument("--fallback-devboxes", action="store_true", help="无 PFS 绑定时只读回查同池开发机挂载")
    p.add_argument("--name", help="限定回查的开发机名称关键字")
    p.set_defaults(fn=cmd_pool_storage)
    p = sub.add_parser("create", help="按 spec 建机（先预览，--confirm 执行）")
    p.add_argument("spec")
    p.add_argument("--confirm", default="", help="预览输出的 fingerprint")
    p.set_defaults(fn=cmd_create)
    p = sub.add_parser("wait")
    p.add_argument("name")
    p.add_argument("--region", choices=tuple(aihc_api.HOSTS), help="按名称默认查台账地域，按 ID 默认北京")
    p.add_argument("--budget", type=int, default=1800)
    p.set_defaults(fn=cmd_wait)
    p = sub.add_parser("ssh-config")
    p.add_argument("name")
    p.set_defaults(fn=cmd_ssh_config)
    p = sub.add_parser("show")
    p.add_argument("name")
    p.add_argument("--region", choices=tuple(aihc_api.HOSTS), help="按名称默认查台账地域，按 ID 默认北京")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("pack-image")
    p.add_argument("name", help="台账名称或 dv-* 实例 ID")
    p.add_argument("--pack-spec", required=True, help="包含仓库与镜像 tag 的 JSON 文件路径")
    p.add_argument("--region", default="")
    p.add_argument("--confirm", default="", help="预览输出的 fingerprint")
    p.set_defaults(fn=cmd_pack_image)
    p = sub.add_parser("wait-pack")
    p.add_argument("name", help="台账名称或 dv-* 实例 ID")
    p.add_argument("pack_job_id", help="CreateDevInstanceImagePackJob 返回的 tk-* ID")
    p.add_argument("--region", default="")
    p.add_argument("--budget", type=int, default=3600)
    p.set_defaults(fn=cmd_wait_pack)
    p = sub.add_parser("add-bos", help="给自建开发机追加 BOS 挂载（先预览，--confirm 执行）")
    p.add_argument("name", help="台账中的开发机名称")
    p.add_argument("--source", required=True, help="bucket 或 bucket/prefix")
    p.add_argument("--mount", required=True, help="容器内挂载点，如 /mnt/bos")
    p.add_argument("--read-write", action="store_true", help="可写挂载；默认只读")
    p.add_argument("--confirm", default="", help="预览输出的 fingerprint")
    p.set_defaults(fn=cmd_add_bos)
    p = sub.add_parser("delete")
    p.add_argument("name")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(fn=cmd_delete)
    return ap


def main() -> int:
    """命令行主入口。

    Returns:
        子命令返回码
    """
    args = build_parser().parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
