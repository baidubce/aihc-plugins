---
name: baidu-add-model-server
description: 把 VLA 模型做成具身评测可用的自定义镜像模型服务（MS）的端到端流程：可以从零开始，先在 GitHub 上确认模型的上游复现方案，按三层构建镜像（上游 CUDA 基础镜像 → 模型 base 镜像 → 评测集适配），也可以直接改造一台能 SSH 的百舸开发机；改造部分包括只读体检判档、补 Ray 环境、写服务、L1 协议级自检、交付前清理，交付每个 benchmark 一条启动命令；用户明确要求时再用 OpenAPI 保存镜像、创建 customImage 评测、取分并与平台预置模型比分。适用于从开源仓库复现模型服务镜像、把 VLA 模型做成 MS、开发机改造或中断恢复、MS 起不来、/config 超时、首帧超时、报「MS 节点不足」、startup_timeout、自定义镜像评测提交与比分。
---


# 开发机改造成 Model Server

## 适用场景

- 用户只有模型的开源仓库和权重，要从零做出能复现的模型服务镜像：先在 GitHub 上确认上游 Dockerfile 与依赖，按三层构建（第 0 层上游基础镜像、第 1 层模型 base、第 2 层评测集适配），每层留来源记录。见「步 0」。
- 用户有一台能 SSH 的百舸开发机，模型多半已在上面手工跑通，要把它改造成具身评测可用的模型服务（MS）。之后用户把开发机保存为镜像，以「用户自定义镜像」方式提交评测。全程不改平台代码。
- 继续或恢复一次中断的开发机改造。
- 排障：MS 起不来、`/config` 探活超时、首帧 act timeout、任务等满 600s 报「MS 节点不足」、L1 全绿但平台 0 分。
- 只读检查：开发机是否满足自定义镜像的 Ray 约束、装的 harness 是哪个版本、属于哪一档、要不要补装 Ray。
- 用户**明确要求**时：
  - 用 OpenAPI 把改造好的开发机保存为镜像，以 `customImage` 创建评测并取分（见「步 9」）；
  - 或者把自定义镜像的分数与平台预置模型比对（见「与平台预置模型比分」）。

## 不适用场景

- 把模型做成控制台下拉里的平台预置模型。这需要改控制面注册表和数据面参数映射。
- 新增评测集、改数据面、直接去集群换镜像或改部署。
- 用 `docker build` 或 docker 命令构建镜像。步 0 只读上游 Dockerfile，在开发机上照它逐段执行，再「保存为镜像」。
- 拿来源查不到的预制镜像当父镜像改造后交付。这类镜像只能当参照，见「步 0」。
- 用户没有明确要求时，不主动代为保存镜像或提交评测，默认由用户在控制台完成。

## 前置条件（本技能不代办，缺了会停在步 0–2）

