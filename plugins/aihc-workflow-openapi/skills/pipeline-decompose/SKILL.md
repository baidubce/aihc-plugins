---
name: pipeline-decompose
description: 把现有数据处理脚本或管线描述拆解为百舸（AIHC）工作流 PipelineTemplate。分析代码/需求 → 识别 CPU/GPU 步骤边界 → 生成菱形 DAG → 自动调用 CreatePipeline 提交并验证。用户说「帮我拆管线」「把这个脚本改成工作流」「生成 pipelinetemplate」「CPU GPU 分开提交」时使用。
---

<!-- aihc-plugins:version-check -->
> **开始前先检查版本**：运行 `python3 <skill目录>/scripts/version_check.py`，看公开插件市场上有没有更新的版本（结果缓存 10 小时）。
> - 结论是「有新版本」（退出码 1）：告诉用户新版本号和更新命令，然后照常继续。
> - 结论是「查不了」（退出码 3）：告诉用户这次没法检查版本，然后照常继续。
<!-- /aihc-plugins:version-check -->

# Pipeline Decompose Skill

把数据处理管线迁移到百舸工作流平台：分析步骤 → 识别 CPU/GPU 边界 → 生成 PipelineTemplate YAML → 自动提交并验证。

---

## 前置条件

- 脚本调用只依赖 Python 3.10+ 标准库；**派生修改**（见 3a-1）需要先 `pip install pyyaml`。

---

## 适用场景

- 用户给出管线代码、脚本入口、或口语化描述（「S1 load→S2 align→S3 <步骤 A>→...」）
- 需要把串行的单机脚本改成按 CPU/GPU 资源分开的并行工作流
- 需要生成可直接提交百舸的 `pipelinetemplate.yaml`
- 需要自动完成 CreatePipeline → 验证 → CreatePipelineRun smoke 测试全流程

---

## 运行失败之后

本 skill 负责「拆解 → 提交 → smoke run → 节点回读」。**运行失败之后的事不在本 skill 范围**，转同插件的 `workflow-run-recovery`：运行失败、被平台驱逐（ephemeral-storage / DiskPressure）、需要重试、需要验收成功运行、需要清理自建资源时都用它。

交接时把下面这些证据一起带过去，缺一项那边就要重新取：

- `pipelineId` 与完整 36 位 `runId`（短前缀查不到）
- 运行原文回读：`describe_raw.py DescribePipelineRun --param runId=<id> --scheme http --allow-plaintext-http --decode`（投影接口只给 `hasFailureEvents` 布尔，拿不到失败原因）
- 节点列表：`DescribePipelineRunNodes --run-id <完整runId>`（含每个节点的 `status` 与 `jobId`）
- 模板里的 `work_dir` 与 `bos_output_prefix`
- 模板是否用「不覆盖」约定：输出目录必须新建（存在即报错）、每个阶段写自己的认领文件（存在即报错）。这类约定会让任何重试确定性失败，必须先腾出工作目录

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

**关键约束**：
1. 编排层节点之间**只能传路径**，不传数据集——所有中间产物必须写 PFS
2. 每个步骤的 Ray 集群是一次性的——跨步骤状态必须落 PFS
3. GPU 步骤和 CPU 步骤**必须使用同一全托管资源池下的不同队列**
4. 识别非线性依赖：某些 GPU 步骤（如分割、渲染）需要直读原始数据而不是上一步输出——这类步骤可与前置 CPU 步骤并行启动，在汇聚步骤等待两路结果
5. **核实镜像内真实入口，禁止猜测启动脚本名**：不同镜像 tag 可能只含单机入口 `cli.py` 而不含分布式入口 `<代码入口>`（需要进容器核实代码或补齐环境、`wget` 探针并打成新镜像时，调用同插件的 `aihc-devbox`）。由于 `RayJob` 的 `spec.command` 运行在无 GPU 的 `Head` 上，纯单机 GPU 脚本需在 `spec.command` 中用 `ray.init(address="auto")` + `@ray.remote(num_gpus=1)` 派发到带卡 `Worker` 执行，否则会在 `Head` 上报 `CUDA is not available`

