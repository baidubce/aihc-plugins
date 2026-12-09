---
name: aihc-devbox
description: 百舸（AIHC）开发机与自定义镜像全生命周期管理：按 spec 创建开发机（支持公网 BLB SSH 与 PFS 挂载）、连接已有开发机（TCP 探测与远端执行授权）、保存镜像前可写层清理与 KubeRay 探针检查、通过 OpenAPI 保存开发机为镜像（CreateDevInstanceImagePackJob）或轻量补层、校验镜像 digest，以及按 ID 安全删除开发机并复核 404。用户说「建一台开发机」「本地 ssh 连开发机」「把开发机打成镜像 / 保存为镜像」「清理开发机可写层」「删掉我建的开发机」时使用。
---

# aihc-devbox

管理百舸（AIHC）开发机的创建、SSH 连接、环境清理、打镜像与安全删除，面向数据管线调试、算子环境封装与自定义运行镜像制作场景。

下文 `<skill_dir>` 指本 `SKILL.md` 所在目录，所有脚本均使用相对 `<skill_dir>/scripts/` 的路径调用，只依赖 Python 3.10+ 标准库与系统 `ssh`。

| 脚本 | 作用 |
|---|---|
| `scripts/devbox.py` | 开发机与保存镜像全生命周期：查同 VPC 应用型 BLB 与空闲端口、生成密钥、建机（支持挂 PFS）、等待就绪、写 SSH 配置、提交并轮询保存镜像任务、按 ID 删除并复核 `404` |
| `scripts/aihc_api.py` | BCE v1 签名直调百舸 OpenAPI Action、空页终止完整分页查询及 BLB REST 接口，自动脱敏 32 位账号标识 |
| `scripts/devbox_cleanup.sh` | 保存镜像前可写层清理：`MODE=list` 先列清单供确认，`MODE=delete` 清理凭据/日志/缓存并复核保留平台 SSH 登录脚本 |
| `scripts/ccr_temp_password.py` | 经用户同意后为 CCR 企业版实例校验状态或签发短期临时密码（写入 `0600` 权限文件，不打印密码） |
| `scripts/image_ref.py` | 只读查询镜像 manifest 与 digest；支持 `--patch-wget` 通过 Registry V2 零拉取补充 KubeRay 探针所需的 `wget` 兼容层 |

---

## 前置条件与凭证

- **云端 API 凭证**：依次读取环境变量 `BCE_AK` + `BCE_SK` → `AIHC_AK` + `AIHC_SK` → `BCE_ACCESS_KEY` + `BCE_SECRET_KEY` → `$AIHC_DEVBOX_ENV`（默认 `~/.aihc-devbox/aksk.env`，权限须为 `0600`）。严禁读取打印明文密钥或将其传入开发机可写层。
- **网络条件**：本机可访问 `aihc.<地域>.baidubce.com`、`blb.<地域>.baidubce.com`（HTTPS）及目标 BLB 公网 IP。
- **计费与写操作门禁**：创建开发机、开启公网端口、签发临时凭证、保存镜像、删除开发机均须先向用户展示关键参数并取得当次确认；只读查询无需确认。

---

## 入口 A：从零创建开发机并配置 SSH

### 1. 选定资源池与队列
使用同插件的 `aihc-gpu-pool-finder` 查询有空闲卡的资源池与队列（GPU 在描述中一律使用接口规格标识，如 `baidu.com/rtx_rpbzzz6_96g_cgpu`）：
- 全托管池（`aihc-` 前缀）建机传 Elastic 子队列 ID；自运维池（`cce-` 前缀）传队列名（如 `default`）。
- **借用队列注意**：借用队列上的开发机可能被随时无通知回收，且 `ModifyDevInstance` 不支持更换队列（返回 `400 can't change resourcePool info`）；长耗时构建优先选非借用队列，在借用队列上改造完应立即保存镜像。
- 优先使用无需认证即可拉取的公开基础镜像建机，避免私有镜像临时密码过期导致后续保存镜像失败。

