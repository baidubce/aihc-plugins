---
name: pipeline-decompose
description: 从原始需求实现或从已有代码改造百舸（AIHC）数据处理管线。优先复用已有开发机，否则按自有 CCR 镜像或默认 Daft 镜像建机；在开发机编写或改造代码、逐步验证 RayJob 入口并跑通全链路，再经确认提交工作流，用同批小样本对照产物。用户说「按需求做一条管线」「帮我拆管线」「把脚本改成工作流」「基于官方模板改管线」「开发机跑通了，迁到工作流」「生成 PipelineTemplate」「CPU GPU 分开提交」时使用。也用于从已有工作流运行只读核对 RayJob 配置和 Worker Pod 日志。
---

<!-- aihc-plugins:version-check -->
> **开始前先检查版本**：运行 `python3 <skill目录>/scripts/version_check.py`，看公开插件市场上有没有更新的版本（结果缓存 10 小时）。
> - 结论是「有新版本」（退出码 1）：告诉用户新版本号和更新命令，然后照常继续。
> - 结论是「查不了」（退出码 3）：告诉用户这次没法检查版本，然后照常继续。
<!-- /aihc-plugins:version-check -->

# Pipeline Decompose Skill

**在开发机上编写或改造业务代码、安装依赖、调试单步并跑通全链路，再用工作流复现。** 本机主要做需求分析、资源编排和接口操作。这里的工作流每个 DAG Step 调度一个独立的 RayJob 集群（Head 和按需配置的 Worker），不会在开发机上接着跑。

## 从哪里开始

| 用户目标 | 处理方式 |
| --- | --- |
| 有自己的代码，需拆解或改造 | 先确定开发机和原始运行入口，在开发机上用小样本复现原代码，再按 CPU/GPU 边界拆分、验证 |
| 只有原始需求，没有代码 | 确认样本、目标产物和验收标准，查官方模板、脚本和镜像内的 Daft 算子，在开发机上组合已有算子，缺什么再实现什么 |
| 还没有输入数据 | 先按[准备输入数据](references/sample-data.md)确定来源：用户的 BOS / PFS 路径或公网地址优先，其次是默认挂载的官方示例数据，再其次经同意下载少量公开素材 |
| 已在开发机跑通，准备迁移 | 从 3a 核对验证记录。匹配的记录可复用，不必另建开发机；有现成镜像或模板不能代替验证 |
| 只要分析、方案或 YAML 草稿 | 按需完成 Phase 1、2 或 3b，标明未验证项；不建机、不提交、不触发运行 |
| 只查模板、运行或节点，或只测平台连通性 | 用同插件 `workflow-openapi`，不启动业务管线迁移 |
| 核对已有运行的 RayJob 状态、镜像、PFS 配置或 Pod 日志 | 走 [RayJob 只读验收](references/rayjob-acceptance.md)，不新建或重试运行 |
| 已有运行失败、重试或独立验收 | 用同插件 `workflow-run-recovery`；若需改造业务逻辑，再回到本流程 |

