---
name: aihc-devbox
description: 百舸（AIHC）开发机与自定义镜像全生命周期管理：按 spec 创建开发机（支持公网 BLB SSH 与 PFS/BOS 挂载）、连接已有开发机（TCP 探测与远端执行授权）、保存镜像前可写层清理与 KubeRay 探针检查、通过 OpenAPI 保存开发机为镜像（CreateDevInstanceImagePackJob）或轻量补层、校验镜像 digest，以及按 ID 安全删除开发机并复核 404；另可列出当前账号的 BOS Bucket 与地域、按前缀列举对象、为工作流中间产物新建 BOS Bucket，并给开发机或工作流配置 BOS 挂载；查询百舸预置镜像及可拉取的版本地址。用户说「建一台开发机」「有哪些预置镜像」「找个带 Ray / PyTorch 的镜像」「我有哪些 BOS bucket」「建一个 BOS 桶」「给开发机 / 工作流挂个 BOS」「本地 ssh 连开发机」「把开发机打成镜像 / 保存为镜像」「清理开发机可写层」「删掉我建的开发机」时使用。
---

# aihc-devbox

管理百舸（AIHC）开发机的创建、SSH 连接、环境清理、打镜像与安全删除，面向数据管线调试、算子环境封装与自定义运行镜像制作场景。

下文 `<skill_dir>` 指本 `SKILL.md` 所在目录，所有脚本均使用相对 `<skill_dir>/scripts/` 的路径调用，只依赖 Python 3.10+ 标准库与系统 `ssh`。

| 脚本 | 作用 |
|---|---|
| `scripts/devbox.py` | 开发机与保存镜像全生命周期：查同 VPC 应用型 BLB 与空闲端口、生成密钥、查询资源池绑定与已有开发机挂载、建机（支持 PFS/BOS）、给自建开发机追加 BOS 挂载（`add-bos`，先预览后确认）、等待就绪、写 SSH 配置、提交并轮询保存镜像任务、按 ID 删除并复核 `404` |
| `scripts/aihc_api.py` | BCE v1 签名直调百舸 OpenAPI Action、空页终止完整分页查询及 BLB REST 接口，自动脱敏 32 位账号标识；也用于查询预置镜像及其版本（见 [查询预置镜像](references/preset-images.md)） |
| `scripts/devbox_cleanup.sh` | 保存镜像前可写层清理：`MODE=list` 先列清单供确认，`MODE=delete` 清理凭据/日志/缓存并复核保留平台 SSH 登录脚本 |
| `scripts/ccr_temp_password.py` | 经用户同意后为 CCR 企业版实例校验状态或签发短期临时密码（写入 `0600` 权限文件，不打印密码） |
| `scripts/image_ref.py` | 只读查询镜像 manifest 与 digest；支持 `--patch-wget` 通过 Registry V2 零拉取补充 KubeRay 探针所需的 `wget` 兼容层 |
| `scripts/bos.py` | BOS 查询与建桶：列出当前账号拥有的 Bucket 及地域、确认 Bucket 能否访问、按前缀列举对象，给出可填入挂载配置的 `sourcePath`；汇总并抽查工作流输出前缀下的结果文件（`peek`，只读）；没有可写桶交接工作流中间产物时，经确认新建私有空桶（`create`，先预览后确认） |

---

## 前置条件与凭证

- **云端 API 凭证**：依次读取环境变量 `BCE_AK` + `BCE_SK` → `AIHC_AK` + `AIHC_SK` → `BCE_ACCESS_KEY` + `BCE_SECRET_KEY` → `$AIHC_DEVBOX_ENV`（默认 `~/.aihc-devbox/aksk.env`，权限须为 `0600`）。严禁读取打印明文密钥或将其传入开发机可写层。
- **网络条件**：本机可访问 `aihc.<地域>.baidubce.com`、`blb.<地域>.baidubce.com`（HTTPS）及目标 BLB 公网 IP。
- **写操作门禁**：创建开发机、追加挂载、开机、关机、开启公网端口、签发临时凭证、保存或补层镜像、删除开发机均须先向用户展示关键参数并取得当次确认，不能自行判断用户已同意；只读查询无需确认。脚本已内置门禁：不带确认参数时只输出预览（退出码 2），用户确认后再带 `--confirm`（或 `delete --yes`）执行。完整清单见 [需要用户确认的关键节点](../pipeline-decompose/references/confirmation-gates.md)。