### Phase 2：方案设计（结合真实队列余量与用户确认）

未提供队列 ID 或需核查空闲卡时，先调用同插件的 `aihc-gpu-pool-finder`（加 `--include-cpu-queues`）盘点同一全托管资源池下的空闲 GPU 队列与配对 CPU 队列。

设计 DAG 结构，区分「数据依赖可并行」与「队列预算下的执行取舍」：
- **空闲卡充足、大批量跑批**：优先采用菱形并行——无数据依赖的步骤同时启动（CPU 预处理 ∥ GPU 分割/补全），汇聚步骤等待全部前置步骤，末端步骤（写出、Demo）并行
- **借用队列仅剩单卡或小样本冒烟启动开销高**：将连续 GPU 算子合并进同一带卡 Worker 内顺序执行，不硬拆多并发节点，也不把串行方案伪称为已验证并行加速

确定资源配置：
- CPU 步骤：`cpu_queue_id`，worker 按 episode 并发数配置
- GPU 步骤：`gpu_queue_id`，K8s `Worker` 整卡申请（`worker_gpu=1`），`sharedMemory=64`（<步骤 B> 类需要大共享内存）；调试与冒烟期将 `SubmitterBackoffLimit` 设为 `0` 防止入口报错反复重试拖长反馈

### Phase 3：生成并提交

**3a. 生成 pipelinetemplate.yaml**

按以下模板规范：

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
  defaultValue: baidu.com/rtx_rpbzzz6_96g_cgpu  # 接口规格标识示例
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

**3a-1. 参考已有模板创建（派生路径）**

当前工作流平台已有模板时（用户说「参考现有的那个管线，帮我建一个新的」「在 xxx 模板基础上改」），走派生而不是从骨架重写：

没有现成模板可参考时，先看随附示例 `references/pipelinetemplate-h2r-example.yaml` 的 `inputs` / `taskTemplates` / `tasks` 三段结构，再按上面的骨架规范从零生成。

1. **找到参考模板**：`DescribePipelines --keyword <名称片段>` 按名模糊匹配，取 `pipelineId`
2. **取回 manifest**：`DescribePipeline --pipeline-id <id>`，响应里 `manifest` 是 Base64，**解码一次**得到 YAML 原文（`originalManifest` 同样是 Base64）
3. **派生修改**（在解码后的 YAML 上做，不重写整份）：

   > ⚠️ **必须用 YAML 解析器修改，不能用文本切片**。用正则/split 切 tasks 段会静默截断或丢失整个 tasks 列表，平台会报 `invalid spec: templates.main-dag must have at least one task`。正确做法：
   > ```python
   > import yaml
   > doc = yaml.safe_load(manifest_yaml)
   > doc['tasks'] = [t for t in doc['tasks'] if t['name'] != 'step5-demo']
   > derived = yaml.dump(doc, allow_unicode=True, default_flow_style=False, sort_keys=False)
   > ```

   - `name`、`description`：改成本次新管线的标识
   - `inputs`：只增不删（保留原参数避免任务模板引用悬空）；需要换值的改 `defaultValue`
   - `taskTemplates`：按需增加新 step 模板；删除某个 task 时对应 taskTemplate **保留**（inputs only-add 原则）
   - `tasks`：调整 `dependencies` 改变 DAG 形状（新增依赖、拆开并行），依赖名只能指向同模板内已存在的 task
4. **提交与验证**：与从零生成路径完全一致（CreatePipeline → 启用+绑资源池 → smoke run → 节点回读）

派生路径的判定：用户提到任何已有管线/模板名，或 `DescribePipelines` 列表里已有同业务名前缀的模板时，优先派生；参考模板缺少新需求所需结构（如没有 PFS 挂载）时，把缺的部分按本 skill 的骨架规范补进派生结果，而不是退回整份重写。

**3b. 提交并验证**

