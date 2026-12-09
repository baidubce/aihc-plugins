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
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import uuid

import aihc_api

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
    """根据 spec 组装 CreateDevInstance 所需的 volumnConfs 列表（CDS 系统盘 + 可选 PFS 挂载）。

    Args:
        spec: 开发机配置字典

    Returns:
        volumnConfs 数组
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
    return vols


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


def cmd_create(args: argparse.Namespace) -> int:
    """按 spec.json 幂等创建开发机并写入本地台账。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 成功，1 失败）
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
    if not KEY.with_suffix(".pub").exists():
        cmd_keygen(args)
    token = (box or {}).get("clientToken") or uuid.uuid4().hex
    clean_spec = {k: v for k, v in spec.items() if k != "imagePassword"}
    state["boxes"][spec["name"]] = {"spec": clean_spec, "clientToken": token, "submittedAt": time.strftime("%F %T")}
    save_state(state)
    code, obj = aihc_api.call("CreateDevInstance", region=region, method="POST", params={"clientToken": token},
                              body=build_create_body(spec, account_id(region)))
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
    detail = get_instance(dev_id, region)
    conf = detail.get("conf", {})
    (conf.get("access") or {}).pop("sshRSAPubKey", None)
    summary = {"id": dev_id, "status": detail.get("status"), "statusReason": detail.get("statusReason"),
               "sii": detail.get("serviceInstanceInfo"), "access": conf.get("access"),
               "resources": conf.get("resources"), "volumnConfs": conf.get("volumnConfs")}
    print(aihc_api.redact(json.dumps(summary, ensure_ascii=False)))
    return 0


def cmd_pack_image(args: argparse.Namespace) -> int:
    """前置校验运行状态与企业版 VPC 域名，提交 CreateDevInstanceImagePackJob 保存镜像任务。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 成功，1 失败，2 参数校验不通过）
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


def cmd_delete(args: argparse.Namespace) -> int:
    """删除本地台账中登记的自建开发机，并轮询 DescribeDevInstance 复核返回 404。

    Args:
        args: 命令行参数

    Returns:
        退出码（0 已确认 404 删除完成，1 删除失败）
    """
    if not args.yes:
        sys.exit("delete is irreversible; pass --yes after user confirmation")
    state = load_state()
    if args.name not in state.get("boxes", {}):
        sys.exit(f"refusing to delete '{args.name}': only self-created boxes in {STATE} can be deleted")
    box = state["boxes"][args.name]
    dev_id = box["id"]
    region = box.get("spec", {}).get("region", "bj")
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
    p = sub.add_parser("create")
    p.add_argument("spec")
    p.set_defaults(fn=cmd_create)
    p = sub.add_parser("wait")
    p.add_argument("name")
    p.add_argument("--budget", type=int, default=1800)
    p.set_defaults(fn=cmd_wait)
    p = sub.add_parser("ssh-config")
    p.add_argument("name")
    p.set_defaults(fn=cmd_ssh_config)
    p = sub.add_parser("show")
    p.add_argument("name")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("pack-image")
    p.add_argument("name", help="台账名称或 dv-* 实例 ID")
    p.add_argument("--pack-spec", required=True, help="包含仓库与镜像 tag 的 JSON 文件路径")
    p.add_argument("--region", default="")
    p.set_defaults(fn=cmd_pack_image)
    p = sub.add_parser("wait-pack")
    p.add_argument("name", help="台账名称或 dv-* 实例 ID")
    p.add_argument("pack_job_id", help="CreateDevInstanceImagePackJob 返回的 tk-* ID")
    p.add_argument("--region", default="")
    p.add_argument("--budget", type=int, default=3600)
    p.set_defaults(fn=cmd_wait_pack)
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