- 已开通百度百舸 AIHC。改造已有开发机时，已创建好一台开发机（[创建开发机](https://cloud.baidu.com/doc/AIHC/s/Tm6db1z9p)）；从零开始时，由步 0 用第 0 / 1 层镜像建开发机（需要一个有空闲卡的队列，和能读写权重的 PFS / BOS）。
- 开发机已开启 SSH：公钥已放进开发机，安全组放行 SSH 端口，本机能连通。
- 账号已开通具身评测，能以自定义镜像新建评测任务。
- 走步 9 时还需要：
  - 百度智能云 AK/SK；
  - 一个 CCR 企业版实例：VPC 域名、命名空间，以及能推送的账号和密码。没有账号密码时，可以经用户同意用 AK/SK 签临时密码（步 9a 第 4 条）。
  - 权重所在的存储（PFS / BOS / CFS / RapidFS）、实例或路径，以及它挂进容器的挂载位置。准备 AK/SK 时一并问，见步 9「通用规则」。

## 随附文件说明

主流程所需内容随技能交付。查空闲卡使用同插件的 aihc-gpu-pool-finder；建机、配 SSH 在百舸控制台操作，也可使用用户自行安装的开发机管理工具。路径均相对技能目录。

| 文件 | 用途与用法 |
|---|---|
| `references/从上游分层构建.md` | 步 0 全文：确认上游复现方案、G0 分层方案、第 0 层查找与转存、第 1 层 `build_base.sh` / `verify_base.sh` 写法、manifest 字段、第 2 层与非原生模型的对齐、常见失败 |
| `references/连接与授权.md` | 阶段 0 全文：地址收集与命令规范化、TCP 探测、授权门禁、登录验证与失败对照表、跳板机、执行纪律、阶段摘要模板 |
| `references/Ray环境.md` | 补装 Ray 解释器：为什么必须装、装在哪、怎么不靠 ENV 进入 PATH，附验证通过的脚本 |
| `references/开发机改造.md` | 主流程脚本：体检、上传、`setup.sh` 模板、运行时同口径离线自检、交付前清理、5d 前置检查表、步 7 详细报告 |
| `references/脚本模板.md` | 服务骨架：形态 A（复用 harness `PredictModelServer`）、形态 B（自己实现协议）、`VECTOR_STEP`、Bearer 鉴权、启动器 `serve.sh`、多 benchmark 配置、训练口径接线 |
| `references/接入表单.md` | 输入 ②–⑥ 的 YAML 表单、可探测字段与出处、填写示例、判废规则 |
| `references/协议自检.md` | 逐条可验的协议与启动清单（`protocol_version = 1`），注明哪些已由脚本自动判定 |
| `references/评测集观测口径.md` | 8 个常用 benchmark 的相机键名、shape、state 字段名与维度、观测开关、action 口径，按 `v0.9.0` 复核。只作速查，不是权威，落地前按阶段 3.5 的三个出处核一遍 |
| `references/观测对齐.md` | 阶段 3.5 全文 |
| `references/恢复点.md` | 中断恢复：`form.yaml` / `PROGRESS` 格式、重新进入时的读取顺序、恢复分支表 |
| `references/改主意回退.md` | 中途改了前面的决定时，回退到哪一步、作废哪些产物、重跑哪道门禁 |
| `references/交互守则.md` | 怎么问、怎么报、怎么收口：一次问齐、推荐项规则、无效回复收敛、auto 边界、出错三分类 |
| `references/交付控制台.md` | 步 8 细则：命令条数与逐字一致、`--ckpt` 为什么可以不同、交付后要提醒的两条坑 |
| `references/走查样例.md` | 用一台假想机走完 G1 到步 8，演示每个停点的输出形状 |
| `references/冒烟测试.md` | L1 协议级冒烟：前置检查表、两终端口径、就绪信号、判读、Troubleshooting 表 |
| `scripts/probe_form_defaults.sh` | 只读。从用户启动脚本、ckpt、模型环境推断表单候选值，逐行输出 `字段<TAB>候选值<TAB>出处`。用法：`<SSH_CMD> -o BatchMode=yes 'bash -s' < <skill目录>/scripts/probe_form_defaults.sh`；启动脚本猜错时前置 `LAUNCH=/root/run_x.sh` |
| `scripts/ray_env_check.sh` | Ray 解释器约束断言，用 `env -i` 复刻运行时口径。要求输出 `RAY_ENV_OK` 且退出码 0。同时检查镜像 PATH 上有 `wget`（KubeRay 默认探针要用）；`KUBERAY_PROBE=1` 时再本地起一次 ray 验证探针，要多出 `KUBERAY_PROBE_OK`（服务在跑、端口被占时不要开）。可用环境变量覆盖 `RAY_VERSION` / `PY_VERSION` / `EXPECT_RAY`（默认 `/usr/local/bin/ray`）/ `IMG_PATH`。两种跑法见下文 |
| `scripts/ms_selfcheck.py` | 对已起好的 MS 跑协议级自动冒烟，逐条 PASS/FAIL，有失败时退出码 1。只依赖 `websockets` + `msgpack` + `numpy`，png/jpeg 用例另需 `pillow`，不依赖 harness。主要参数：`--url`、`--obs-spec`（必给）、`--benchmark`、`--bench-param KEY=VALUE`、`--require-auth`、`--list`。Token 只从环境变量 `VLA_EVAL_SERVER_TOKEN` 读 |
| `scripts/image_ref.py` | 只读。查镜像引用存不存在并打印 digest（多架构逐个平台）。步 0 用它判断 aihc 里有没有上游基础镜像、转存后核对 digest。默认匿名，私有仓库用 `REG_USERNAME` / `REG_PASSWORD` 环境变量。退出码：0 都存在；1 有不存在的；3 网络或鉴权错误 |
| `scripts/ccr_temp_password.py` | 写操作，只在用户选了「用 AK/SK 签临时密码」后用（步 9a 第 4 条）。给 CCR 企业版实例签临时密码，写进用户指定的 env 文件（权限 600），标准输出只有有效期和文件路径。`--check` 检查实例和登录用户名，不签发。读 `BCE_AK` / `BCE_SK`。退出码：0 成功；1 接口失败或实例不在运行；2 参数、凭据或输出文件已存在；3 网络错误 |
| `scripts/devbox_cleanup.sh` | 交付前清理：先 MODE=list，经确认才 MODE=delete。删除临时凭据与验证产物，保留 SSH 支持文件。额外平台日志由 PLATFORM_LOG_DIR 指定，额外路径用 EXTRA_PATHS；通过时输出 CLEANUP_OK。 |
| `scripts/call_eval.py` | 调用百舸 OpenAPI（bce-auth-v1 签名，自动带 `version: v2` 头），只用 Python 3 标准库。环境变量：`BCE_AK`、`BCE_SK`（必需），`AIHC_ENDPOINT`（按地域填，默认 `aihc.bj.baidubce.com`）。用法：`python3 <skill目录>/scripts/call_eval.py METHOD ACTION [key=value ...] [--body file.json]`。输出第一行是 HTTP 状态码。退出码：0 成功；1 非 2xx；2 参数或凭据缺失；3 网络错误（查询类可直接重试） |

`ray_env_check.sh` 的两种跑法：

- **只读判档时**，开发机上还没有这份脚本，从本机经 stdin 送过去执行，不写盘：
  ```bash
  <SSH_CMD> -o BatchMode=yes 'bash -s' < <skill目录>/scripts/ray_env_check.sh
  ```
  轻档时前置 `EXPECT_RAY=<第一个 ray 路径>`，写成 `'EXPECT_RAY=… bash -s'`。
- **改造后与交付前**，脚本已落到开发机，直接跑：`bash /opt/ms-<name>/ray_env_check.sh`。

**口径优先级**：随附资料与本文冲突时，按下面几条理解。

- 凡写「平台挂载路径由提交评测时的 `ckptPath` 决定」或「ckptPath 必填」的地方，一律按「步 8」「步 9」理解：自定义镜像**不接收 `ckptPath`**，权重经 `dataSources` 挂载，挂载后的路径写进 command 的 `--ckpt`。
- `references/交互守则.md`「越界」把「保存成镜像推仓库」挡回。用户明确要求时，这一条由步 9 覆盖；「直接去集群换镜像」仍然挡回。
- 保存镜像的进度查询一律用 `DescribeDevInstanceImagePackJob`。公开文档里的 `DevInstanceImagePackJobDetail` 验证返回 404。
- 交付前清理以步 7 为准：删除 SSH environment 中的令牌和用户私钥；保留 SSH 登录公钥、平台公钥辅助程序、主机密钥和 sshd 配置。

## 规定的 harness 基线：tag `v0.9.0`

需要上游 harness 的服务写法，或者 benchmark 的观测口径时，一律对齐公开仓库 `github.com/allenai/vla-evaluation-harness` 的 tag `v0.9.0`（commit `8798464`）。

```bash
git show v0.9.0:src/vla_eval/benchmarks/<name>/benchmark.py | less
"$MODEL_ENV/bin/python" -c "import vla_eval,vla_eval._version as v; print(v.version, vla_eval.__file__)"   # 开发机上实际装的版本
```

- 镜像 tag 里的 `h090` 只是书写约定，不是 git ref。不要读 `main` 或其他分支。
- 开发机上可能装着多份 vla-eval，例如重建后残留在 `/opt/conda` 的 editable 0.5.0，和服务自己目录下的 0.9.0。处理方法：
  - 逐份列出所在环境、版本号、源码目录，以及该目录的 git tag 和 commit；不是 git 仓库时写「tag 无法核实」；
  - 指出目标服务实际加载的是哪一份：看 `serve.sh` 指向的解释器和目录、服务进程的 Python 环境、`SETUP_INFO`；
  - 以服务实际加载的那份判断版本。不要因为某个环境里有一份旧版，就判定整机是旧版。
- 服务实际用的不是 `v0.9.0` 时（例如以 editable 方式装着 0.5.0）：
  - 明确报出实际版本和源码目录对应的 tag；
  - 键名与协议仍以 `v0.9.0` 为准；
  - 差异写进 `SETUP_INFO`；
  - 不默认走形态 A。
- ⚠️ **唯一的例外是 robodojo**：平台的 RoboDojo BA 镜像跑的是 harness **平台扩展版**，它比 `v0.9.0` 多一个 `RoboDojoBenchmark(action_type="joint"|"ee")` 与整套 ee 口径（`ee_state` 16D / `ee_pose` 16D `dual_eef_pos3_quatwxyz4_gripper1`）。这一条不是「跟随已装版本」，而是 robodojo 的平台事实：
  - 要 joint（14D）：`v0.9.0` 与 平台扩展版 都能跑，口径相同；
  - 要 ee（16D）：平台支持，env_cfg 要开 `observation.robot.world_ee_state: true`。`v0.9.0` 源码里没有 `action_type` 这个参数，ee 口径看 `references/评测集观测口径.md` §3.7，不要因为在 `v0.9.0` 里查不到就判为不支持；
  - 两者取哪套要在 ④/⑥B 里落成 `action_type` + 一份写死 `state_key` 的 yaml（见 `references/评测集观测口径.md` §3.7 开头的对照表与 `references/接入表单.md` 的 ee 变体），差异照样写进 `SETUP_INFO`。
- 相对 `v0.5.0` 的破坏性变化：
  - `PredictModelServer` 改成 `predict(obs, row)` + `reset_episodes` / `finish_episodes`；
  - `SessionContext`、`action_ensemble`、`ema_alpha` 已删除；
  - 新增 `VECTOR_STEP` 等由 HELLO `capabilities` 协商的消息；
  - robotwin 新增 `send_state`；
  - benchmark 收不下的 `observation_params` 改为打 warning。
- `robodojo` 与 `ocbench` 是 `VectorStepBenchmark`，MS 必须声明 `capabilities: {"vector_step": true}` 并实现 `VECTOR_STEP`/`VECTOR_RESULT`。
  - 缺了这一条，线上只表现为 `exit code 1` + 0 episode，没有任何 traceback，MS 日志只有 connect→close。
  - RoboTwin、LIBERO 是单步协议，不声明。

## 平台对自定义镜像的硬约束

自定义镜像不改变运行形态：仍是 RayJob 里的 `WorkerMSCustom` worker group 跑 `ModelServerActor`（`num_gpus=1`）。

1. **镜像必须能组 Ray 集群**：`ray[default]==2.49.2` + Python `3.13.12`，patch 级一致，且裸 `ray` 在镜像 ENV 的 PATH 上、排在第一个。
   - 平台代码对此**没有任何校验**。不满足时任务等满 600s 报「MS 节点不足」，离根因很远，所以必须在改造阶段断言。
   - 模型环境不受这条约束，另起一套即可。
   - 版本值由本技能钉死，不问用户。要改时用 `RAY_VERSION=` / `PY_VERSION=` 覆盖，并写进 `SETUP_INFO`。
2. **服务必须满足协议**：
   - 进程自己从 `MS_PORT` 读端口，监听 `0.0.0.0`；
   - 同一端口提供 `GET /config` 和 WebSocket msgpack。`/config` 返回 200 是唯一的就绪信号，必须在模型加载完、能推理之后才返回。
3. **时限**：从启动到就绪不超过 900s；收到 `SIGTERM` 后 30s 内退出（启动器用 `exec`，让信号直达）。
4. **运行时无外网、无代理**，不依赖 `HF_ENDPOINT`，不假设 `HF_HOME` 可写。

## 三条底线

保存为镜像的本质是 commit 可写层：

1. **镜像只带文件，不带 ENV**。SSH 会话里 `export` 的东西不会进镜像。uv 缓存靠 `/etc/uv/uv.toml` 钉住，可执行入口靠软链进镜像 ENV PATH 上已有的根盘 `bin` 目录。
2. **改造时是 root，运行时未必是**。落盘内容都放 `/opt/*` 并 `chmod -R a+rX`，不依赖 `$HOME`。
3. **运行时无外网**。tokenizer、remote code、编译产物、`gs://` 资源都要在改造时真建一次，并断言存在。

推论：

- 开发机上的手工调试痕迹（`~/.cache`、`/root` 下的实验目录）不能当作镜像内容的来源。脚本用到什么，就由脚本自己产生什么。
- 可写层里有什么，镜像里就有什么。平台写入的凭据文件也会被打进镜像，见步 7「清理」。

## 判读步骤

### 端到端总览

从零开始时按这条链路走，每一段的出口是下一段的入口：

```text
步 0  GitHub 确认上游复现方案 → G0 分层方案 → 第 0 层：aihc 有就复用、没有就从官方转存
      → 第 1 层：用第 0 层建开发机，build_base.sh + verify_base.sh，保存为模型 base 镜像
步 1–8  用第 1 层建开发机，按评测集写 MS，两次 L1，清理，交付启动命令（= 第 2 层的内容）
步 9  保存第 2 层镜像 → CreateEmbodiedEval（customImage）→ 轮询 → DescribeEmbodiedEvalResult 取分
```

已有一台改造对象开发机时，从步 1 开始。已有可复现的第 1 层（manifest 和 digest 核对通过）时，步 0 只做核对。

### 步 0 与八步停点（步 0、步 9 可选）

| 步 | 做什么 | 停下问用户？ |
|---|---|---|
| 0 | （从零开始时）上游复现方案 → 分层方案 → 第 0 层查找或转存 → 第 1 层构建、验证、保存 | **G0**：用户选定 ckpt（上游有多个时）并确认分层方案，同一轮问清 PFS 实例和挂载位置；转存、建开发机、保存镜像每个写操作前单独确认 |
| 1 | 开始前对齐：缺 ①开发机地址、④benchmark 时一次问齐 | **G1**，只问上下文里没有的 |
| 2 | 本地 TCP 探测 → 回显 SSH 命令与探测结果 → 取授权 | **G2**：授权远端执行 / 只生成命令 / 重输 / 取消 |
| 3 | 只读环境探测 | 不问，G2 已覆盖只读 |
| 4 | 判档 | 不问，结论并进 G3 |
| 5 | probe 预填 → 探测结论与预填表单一次回显 → 前置检查 | **G3** |
| 6 | 改造计划 | **G4**：按计划执行 / 看 setup.sh / 调整 / 取消 |
| 7 | setup.sh → 摘要 → L1 → 清理 → 复跑 L1 | **G5**：删除前确认清理清单 |
| 8 | 高亮交付：控制台填写指引 | 只问公钥去留 |
| 9 | （可选，用户明确要求时）OpenAPI 保存镜像 / 创建评测 / 查分 | 进入时把缺的资源连同 PFS 实例和挂载位置一次问齐；每个写操作前单独确认；查询不问 |

- 两条不可让渡的次序：**G2 之前零远端执行**（只读也不行）；**L1 没过不进步 8**。
- 机器门禁（`RAY_ENV_OK`、两次 L1 全通过且退出码 0）只看判据。不过就按 `references/交互守则.md`「出错」处置，不问「要不要继续」。
- 问法规则（一次问齐、首项推荐且推荐不编造、无效回复收敛、auto 边界、阻断与标注）见 `references/交互守则.md`。三条要点：
  1. 一个停点的缺项装进同一次提问。
  2. 推荐值只能按这个优先级取：本次会话用户消息 > 同机记忆 > probe 结果 > 查表。都没有就不标推荐，第 1 项固定为「不确定，先停」。
  3. 终态最后一行是 `下一步建议：…`。
- 判断阻断还是标注：
  - 错了会静默错分数的，阻断；
  - 错了会大声报错、或只影响呈现的，标注；
  - 拿不准按阻断处理。
- 用户显式要求偏离训练口径时照做，但把「偏离项 + 用户原话 + 可能后果」写进 `假设：` 与 `SETUP_INFO`。

### 步 0（可选）：从上游分层构建

只在用户从零开始、或现有镜像来源查不到时进入。全文见 `references/从上游分层构建.md`，要点：

- **0a 只读查上游**：仓库与 commit、Dockerfile 的 `FROM`（含 digest）和各 stage、锁文件 sha256、apt 快照源、推理入口与自带测试、上游给出的**全部** ckpt / 权重变体（仓库与 revision、适用评测集、机器人、训练数据、上游报告分数）、上游有没有为目标评测集写好的转换函数。
- **ckpt 由用户选（硬规则）**：上游有多个 ckpt 或权重变体时，把完整列表连同每个的适用评测集、机器人、训练数据、上游报告分数及出处列给用户，不标推荐、不给默认值，用户选定后才继续；只有一个时也在 G0 写明用哪个、出处在哪。选定的 ckpt 名称、下载来源和校验值写进 manifest。选错了不报错，只是效果复现不了。
- **本机连不上上游时**：raw.githubusercontent.com、huggingface.co、docker.io、nvcr.io 在部分网络下会被固定拦截（0 秒内 `Connection reset by peer`，nvcr.io 匿名返回 401），重试同一地址没有用。上游文件改走 `api.github.com` 的 contents 接口；第 0 层 digest 以上游 Dockerfile `FROM` 行钉的 `@sha256:` 为准；权重用已有副本按 sha256 核对。查不到的项写「未查」，不要猜。细则见 `references/从上游分层构建.md`「0a」「0b」。
- **G0**：ckpt 一行 + 每层一行（父镜像地址 + digest、步骤、与上游不一样的地方及理由、验证项、新 tag），用户确认后才动手。
- **0b 第 0 层**：先用 `scripts/image_ref.py` 查 `ccr-registry.baidubce.com/aihc/` 下有没有同名同 tag、且 digest 与上游一致的镜像；没有才转存（整个 index 原样复制，推前确认 tag 不存在）。
- **0c 第 1 层**：用第 0 层建开发机，`build_base.sh` 照 Dockerfile 逐段执行（apt 只读快照源、pip 带官方哈希 `--require-hashes`），再加平台要的三样：harness `v0.9.0`、`/opt/ray-py`、`wget`。`verify_base.sh` 全过（含 `KUBERAY_PROBE=1 bash ray_env_check.sh`）才清理、保存。
- **来源记录**：每层在镜像里留 `/opt/manifest.json` 与 `/opt/build-info/`；不写凭据、资源 ID、内网 IP。
- 第 1 层存好后，用它建开发机，进步 1。

### 步 1–2：连接与授权

- 起步只需要 ①`host:port` 与 ④benchmark。
- 不默认 SSH 端口 22。百舸是非标端口，常见 `8181`。
- 用户本机 ssh config 里已有主机别名时，可以直接用 `ssh <别名>` 作为 SSH 命令。
- ②③⑤⑥ 不在步 1 问，由 probe 预填后在 G3 一次确认。
- 流程：本地 `nc -z` 探 TCP（不算远端执行）→ G2 → 授权后用 `echo connected` 验证登录。
- 刚建好或刚重启的开发机，状态变成运行中后 sshd 可能还没起来，首次登录报 `Connection refused` 不算失败：每 10 秒重试一次，最多 3 分钟，例如 `for i in $(seq 18); do <SSH_CMD> -o BatchMode=yes -o ConnectTimeout=20 'echo connected' && break; sleep 10; done`。3 分钟后仍连不上再按 `references/连接与授权.md` 排查。
- `dry_run` 下一条远端命令都不执行，只输出命令请用户自跑并贴回。
- 细则见 `references/连接与授权.md`。

### 步 3–4：只读探测与判档

体检脚本见 `references/开发机改造.md`「体检」。全程不安装、不写盘。要回答的问题：

- 镜像 ENV 的 PATH（从 `/proc/1/environ` 取）上第一个 `ray` 是什么；
- 有没有在根盘上、可供软链的 PATH 目录；
- 模型环境、ckpt、远端资源各在哪；
- harness 有几份，服务实际加载哪一份（见「规定的 harness 基线」）；
- 关键路径在根盘还是挂载盘（挂载盘不进镜像）；
- 运行时用户与 HOME；
- 根盘空间与可写层体积；
- 是否有代理或凭据落在文件里（只列路径，不打印内容）。

判档口径只有一个：`env -i PATH="<镜像 PATH>" HOME=/root bash -c 'command -v ray'`。SSH 会话里 `ray --version` 正常不算数。Ray 约束的结论用随附 `ray_env_check.sh` 判（只读阶段按「随附文件说明」经 stdin 执行），以它打出的 `RAY_ENV_OK` / `RAY_ENV_FAILED` 行和退出码为准。

- **轻档**：PATH 上第一个 `ray` 已是 `ray[default]==2.49.2`，按 shebang 反查的解释器是 Python `3.13.12`，且 import 口径也一致。结论是跳过补装，不需要为 Ray 联网。
  - 这时第一个 `ray` 往往是既有路径（如 `/opt/conda/bin/ray`）。跑 `ray_env_check.sh` 要带 `EXPECT_RAY=<该路径>`，否则默认的 `/usr/local/bin/ray` 会让「第一个 ray 路径」一项误报 FAIL。
  - 报告里说明这一点，交付前复跑时也用同一个 `EXPECT_RAY`。
- **重档**：走阶段 2 补装。
  - 重档不等于一定要下载：脚本会先探测可复用的 ray 与 python，命中时打 `RAY_REUSE:` / `PY_REUSE:`。
  - 第一个 `ray` 存在但版本不满足约束时是**硬失败**：KubeRay 只认第一个，软链盖不掉。
- `vla_eval` 和 Ray 装在同一个环境里时，不要往这个环境装模型依赖，否则可能改动 `ray` / `grpcio` / `protobuf` 的版本。
- 某条只读探测命令被执行环境拦下时，把该项记为「未检查」并写进报告，不换写法绕过。

判档表放在 G3 回显最上面。满足项合成一行，只逐行展开不满足项：

```text
环境探测结果（只读，未做任何改动）
| 项 | 现状 | 满足 | 不满足的后果 |
| PATH 上第一个 ray | <路径|无> | ✓/✗ | KubeRay 只认它 → 任务等满 600s 报「MS 节点不足」 |
| Python 3.13.12 | <…> | ✓/✗ | 版本不一致连不上 GCS，不报版本错 |
| harness 版本 | <服务实际加载的版本 / 源码 tag；其余副本另列> | ✓/✗ | 不是 v0.9.0 时按 v0.9.0 核键名与协议，差异写进 SETUP_INFO |
| 其余已满足 | 可软链目录 / 模型环境 / ckpt（根盘|挂载盘）/ 根盘可用 / 代理或凭据落盘 | ✓ | — |
判档: <轻档：已满足 Ray 约束，可跳过补装|重档：需补装 Ray 解释器，需/不需外网>
```

### 步 5：预填表单 → G3 → 前置检查

**5a benchmark 选项**（多选）：

| 选项 | 说明 |
|---|---|
| robodojo | 3 相机 480×640 / `state` 14D / action 14D 绝对关节（`action_type=joint`，默认），vector 协议；`action_type=ee` 时 `ee_state` 16D / `ee_pose` 16D（口径来自 harness 平台扩展版，`v0.9.0` 源码里没有），且 env_cfg 要开 `world_ee_state` |
| robotwin | `head_camera` / `left_camera` / `right_camera` 3 相机 240×320 / `joint_state` 14D / action 14D（`action_type=ee` 时 16D，开 `send_state` 另发 `states` 16D） |
| libero | `agentview`（+wrist）/ `states` 8D / action 7D |
| calvin | `rgb_static`（+gripper）/ `states` 8D / action 7D |

- 其余（simpler / libero_pro / robocasa / behavior_1k）走手填。
- 说明列的数字取自 `references/评测集观测口径.md` §2；不在已核实清单里的名字没有默认值，按 §3.9 现查。

**5b 只读探测**：跑 `scripts/probe_form_defaults.sh`，按 `references/接入表单.md`「可探测字段与出处」逐行映射进 YAML。benchmark 侧字段查表填写。

**5c G3 一次确认**：顺序是判档表 → 预填 YAML（每行注出处）→ `假设：` 块 → 一次选项提问，加至多一条文本题。

- 预填值是候选，不是结论。predict 函数点名之前，由 predict 推出的行标「待核」。
- 以下几行无默认值，不许猜，不标推荐：probe 来的 ckpt，以及 L3 行 `state_layout` / `action_layout` / `action_denormalize_by` / `runtime_downloads`。
- `action_format` 逐字取自 benchmark 的 `get_action_spec()`。模型语义与之冲突时停下问用户，不改串。
- 有构造参数的 benchmark（robotwin `action_type` / calvin `absolute_action`）另收 `action_params`，它必须与提交评测时实际用的值一致。
- `sample_action` 是唯一可降为标注的项。
- 用户累计两次答不出同一行时，收敛成「导出待补清单并停（推荐）/ 补填 / 取消」。

**⑥C 训练口径**（决定有没有分，L1 拦不住）：

- 三项：
  - `action_mode`，以及推理侧是否再叠一次 `state+action`；
  - `is_history`：槽位数、相机、采样率、是否含当前帧；
  - `action_horizon`。
- 必须回**训练入口**的 dataclass/argparse 默认值取证，并带 `file:line`。
- 不许照抄推理 serve 脚本的默认值。
- 拿不到训练脚本就作为 L3 追问用户。

**5d 改造前置检查**：只读，不问人，结论带进 G4。只有两条硬失败：

- `/etc/uv/uv.toml` 已存在，但没把 `cache-dir` 钉成 `/opt/uv-cache`；
- PATH 上第一个 `ray` 不满足约束。

硬失败的选项是「不确定，先停 / 重探（已处理）/ 取消」，重探至多 2 次。完整检查表见 `references/开发机改造.md`「改造前置检查（步 5d）」。

### 步 6：改造计划（G4）

每条计划都写明「落点 / 动作 / 是否需外网 / 可否回滚」：

```text
[1] /opt/ray-py             新建 venv + 装 ray[default]==2.49.2   需外网:<是|否(REUSE)>  回滚:删目录
[2] /opt/uv-bin,/opt/uv-python,/opt/uv-cache                     需外网:<是|否>         回滚:删目录
[3] /etc/uv/uv.toml         cache-dir=/opt/uv-cache                需外网:否              回滚:仅本次新建的才删
[4] /usr/local/bin/{ray,uv} 软链                                   需外网:否              回滚:删软链
[5] /opt/ms-<name>/         server.py / serve.sh / _base.yaml / <benchmark>.yaml×N / obs.<benchmark>.json×N /
                            ray_env_check.sh / ms_selfcheck.py / SETUP_INFO      需外网:否  回滚:删目录
[5b] /opt/<name>-cache/     运行时资源落盘                         需外网:<是|否>         回滚:删目录
[6] <模型环境>              pip install websockets msgpack pillow  需外网:<是|否(REUSE)>  回滚:pip uninstall
不动：模型权重、现有推理栈、/root 下既有实验目录
```

- 轻档时，[1]–[4] 合成一条「REUSE 既有 ray，不写」。
- 计划里有覆盖已有目录或 `rm` 的条目时，不标推荐。
- 进 G4 前 ②–⑥ 必须收齐。G4 之前零写操作。
- 选「执行」即覆盖步 7 的全部安装与写盘，执行中不再逐段确认。

### 步 7：执行、L1、清理、复跑

- **固化成一份脚本**：开发机上的一切改动只来自一份幂等的 `setup.sh`。
  - 本地放在不入库的工作目录，上传到 `/tmp/setup-<name>/`。
  - 两端比对 sha256 后经 heredoc 执行。
  - 改了就整份重跑。
- **脚本必须自带**：
  - 镜像 ENV 回取；
  - 网络只探测、不默认配代理（只在显式传入 `SETUP_PROXY` 时于本进程内生效）；
  - 运行时资源真建并 `test -f` 断言；
  - `chmod -R a+rX`；
  - 结尾写 `SETUP_INFO`：`setup_sha256`、ray/python 版本与来源、harness 实际版本与差异、轻档时用的 `EXPECT_RAY`。
- **Ray 段**：见 `references/Ray环境.md`，先探测可复用的，再决定是否安装。
- **服务段**：见 `references/脚本模板.md`。最容易踩的几条：
  1. 端口读 `MS_PORT`，不写死。
  2. 探活是 `GET /config`，不是 `/health`；权重加载和 warmup 在监听之前完成。
  3. ACTION 永远是 1-D 单步，chunk 只在服务内缓存。
  4. per-episode 状态按 `row.id`（形态 A）或 `session_id`（形态 B）分桶；推理异常回 ERROR，不回零动作，不关连接。
  5. `get_action_spec()` 的 `format` 逐字等于 benchmark 的值，维度照抄，不套「ee=16 / joint=14」这类记忆数。
  6. MS 声明的口径要与提交评测的构造参数成对。例如 robotwin 声明 16D 时必须传 `action_type=ee`，否则会被静默截断成 14 维。
  7. RoboDojo 有 joint 和 ee 两种动作空间（见「规定的 harness 基线」的 robodojo 例外）：模型输出 16D 末端位姿时用 `action_type=ee`（`ee_state` / `ee_pose` 16D，env_cfg 开 `world_ee_state`），joint 和 ee 各写一份 yaml，`state_key` 写死。不要靠改 `format` 串让检查通过。
  8. ⑥C 训练口径要真实透传给推理 CLI，并在启动日志里打一行。
- **观测对齐（阶段 3.5）**：见 `references/观测对齐.md`。
  - 真实键名只认三个出处：`v0.9.0` 参考 MS 的 `_CAMERA_MAP`、benchmark 实现、`docs/reproductions/`。不认开发机上手工跑通时的命名。
  - 禁止改模型侧参数去迁就键名，那常会逐字进入 prompt。
  - 不补零、不嗅探；一个 benchmark 一份 yaml。
  - 自检口径必须等于真实口径。
- **摘要**：`SETUP_OK` 后先给摘要表，用户要了才给详细报告（`references/开发机改造.md`「步 7 详细报告」）。
- **L1（交付门禁）**：

  ```bash
  bash /opt/ms-<name>/ray_env_check.sh                 # 轻档：EXPECT_RAY=<既有第一个 ray> bash …；要 RAY_ENV_OK + 退出码 0
  # 以运行时用户 + env -i 只带镜像 ENV + 代理指向死端口起 MS（命令见 开发机改造.md「自检」），每个 benchmark 各起一次
  "$MODEL_ENV/bin/python" /opt/ms-<name>/ms_selfcheck.py --url ws://127.0.0.1:18000 \
      --obs-spec /opt/ms-<name>/obs.<benchmark>.json --benchmark <benchmark> [--bench-param action_type=ee]
  ```

  - 通过标准：通过数等于用例总数、退出码 0、全程不带 `--skip`。唯一例外是缺 `pillow` 时 png/jpeg 自动降为 INFO。
  - 解释器用模型环境那个，不用裸 `python3`。
  - 自检入口一律是 `/opt/ms-<name>/`，不是 `/tmp`。
  - 人工三项：
    - 日志里的 ckpt 路径就是传入的那个；
    - 观测预处理与上游逐项对齐；
    - `references/协议自检.md` 里标「人工」的条目已过。
- **清理（G5）**：
  - 先只列不删，确认后再删。用 `scripts/devbox_cleanup.sh`：先 `MODE=list` 出清单进 G5，确认后 `MODE=delete`，输出 `CLEANUP_OK` 才算完成。不要另写清理脚本：自写脚本开了 `set -e` / `pipefail` 时，`grep` 查不到代理行之类的内容会返回 1，脚本中途退出，服务停了、文件没删。
  - 以下各项必删，不可剔除：私钥、凭据、history、代理行，以及 **`/root/.ssh/environment`**。私钥不读不打印。
    - `/root/.ssh/environment` 由平台开机时写入整份容器环境变量，里面有这台开发机的令牌类变量（如 `JUPYTER_TOKEN`、`CS_PASS`）。
    - 保存镜像会把它一起打进去。
    - 删除不影响评测：MS 由平台按 `command` 和 `envs` 启动，不依赖这个文件。
  - `/root/.ssh` 下的平台文件，「必删」只指 `environment`。下面两项必须保留，清理时和保存镜像前都不删：
    - SSH 登录所需的公钥辅助程序、主机密钥和 sshd 配置必须保留，不读取或打印密钥内容。先通过 sshd 的有效配置确认受保护路径。
  - 误删 SSH 公钥辅助程序时，使用控制台浏览器终端按服务提供方的恢复流程修复，再确认 SSH 可登录；不要猜测系统文件路径或盲目重启。
  - **平台写入可写层的口令文件和运行日志**也会进镜像，`devbox_cleanup.sh` 一并列出并删除。具体清单如下：
    - `/root/.config/code-server/config.yaml`：带 code-server 登录口令（`password` 键非空）。平台开机脚本不写它，code-server 缺它时自己重新生成。
    - `/root/.local/share/jupyter/runtime/`：`jpserver-*.json` 里有 jupyter token，另有 cookie secret。jupyter 每次启动重建。
    - 运行日志：只清理用户确认过的日志文件、保留目录。平台特有日志目录由用户通过 PLATFORM_LOG_DIR 显式指定；默认不猜测。另清理 supervisor 临时日志和 code-server 日志。
    - 包源配置 `/root/.pip/pip.conf`、`/root/.config/pip/pip.conf`、`/etc/pip.conf`、`/root/.pydistutils.cfg`：平台开机写入镜像站地址，不带账号密码，只删代理行；源地址里带账号密码（`://用户:密码@`）时整份删。
    - 保留 Jupyter 主配置及 SSH 守护进程配置。
    - 保存前核对实际镜像配置的 `Env` 及平台启动时的环境变量注入机制，确认 `JUPYTER_TOKEN` 等敏感变量是否被持久化；只核对变量名、来源和是否持久化，不读取或打印敏感值，不假定某个实例的结论适用于其他用户。发现持久化的凭据时先停下，列出变量名和风险供用户确认；按确认范围处理并重新核对后再保存，不擅自修改或回显凭据。
    - 挂载目录是否进入镜像需以开发机实际挂载信息为准，不清理平台挂载内容。
    - 列出的路径和这里不一致时（平台改了开机脚本），以实际列出的为准，多出来的口令类文件列给用户，确认后放进 `EXTRA_PATHS`。
    - 这些文件只服务开发机自己的浏览器终端和包源。MS 由平台按 `command` 起，删了不影响评测。运行中的 code-server、jupyter 已把配置读进内存，删文件不影响当前的浏览器终端。
  - **验证产物**也删：`/tmp/ray`、`/tmp/torchinductor_root`、`/root/.triton`、`/root/.nv`。依据是三条底线第 2、3 条：编译产物由 `setup.sh` 建到 `/opt` 并断言存在，运行时不靠 `$HOME` 和 `/tmp` 里的缓存。清理后复跑 L1 会重新生成其中几项（如 `/root/.nv`、`/tmp/torchinductor_root`），复跑通过后和 `/tmp/ms-selfcheck.*` 一起再删一次（见 `references/开发机改造.md`「清理」最后一条），不另问。
  - 基础镜像自带的 sshd 主机密钥不用删。
  - `authorized_keys` 只含公钥，默认保留，在步 8 之后单独问去留。
  - 不 `uv cache prune`；不删 `/opt/ms-<name>`、`/opt/<name>-cache`、`/opt/ray-py`、`/opt/uv-*`、`/etc/uv/uv.toml`、模型环境。
  - **清理后按同一条命令复跑整套 L1**。用户催促也不跳过，回一句为什么必须做。
    - `devbox_cleanup.sh` 会先停掉 MS。复跑时整段照 `references/开发机改造.md`「自检」重来：先跑启动段，等它打出 `/config 200` 再跑 `ms_selfcheck.py`。只跑自检那段会连不上（端口无监听）。
    - 不要另写等待循环。
  - 细则见 `references/开发机改造.md`「清理」。

### 步 8：高亮交付控制台指引

只有清理完成、且清理后复跑 L1 全绿，才进这一步。输出必须高亮：

```text
⚠️ 请到百舸控制台「开发机 → 保存为镜像」制作开发机镜像

镜像 tag 必须是全新的一个，不要复用旧 tag（节点有镜像缓存，同名覆盖不生效）。

制作完成后，新建评测任务（模型来源选「用户自定义镜像」）时按下面填：
  image      : <保存后的镜像地址:新 tag>
  command    : bash /opt/ms-<name>/serve.sh --config /opt/ms-<name>/<benchmark>.yaml \
                 --ckpt <数据源挂载点下的权重路径>
  envs       : <取自 SETUP_INFO；用 HF 栈时如 HF_HOME=/opt/<name>-cache/hf HF_HUB_OFFLINE=1 HF_MODULES_CACHE=/tmp/hf_modules>
  数据源     : 把权重所在的 PFS / BOS 挂进来（自定义镜像不接收 ckptPath，权重路径只经 --ckpt 传入）

端口无需填写：平台以 MS_PORT 注入，serve.sh 自己读。命令不经 shell，写在里面的 $MS_PORT 不会被替换；
写死端口（--port 8000、host:8000）会被直接拒绝（400）。
envs 最多 32 个，保留名填了即 400：EVAL_SPEC、EVAL_SPEC_VERSION、EVAL_RESULT_FILE、EVAL_PLATFORM_MOUNT、
EVAL_SRC_MOUNT、EVAL_RESULT_MOUNT、CUDA_VISIBLE_DEVICES、PYTHONPATH、MS_PORT、HTTP_PROXY、HTTPS_PROXY、NO_PROXY、ALL_PROXY、RAY_*。
```

硬要求：

- 实际输出时把 `<name>`、yaml、envs 换成实值，只有 `--ckpt` 的挂载路径可以留占位。
- 命令条数等于 benchmark 数，每条带自己的 `--config`。
- 每条命令除 `--ckpt` 外，逐字等于 L1 跑过的那条。
- 需要 shell 逻辑时用 `/bin/bash -c "…"` 包一层，不用 `bash -lc`。

高亮块之后依次给：

1. `假设：` 汇总；
2. `下一步建议：先用 1 个子任务、少量 episode 提一次核对分数量级，再放全量`；
3. `authorized_keys` 一问：保留（推荐）/ 删除。

细则见 `references/交付控制台.md`。

### 步 9（可选）：用 OpenAPI 保存镜像与创建评测

只在用户**明确要求**用 OpenAPI 做这几件事时进入。不要回答「材料里没有保存镜像的接口」：保存镜像有 OpenAPI，步骤如下。

**通用规则**：

- AK/SK 只放在本机环境变量里：`export BCE_AK=… BCE_SK=… AIHC_ENDPOINT=<地域域名>`。不放到开发机上，因为可写层会进镜像。
- **准备 AK/SK 等资源时，同一轮问清权重存储和挂载位置**。让用户准备 AK/SK、`AIHC_ENDPOINT` 的那一轮，一并让用户给出：权重所在的存储类型（PFS / BOS / CFS / RapidFS）、对应的实例或路径、容器内的挂载位置（`dataSources` 的 `mountPath`）。
  - 时点：从零开始时在步 0 的 G0（建开发机之前），其余情况在进入步 9 时。本次会话里用户已经给过的不再问，只问缺的。
  - 问法按 `references/交互守则.md`「怎么问」：缺项在一条消息里列齐，一行答完。
  - 存储信息没有默认值，不猜。参考任务的 `dataSources`、文档示例里的 `/mnt/pfs` 都不能直接拿来填；已有开发机上探到的挂载点可以列出来供用户参考，不标推荐，也不直接拿来填。实例 ID、存储路径只认用户给的。
  - 用在两处：步 0 建开发机时的存储挂载；9d 的 `dataSources`（按存储类型填实例/路径和挂载位置）与 `command` 的 `--ckpt`（路径必须在挂载位置之下）。
  - 这些信息不是凭据，可以回显，并列进建开发机、创建评测这两次写操作的确认。实例 ID 不写进镜像里的 manifest 和 `SETUP_INFO`。
  - 权重在 BOS / CFS / RapidFS 上时由用户说明，同样问清类型、实例/路径和挂载位置。
  - 没给齐，不建开发机（步 0）、不进 9d。9a–9c 保存镜像用不到它们，可以先做。
- **写操作前逐次确认**。每次写操作前单独列出这几项，等用户点选「确认执行」后才调用：
  - 将创建什么；
  - 在哪个仓库或资源池；
  - 用哪个 tag 或 clientToken；
  - 能否撤回；
  - 创建评测时另列：每条 `benchmarkConfigs` 的总 episode 数（RoboTwin 是 `episodesPerTask × test_num`）、`parallelShards` 与评测集卡数、RoboTwin 平台版本和启动是否可能撞 3600 秒 watchdog（见 9d「RoboTwin 提交前核对」）。
- 一次确认只覆盖当次操作：保存镜像获批，不代表创建评测也获批。
- 只给命令、不代为执行时，同样在每个写操作前写明「执行前确认」。
- 查询类接口不需要确认：`DescribeDevInstance`、`DescribeDevInstanceImagePackJob`、`DescribeEmbodiedEval(s)`、`DescribeEmbodiedEvalResult`、`DescribeEmbodiedEvalBenchmarks`。

**9a 保存前核对（只读）**

1. 开发机运行中：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeDevInstance devInstanceId=<dv-…>
   ```
   返回的 `status` 必须为 3。不是运行中时接口直接拒绝。参数名以百舸公开 OpenAPI 说明为准。
2. 交付前清理已完成：SSH environment 已删除，SSH 辅助程序、主机密钥及配置仍在；清理后复跑 L1 全绿，否则回到步 7。
3. 开发机只由 `setup.sh` 改造过，没有 SSH 会话里的手工补丁。
4. 保存目标和凭据：
   - **保存只写 CCR 企业版**：`registry` 填实例的 VPC 域名（北京验证形态是 `ccr-<实例>-vpc.cnc.bj.baidubce.com`，其他地域换成对应地域段，以实例详情页为准），评测请求里的 `customImage.image` 也写这个域名。
     - 填公网域名（`-pub`）时，任务推送到一半会变成状态 30（失败）。`-pub` 只用于在 VPC 外的本机读取镜像清单做核对。
   - **企业版的账号和密码**：
     - 用户给了就直接用：实例的固定账号，或用户自己签好的临时密码，放在用户给的 env 文件里。
     - 用户没给：停下来问用户，三选一，不设默认，每次都问：
       ① 用户自己提供账号密码；
       ② 用户同意后，用 AK/SK 给用户指定的企业版实例签一个临时密码（`scripts/ccr_temp_password.py`）；
       ③ 先不保存，停在这里。
     - 问 ② 时要说清：有效期几个小时（按保存加评测的时长估，；签出后不能吊销，只能等过期；密码写进用户指定的本机 env 文件（权限 600），不打印，不写进 manifest、日志、命令行参数和 envs。
     - 选了 ② 时，先只读跑 `ccr_temp_password.py --registry <域名> --check`，确认实例在运行、能取到登录用户名，再签发：`python3 <skill目录>/scripts/ccr_temp_password.py --registry <域名> --hours <小时> --out <env 文件>`。env 文件里 `CCR_EE_REGISTRY` 是 VPC 域名，`CCR_EE_EXPIRES_AT` 是过期时间（UTC）。
     - 临时密码过期后，保存和评测拉镜像都会失败。跑长评测前看一眼剩余时间，不够就回到这里重新问用户。
     - 不调同一路径的 PUT（那是重置实例的永久密码）。用户给的个人账号密码文件不改。
   - 模型服务镜像与评测集镜像都放在带凭据的私有仓库时，要放在同一个仓库地址下。
   - 要让别人不带凭据复现时：由用户提供公开仓库（如 `ccr-registry.baidubce.com/aihc/`）的账号，保存到企业版后在开发机上用 crane 复制过去，复制前确认目标 tag 不存在，复制前后核对 digest 一致（`scripts/image_ref.py`，复制后匿名拉 manifest）。用户没要求跨仓库分发时不做这一步。
5. 开发机是用**私有镜像**建的：建机时存的仓库临时密码会过期，过期后保存会停在状态 3 约 6 分钟再变 30，报错里不说是凭据。先确认建机凭据还有效；过期了用 `ModifyDevInstance` 只换开发机配置里镜像的用户名和密码——这会重启开发机换 Pod（约 1 分 20 秒，`/opt` 都在），重启前先查队列还有空闲卡、没有排队，重启后平台会重写 `/root/.ssh/environment`，保存前要再删一次。能用公开地址建开发机就用公开地址。
6. 开发机在借用队列上时，保存前后都可能被回收（不发事件，开发机直接变停止）。被回收后 `ModifyDevInstance` 也换不了队列（400 `can't change resourcePool info`），只能新建开发机重跑。所以借用队列上改造完就尽快保存，不要隔夜留着。

**9b 发起保存（写，先确认）**

请求体文件 `pack.json` 的字段全部必填：

| 字段 | 含义 |
|---|---|
| `devInstanceId` | 开发机 ID（`dv-` 开头） |
| `imageName` | 镜像名 |
| `imageTag` | **每次都用新 tag**，不覆盖旧 tag |
| `registry` / `namespace` | 企业版实例的 VPC 域名 / 命名空间 |
| `username` / `password` | 企业版登录用户名和密码（用户提供的，或用户同意后用 `ccr_temp_password.py` 签的临时密码） |

```bash
python3 <skill目录>/scripts/call_eval.py POST CreateDevInstanceImagePackJob --body pack.json
rm -f pack.json        # 确认返回 2xx 后再删；密码只在这个文件里，不进命令行参数、日志或 envs
```

退出码 3（网络错误）时请求可能已被受理：先只读查一次开发机上有没有在跑的保存任务，确认没有再重试，避免往同一 tag 推两次。

返回 `imagePackJobId`（`tk-` 开头）。

**9c 轮询（只读）**

```bash
python3 <skill目录>/scripts/call_eval.py GET DescribeDevInstanceImagePackJob devInstanceId=<dv-…> imagePackJobId=<tk-…>
```

- 状态码：1 初始化、2 运行中、3 制作中、4 推送中、5 完成、30 失败。轮询到 5 或 30 为止。
- 公开文档里的 `DevInstanceImagePackJobDetail` 验证返回 404，不要用。
- 约每 30–60 秒查一次。可写层几十 GB 时，要按十几到几十分钟等。
- 变成 30 时按这个顺序查：① 开发机是用私有镜像建的，配置里存的建机镜像凭据是否过期（见 9a 第 5 条）；② `registry` 是不是企业版的 VPC 域名，填成公网 `-pub` 域名会停在 4 之后失败；③ `username` / `password` 用的是临时密码时，看它是不是已经过期（env 文件里的 `CCR_EE_EXPIRES_AT`），过期了回 9a 第 4 条重新问用户。不要因为一次失败就换仓库，也不要不问用户就换凭据来源。
- 保存不会停开发机，但保存期间不要再改可写层。
- 成功后镜像地址是 `<registry>/<namespace>/<imageName>:<imageTag>`。

**9d 创建评测 `CreateEmbodiedEval`（写，先确认）**

```bash
python3 <skill目录>/scripts/call_eval.py POST CreateEmbodiedEval clientToken=<新 UUID> --body create.json
```

请求体要点：

- **`modelConfig`**：
  - `modelType=customImage`，不填 `modelName`。
  - `customImage` 包含 `image`（9c 的地址原样填）、`command`、`envs`、`imageConfig`。
- **`command`**：用步 8 那条，`--ckpt` 写用户给的挂载位置下的权重路径。不写死端口，服务读 `MS_PORT`。
- **`dataSources`**：把权重所在的存储挂进来，按用户给的存储类型填，`mountPath` 用用户给的挂载位置（见「通用规则」）。`ckptPath` 不会传给自定义镜像。
  - 已验证可用的类型与字段：
    - `pfs`：`name` 填 PFS 实例 ID，`sourcePath` 填实例内 `/` 开头的路径，`mountPath` 填挂载位置；
    - `bos`：`sourcePath` 填 `<bucket>/<prefix>`，不带前导 `/`；
    - `cfs`：`options.cfsInstanceId`、`options.cfsMountPoint` 必填，`sourcePath` 填实例内绝对路径，目录必须事先存在；
    - `rapidfs`：`name` 填 RapidFS 实例 ID，`sourcePath` 填 Master `ip:port`。
  - 请求体里不要写 `pfsId`，也不要依赖 `rapidfsSubPath`，控制面会丢弃。
  - 公开文档已覆盖 BOS / PFS / CFS / RapidFS；文档和代码不一致时以这里的字段为准，不要回复「只支持 BOS」。
- **`imageConfig`**：
  - 私有镜像带 `username` 和 `password`，两者同时填或同时不填。
  - **密码只放 `imageConfig.password`**，不放进 `envs`，因为 `envs` 在任务详情里会原样返回。
- **`envs`**：必须是数组，每个变量是数组里的一个对象（字段名照接口文档或同队列成功评测的请求体），没有环境变量时写 `[]`。写成对象（`{}` 或 `{"KEY": "VAL"}`）会返回 400，报错是 `cannot unmarshal object into Go struct field ... envs of type []openapi.EnvVar`；400 时评测没建出来，改好后换新的 `clientToken` 重提。最多 32 个，避开步 8 列出的保留名。
- **`benchmarkConfigs[]`**：
  - 一个子任务一条，写子任务名、`episodesPerTask`、benchmark `params`（如 RoboDojo 的 `env_config`、`seed`）。
  - **每一条都必须带 `modelOverride`，至少包含 `chunkSize` 和 `extraArgs`**。只要有一条缺失，创建就返回 400，`customImage` 也不例外。
  - **`customImage` 的 `modelOverride` 不会传给镜像**：平台按镜像自己的 `command` 原样起服务（数据面「ms_args 不参与拉起」），`chunkSize` / `extraArgs` 只用来过创建校验、记进结果。镜像实际用的 chunk 由 MS yaml 决定。所以 `chunkSize` 填成 MS yaml 里的实际 chunk 长度，结果里记的值才对得上；想换 chunk 要改 yaml 重做镜像，只改这个字段不生效。
  - `modelOverride` 的值按镜像自身的训练口径填。要与平台预置比分时，取 `DescribeEmbodiedEvalBenchmarks` 返回的预置默认值，或从基线任务现查，并让 MS yaml 的同名口径与之一致（见「与平台预置模型比分」第 2 条）。
  - 图像翻转、夹爪符号、动作反归一化这类推理协议细节由镜像自己保证。
  - **`parallelShards` 是评测集侧的分片数**，和模型服务用几张卡无关。必须大于 0，不填返回 400（`benchmarkConfs[0].parallelShards must be > 0`）。另外还要同时满足三条，否则也是 400：是评测集卡数的整数倍、每卡不超过上限、不超过本次总 episode 数。RoboTwin 每卡上限：旧版平台是 4；新版按接口规格设置不同上限，提交前按实际接口约束确认。无法确认规格上限时，每卡先不超过 2。评测集 1 张卡、少量 episode 时填 1。
  - **RoboTwin 先过下面的「RoboTwin 提交前核对」**，每一项的结论写进本次写操作的确认。
  - RoboTwin 走末端位姿时 `params.action_type=ee` 要和 MS 的声明一致（或只靠 MS 经 HELLO 声明、params 不填），不然 16D 会被静默截成 14D。
  - 要录视频时每条加 `recordVideo: true`，取回走 `DescribeEmbodiedEvalVideo`（预签名地址约 15 分钟有效）。录的是仿真器头部相机画面，和模型自己预测的未来帧无关。
- **其余字段**：资源规格、队列、资源池等字段名以百舸公开 OpenAPI 说明为准。最稳的做法是先只读查一个成功的同类任务（`DescribeEmbodiedEval`），照它的结构改。
  - **`queueId` 在自运维资源池上填队列名**：资源池 ID 以 `cce-` 开头时，`queueId` 填 `DescribeQueues` 返回的 `queueName`（如 `default`），不是 `queue-` 开头的队列 ID。填成队列 ID 会返回 403 `Forbidden`（`Operation is not allowed`），评测没建出来，改成队列名后换新的 `clientToken` 重提。aihc-gpu-pool-finder 只列队列 ID，队列名用 `python3 <skill目录>/scripts/call_eval.py GET DescribeQueues resourcePoolId=<资源池ID>` 查。全托管资源池照同队列成功评测的写法。
  - 照搬时会连带原任务的队列、资源池、`dataSources`（存储实例和挂载点）、镜像地址和 `--ckpt` 路径。提交前把 `customImage.image`、`command`（含 `--ckpt`）、`dataSources` 的类型 / 实例 / `mountPath`、`modelOverride`、队列和资源池逐项列给用户核对，写进本次写操作的确认里。照搬带出来的 `dataSources` 与用户给的 PFS 实例、挂载位置不一致时，以用户给的为准，差异列进确认。
  - 同一请求体用请求里给的资源池 ID 连续返回 500 时，不要原样重试：查同队列成功过的评测用的是哪种资源池写法（`resourcePoolType` 与对应的资源池 ID），照它改。借用队列上验证改成同队列成功评测的写法后一次建成。
- **clientToken**：每次新建任务都生成新的；同一次请求因网络错误（退出码 3）重试时沿用原值，避免重复建任务。
- **观测开关**：benchmark 参数里不要填 `send_state` / `num_envs` / `render_every` 这类同时由 MS 声明的观测开关，除非有意要压过 MS 的声明（见下节）。

**RoboTwin 提交前核对**（只读，不问人；结论逐项写进创建评测那次写操作的确认）：

1. **先判平台是哪一版**：`python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=robotwin_pi05 benchmarkName=robotwin`（`modelName` 必填；调用报错时不能当成「没有这个参数」）。看任一子任务的 `paramsSchema`：
   - `test_num` 的说明里写「episodePerTask 固定为 1」，`optionalArgs` 里有 `tasks`：**新版**（BA 镜像 the platform current RoboTwin image 起）；
   - 都没有（`test_num` 说明是「harness 的 max_episodes_per_task 取自本字段」，`requiredArgs` 里有 `task_name`）：**旧版**（the platform legacy RoboTwin image）。
   - 拿不准时两边取严：启动时长按旧版估（第 3 条），无法确认接口规格的上限时，每卡分片数不超过 2。
2. **总 episode 数 = `episodesPerTask × params.test_num`**，两者不是二选一。`test_num` 不填按 100 算（平台默认参数），所以只把 `episodesPerTask` 填成 100 也是 10000 集，几小时跑不完。固定写 `episodesPerTask: 1`，要跑 N 集就写 `params.test_num: N`：每个 episode 对应一个种子，同一种子重复跑场景完全相同，`episodesPerTask > 1` 只是确定性重复（新版直接拒收）。确认里写出「总 episode 数 = 1 × N」。平台不出部分成功率，跑太久只能手动停，停了拿不到分。
3. **启动时长与 watchdog（旧版最容易失败的一项）**：
   - 旧版每个分片启动时先跑专家规划器校验：按种子逐个试，攒够 `test_num` 个专家能做成的种子才开始第一个 episode。这段时间不喂 watchdog，进度里 `total_episodes` 一直是 0。平台给 RoboTwin 的 watchdog 是 3600 秒，公开评测集的参数改不了。超时的表现是 `shard_failures` 全是 `watchdog`、0/0，一个 episode 都没跑；原样重提还会再超时。
   - 校验时长随任务步数上限（第 6 条）和要试的种子数增长。要试的种子数至少是 `test_num`，专家做不成的种子越多试得越多，demo_randomized 下明显更多。加分片不缩短（每个分片各跑一遍）。
   - 已知数据（FastWAM 验证，test_num 100）：place_container_plate（clean，400 步）约 6.5 分钟出首个 episode；open_microwave（clean，1500 步）约 48 分钟；put_bottles_dustbin（clean，1700 步）超过 60 分钟被杀；open_microwave、scan_object（randomized）估算约 52–53 分钟。
   - 其余任务没有验证，用同事的估算式看量级：启动秒数 ≈ 240 + 0.015 × 试的种子数 × 步数上限。系数只用两次验证、一种卡型标定，换卡型会变；试的种子数先按 `test_num` 的 1.2 倍估（由 open_microwave clean 的 48 分钟反推），demo_randomized 要往上加。
   - 怎么做：上面已知会超时或贴近上限的任务，以及估出来超过 45 分钟的，在旧版上按「大概率超时」告诉用户，给三个选项：减小 `test_num`（校验时间大致按它线性缩短，但样本少，和榜单的 100 集不可比）、等平台换新版镜像、请平台按任务调大超时。不要用 `skip_expert_check=true` 绕：它改用连续种子，专家做不成的种子也计入分母，分数和榜单不可比。
   - 启动阶段 `total_episodes` 为 0 不代表卡死，按上面的耗时等；过了 60 分钟仍是 0，基本会被 watchdog 杀掉。
   - 新版：`seed=0` 且 `test_num ≤ 100` 时直接用镜像自带的种子表，启动不再跑校验；`seed` 不为 0 或 `test_num > 100` 时仍和旧版一样现跑，同样受 3600 秒限制。
4. **`instruction_type`**：旧版默认 `seen`；榜单 Hard（demo_randomized）用的是 `unseen`，对榜单时显式填。新版不填时按场景取（demo_clean → seen，demo_randomized → unseen）。
5. **`render_every`**：提交时 params 里写了这个键，会静默盖过 MS 的声明（见「与平台预置模型比分」第 3 条）。MS 声明了大于 1 的值来提速、而这次要按榜单复现时，在 params 里写 `render_every: 1` 即可，不用重做镜像；要用 MS 的声明就不写这个键。新版要求 params 里的 `render_every` 整除 `modelOverride.chunkSize`，不整除返回 400。用法与代价见 `references/评测集观测口径.md` §3.6。
6. **步数上限 `max_steps`**：平台按任务下发，等于该任务的 step_lim（取自镜像内 `_eval_step_limit.yml`），不是 harness 兜底的 1700。判「`avg_steps` 顶到上限」时和这个值比，拿 1700 比会把 400 步顶格的 0 分任务看成正常。
   - 400：adjust_bottle、beat_block_hammer、click_alarmclock、click_bell、grab_roller、lift_pot、move_can_pot、move_pillbottle_pad、move_playingcard_away、move_stapler_pad、pick_diverse_bottles、pick_dual_bottles、place_a2b_left、place_a2b_right、place_container_plate、place_fan、place_mouse_pad、place_object_scale、place_object_stand、place_phone_stand、press_stapler、rotate_qrcode、stamp_seal、turn_switch
   - 500：place_bread_skillet、place_burger_fries、place_empty_cup、place_shoe、scan_object
   - 600：dump_bin_bigbin、handover_mic、place_dual_shoes
   - 700：open_laptop、place_bread_basket、place_can_basket、place_object_basket、put_object_cabinet、shake_bottle、shake_bottle_horizontally
   - 800：handover_block、place_cans_plasticbox、stack_blocks_two
   - 900：hanging_mug、stack_bowls_two
   - 1200：blocks_ranking_rgb、blocks_ranking_size、stack_blocks_three、stack_bowls_three
   - 1500：open_microwave；1700：put_bottles_dustbin

**9e 查状态与分数（只读）**

- 用 `DescribeEmbodiedEvals` 或按任务 ID 的 `DescribeEmbodiedEval` 轮询，直到 `Succeeded`。
- 之后用 `DescribeEmbodiedEvalResult` 取分数，不要用列表接口的字段代替。
- 排队与节点发现可能耗 600s，MS 启动探活上限 900s，这段时间看不到进度属于正常。RoboTwin 旧版平台还要加上每个分片的专家校验时间（长任务几十分钟），期间 `total_episodes` 一直是 0，见 9d「RoboTwin 提交前核对」第 3 条。
- **RoboTwin 评测 `Failed`，`shard_failures` 全是 `watchdog`、0/0**：启动期专家校验超过 3600 秒被杀，不是模型服务的问题。原样重提还会失败，按 9d 第 3 条换做法（减小 `test_num`、等新版、请平台调超时），不要开 `skip_expert_check`。
- **startup_timeout（30 分钟内未开始运行）**，平台日志里 Ray runtime 起来后约 10 分钟同名 Pod 被重建、反复到超时、MS 本身没报错：间隔约 630s 就是 KubeRay 默认存活探针判失败的时间，先查镜像里有没有 `wget`（`ray_env_check.sh` 会报），没有就在构建层补装、存新 tag。
- 1 个 episode 只证明链路通、分数量级大致对，不能用来评价模型。

### 与平台预置模型比分

用于把自定义镜像的分数与平台预置模型（如 Pi0.5 (RoboDojo)）或开源 harness 基线比对。

1. **先只读查出基线的实际配置**，逐项照抄，不凭记忆填：
   - 按任务 ID 查 `DescribeEmbodiedEval`；
   - 或用 `DescribeEmbodiedEvalBenchmarks` 查预置默认值。
2. **必须一致的项**：
   - 同一份权重；
   - 同一评测集与子任务；
   - 同样的 `episodesPerTask`、`seed`，RoboTwin 还包括 `test_num`；
   - 相同的 benchmark `params`（RoboDojo 的 `env_config`、`send_state` 等）；
   - **`benchmarkConfigs[].modelOverride` 相同**：`chunkSize`、`extraArgs.config_name`、`extraArgs.norm_asset_id`。

   自定义镜像里 MS yaml 的同名口径（chunk、config 名、归一化资产）也要与之一致，否则分差归不到镜像上。
3. **两边的构造参数来源要一致**：
   - 预置 MS 经 HELLO 声明了 `observation_params`（如 `send_state`、`num_envs`、RoboTwin 的 `render_every`）的，自定义 MS 要声明同样的值；或者两边提交时都显式填同一组值。
   - 提交时填的同名键会静默压过 MS 的声明（harness，「Eval config wins」），所以不要一边靠声明、另一边靠填写。
   - 观测编码 `image_format` 两边相同。
4. **判分口径**：
   - 按统计误差判，不要求逐位一致。RoboDojo 本身波动较大，开源复现与官方报告也差约 1 个点。
   - 先用单个子任务、少量 episode 核对量级，再跑全量。
   - 某次示例任务的具体 `chunkSize` 或 `config_name` 不是通用默认值，只能从基线现查。modelOverride 与预置不同的示例任务只证明链路通，分数不能当基线。
5. **基线来源**：XPolicyLab 是 RoboDojo、RoboTwin 官方榜单的模型侧适配层。harness 的 RoboDojo π0.5 服务与平台预置 Pi0.5 (RoboDojo) 都按它的 Pi_05 适配编写，可以作为基线。

## 四个「没有报错但分数是错的」

1. **加载的是那个 ckpt 吗？** 日志里打印一次实际路径。ckpt 参数不给默认值，宁可启动失败。
2. **观测对齐了吗？** 检查相机键名、RGB/BGR、HWC/CHW、归一化、state 字段名与维度、图像翻转。两套命名空间不能混，不要改模型侧参数去迁就键名。
3. **动作语义对吗？** 检查夹爪符号、delta/absolute、`unnorm_key`、chunk 截断位置。
4. **推理框架的默认值等于训练时的值吗？**
   - 验证案例：dm05 / RoboDojo 的 `action_mode` 训练用 `ABSOLUTE`，推理默认 `RELATIVE`，再加上缺 20 路历史帧。
   - 结果是 L1 全绿、`num_errors=0`、`avg_steps` 顶到 max_steps、0 分。RoboTwin 的 max_steps 按任务取（400–1700），和该任务的值比，见 9d「RoboTwin 提交前核对」第 6 条。

## 输出要求

- 每完成一个逻辑阶段只报一行：`✓ <完成了什么，带关键数字> → 接下来 <Y>`。
- 默认输出 ≤500 字符。规定的表、计划块、FAIL 详情、命令块不受此限。
- 结论先行，直接给出：
  - 判档结论；
  - 是否需要补装 Ray；
  - harness 实际版本与差异（有多份时逐份列出并指出服务加载哪份）；
  - L1 判据：`RAY_ENV_OK`，以及每个 benchmark 一行通过数/总数与退出码。
- 未检查的项、被拦下的命令、假设，写进 `假设：` 块，并说明不对时会影响什么。
- 每个终态最后一行是 `下一步建议：…`。G4 之后、步 8 之前的终态，在它上一行加 `⚠️ 此可写层未完成清理与复检，勿保存为镜像`。
- 出错按 `references/交互守则.md`「出错」格式报，不贴堆栈：卡在哪、发生了什么、影响、打算、需要你做什么。
- 不打印私钥、token、AK/SK、仓库密码。dump `/proc/1/environ` 时过滤凭据类键。
- 调用方要求结构化输出时，按调用方给出的格式输出。

## 常见误判

| 误判 | 正确做法 |
|---|---|
| 用 SSH 会话里的 `ray --version` 判档 | 只认 `env -i PATH=<镜像PATH>` 口径下的第一个 `ray`，并按 shebang 反查解释器版本；结论以 `ray_env_check.sh` 的结论行和退出码为准 |
| 只读阶段要跑 `/opt/ms-<name>/ray_env_check.sh`，但它还不存在 | 从本机经 stdin 送过去执行：`<SSH_CMD> -o BatchMode=yes 'bash -s' < <skill目录>/scripts/ray_env_check.sh`，不写盘 |
| 轻档机上 `ray_env_check.sh` 报「第一个 ray 是 /opt/conda/bin/ray，期望 /usr/local/bin/ray」，于是判为不满足 | 这是默认 `EXPECT_RAY` 造成的误报。用 `EXPECT_RAY=<实际路径>` 复跑，全部 PASS 即满足，报告里说明 |
| `/opt/conda` 里有一份 editable 的 vla-eval 0.5.0，就判定整机是 0.5.0 | 逐份列出，以服务实际加载的那份为准（看 `serve.sh` 与服务进程的 Python 环境） |
| 开发机装着 harness 0.5.0，就照 0.5.0 写服务 | 以 `v0.9.0` 为准核键名与协议，差异写进 `SETUP_INFO`；不默认走形态 A |
| RoboDojo 的 MS 不声明 `vector_step` | 必须声明并实现 `VECTOR_STEP`/`VECTOR_RESULT`；`--benchmark robodojo` 自检会拦住 |
| `v0.9.0` 源码里 RoboDojo 没有 `action_type`，就认为 RoboDojo 只收 14D 关节，让末端位姿模型在 MS 内转成关节，或改 `format` 串 | 平台的 RoboDojo 支持 `action_type=ee`：用 `action_type=ee` + `ee_state` 写死的 yaml + env_cfg 开 `world_ee_state`。任何情况下都不改 `format` 串 |
| robodojo 的 ee 也照 robotwin 写 `action_type=qpos`，或把 `ee_state` 加进 `state/states/joint_state` 的 fallback 链 | robodojo 取值是 `joint`/`ee`（不叫 `qpos`），对不上直接 ValueError；`ee_state` 不进 fallback 链，一份 yaml 一个 `action_type` |
| `obs.json` 写 224×224 或模型内部相机名 | RoboDojo 线缆尺寸是 480×640×3，键名用 benchmark 实发的那套；写错时 L1 照样全过 |
| 训练口径照抄推理 serve 脚本的默认值 | 回训练入口取证，并带 `file:line` |
| 认为平台挂载路径由 `ckptPath` 决定 | 自定义镜像不接收 `ckptPath`；权重经 `dataSources` 挂载，路径写进 command |
| 照搬参考任务的 `dataSources`，或拿开发机上的挂载路径当评测的挂载位置，不问用户 | 准备 AK/SK 等资源时，同一轮让用户给出 PFS 实例和挂载位置；`dataSources` 按它填，`--ckpt` 写在这个挂载位置下 |
| 「保存镜像的 OpenAPI 不存在」，于是只给控制台路径 | 用户要求 OpenAPI 时，走 `CreateDevInstanceImagePackJob` + `DescribeDevInstanceImagePackJob` 轮询 |
| 用 `DevInstanceImagePackJobDetail` 轮询保存进度 | 它验证返回 404，改用 `DescribeDevInstanceImagePackJob`，轮询到状态 5 或 30 |
| CCR 企业版的 `registry` 填公网 `-pub` 域名 | 填实例的 VPC 域名，`customImage.image` 也写 VPC 域名；`-pub` 会在推送中失败（状态 30） |
| 用户没给企业版凭据，Agent 直接用 AK/SK 签临时密码 | 先停下问用户三选一（自己提供 / 同意后用 `ccr_temp_password.py` 签临时密码 / 先不保存），不默认选签发；签了就写进 600 权限的 env 文件，不打印 |
| 清理只删 history 和私钥 | 还要删 `/root/.ssh/environment`，里面有平台写入的令牌类变量，会被打进镜像 |
| 清理时把 SSH 配置目录整体当成凭据删除 | 只删除确认的令牌环境文件与用户私钥，保留登录公钥、平台辅助程序、主机密钥及配置；误删时从控制台按服务方恢复流程修复 |
| `customImage.envs` 写成 `{}` 或 `{"KEY": "VAL"}` | 必须是数组，没有变量写 `[]`；写成对象返回 400（`cannot unmarshal object ... of type []openapi.EnvVar`），评测没建出来，换新 `clientToken` 重提 |
| 清理时自己写一段 `set -euo pipefail` 的删除脚本 | 用 `scripts/devbox_cleanup.sh`；自写脚本里 `grep` 查不到内容返回 1，脚本中途退出，服务停了、文件没删 |
| 新开发机首次 SSH 报 `Connection refused` 就判开发机坏了 | 刚变成运行中时 sshd 可能还没起来，每 10 秒重试，最多 3 分钟 |
| raw.githubusercontent.com / huggingface.co 连接被重置就反复重试 | 0 秒内被重置是固定拦截，换 `api.github.com` contents 接口；镜像 digest 以 Dockerfile `FROM` 钉的为准；权重用已有副本核 sha256 |
| 创建评测只写「模型来源=自定义镜像」 | 写全 `modelType=customImage`、`customImage.image/command/envs/imageConfig`、`dataSources`、`imageConfig.password`，`Succeeded` 后调 `DescribeEmbodiedEvalResult` |
| 自定义镜像评测省掉 `modelOverride` | 每条 `benchmarkConfigs` 都必须带 `chunkSize` 和 `extraArgs`，缺一条创建即 400 |
| 以为改 `modelOverride.chunkSize` 就改了自定义镜像的 chunk | 它不传给镜像，只过校验、记进结果；实际 chunk 由 MS yaml 定。填成 yaml 的实际值，要换 chunk 就改 yaml 重做镜像 |
| RoboTwin 把 `episodesPerTask` 和 `test_num` 都填成想要的 episode 数，或只把 `episodesPerTask` 填成 100 | 实际数是两者乘积，`test_num` 不填按 100 算。固定 `episodesPerTask: 1`、`test_num: N`，确认里写出总数，比分两边用同一组值 |
| RoboTwin 长任务 `total_episodes` 一直是 0，以为卡死就停掉，或者开 `skip_expert_check` 提速 | 旧版平台启动时每个分片现跑专家校验，长任务几十分钟，超过 3600 秒被 watchdog 杀（`shard_failures` 全是 `watchdog`）。提交前按 9d「RoboTwin 提交前核对」第 3 条估；`skip_expert_check` 会让分数和榜单不可比 |
| RoboTwin 判「`avg_steps` 顶到 `max_steps`」时拿 1700 比 | 平台按任务下发 step_lim（400–1700），和该任务的值比，见 9d 第 6 条 |
| 比分时只对齐 seed 和 episode 数 | 还要对齐 `modelOverride` 的 `chunkSize`、`extraArgs.config_name`、`extraArgs.norm_asset_id`，以及 benchmark params |
| 保存镜像、创建评测时不提示确认 | 每个写操作前单独确认，一次确认只覆盖当次 |
| 复用旧镜像 tag | 每次保存都用新 tag，节点有镜像缓存 |
| `/config` 返回 200 就算能推理 | 必须发真实形状的观测计时，跑完整套 L1 |
| 清理后（或任何一次重启 MS 后）起完服务马上跑 `ms_selfcheck.py`，报连接失败 | `devbox_cleanup.sh` 会停服务，复跑 L1 要先按 `references/开发机改造.md`「自检」的启动段重新起 MS，等 `/config` 返回 200 再跑自检。自己写等待循环时不要在 `set -e` 下用 `c=$(curl …)` 取状态码：服务还没监听时 curl 返回 7（连接被拒），整段脚本直接以 7 退出；照启动段用 `until curl -sf …; do …; done` |
| 拿来源查不到的预制镜像改造后交付 | 走步 0：从上游 Dockerfile 分层构建，每层留 manifest；预制镜像只当参照 |
| 上游有多个 ckpt，默认挑名字最像目标评测集的那个 | 效果对不上（同一评测集的不同 ckpt 训练数据和设置不同，分数可差几十个点）。把完整候选表列给用户选，不标推荐；只有一个时也在 G0 写明 |
| aihc 里有同名 tag 就直接用当第 0 层 | 用 `image_ref.py` 比 digest，和上游逐个一致才算有 |
| 纯 CUDA 基础镜像上 L1 全过就交付 | 还要有 `wget`：KubeRay 默认探针用它，缺了评测 startup_timeout；`ray_env_check.sh` 会报，构建层用 `KUBERAY_PROBE=1` 验证 |
| 创建评测不填 `parallelShards`，或按模型服务卡数填 | 它是评测集侧分片数：必须 > 0、是评测集卡数的整数倍、每卡不超过上限、不超过总 episode 数，否则 400；评测集 1 张卡、少量 episode 时填 1 |
| 用私有镜像建的开发机，保存失败就反复重试 | 先查建机凭据是否过期，按 9a 第 5 条换凭据；重启前查队列 |
| checkpoint 配置里有占位路径（`/path/to/...`），就在 MS 里覆盖并检查目录存在 | 先读加载代码确认它会不会被读，用不覆盖的写法试起；用不到的路径不加存在性检查，见 `references/从上游分层构建.md`「非原生模型的对齐」 |
| 模型上游注释说四元数是 xyzw、harness spec 串写 `quatwxyz`，就在 MS 里重排 | RoboTwin 实际是 w 在前，transforms3d `mat2quat`），spec 串是对的；上游注释只是命名不准，训练、部署、写回读法一致。进出用模型上游同一对转换函数，MS 不重排；拿真实数据比两条链路逐位一致为准（OpenWAM 故意重排一次偏差 1.02 / 2.00），结论写进 `SETUP_INFO` |

## 交付边界

- 默认交付止于「改造完成 + L1 协议级冒烟通过」：一台自检全绿的开发机，加上每个 benchmark 一条能填进控制台的启动命令。不改平台任何代码。
- 保存镜像、提交评测默认由用户在控制台完成。用户明确要求时，按步 9 给出 OpenAPI 完整步骤，或在逐次确认后代为调用。
- 不做：做成控制台下拉里的平台预置模型、加评测集、改数据面、直接去集群换镜像或改部署、用 Dockerfile 构建镜像。
- 改造脚本与服务代码默认不入库。用户明确要求入库时，再讨论落位与 commit。

公开版清理说明：保留全部现存 SSH 支持文件（只移除 environment 和用户私钥）。额外平台日志目录须先由用户确认，再通过 `PLATFORM_LOG_DIR` 指定；不设置时不会扫描平台私有目录。