### 2. 查找同 VPC 应用型 BLB 与空闲端口
公网 SSH 可绑定与资源池同 VPC 的任一可用应用型 BLB（脚本自动过滤 `CCE/` 前缀的集群系统 BLB）：

```bash
python3 <skill_dir>/scripts/devbox.py blbs <POOL_ID>
python3 <skill_dir>/scripts/devbox.py ports <BLB_ID>
```

### 3. 编写 spec 并经用户确认后建机
参照 `references/spec.example.json` 准备配置（如需与工作流共享 PFS 数据，填写可选 `pfs` 段），将队列、规格×卡数、CPU/内存/系统盘、镜像、PFS 挂载点及 BLB 端口列给用户确认后执行：

```bash
python3 <skill_dir>/scripts/devbox.py create spec.json
python3 <skill_dir>/scripts/devbox.py wait <name>
python3 <skill_dir>/scripts/devbox.py ssh-config <name>
ssh <name>
```

- `create` 先持久化 `clientToken` 到本地台账 `~/.aihc-devbox/state.json`，同名实例已存在时直接返回，防止重复建机。
- 共享账号下只操作本地台账登记的自建实例，不复用、不修改他人开发机。
- 状态 `1` 排队 → `2` 拉取/启动 → `3` 运行中（`18/19/20` 为失败）。刚变为 `3` 时容器内 `sshd` 可能仍需数十秒启动，首次连接若遇 `Connection refused` 可每 10 秒重试、最多等待 3 分钟。
- 若停在状态 `1` 超过 10 分钟且 `podName` 为空，多为单节点同时满足卡数/CPU/内存/系统盘的余量不足，先删除后核查单节点最大余量。

---

## 入口 B：连接已有的百舸开发机

当用户直接提供已有开发机的 `<host>:<port>` 或完整 `ssh` 命令时，无需新建开发机，严格按 `references/ssh-connect.md` 的三步门禁接入：

1. **本地 TCP 探测**：`nc -z -w 5 <host> <port>`（不碰私钥，确认端口可达）。
2. **远端执行授权**：向用户回显规范化后的 SSH 命令与探测结果，由用户选择远端执行（`remote_exec`）或仅生成命令（`dry_run`）。
3. **登录验证**：授权后执行 `<SSH_CMD> -o StrictHostKeyChecking=accept-new -o BatchMode=yes "echo connected"`。

---

## 环境改造与保存为镜像（打镜像）

### 1. 镜像可复现与百舸工作流适配底线
- **镜像只保留文件系统改动，不继承交互 Shell `export` 的环境变量**：新增工具软链到镜像原有 `PATH` 目录（如 `/usr/local/bin`），运行目录放在 `/opt/*` 并执行 `chmod -R a+rX`（工作流容器运行用户未必是 `root`，不要依赖 `$HOME`）。
- **权重与大体积数据不进镜像**：存放在 PFS/BOS，工作流运行时通过 `datasources` 挂载传入。
- **KubeRay 健康探针依赖 `wget`**：百舸工作流 `RayJob` 的存活/就绪探针固定调用 `wget` 访问本地 `52365` 端口，纯 CUDA 等镜像常缺 `wget`，会导致 Worker Pod 反复探针超时重建。保存前确认镜像 `PATH` 中存在可执行 `wget`。

### 2. 保存前可写层清理（必做）
「保存为镜像」会将整个容器可写层打包。保存前必须先只读列出待清理项，经用户确认后再执行删除：

```bash
# 1) 只列不删，将清单交用户确认（不打印敏感文件内容）
ssh <name> 'MODE=list bash -s' < <skill_dir>/scripts/devbox_cleanup.sh

# 2) 用户确认后执行删除并复核输出 CLEANUP_OK
ssh <name> 'MODE=delete bash -s' < <skill_dir>/scripts/devbox_cleanup.sh
```

- 必删项：`/tmp` 调试残留、shell/python history、git/docker/netrc/HF 凭据、配置文件中的代理行、`/root/.ssh/environment`（含平台注入令牌）、用户私钥、code-server 与 jupyter 产出的口令/运行日志。
- **强制保留项**：`/root/.ssh/get_authorized_keys.sh`（百舸开发机 `sshd` 依赖该脚本拉取登录公钥，误删将导致立即无法 SSH 登录，可从 `/etc/aibox/get_authorized_keys.sh` 恢复）与 `/root/.ssh/aibox-host-keys/`。