---

## 管线开发先选环境

先做[建机前的资源自查](../pipeline-decompose/references/resource-discovery.md)，再决定是否需要新建。优先用当前身份查询目标池绑定的 PFS、同池开发机的挂载和配对队列，不要求用户手填能查到的 ID 或路径。以下命令只读，可从已有实例反查池 ID：

```bash
REGION=su  # 替换为实例所在地域，省略 --region 时默认北京
python3 <skill_dir>/scripts/devbox.py inventory --region "$REGION" --name <项目关键词>
python3 <skill_dir>/scripts/devbox.py pool-storage <池ID> --region "$REGION" --fallback-devboxes
python3 <skill_dir>/scripts/devbox.py inventory --region "$REGION" --pool <池ID>
python3 <skill_dir>/scripts/devbox.py inspect <开发机ID> --region "$REGION"
python3 <skill_dir>/scripts/devbox.py show <开发机ID> --region "$REGION"
python3 <skill_dir>/scripts/devbox.py wait <开发机ID> --region "$REGION"
```

`show`、`wait`、`pack-image` 和 `wait-pack` 按台账名称查询时沿用台账地域，直接传 `dv-*` 时默认北京，显式 `--region` 优先。创建开发机在 spec 里填 `region`，与资源池、队列和挂载桶保持一致。地域缩写见[选择地域](../pipeline-decompose/SKILL.md#选择地域)。

需要给开发机或工作流配置 BOS 存储时，按 [BOS 查询与配置参考](references/bos-query.md)用 `bos.py` 列桶、确认地域与访问权限并列举项目前缀（没有可写的桶交接工作流中间产物时，经确认用 `create` 在工作流所在地域新建私有桶），再写进新建 spec、用 `add-bos` 追加到已有自建开发机，或用 `pipeline-decompose` 的 `add_bos_datasource.py` 加进工作流模板。

`inventory` 按 `onlyMyDevs=true` 分页，`complete=false` 表示未取全。`inspect` 仅对授权范围内的候选取详情；`mounts` 为 null 表示未获挂载信息，空数组仅表示没有直接的 PFS/BOS 卷。共享账号下只将其他实例的可见配置作参考，不登录、不修改。项目 BOS 不明时先查 `pool-storage` 的 `pfsIds`。加 `--fallback-devboxes` 后，没有 PFS 候选才自动回查同池已有开发机挂载；可加 `--name` 按项目缩小范围。绑定和历史配置不证明目录读写权限或实例运行状态。

- **已有开发机**：优先走入口 B，已有 SSH 配置可用就不重复询问，不索取私钥或明文密码。经授权后在约定目录编写、调试和验证业务代码。即使能登录，也不默认获得清理、制作镜像或删除实例的权限。
- **需建机且有项目代码**：先询问是否有配套镜像。由用户自行导入 CCR 镜像仓库，提供完整镜像引用，例如 `ccr-<实例>-vpc.cnc.<地域>.baidubce.com/<命名空间>/<镜像名>:<tag>`。确认目标资源池可以拉取后填入建机配置的 `image`。私有镜像需核对拉取授权和有效期，不把密码写入交付材料。
- **输入数据**：建机前确认验证用的数据在哪里。用户的 BOS / PFS 路径写进 spec 的挂载；没有时用默认挂载的官方示例数据，或经同意下载少量公开素材到工作目录。来源顺序和各管线的示例数据见 [准备输入数据](../pipeline-decompose/references/sample-data.md)。
- **只有需求或未提供配套镜像**：按同插件 [开发机选型指南](../pipeline-decompose/references/devbox-to-workflow.md#选择开发机和基础镜像) 的默认 Daft 镜像准备建机配置，按需补齐依赖。项目对 Python、CUDA、Ray 版本有要求时，先按 [查询预置镜像](references/preset-images.md) 找匹配的预置版本，找不到再自己打镜像。业务实现、算子定位和 RayJob 逐步验证由 `pipeline-decompose` 组织。
- **需要更新工作流镜像**：可基于当前百舸开发机按下文保存新 tag，核对 digest 后将新引用交给工作流。原镜像已满足要求，且代码、模型通过共享挂载提供时，无需重新打包。

## 入口 A：从零创建开发机并配置 SSH

### 1. 选定资源池与队列
使用同插件的 `aihc-gpu-pool-finder` 查询有空闲卡的资源池与队列（GPU 在描述中一律使用接口规格标识，如 `baidu.com/<YOUR_GPU_SPEC>`）：
- 全托管池（`aihc-` 前缀）建机传 Elastic 子队列 ID；自运维池（`cce-` 前缀）传队列名（如 `default`）。
- **借用队列注意**：借用队列上的开发机可能被随时无通知回收，且 `ModifyDevInstance` 不支持更换队列（返回 `400 can't change resourcePool info`）；长耗时构建优先选非借用队列，在借用队列上改造完应立即保存镜像。
- 用户已提供可用的项目镜像时优先复用；没有配套镜像时优先选择无需认证即可拉取的公开基础镜像。若由私有镜像建机且稍后要保存新镜像，提前核对拉取凭证有效期。

### 2. 查找同 VPC 应用型 BLB 与空闲端口
公网 SSH 可绑定与资源池同 VPC 的任一可用应用型 BLB（脚本自动过滤 `CCE/` 前缀的集群系统 BLB）：

```bash
python3 <skill_dir>/scripts/devbox.py blbs <POOL_ID> --region "$REGION"
python3 <skill_dir>/scripts/devbox.py ports <BLB_ID> --region "$REGION"
```

### 3. 编写 spec 并经用户确认后建机
参照 `references/spec.example.json` 准备配置。`pfs` 和 `bos` 各可传对象或列表。新建管线验证机时，仅在北京且运行身份有读取权限时使用官方 Daft 桶。其他地域或无权访问时，按[自有桶准备说明](../pipeline-decompose/references/workflow-tpl-assets/README.md#开发机默认的-daft-只读挂载)准备同地域副本，同步替换模板默认值和任务实参。在 spec 中显式加入所选的只读 `bos`（`sourcePath` 为桶/前缀、`mountPath` 为容器绝对路径、`readOnly` 默认为 true）。通用 `create` 不自动添加卷。将队列、规格×卡数、CPU/内存/系统盘、镜像、PFS/BOS 源与挂载点、读写方式及 BLB 端口列给用户确认后执行：

```bash
python3 <skill_dir>/scripts/devbox.py create spec.json                          # 预览，输出 fingerprint
python3 <skill_dir>/scripts/devbox.py create spec.json --confirm <fingerprint>  # 用户确认后建机
python3 <skill_dir>/scripts/devbox.py wait <name>
python3 <skill_dir>/scripts/devbox.py ssh-config <name>
ssh <name>
```

- `create` 先持久化 `clientToken` 到本地台账 `~/.aihc-devbox/state.json`；台账有同名且未标记删除的实例时直接返回。这不是实时状态。创建请求超时、返回结果不明或台账里的实例连不上时，先在正确账号和地域用 `inventory` 与 `inspect` 核对云端实例及项目归属，不换名称或 token 盲目重建。
- 共享账号下只操作本地台账登记的自建实例，不复用、不修改他人开发机。
- 状态 `1` 排队 → `2` 拉取/启动 → `3` 运行中（`18/19/20` 为失败）。刚变为 `3` 时容器内 `sshd` 可能仍需数十秒启动，首次连接若遇 `Connection refused` 可每 10 秒重试、最多等待 3 分钟。
- 若停在状态 `1` 超过 10 分钟且 `podName` 为空，多为单节点同时满足卡数/CPU/内存/系统盘的余量不足，先删除后核查单节点最大余量。

### 启动异常时查开发机事件

开发机卡在调度、拉镜像或启动阶段时，可在同账号、同地域先用 `inventory` / `inspect` 核对准确的 `dv-*` ID，再按[开发机事件参考](references/devbox-events.md)查事件。正常启动无需查询。开发机事件不是工作流 `failureEvents`，也不是 RayJob Worker 日志。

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
python3 <skill_dir>/scripts/ccr_temp_password.py --registry <VPC域名> --hours 2 --out /tmp/ccr.env            # 预览
python3 <skill_dir>/scripts/ccr_temp_password.py --registry <VPC域名> --hours 2 --out /tmp/ccr.env --confirm  # 用户确认后签发
```

### 4. 提交并轮询保存镜像任务
参照 `references/pack.example.json` 填写目标仓库与新 `imageTag`（每次使用新 tag，不覆盖已有 tag）。经用户确认后执行：

```bash
# 提交 CreateDevInstanceImagePackJob（提交后立即删除本地含密码的 pack.json）
python3 <skill_dir>/scripts/devbox.py pack-image <name或dv-id> --pack-spec /tmp/pack.json                          # 预览
python3 <skill_dir>/scripts/devbox.py pack-image <name或dv-id> --pack-spec /tmp/pack.json --confirm <fingerprint>  # 用户确认后提交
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
  python3 <skill_dir>/scripts/image_ref.py --patch-wget <源镜像含tag> <目标新tag镜像>            # 预览
  python3 <skill_dir>/scripts/image_ref.py --patch-wget <源镜像含tag> <目标新tag镜像> --confirm  # 用户确认后推送
  ```

---

## 开机、关机与定时关机

`devbox.py` 不包含这三个操作，用 `aihc_api.py` 直接调公开 API。都是写操作，会改变实例状态，每次执行前向用户说明并取得确认；只操作本地台账里的自建实例。

| 接口 | 调用 | 前置状态 |
| --- | --- | --- |
| [StartDevInstance](https://cloud.baidu.com/doc/AIHC/s/Fmbkovqsa) | `POST`，Query `devInstanceId` | `5` 已停止或 `18` 失败 |
| [StopDevInstance](https://cloud.baidu.com/doc/AIHC/s/Ymbkoethu) | `POST`，Query `devInstanceId` | 除 `5`、`11`、`18`、`19`、`20` 外均可 |
| [TimedStopDevInstance](https://cloud.baidu.com/doc/AIHC/s/Kmbkpd1zi) | `POST`，body `{"devInstanceId": "<dv-*>", "enable": true, "delaySec": <大于 3600 的秒数>}`；`enable: false` 取消 | `3` 运行中 |

```bash
python3 <skill_dir>/scripts/aihc_api.py call StartDevInstance --region <地域> --method POST --param devInstanceId=<dv-*> --confirm
python3 <skill_dir>/scripts/devbox.py wait <name>
python3 <skill_dir>/scripts/aihc_api.py call StopDevInstance --region <地域> --method POST --param devInstanceId=<dv-*> --confirm
```

开机后用 `wait` 等到状态 `3` 再连接；关机后用 `inspect` 回读到状态 `5`。原本停机的实例在验证完成后停回去。调试期间可以开启定时关机，避免忘记关机一直占用队列资源。

## 收尾：查看与安全删除开发机

```bash
python3 <skill_dir>/scripts/devbox.py list
python3 <skill_dir>/scripts/devbox.py delete <name>        # 预览要删除的实例
python3 <skill_dir>/scripts/devbox.py delete <name> --yes  # 用户确认后删除
```

- 删除操作不可逆，执行前必须取得用户确认；未要求删除时保留开发机。
- `delete` 仅允许操作本地台账中自己创建的实例，提交后调用 `DescribeDevInstance` 复核 `HTTP 404`（`NotFound`）。报告清理结果时，再用同账号、同地域的完整 `inventory` 核对精确 ID 不在列表中，并验证原 SSH 端点不可达（适用时）。单次 404 或单独连不上 SSH 不足以证明已删除。