用同插件 `workflow-openapi` skill 里的 `workflow_api.py`（需整插件安装）。协议参数与 `workflow-openapi` 第 1 节一致：脚本默认 HTTPS 且不会自动降级，北京地域默认用 HTTP，所以**每一条命令**都同时加 `--scheme http --allow-plaintext-http`（含写操作的预览与 `--confirm` 执行）；用户要求 HTTPS 时不带这两个参数，并先按该节做只读探针。

```bash
SCRIPT=<skill目录>/../workflow-openapi/scripts/workflow_api.py

# 准备请求体（manifest 写 YAML 原文）
python3 -c "
import json
manifest = open('pipelinetemplate.yaml').read()
json.dump({
    'name': '<管线名>',
    'description': '<描述>',
    'pipelineType': 'normal',
    'manifest': manifest
}, open('/tmp/create-body.json', 'w'))
"

# 预览（拿 fingerprint）
python3 $SCRIPT CreatePipeline --body /tmp/create-body.json --manifest-input-format yaml --scheme http --allow-plaintext-http

# 确认执行
python3 $SCRIPT CreatePipeline --body /tmp/create-body.json --manifest-input-format yaml --confirm <fingerprint> --scheme http --allow-plaintext-http

# 回读验证
python3 $SCRIPT DescribePipeline --pipeline-id <pipelineId> --scheme http --allow-plaintext-http

# 启用（创建后 disabled=true，必须先 UpdatePipeline 才能触发运行）
printf '{"disabled":"false","resourcePoolId":"<资源池ID>"}' > /tmp/update.json
python3 $SCRIPT UpdatePipeline --pipeline-id <pipelineId> --body /tmp/update.json --scheme http --allow-plaintext-http
python3 $SCRIPT UpdatePipeline --pipeline-id <pipelineId> --body /tmp/update.json --confirm <fp> --scheme http --allow-plaintext-http

# smoke run
printf '{"pipelineId":"<pipelineId>"}' > /tmp/run.json
python3 $SCRIPT CreatePipelineRun --body /tmp/run.json --scheme http --allow-plaintext-http
python3 $SCRIPT CreatePipelineRun --body /tmp/run.json --confirm <fp> --scheme http --allow-plaintext-http

# 轮询至终态（必须传完整的 36 位 UUID runId，只读轮询期间不夹带恢复写操作）
python3 $SCRIPT DescribePipelineRun --run-id <完整runId> --scheme http --allow-plaintext-http
python3 $SCRIPT DescribePipelineRunNodes --run-id <完整runId> --scheme http --allow-plaintext-http

# 验证完成后的运行记录清理与双重取证（如需删除测试运行记录）
python3 $SCRIPT DeletePipelineRun --run-id <完整runId> --scheme http --allow-plaintext-http
python3 $SCRIPT DeletePipelineRun --run-id <完整runId> --confirm <fp> --scheme http --allow-plaintext-http
# 双重取证：1) 按 ID 查明确返回 HTTP 404；2) DescribePipelineRuns 完整列表不含该 runId；同时核实底层 jobId 的 Head/Worker 已终态停止
```
删除前后的完整证据要求（自建开发机、共享资源边界、删除三证）见同插件 `workflow-run-recovery` 的清理规则，细则以那边为准，本文不重复展开。

**3c. 产物验收与效率评估口径**

- **严防首帧假通过**：算子退出码 0 或自带 `validate` 只读 `ds[0]` 不等于整批可用；多 episode 数据集（如 <数据格式> 视频拼接）须在默认容差下抽查**每个 episode 的首尾样本**并完整解码目标视频（若遇拼接边界 tick 偏移触发 `FrameTimestampError`，在保留原视频与原始失败记录并获独立授权后，做包级无损 PTS/duration 重封装而非放宽容差或重编码）。成功运行的独立验收四件套（云端原始回读、交付对象独立读回、真实客户端打开扫描、验收脚本在真实路径重跑）见同插件 `workflow-run-recovery`，细则以那边为准，本文不重复展开
- **耗时与利用率诚实记账**：CLI 启动/import、纯算子计算、工作流调度排队、后置修复与失败试跑分开计量；无精确 GPU 分配/释放账单事件时，只报告采样观察区间或 Worker 生命周期窗口上界，不跨口径相除承诺提速倍数，不冒充账单值。失败运行的时长口径（云端起止时间为准、本机观测值不作业务时长）见同插件 `workflow-run-recovery`，细则以那边为准，本文不重复展开
- **平台清理边界披露**：平台当前无删除工作流模板的 OpenAPI（测试模板保留）；`autoCreatePVC: true` 在接口未返回归属标识时不能由 Pod 停止推定 PVC 已回收。共享存储、共享负载均衡、他人资源的边界与「读不到就不声明已删」的规则见同插件 `workflow-run-recovery`，细则以那边为准，本文不重复展开