**选择开发机**：先做[资源自查](references/resource-discovery.md)，项目 BOS 不明确时先查池绑定 PFS，再回查同池已有开发机挂载。已有合适的实例优先复用，缺少 SSH 登录方式时再问用户，按 `aihc-devbox` 确认后连接，不重复建机。没有实例但有自有镜像时，请用户先自行导入其 CCR 仓库，提供目标资源池可拉取的完整镜像引用（企业版实例域名通常以 `ccr-` 开头）。没有实例、也没提供镜像时，无论有无代码，默认提议用 [Daft 基础镜像](references/devbox-to-workflow.md#选择开发机和基础镜像) 建机，经确认后在开发机上补齐依赖。

## 前置条件

- 脚本调用只依赖 Python 3.10+ 标准库；**派生修改**（见 3b-1）和给模板追加 BOS 数据源的 `scripts/add_bos_datasource.py` 需要先 `pip install pyyaml`。
- 给工作流模板加 BOS 挂载：工作流只能挂与自己同地域（北京）的桶，先用 `aihc-devbox` 的 `bos.py head <bucket> --expect-region bj` 确认桶在 `bj` 且可访问，再用 `add_bos_datasource.py` 生成新模板并按 3c 提交，见 [BOS 查询与配置参考](../aihc-devbox/references/bos-query.md#工作流add_bos_datasourcepy)。

---

## 运行失败之后

本 skill 负责拆解、开发机验证、工作流提交和小样本对照。运行失败、被平台驱逐（ephemeral-storage / DiskPressure）、需要重试、独立验收或清理自建资源时，转同插件的 `workflow-run-recovery`。

交接时把下面这些证据一起带过去，缺一项那边就要重新取：

- `pipelineId` 与完整 36 位 `runId`（短前缀查不到）
- 运行原文回读：`describe_raw.py DescribePipelineRun --param runId=<id> --decode`（已改用 HTTP 时加 `--scheme http --allow-plaintext-http`）（投影接口只给 `hasFailureEvents` 布尔，拿不到失败原因）
- 节点列表：`DescribePipelineRunNodes --run-id <完整runId>`（保留 `status`、`jobId`、`queueId`；`omitted` 表示未执行）
- 有 `jobId` 时，按[作业详情与 Pod 日志](references/rayjob-acceptance.md)核对训练作业的实际状态。工作流已失败不代表底层作业已停止写入；作业状态未知或仍在运行时，不移动目录、不清理、不重跑。日志接口返回 404 不能代替作业详情
- 本次实际使用的 `work_dir`、`bos_output_prefix` 和目录不覆盖约定；报告先保留失败产物与认领文件，经确认且排除活动写入后再按恢复技能处理

---

## 三阶段工作流

### Phase 1：分析（只需要代码地址或需求描述）

**目标**：识别步骤边界、CPU/GPU 分布、非线性依赖。

输出结构化分析：

| 步骤 | 功能 | 资源 | 输入路径 | 输出路径 | 依赖 |
|------|------|------|----------|----------|------|
| step1 | ... | CPU | ... | PFS/.../01_... | — |
| step2 | ... | GPU | zarr（原始，非上一步输出） | PFS/.../02_... | — |
| step3 | ... | GPU | PFS step1 + PFS step2 | PFS/.../03_... | step1, step2 |

**优先核对官方模板**：动手拆解前，先查阅同插件 `workflow-openapi` 随附的官方工作流模板速查（`../workflow-openapi/references/official-templates.md`，覆盖 P1～P6、P8 完整管线与 43 个单步独立模板）及 3 份脱敏发布态模板（`../workflow-openapi/templates/official-p1-visual-clean.yaml`、`official-p5-unify-merge.yaml`、`official-p6-cpu-gpu-split.yaml`）。若需求匹配官方场景，从发布态模板派生改造；无匹配模板或需自定义菱形 DAG 时，再按本节流程拆解。

<!-- workflow-tpl-reference:begin -->
**核对完整模板和算子实现**：按 [workflow-tpl 参考索引](references/workflow-tpl-assets/README.md) 找到对应场景的完整在线模板，再按步骤命令核对运行入口。P1～P6、P8 新建管线开发机时，默认按该索引的官方 Daft BOS 路径准备只读挂载，纳入建机预览；发现挂载冲突或无权限时，不静默跳过或覆盖。参考副本只用于阅读和派生，不直接运行或提交。
<!-- workflow-tpl-reference:end -->

**关键约束**：
1. 编排层节点之间**只能传路径**，不传数据集——所有中间产物必须写 PFS（无 PFS 时参考官方 P8 的双 BOS 挂载模式）
2. 每个步骤的 Ray 集群是一次性的——跨步骤状态必须落 PFS/BOS 持久化目录
3. GPU 步骤和 CPU 步骤**必须使用同一全托管资源池下的不同队列**
4. 识别非线性依赖：某些 GPU 步骤（如分割、渲染）需要直读原始数据而不是上一步输出——这类步骤可与前置 CPU 步骤并行启动，在汇聚步骤等待两路结果
5. **核实目标镜像内的实际入口与所用算子，禁止猜测启动脚本名**：不同镜像 tag 的脚本和算子参数可能不同，选型后在 3a 实测。若 `RayJob` 的 `spec.command` 在无 GPU 的 `Head` 上启动，应通过 Ray 把 GPU 计算派发给带卡 `Worker`，不能因开发机上的单机命令能用 GPU，就原样让它在 `Head` 上计算

### Phase 2：方案设计（结合真实队列余量与用户确认）

未提供队列 ID 或需核查空闲卡时，先调用同插件的 `aihc-gpu-pool-finder`（加 `--include-cpu-queues`）盘点同一全托管资源池下的空闲 GPU 队列与配对 CPU 队列。

设计 DAG 结构，区分「数据依赖可并行」与「队列预算下的执行取舍」：
- **空闲卡充足、大批量跑批**：优先采用菱形并行——无数据依赖的步骤同时启动（CPU 预处理 ∥ GPU 分割/补全），汇聚步骤等待全部前置步骤，末端步骤（写出、Demo）并行
- **借用队列仅剩单卡或小样本冒烟启动开销高**：将连续 GPU 算子合并进同一带卡 Worker 内顺序执行，不硬拆多并发节点，也不把串行方案伪称为已验证并行加速

确定资源配置：
- CPU 步骤：`cpu_queue_id`，worker 按 episode 并发数配置
- GPU 步骤：`gpu_queue_id`，K8s `Worker` 整卡申请（`worker_gpu=1`），`sharedMemory=64`（图像修复/视频渲染类步骤通常需要较大共享内存）；调试与冒烟期将 `SubmitterBackoffLimit` 设为 `0` 防止入口报错反复重试拖长反馈
- 按数据量估算每步的 Worker 数与 CPU/GPU 申请量，小样本不按全量申请；连续的小步骤或同卡上的多个 GPU 算子可以合并进同一节点。估算方法见[资源与性能调优](references/performance-tuning.md)
- 队列可能配置了资源模板：每个角色的 CPU 和内存（带卡时含 GPU 数）要命中模板，否则提交时报 `Resource template mismatch`。模板没有公开查询接口，还会变更；先向用户或资源池管理员要允许的规格，按角色把资源参数化。RayJob 的 Head 只能申请 CPU。见[提交前的作业规格检查](references/job-submit-checks.md)
- 用私有 CCR 镜像时，每个角色都要配 `imageConfig`（用户名和密码），否则 Pod 一直拉不到镜像；凭据提交时再注入，模板里只留占位符，见同一文档

**方案确认（关键节点）**：把步骤拆分、DAG、每步资源与队列、镜像、挂载、并发度和数据来源整理成方案交给用户，用户明确确认后才进入 Phase 3 建机和开发。执行过程中所有创建或修改资源的操作也要逐项确认，清单见[需要用户确认的关键节点](references/confirmation-gates.md)。

### Phase 3：开发机验证、迁移并验收

#### 3a. 开发机逐步验证与全链路联调

0. 从第一次写操作（建机、改挂载、建模板、触发运行等）开始，按 [变更台账模板](templates/change-ledger.md) 在 `phase3/change-ledger.md` 每做一步记一行，交付说明的云资源变更清单从这里整理。
1. 按入口选择开发机，经授权后在约定工作目录准备代码、安装依赖并实现或改造步骤。按[准备输入数据](references/sample-data.md)确定样本来源，把需要的 BOS / PFS 路径纳入建机挂载；没有输入数据不开始逐步验证。创建、挂载、SSH 和保存镜像按同插件 `aihc-devbox` 执行；不把私钥、密码或业务凭据写进工作目录、模板或镜像。
2. 用固定小样本逐步执行实际入口。对每个计划中的 RayJob Step，参考对应在线模板核对 `spec.command`、Head/Worker、队列、资源和挂载。在开发机验证程序的 Ray 执行路径和实际产物；本地 Ray 通过不等于线上多 Worker 或调度已通过。再用同套入口跑全链路，跨节点的交接产物必须落到双方可访问的 PFS/BOS；冒烟时在实际作业容器复核[挂载来源和样本摘要](references/resource-discovery.md#验证是同一个挂载而不是同名目录)。
3. 原镜像满足要求就沿用；需要固化新场景所需的环境时，按 `aihc-devbox` 将当前百舸开发机清理并保存到获授权的 CCR 仓库，使用新 tag，核对 digest 后把镜像引用填入工作流。最终运行环境有实质变化时，重验受影响步骤和全链路。
4. 在 `dev-verify-log.md` 记录代码版本、镜像引用、入口与参数、挂载、样本、已验证的 Ray 拓扑及单步和联调结果。选镜像、查算子、测 Ray Step 和交付清单见 [从开发机迁移到工作流](references/devbox-to-workflow.md)。

#### 3b. 生成 pipelinetemplate.yaml

将验证过的业务入口映射到 `taskTemplates[].spec.command`，显式传入参数、环境变量和挂载；不要依赖开发机的临时 `export`、本地路径或常驻进程。写 `jobSpec` 时按[提交前的作业规格检查](references/job-submit-checks.md)核对队列资源模板和私有镜像凭据。用 YAML 解析并替换参数后的命令原样验证，检查实际参数与上下游路径；见[命令核验](references/devbox-to-workflow.md#核对作业真正执行的命令)。未完成 3a 的方案只可生成草稿，不算可提交模板。按以下模板规范：

```yaml
version: v1
kind: PipelineTemplate

inputs:
- name: image
  type: string
  defaultValue: <镜像地址>
- name: cpu_queue_id
  type: string
  defaultValue: <CPU队列ID>
- name: gpu_queue_id
  type: string
  defaultValue: <GPU队列ID>
- name: gpu_card_resource
  type: string
  defaultValue: baidu.com/<YOUR_GPU_SPEC>  # 接口规格标识示例
- name: pfs_id
  type: string
  defaultValue: <YOUR_PFS_ID>
- name: pfs_source_path
  type: string
  defaultValue: /<项目名>
- name: pfs_mount_path
  type: string
  defaultValue: /mnt/pfs/<项目名>
- name: pfs_base_dir
  type: string
  defaultValue: /mnt/pfs/<项目名>
- name: raw_data_root
  type: string
  defaultValue: <原始数据路径>
- name: run_id
  type: string
  defaultValue: <YYYYMMDD>-run1
- name: code_root
  type: string
  defaultValue: <镜像内代码目录>
# ... 其他步骤特有参数

taskTemplates:
- name: <cpu-step>-template
  type: CustomTask
  spec:
    queue: '{{pipeline.parameters.cpu_queue_id}}'
    jobType: RayJob
    command: >-
      cd {{pipeline.parameters.code_root}} && python3 <你的启动脚本> <子命令>
      --base_dir {{pipeline.parameters.pfs_base_dir}}
      --run_id {{pipeline.parameters.run_id}}
    jobSpec:
      Head: { ... }
      Worker: { ... }
    datasources:
    - type: pfs
      name: '{{pipeline.parameters.pfs_id}}'
      sourcePath: '{{pipeline.parameters.pfs_source_path}}'
      mountPath: '{{pipeline.parameters.pfs_mount_path}}'
    labels:
      aijob.cce.baidubce.com/create-from-aihcp: 'true'
      aijob.cce.baidubce.com/log-collection: v3
    autoCreatePVC: true

tasks:
- name: step1-<name>
  taskTemplateName: <cpu-step>-template
  inputs: [...]
  # 无 dependencies → 与 step2 同时启动

- name: step2-<name>
  taskTemplateName: <gpu-step>-template
  inputs: [...]
  # 无 dependencies → 与 step1 同时启动

- name: step3-<name>
  taskTemplateName: <gpu-step>-template
  inputs: [...]
  dependencies:
  - step1-<name>
  - step2-<name>  # 汇聚两路
```

##### 3b-1. 参考已有或官方模板创建（派生路径）

模板可在 Phase 1 查阅选型；派生和从零生成走同一套开发机验证规则。当前工作流平台已有模板，或需求匹配同插件 `workflow-openapi` 随附的官方发布态模板（`../workflow-openapi/references/official-templates.md` 及 `../workflow-openapi/templates/official-p1-visual-clean.yaml`、`official-p5-unify-merge.yaml`、`official-p6-cpu-gpu-split.yaml`）时，优先走派生而不是从零重写；没有现成模板可参考时，先看随附示例 `references/pipelinetemplate-h2r-example.yaml` 的 `inputs` / `taskTemplates` / `tasks` 三段结构，再按上面的骨架规范从零生成。

1. **找到参考模板**：线上已有模板用 `DescribePipelines --keyword <名称片段>` 按名模糊匹配取 `pipelineId`，再调 `describe_raw.py DescribePipeline --param pipelineId=<id> --decode` 取回解码一次的 YAML 原文；官方模板直接复制随附发布态文件到本地新路径。
2. **派生修改**（在 YAML 原文上做结构化修改，不重写整份）：

   > ⚠️ **必须用 YAML 解析器修改，不能用文本切片**。用正则/split 切 tasks 段会静默截断或丢失整个 tasks 列表，平台会报 `invalid spec: templates.main-dag must have at least one task`。正确做法：
   > ```python
   > import yaml
   > doc = yaml.safe_load(manifest_yaml)
   > doc['tasks'] = [t for t in doc['tasks'] if t['name'] != 'step5-demo']
   > derived = yaml.dump(doc, allow_unicode=True, default_flow_style=False, sort_keys=False)
   > ```

   - `name`、`description`：改成本次新管线的标识
   - `inputs`：只增不删（保留原参数避免任务模板引用悬空）；需要换值的改 `defaultValue`，并替换全部 `<YOUR_*>` 占位符
   - `taskTemplates`：按需增加新 step 模板；删除某个 task 时对应 taskTemplate **保留**（inputs only-add 原则）
   - `tasks`：调整 `dependencies` 改变 DAG 形状（新增依赖、拆开并行），依赖名只能指向同模板内已存在的 task
3. **提交与验收**：与从零生成路径完全一致，先满足 3a，再走 3c 的写前确认与回读、3d 的工作流小样本产物对照

派生路径的判定：用户提到任何已有管线/模板名、`DescribePipelines` 列表里已有同业务名前缀的模板，或命中随附的完整管线或单步模板场景时，优先派生；参考模板缺少新需求所需结构（如没有 PFS 挂载）时，把缺的部分按本 skill 的骨架规范补进派生结果，而不是退回整份重写。

#### 3c. 提交并验证

**提交门槛**：新建或改造业务管线，无论从零生成还是派生模板，3a 的逐步验证和全链路联调都须有对应证据。缺少证据、配置与基线不一致或开发机验证失败时，指出阻塞项，停在草稿，不执行业务管线的 `CreatePipeline`、`UpdatePipeline` 或 `CreatePipelineRun`。准备工作流冒烟时，使用基线的同一批样本、相同业务参数与独立输出路径，再走写前确认。

用同插件 `workflow-openapi` skill 里的 `workflow_api.py` 与 `describe_raw.py`（需整插件安装）。协议参数与写前逐项确认规则与 `workflow-openapi` 一致：脚本默认 HTTPS 且不会自动降级，建议优先 HTTPS（不带协议参数，先做只读探针）；HTTPS 返回 404 并经用户确认改用 HTTP 时，**每一条命令**都同时加 `--scheme http --allow-plaintext-http`（含写操作的预览与 `--confirm` 执行）。下面示例为 HTTP 写法。

```bash
SCRIPT=<skill目录>/../workflow-openapi/scripts/workflow_api.py
RAW=<skill目录>/../workflow-openapi/scripts/describe_raw.py

# 准备请求体（manifest 写 YAML 原文，并直接绑定 resourcePoolId 避免触发运行报 403）
python3 -I -c "
import json, sys
manifest = open(sys.argv[1], encoding='utf-8').read()
json.dump({
    'name': '<管线名>',
    'description': '<描述>',
    'pipelineType': 'normal',
    'resourcePoolId': '<资源池ID>',
    'manifest': manifest,
}, open('/tmp/create-body.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
" ./pipelinetemplate.yaml

# 预览（拿 fingerprint）→ 逐项向用户确认后才执行 --confirm
python3 $SCRIPT CreatePipeline --body /tmp/create-body.json --manifest-input-format yaml --scheme http --allow-plaintext-http
python3 $SCRIPT CreatePipeline --body /tmp/create-body.json --manifest-input-format yaml --confirm <fingerprint> --scheme http --allow-plaintext-http

# 双路回读验证（元数据 + 原文 manifest 单次解码）
python3 $SCRIPT DescribePipeline --pipeline-id <pipelineId> --scheme http --allow-plaintext-http
python3 $RAW DescribePipeline --param pipelineId=<pipelineId> --scheme http --allow-plaintext-http --decode > /tmp/pipeline-raw.json

# 注：创建时已传 resourcePoolId 的 normal 模板回读 disabled="true"、status="init" 属正常，可直接触发运行；
# 仅在创建时漏传 resourcePoolId（触发会报 403 AccessDenied）或需修改定时模板启停时，才需 UpdatePipeline：
# printf '{"resourcePoolId":"<资源池ID>"}' > /tmp/update.json
# python3 $SCRIPT UpdatePipeline --pipeline-id <pipelineId> --body /tmp/update.json --scheme http --allow-plaintext-http
# python3 $SCRIPT UpdatePipeline --pipeline-id <pipelineId> --body /tmp/update.json --confirm <fp> --scheme http --allow-plaintext-http

# smoke run（经用户确认后执行；仅当已回读确认模板默认值是约定的小样本、参数和独立输出路径时，才用下方最简请求体）
printf '{"pipelineId":"<pipelineId>"}' > /tmp/run.json
python3 $SCRIPT CreatePipelineRun --body /tmp/run.json --scheme http --allow-plaintext-http
python3 $SCRIPT CreatePipelineRun --body /tmp/run.json --confirm <fp> --scheme http --allow-plaintext-http

# 轮询至终态（必须传完整的 36 位 UUID runId，只读轮询期间不夹带恢复写操作）
python3 $SCRIPT DescribePipelineRun --run-id <完整runId> --scheme http --allow-plaintext-http
python3 $SCRIPT DescribePipelineRunNodes --run-id <完整runId> --scheme http --allow-plaintext-http

# 验证完成后的运行记录清理与双重取证（如需删除测试运行记录）
python3 $SCRIPT DeletePipelineRun --run-id <完整runId> --scheme http --allow-plaintext-http
python3 $SCRIPT DeletePipelineRun --run-id <完整runId> --confirm <fp> --scheme http --allow-plaintext-http
# 双重取证：1) DescribePipelineRun 返回 HTTP 404；2) DescribePipelineRuns 列表不含该 runId
```

#### 3d. 作业、产物与效率验收

- **回读底层作业**：按 [RayJob 只读验收](references/rayjob-acceptance.md)从运行节点定位作业，核对状态、镜像、PFS 配置和目标 Worker 的算子日志。记录实际查过的 Pod，不把单个 Worker 的日志当成整个作业的覆盖。
- **与开发机基线对照**：工作流节点成功只是必要条件。按提交前约定的口径核对同批样本、实际文件和关键列，区分成功、跳过和行级失败；见[产物判据](references/devbox-to-workflow.md#用实际产物判断样本是否通过)。含非确定性结果时，按预先约定的容差或业务指标验收。输出不符就记录差异和证据，不视为迁移成功。
- **严防首帧假通过**：算子退出码 0 或自带 `validate` 只读 `ds[0]` 不等于整批可用；多 episode 数据集（如多段视频拼接导出）须在默认容差下抽查**每个 episode 的首尾样本**并完整解码目标视频（若遇拼接边界 tick 偏移触发 `FrameTimestampError`，在保留原视频与原始失败记录并获独立授权后，做包级无损 PTS/duration 重封装而非放宽容差或重编码）。
- **性能调优**：跑通后按 `DescribeJobMetrics` 的实际用量和节点耗时调一轮：数据量少时降低 CPU/GPU 申请量，资源有富余时提高并发，短步骤合并减少调度开销。调整方案先经用户确认，调完用同一批样本复核产物，见[资源与性能调优](references/performance-tuning.md)。
- **耗时与利用率诚实记账**：CLI 启动/import、纯算子计算、工作流调度排队、后置修复与失败试跑分开计量；无精确 GPU 分配/释放账单事件时，只报告采样观察区间或 Worker 生命周期窗口上界，不跨口径相除承诺提速倍数，不冒充账单值。
- **平台清理边界披露**：公开 API 有删除模板的 [DeletePipeline](https://cloud.baidu.com/doc/AIHC/s/Bmtmkncn7)，但本插件随附脚本不包含它，也未验证；测试模板默认保留，需要删除时单独确认后在控制台或按公开文档调用；`autoCreatePVC: true` 在接口未返回归属标识时不能由 Pod 停止推定 PVC 已回收。
- 独立验收四件套、失败运行时长口径、共享资源边界与删除三证细则统一见同插件 `workflow-run-recovery`，本文不重复展开。

---

## 关键坑点（必须了解，否则必踩）

| 坑 | 现象 | 解法 |
|----|------|------|
| 创建时漏传 `resourcePoolId` | `CreatePipelineRun` 返回 `403 AccessDenied` | `CreatePipeline` 请求体直接传 `resourcePoolId`；已漏传时经确认调 `UpdatePipeline` 绑定后再触发 |
| 误把 `normal` 模板回读 `disabled="true"` 当异常 | 新建绑定资源池的 `normal` 模板回读为 `disabled="true"`、`status="init"` | 属平台正常状态，可直接调用 `CreatePipelineRun` 手动触发，无需改成 `"false"`（`disabled` 字符串仅控制 `cron` 定时触发启停） |
| manifest 发 Base64 而非 YAML 原文 | 接口返回 200，但回读要解码两次，模板跑不起来 | 用 `--manifest-input-format yaml`，回读用 `describe_raw.py --decode` 解码一次核对 |
| 派生修改用正则/split 文本切片 | 运行时报 `templates.main-dag must have at least one task` | 强制用 `yaml.safe_load` → 改 `doc["tasks"]` → `yaml.dump`，保留 `inputs` 与 `taskTemplates` |
| 传 8 位短前缀查运行详情 | `DescribePipelineRun` 返回 `404 pipelineRunNotFound` | 先 `DescribePipelineRuns` 取完整 36 位 UUID，切勿误判为历史记录被平台清除 |
| RayJob `spec.command` 直接裸跑单机 GPU 脚本 | `Head` 无 GPU 报 `CUDA is not available`，或猜错启动脚本名失败 | 先核实镜像真实入口；单机 CLI 用 `@ray.remote(num_gpus=1)` 派发到 `Worker` |
| PFS 占位符未替换就提交 | step `CreateFailed`（`jobId` 为空无容器日志） | 替换全部占位符，提前确认同地域 RUNNING 态 PFS 实例并查 `describe_raw.py` 的 `failureEvents` |
| step 间直读原始数据 | 某些 GPU step 吃原始数据，不是上一步输出 | 这类 step 数据依赖上可与前置 CPU step 并行启动 |
| 角色规格不在队列资源模板内 | 节点 `CreateFailed`、无 `jobId`，`failureEvents` 为 `Resource template mismatch for queue <队列>, role <角色>`；同一规格以前成功过也可能被拒 | 只调整报错里那个角色的 CPU / 内存，向管理员给的或该队列最近被接受的规格靠拢，经确认后重提；原样重试无效。见[作业规格检查](references/job-submit-checks.md#队列资源模板) |
| RayJob Head 申请了 GPU | `RayJob Head 节点不支持设置 GPU 资源` | GPU 只申请在 Worker 上，Head 只申请 CPU；不照抄旧模板里 Head 带卡的写法 |
| 私有镜像没配 `imageConfig` | 节点 `running` 有 `jobId`，但 Pod 事件是 `ErrImagePull` / `ImagePullBackOff`，作业一直挂着 | Head 和 Worker 都配 `imageConfig`，提交时从私有文件注入 CCR 临时密码；已挂住的运行用 `StopPipelineRun` 停掉。见[私有镜像凭据](references/job-submit-checks.md#私有镜像的仓库凭据) |
| 预览指纹的协议/内容绑定 | 改了 body 或切换 HTTP/HTTPS 后旧 `fingerprint` 被拒 | `fingerprint` 绑定方法、协议与 body 内容；任一变化须用同参数重新预览 |

---

## 向用户索要信息的时机

先用只读查询核对已有环境和项目路径，只问仍缺失的信息和操作授权。

| 时机 | 问什么 |
|------|--------|
| Phase 1 开始 | 已有代码问项目位置与原入口；只有需求问输入样例、目标产物和验收标准 |
| 需要动手开发或验证时 | 先查已有验证记录和开发机；已有机仅在缺少时问 SSH 登录方式，没有机且有代码再问配套 CCR 镜像。确认工作目录、样本和共享路径；问用户数据放在哪个 BOS / PFS 路径或公网地址，没有时说明将用官方示例数据或下载公开素材 |
| 3b 生成可提交模板前 | 自查后仍无法确定的项目归属、挂载权限、镜像引用与输入路径 |
| Phase 2 结束 | 方案整体确认：步骤、资源、队列、镜像、挂载、并发度和数据来源 |
| 3c 提交前 | 资源池 ID（如未知）、本次小样本范围和独立输出路径（如未确认） |
| 3d 调优前 | 并发、资源申请量和步骤合并的调整方案 |

能自己查到的不问用户：用 `workflow_api.py DescribePipelines` 看已有管线的队列配置做参考。

---

## 产物目录约定

```
remodel-workspace/<项目名>/
├── phase1/analysis-report.md
├── phase2/design-proposal.md
└── phase3/
    ├── dev-verify-log.md         ← 开发机单步验证与联调基线
    ├── pipelinetemplate.yaml     ← 工作流模板（未验证时标为草稿）
    ├── workflow-verify-log.md    ← pipelineId、runId、节点状态和产物对照
    ├── change-ledger.md          ← 云资源变更台账（每次写操作追加一行）
    ├── operation-guide.md        ← 操作手册（运行、排错命令）
    └── delivery-report.md        ← 写给用户的改造交付说明（主文档）
```

收尾时按 [交付说明模板](templates/delivery-report.md) 写 `delivery-report.md`：改动对照、运行方式、依赖资源、验证结果、云资源变更清单和维护排错，其余文件作为附件，规则见[交付清单](references/devbox-to-workflow.md#交付给用户)。

---

## 不适用场景

- 在线推理服务、实时流处理（延迟 < 秒级）
- 单节点够用、不需要 episode 粒度并行的场景
- 只需要概念解释、没有管线分析或模板交付要求的场景（直接回答，不走本 skill）