### 3. 准备 CCR 企业版仓库凭证
- 平台保存镜像的目标 `registry` **必须填写 CCR 企业版实例的 VPC 域名**（形如 `ccr-xxxxxxxx-vpc.cnc.<地域>.baidubce.com`）；若误填公网 `-pub` 域名，任务会在推送阶段变为状态 `30` 失败。
- 公开文档：[制作开发机镜像](https://cloud.baidu.com/doc/AIHC/s/fm8ch1qjj)（控制台操作，写明镜像保存在 CCR 镜像仓库）、[创建企业版实例](https://cloud.baidu.com/doc/CCR/s/skw63yms7)（CCR 企业版实例与访问域名）。
- 用户未提供仓库账号密码时，询问用户选择：由用户提供固定凭证，或经用户同意用 AK/SK 签发短期临时密码（签出后不可吊销，到期自动失效）：

```bash
python3 <skill_dir>/scripts/ccr_temp_password.py --registry <VPC域名> --check
python3 <skill_dir>/scripts/ccr_temp_password.py --registry <VPC域名> --hours 2 --out /tmp/ccr.env
```

### 4. 提交并轮询保存镜像任务
参照 `references/pack.example.json` 填写目标仓库与新 `imageTag`（每次使用新 tag，不覆盖已有 tag）。经用户确认后执行：

```bash
# 提交 CreateDevInstanceImagePackJob（提交后立即删除本地含密码的 pack.json）
python3 <skill_dir>/scripts/devbox.py pack-image <name或dv-id> --pack-spec /tmp/pack.json
rm -f /tmp/pack.json

# 轮询 DescribeDevInstanceImagePackJob 直至状态 5（完成）或 30（失败）
python3 <skill_dir>/scripts/devbox.py wait-pack <name或dv-id> <imagePackJobId>
```

- 状态码：`1` 初始化 → `2` 运行中 → `3` 制作中 → `4` 推送中 → `5` 完成；`30` 失败（公开文档中的 `DevInstanceImagePackJobDetail` 返回 404，统一用 `DescribeDevInstanceImagePackJob`）。
- 公开文档：[制作开发机镜像（CreateDevInstanceImagePackJob）](https://cloud.baidu.com/doc/AIHC/s/rmbkpkt4x)、[查询镜像任务详情（DescribeDevInstanceImagePackJob）](https://cloud.baidu.com/doc/AIHC/s/lmbkplvkw)。
- 若变为 `30`，按顺序排查：① 开发机是否由私有镜像创建且建机凭据已过期；② `registry` 是否误填 `-pub` 公网域名；③ 临时密码是否已过 `CCR_EE_EXPIRES_AT`。

### 5. 校验镜像与零拉取轻量补层
- **核验镜像存在与 Digest**：
  ```bash
  python3 <skill_dir>/scripts/image_ref.py <registry>/<namespace>/<imageName>:<imageTag>
  ```
- **零拉取补齐 `wget` 探针层（可选快捷路径）**：当已有镜像代码环境完备、仅缺 `wget` 导致百舸 `RayJob` 探针失败时，无需启动开发机，经用户确认后可通过 Registry V2 接口直接追加 1KB Python3 `wget` 兼容层生成新 tag（需设置 `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`）：
  ```bash
  python3 <skill_dir>/scripts/image_ref.py --patch-wget <源镜像含tag> <目标新tag镜像>
  ```

---

## 收尾：查看与安全删除开发机

```bash
python3 <skill_dir>/scripts/devbox.py list
python3 <skill_dir>/scripts/devbox.py delete <name> --yes
```

- 删除操作不可逆，执行前必须取得用户确认；未要求删除时保留开发机并提醒持续计费。
- `delete` 仅允许操作本地台账中自己创建的实例，提交后自动调用 `DescribeDevInstance` 复核返回 `HTTP 404`（`NotFound`）才判定为已彻底删除。