---

## 关键坑点（必须了解，否则必踩）

| 坑 | 现象 | 解法 |
|----|------|------|
| CreatePipeline 默认 `disabled=true` | 创建后立即 CreatePipelineRun → 403 AccessDenied | 先 `UpdatePipeline(disabled="false", resourcePoolId=...)`（`disabled` 为字符串） |
| 创建时 resourcePoolId 为空 | CreatePipelineRun → 403 AccessDenied | 和 `disabled="false"` 合并在同一次 UpdatePipeline |
| manifest 发 Base64 而非 YAML 原文 | 接口返回 200，但回读要解码两次，模板跑不起来 | 用 `--manifest-input-format yaml`，回读用 `describe_raw.py --decode` 解码一次核对 |
| 派生修改用正则/split 文本切片 | 运行时报 `templates.main-dag must have at least one task` | 强制用 `yaml.safe_load` → 改 `doc["tasks"]` → `yaml.dump`，保留 `inputs` 与 `taskTemplates` |
| 传 8 位短前缀查运行详情 | `DescribePipelineRun` 返回 `404 pipelineRunNotFound` | 先 `DescribePipelineRuns` 取完整 36 位 UUID，切勿误判为历史记录被平台清除 |
| RayJob `spec.command` 直接裸跑单机 GPU 脚本 | `Head` 无 GPU 报 `CUDA is not available`，或猜错 `<代码入口>` 失败 | 先核实镜像真实入口；单机 CLI 用 `@ray.remote(num_gpus=1)` 派发到 `Worker` |
| PFS 占位符 | step CreateFailed，jobId 为空（无容器日志） | 提前确认同地域 RUNNING 态 PFS 实例，查运行原文 `failureEvents` |
| step 间直读原始 zarr | 某些 GPU step 吃原始数据，不是上一步输出 | 这类 step 数据依赖上可与前置 CPU step 并行启动 |
| `disabled=true` 时拿到的 fingerprint 失效 | UpdatePipeline 后重触发，fingerprint 相同依然有效（body 未变） | fingerprint 由 body 内容决定，与管线状态无关 |

---

## 向用户索要信息的时机

渐进式：只在真正用到时才问。

| 时机 | 问什么 |
|------|--------|
| Phase 1 开始 | 管线代码路径（本地/镜像内），或口语化描述 |
| Phase 3 写 YAML 前 | CPU 队列 ID、GPU 队列 ID、PFS 实例 ID、镜像地址、raw data 路径 |
| Smoke run 前 | 资源池 ID（如未在管线上绑定） |

能自己查到的不问用户：用 `workflow_api.py DescribePipelines` 看已有管线的队列配置做参考。

---

## 产物目录约定

```
remodel-workspace/<项目名>/
├── phase1/analysis-report.md
├── phase2/design-proposal.md
└── phase3/
    ├── pipelinetemplate.yaml     ← 提交百舸的模板
    ├── dev-verify-log.md         ← 验证日志（pipelineId、runId、节点状态）
    └── operation-guide.md        ← 交付手册
```

---

## 不适用场景

- 在线推理服务、实时流处理（延迟 < 秒级）
- 单节点够用、不需要 episode 粒度并行的场景
- 只需要概念解释、不打算实际提交的场景（直接回答即可，不走本 skill）
