---
name: workflow-openapi
description: 百度智能云百舸（AIHC）工作流 OpenAPI 调用、排错、端到端验证及官方 PipelineTemplate 选型改造指南（默认北京，其他地域加 --region）；适用于查询或操作工作流模板与运行、排查运行失败或 Pod 驱逐、判断能否重试、定位 HTTP/HTTPS 与业务错误码、解析 manifest 与节点状态、以及基于官方模板搭建或调试数据处理工作流的场景。
---

<!-- aihc-plugins:version-check -->
> **开始前先检查版本**：运行 `python3 <skill目录>/scripts/version_check.py`，看公开插件市场上有没有更新的版本（结果缓存 10 小时）。
> - 结论是「有新版本」（退出码 1）：告诉用户新版本号和更新命令，然后照常继续。
> - 结论是「查不了」（退出码 3）：告诉用户这次没法检查版本，然后照常继续。
<!-- /aihc-plugins:version-check -->

# 工作流 OpenAPI 操作与排错指南

## 适用场景

- 通过工作流 OpenAPI（11 个接口，默认北京地域，见[官方文档索引](references/actions.md#0-官方-api-文档)）查询或操作模板与运行（列表、详情、节点、创建、更新、触发、停止、重试、删除）。
- 排查工作流接口的 HTTP/HTTPS `404 ResourceNotFound`、业务错误码、签名请求头或随附脚本退出码问题。
- 读取并解析原始响应里的 `manifest`、`originalManifest`、`inputParameters`、节点 `inputs`/`outputs`、`failureEvents` 与模板/运行/节点状态。
- 在北京或其他地域执行 11 个接口的端到端可用性验证并清理测试运行记录。
- 需要为手部姿态、具身语义或具身数据质检接入在线算子节点时，转同插件 `online-operators` 编写节点并回接工作流。
- 需要把 Lance 表登记到数据湖目录、创建 catalog/database/table 元数据时，转同插件 `lake-catalog` 执行预览确认和登记，再回接工作流。

## 地域

工作流接口按地域分入口：`aihc.<地域>.baidubce.com`，地域缩写有 `bj`（北京）、`gz`（广州）、`su`（苏州）、`bd`（保定）、`yq`（阳泉）、`cd`（成都）、`hkg`（香港）、`fwh`（武汉）。随附的 `workflow_api.py` 和 `describe_raw.py` 默认北京，其他地域每条命令都加 `--region <地域>`（含预览、`--confirm` 和回读）；写操作的预览指纹绑定地域，换地域后要重新预览。

- **同一地域**：模板、资源池、队列、开发机、BOS 桶都要在同一个地域；模板绑定的 `resourcePoolId` 要是该地域的资源池，工作流和开发机只能挂同地域的 BOS 桶。
- **地域差异**：各地域接口开放状态可能不同（例如武汉的只读查询可能返回 `500`），使用前先用只读探针确认，以现查为准。
- **协议**：所有地域默认 HTTPS。仅在告知明文传输风险并获用户明确授权后才可改用 HTTP，不自动降级。
- **资源池要自己选**：同一个账号在不同地域的资源池不同；在其他地域先查该地域的资源池和队列，选用户有权限且已在用的池。用不熟悉的资源池时，`CreatePipelineRun` 可能返回 `500 InternalError`，换成该地域用户已有工作流在用的资源池再试。
- 基于官方发布态模板（P1～P6、P8 完整管线或 43 个单步独立模板）选型、改造、校验并提交 `PipelineTemplate`。

## 不适用场景

- **删除工作流模板**：本手册的 11 个接口和随附脚本不含删除模板；需要时在控制台操作，或经确认后按公开 API [DeletePipeline](https://cloud.baidu.com/doc/AIHC/s/Bmtmkncn7) 调用。
- **非工作流接口族**：请查阅对应接口族的文档。
- **工作流 OpenAPI 以外的运维**：如底层计算作业日志拉取、队列/资源池配额调整、BOS 桶或 PFS 实例创建。在线算子 REST 调用、结果门禁和具身语义处理由 `online-operators` 负责，不按工作流 11 个接口调用；Lance 表登记网络数据湖目录和元数据由 `lake-catalog` 负责。

---

## 判读步骤

按以下顺序判读并执行；只读查询与排错走步骤 1～3、5，写操作必须完整走步骤 4，端到端验证或官方模板改造按步骤 6、7 执行。

### 步骤 1：确认入口、协议与鉴权

1. **入口、方法与请求头**
   - 入口：`aihc.bj.baidubce.com` 根路径 `/?action=<Action>`（**无资源路径**）。
   - 方法：`Describe*` 全部用 `GET`；`Create*`、`Update*`、`Stop*`、`Retry*`、`Delete*`（含更新模板、删除运行）全部用 `POST`，不用 `PUT`/`DELETE`。
   - 必备请求头（原始 HTTP 请求按标准 `Header: value` 报文行携带）：
     - `Host: aihc.bj.baidubce.com`
     - `Version: v2`
     - `x-bce-date: <UTC 时间，格式 YYYY-MM-DDTHH:MM:SSZ>`
     - `Authorization: bce-auth-v1/<AK>/<timestamp>/<有效秒数>/host;x-bce-date/<signature>`
     - 带 JSON body 时额外携带：`Content-Type: application/json`
   - 自建客户端 `bce-auth-v1` 签名步骤：① 取 UTC `timestamp`；② `prefix = bce-auth-v1/<AK>/<timestamp>/<有效秒数>`，`signingKey = hex(HMAC-SHA256(SK, prefix))`；③ 含 `action` 的全部 query 键值百分号编码（`safe=""`）后按字典序用 `&` 拼接；④ 构造 `METHOD\n/\n<规范化query>\nhost:aihc.bj.baidubce.com\nx-bce-date:<编码后timestamp>`；⑤ `sig = hex(HMAC-SHA256(signingKey, 规范化请求))`，`Authorization: <prefix>/host;x-bce-date/<sig>`。

2. **凭据注入**
   - 凭据只通过环境变量 `AIHC_AK`、`AIHC_SK` 成对注入（密钥管理器或不回显 `read -s`），SK 仅在本地参与签名、不随请求发送；严禁写入命令行、代码、历史、日志或 `manifest`。

3. **各地域默认 HTTPS 与首次明文告知**
   - **接口与协议**：11 个接口均支持签名调用；协议以[官方 API 文档](https://cloud.baidu.com/doc/AIHC/s/1mtmdsxbe)为准：建议优先使用 HTTPS；HTTPS 返回 `404 ResourceNotFound` 时，经用户确认后可改用 HTTP，不自动切换。切勿断言“北京只开放 HTTP”或“不支持 HTTPS”。
   - **改用 HTTP 时**：随附脚本默认 HTTPS 且**不自动降级**，走 HTTP 时每条命令（含预查、预览、`--confirm` 和回读）都必须同时加 `--scheme http --allow-plaintext-http`；写操作预览指纹绑定协议，预览与 `--confirm` 须使用同一组协议参数。
     - 只传 `--scheme http`：本地报错退出码 1，请求不发出。
     - 只传 `--allow-plaintext-http`：不报错但仍静默走 HTTPS（`workflow_api.py` 看输出 `scheme` 字段核对，`describe_raw.py` 输出无 `scheme` 字段须核对命令行）。
   - **首次 HTTP 明文告知（不得省略）**：说明本次为明文 HTTP 传输；SK 仅本地签名不发送；随附脚本在 HTTP 下将签名有效期设为 60 秒（此为随附脚本的实现选择，非服务端或 HTTP 协议强制限制，自行构造请求时有效期由调用方设定）；请求体与响应在链路上可见，`manifest` 不得放密钥或口令。
   - **用户明确要求 HTTPS 时**：随附脚本不传协议参数，先发一条只读探针 `DescribePipelines --page-number 1 --page-size 1`；返回 200 则整次操作统一用 HTTPS；返回 `404 ResourceNotFound` 时如实告知“HTTPS 入口此刻不可用”，由用户决定是否改用 HTTP，**不得自动切换**。同一次写操作严禁混用协议。

4. **入口只读探针**
   - 怀疑入口未上线或核验连通时，直接发只读探针（以下为北京 HTTPS 示例）：
     - 原始 HTTP 请求（目标 `https://aihc.bj.baidubce.com/?action=DescribePipelines&pageNumber=1&pageSize=1`）：
       ```http
       GET /?action=DescribePipelines&pageNumber=1&pageSize=1 HTTP/1.1
       Host: aihc.bj.baidubce.com
       Version: v2
       x-bce-date: <UTC 时间，如 2026-12-11T00:00:00Z>
       Authorization: bce-auth-v1/<AK>/<timestamp>/<有效秒数>/host;x-bce-date/<signature>
       ```
     - 随附脚本命令：
       ```bash
       python3 <skill目录>/scripts/workflow_api.py DescribePipelines \
         --page-number 1 --page-size 1
       ```
     返回 200 且回显 `items`/`total`/`pageNumber`/`pageSize` 即入口与鉴权正常（`items: []` 也属成功）。

---

### 步骤 2：定位 Action、参数位置与筛选规则

| Action | 方法 | Query 参数（`action` 外） | JSON body | 成功后回读核对 |
|---|---|---|---|---|
| `DescribePipelines` | GET | `pageNumber`、`pageSize`、`keyword`、`pipelineId`、`name`、`pipelineType`、`resourcePoolId`（全可选） | 无 | 分页回显与目标 `pipelineId` |
| `DescribePipeline` | GET | `pipelineId` 必填 | 无 | 核对返回 `pipelineId`、元数据与 `manifest` |
| `DescribePipelineRuns` | GET | `pipelineId` 必填；`status`、`startTime`、`endTime`、`pageNumber`、`pageSize` 可选 | 无 | `items` 内 `pipelineId` 与请求一致 |
| `DescribePipelineRun` | GET | `runId` 必填 | 无 | `runId`、`pipelineId`、`status` |
| `DescribePipelineRunNodes` | GET | `runId` 必填 | 无 | `runId` 与 `nodes` 数组（空数组合法） |
| `CreatePipeline` | POST | 无 | `name`、`manifest` 必填；建议同传 `resourcePoolId` 及其他模板字段 | 响应仅返 `pipelineId`/`status`（不含 `resourcePoolId`），须回读 `DescribePipeline` + 原文 `manifest` |
| `UpdatePipeline` | POST | `pipelineId` 必填 | 待修改的模板字段（至少一项，可只传要改的字段） | 响应返更新后模板，仍须回读 `DescribePipeline` 确认生效 |
| `CreatePipelineRun` | POST | 无 | `pipelineId` 必填；`isCronRunOnce` 可选布尔 | 响应不含 `pipelineId`，须回读 `DescribePipelineRun` |
| `StopPipelineRun` | POST | `runId` 必填 | `terminate` 可选布尔、`message` 可选字符串 | 异步生效，轮询 `DescribePipelineRun` 至 `status=terminated` |
| `RetryPipelineRun` | POST | `runId` 必填 | `mode` 可选（`full` 默认 / `breakpoint`） | `full` 返新 `runId`，`breakpoint` 返原 `runId`；轮询至终态 |
| `DeletePipelineRun` | POST | `runId` 必填 | 无 | 回显 `runId`，再查 `DescribePipelineRun` 返 404 且列表不含该记录 |

- **对象 ID 位置**：仅 `CreatePipelineRun` 的 `pipelineId` 在 **JSON body**，其余全部接口的 `pipelineId` / `runId` 均在 **Query**。
- **OpenAPI 原生参数名与脚本 CLI 参数对照**：
  - 原始 HTTP 请求与 `describe_raw.py --param KEY=VALUE` 使用 **OpenAPI 原生驼峰参数名**（如 `pipelineId`、`runId`、`pageNumber`、`pageSize`、`pipelineType`、`resourcePoolId`、`startTime`、`endTime`）。
  - `workflow_api.py` 将上述 Query 参数映射为**短横线 CLI 参数**（`--pipeline-id`、`--run-id`、`--page-number`、`--page-size`、`--pipeline-type`、`--resource-pool-id`、`--start-time`、`--end-time`）。
  - 给出调用说明或脚本命令时，应同时交代底层 OpenAPI 的 HTTP 方法、原生参数名及位置（Query 还是 JSON body）与对应的随附脚本参数，避免对接原始 HTTP 或 `describe_raw.py` 时参数名或位置出错。
- **模板字段**：`name`（1～255 字符）、`description`、`manifest`（YAML 原文）、`pipelineType`（`normal`/`cron`）、`cronExpression`（五段，cron 必填）、`disabled`（**字符串** `"true"` 暂停 / `"false"` 启用，非布尔）、`resourcePoolId`、`concurrencyPolicy`（`Allow` 允许并发 / `Forbid` 已有运行时跳过本次调度 / `Replace` 用本次运行替换当前运行）。`isCronRunOnce` 的语义以官方文档为准；需要“只跑一次”时，建 `normal` 模板再手动触发是更稳妥的做法。
- **筛选与排序**：
  - `DescribePipelines`：`keyword`（模糊匹配名称或 ID）、`name`（模糊匹配名称）、`pipelineId`（模糊匹配）均为**模糊匹配**；`resourcePoolId` 为**精确匹配**。仅按名称筛选优先用 `name`（避免 `keyword` 误匹配 ID）；筛选无匹配记录仍返回 HTTP 200 空列表（`items: []`），不会返回 404。`pageNumber` 从 1 开始（默认 1），`pageSize` 默认 10；翻页时保持同一筛选条件与 `pageSize` 递增 `pageNumber`。查单个已知模板详情或确认其是否存在，用 `DescribePipeline` 而非列表接口。
  - `DescribePipelineRuns`：`startTime`、`endTime` 采用 ISO 8601 格式。
  - `DescribePipelineRuns` 与 `DescribePipelines` 按 `createdAt` 倒序（新的在前，接口无排序参数）。查某模板“最近一次运行”时，调 `DescribePipelineRuns`（`GET`，Query 传必填 `pipelineId` 及 `pageNumber=1`、`pageSize=1`，对应 `workflow_api.py` 的 `--pipeline-id`、`--page-number 1`、`--page-size 1`）取第 1 页第 1 条并用 `createdAt` 核对，无需翻完所有页；再以该 `runId`（Query 传 `runId`）调 `DescribePipelineRun` 与 `DescribePipelineRunNodes` 查看运行与各节点状态。

---

### 步骤 3：解析 `manifest`、内层字段与三层状态

1. **`manifest` 编码与模板级 vs 运行级回读差异**
   - **提交必须用 YAML 原文**：`CreatePipeline`/`UpdatePipeline` 的 `manifest` 必须传 **YAML 原文**（直接发 Base64 虽返 200 但会被服务端二次编码，模板不可用）。`workflow_api.py` 默认 `--manifest-input-format base64`（本地解码后再发原文，传 YAML 会安全报退出码 1）；请求体放 YAML 原文时加 `--manifest-input-format yaml`（先确认内容不是 Base64）。
   - **响应是 Base64**：`DescribePipeline` 与 `DescribePipelineRun` 返回的 `manifest`、`originalManifest` 均为 Base64，解码一次即 YAML（可用 `describe_raw.py ... --decode` 解码并检查 `_decodeNotes`）。
   - **模板级 vs 运行级差异**：`DescribePipeline` 的 `manifest` 解码一次与提交 YAML **逐字一致**；`DescribePipelineRun` 的 `manifest` 会由服务端重新序列化（字段顺序变化）并自动注入 `inputs` 中的 `CceClusterID`、`ResourcePoolID`、`AccountID`，**不能与提交模板逐字比对**（属正常注入，不是接口异常或二次编码）。核对提交时的模板快照看 `DescribePipelineRun` 的 **`originalManifest`**，核对模板原文调 **`DescribePipeline`**。
   - **安全处理**：原始详情与运行级 `manifest` 含 `AccountID`、`CceClusterID`/`cceClusterId`、`ResourcePoolID`/`resourcePoolId`、`pipelineId`、`runId` 等真实标识及凭据路径；落盘前设 `umask 077`（或 `chmod 600`），用完删除临时文件，禁止粘贴到第三方在线解码/比对工具，对外引用或记录前必须隐藏这些标识。

2. **内层字段解析**
   - `DescribePipelineRun` 的 `inputParameters` 与 `DescribePipelineRunNodes` 的 `inputs`/`outputs` 都是 **JSON 字符串**，非空时二次解析，空串表示未记录。`runType` 常见值为 `manual`（手动）、`cron`（定时）、`cron_sync`（同步定时）。
   - `failureEvents` 为自由文本，空串表示无失败事件记录（保留失败状态，不要推测根因，转查 `DescribePipelineRunNodes`）。运行详情不返回 `pipelineName`、`message`，查模板名须凭 `pipelineId` 调 `DescribePipeline`。
   - 定位节点时同时核对 `nodeId`、`name`、`status`；`jobId`/`jobType`/`queueId`/`resourcePoolId` 未关联时可为空串，节点字段为空不代表运行总体状态，运行结果以 `DescribePipelineRun` 为准。

3. **三层状态判读**
   - **模板级 `status`**：`init` 表示从未触发过运行；`running` 表示至少触发过一次运行，**即使运行记录全删光（`total=0`）仍为 `running`**，不代表当前有运行在执行。判断当前有无运行在跑，须用完整 `pipelineId` 且不带额外筛选调 `DescribePipelineRuns` 看各运行的 `status`（`running`/`pending`）；若此前曾对运行中实例直接删记录，列表虽为 `total=0`，但底层作业是否终止未验证。新建 `normal` 模板绑定 `resourcePoolId` 后回读 `disabled="true"`、`status="init"` 属正常，可直接手动触发 `CreatePipelineRun`，无需改为 `"false"`。
   - **运行级 `status`**：非终态为 `pending`、`running`；终态仅为 `succeeded`、`failed`、`error`、`terminated`。**`unknown` 及任何未识别状态均不判为终态**，须保留原值、继续观察或如实报告（轮询循环仅在命中上述四个明确终态时结束，严禁遇到 `pending`/`running` 以外的值就直接结束）。停止后 `argoPhase` 会滞后且稍后变为 `failed`，判定运行结果与停止完成一律以 `status` 为准，勿等待 `argoPhase`。
   - **节点级 `status`**：除 `pending`/`running`/`succeeded`/`failed`/`error`/`terminated`/`skipped`/`omitted` 外，还会出现接口文档未列的正常中间状态 `job-submitting`（`jobId` 为空）→ `scheduled`（出现 `jobId`/`jobType`/`queueId`，说明作业已提交，不代表失败），以及 `CreateFailed`（作业提交失败，常见于 `jobSpec` 缺 role 规格或 `tasks.dependencies` 指向不存在任务）、`manualtermination`（人工终止）。一律保留原值、不映射为 `failed`，并将根因失败节点与下游 `omitted`/`skipped` 区分。

运行失败或准备重试时，先按[失败排查与重试](references/run-failures.md)核实根因、底层作业和已有输出。只要求排查时，到给出证据和建议为止，不执行写操作。

---

### 步骤 4：写操作闭环（预查 → 预览 → 逐项确认 → 单次执行 → 回读）

所有写操作（`CreatePipeline`、`UpdatePipeline`、`CreatePipelineRun`、`StopPipelineRun`、`RetryPipelineRun`、`DeletePipelineRun`，含失败后用 `UpdatePipeline` 修复线上模板）均执行：

1. **同协议只读预查**：先用与写入相同的协议查目标现状（建模板前按 `name` 查重并精确比对；停/重试/删前查 `DescribePipelineRun`）。**只读预查失败时禁止继续确认写入**；写预览不联网，HTTPS 预查报 404 时绝不能用 HTTPS 预览指纹提交，应先核对入口和参数。若告知明文风险并获准改用 HTTP，须按 HTTP 重新预查成功后再预览，使用新指纹。
2. **写前预览**：运行 `workflow_api.py` 不带 `--confirm`，得到退出码 `2` 的预览 JSON（含 `fingerprint`、`scheme`、`target`、`bodyFields`，不读凭据不联网）。
3. **逐项向用户确认**：打开 body 核对实际取值，向用户逐项展示目标、协议、关键字段及影响（新建/更新模板时列清模板名、`pipelineType`、`resourcePoolId`、队列、镜像、BOS/PFS 挂载与路径、GPU 接口规格、`tasks.dependencies`、`autoCreatePVC: true` 副作用及测试模板会保留在控制台；触发/重试时说明会真实起作业并占用队列配额），取得用户**逐项明确同意**。
4. **单次确认执行**：经用户逐项明确同意后，才用与预览**完全相同的参数（含同一协议参数）**加 `--confirm <fingerprint>` 只执行一次。
5. **回读判定（不以写接口返 200 判成功）**：
   - `CreatePipeline` / `UpdatePipeline`：接口不校验模板语义；用 `workflow_api.py DescribePipeline` 核对元数据 + `describe_raw.py DescribePipeline --decode` 核对 `manifest` 单次解码与提交一致且无 `_decodeNotes`。未触发运行时结论仅写“已创建/更新且回读一致，可运行性未验证”。
   - `CreatePipelineRun`：响应不含 `pipelineId`，必须用返回 `runId` 调 `DescribePipelineRun` 核对 `pipelineId` 并按需轮询至终态。
   - `StopPipelineRun`：异步生效（返 200 时仍为 `running`），必须轮询 `DescribePipelineRun` 至 `status=terminated`（不等待滞后且稍后变为 `failed` 的 `argoPhase`；生效后 `retryable=true`、`failureEvents` 为空、节点为 `manualtermination`）。若生效前自然结束，结论写“已调用停止，生效未取得证据”。
   - `RetryPipelineRun`：`retryable` 取值为 `terminated`/`failed` 为 `true`，`succeeded`/运行中为 `false`，**只约束 `mode=breakpoint`**。
     - **`mode=full`（默认）**：不受 `retryable` 限制，对 `succeeded`（`retryable=false`）也可用；返回**新 `runId`**，原记录保留。核对新旧 `runId` 不同后，对新 `runId` 调 `DescribePipelineRun` 轮询至终态。
     - **`mode=breakpoint`**：仅对 `retryable=true`（`terminated`/`failed`）可用，对 `succeeded` 或尚未停至 `terminated` 的运行返回 `400 InvalidRunStatus`；返回**原 `runId`**，该运行回到 `running`（`createdAt` 不变、`startedAt` 更新，失败/终止节点以新 `nodeId`/`jobId` 重跑）。核对 `runId` 相同后轮询至终态并按需查节点。
   - `DeletePipelineRun`：不要求运行已结束，但直接删除运行中实例后底层作业是否终止未验证；需确保停机须**先 `StopPipelineRun` 至 `terminated` 再删**。删除证据必须同时满足 `DescribePipelineRun` 返回 `404 pipelineRunNotFound` **且** `DescribePipelineRuns` 不再包含该记录（不可用 `DescribePipelineRunNodes` 的 500 作删除证据）。
6. **结果未知严禁重发 `--confirm`**：遇到超时/传输中断（退出码 `1③`）、429/5xx 或 2xx 业务码/响应校验异常（退出码 `1④`）时，先用只读接口核实真实状态：`CreatePipeline` → `DescribePipelines` 按 `name` 翻页精确比对；`UpdatePipeline` → `DescribePipeline`；`CreatePipelineRun`/`full` 重试 → `DescribePipelineRuns` 第 1 页；`StopPipelineRun`/`breakpoint` 重试/`DeletePipelineRun` → `DescribePipelineRun`。

---

### 步骤 5：排错诊断（退出码与错误码对照）

#### `workflow_api.py` 退出码分型

- **`0`**：成功，stdout 输出投影 JSON（含 `httpStatus`、`requestId`、`scheme`）。
- **`2`**：写操作预览（stdout 含 `"preview": true`）或 argparse 参数错误（stderr）。请求未发。
- **`1①`（本地校验 / JSON 语法 / 编码错误）**：走 `ValueError` 分支，**无 `HTTP <状态码>` 前缀**（且非传输错误），请求未发。本地参数校验报错为中文说明，但 body 文件 JSON 语法错误（`json.JSONDecodeError`）或非 UTF-8 编码（`UnicodeDecodeError`）会输出 Python 原生英文异常信息，**不可仅以 stderr 是否为中文作为识别依据**。
- **`1②`（服务端非 2xx）**：stderr 输出 `HTTP <状态码> code=<错误码> requestId=<ID>`。
- **`1③`（文件或传输错误）**：打开文件失败或网络超时/中断；传输中断时写操作结果未知，禁重发 `--confirm`，先只读核实。
- **`1④`（2xx 但业务 `body.code` 异常或响应校验失败）**：stderr 仍可能带 `HTTP 200 code=<错误码> requestId=<ID>`；服务端已接收请求，写操作可能已生效，**严禁重发 `--confirm`**，先只读核实。

#### 服务端错误码对照

| 状态与错误码 | 场景 | 含义与处理 |
|---|---|---|
| `404 ResourceNotFound`（HTTPS） | 任意 | HTTPS 入口此刻未开放，或自构请求拼错 Action。非接口未上线/对象不存在/鉴权失败（`keyword`/`name` 过滤无结果仍返 HTTP 200 空列表 `items: []`）。排查列表 404 时先核对分页参数、`action` 均在 Query 且对象 ID 位置符合契约，不因 404 反复重试或擅自改动业务参数，全程保持只读；经用户确认后可改用 HTTP 重发，不自动切换 |
| `404 ResourceNotFound`（HTTP） | 任意 | Action 拼错或未走根路径 `/?action=`，核对拼写与路径，不换协议 |
| `400 InvalidParameter` | 已知 Action | 缺必填参数或取值不合法，按步骤 2 补齐 |
| `403 AccessDenied` | `CreatePipelineRun` | 常见于模板未绑定 `resourcePoolId`；经用户逐项确认后用 `UpdatePipeline` 绑定后再触发 |
| `404 pipelineNotFound` | `DescribePipeline` / `DescribePipelineRuns` / `UpdatePipeline` | 模板 ID 不存在，核对 `pipelineId` |
| `500 InternalError` | `CreatePipelineRun` | 不存在的 `pipelineId` 也会返回此码；先 `DescribePipeline` 核对，勿盲目重试 |
| `404 pipelineRunNotFound` | `DescribePipelineRun` / `RetryPipelineRun` / `DeletePipelineRun` | runId 不存在或已删除（删除回查预期结果） |
| `500 InternalError` | `DescribePipelineRunNodes` / `StopPipelineRun` | 不存在的 `runId` 也会返回此码（非瞬时故障）；先 `DescribePipelineRun` 核对，不可作删除证据 |
| `400 InvalidRunStatus` | `RetryPipelineRun` | 对 `retryable=false`（如 `succeeded` 或尚未停止生效的运行）执行了 `mode=breakpoint`；属确定性状态错误、非瞬时故障，原样重试不会成功。对 `succeeded` 改用 `mode=full`，对刚调用停止的运行先轮询确认 `status=terminated` 且 `retryable=true` 再断点重试 |
| `429` / 超时 / 其他 `5xx` | 任意 | 瞬时故障：只读退避同参数重试（不换协议）；写操作结果未知，禁重发 `--confirm`，先只读核实 |

---

### 步骤 6：11 个接口端到端验证流程

新环境接入或需证明北京 11 个接口全部真实可用且不留运行记录时使用。全程使用同一地域和协议（默认 HTTPS），每个写步骤均按步骤 4 先预览、**经用户逐项明确同意后**才单次 `--confirm`。

- **执行前须与用户确认**：会真实创建 1 个模板、触发 2 次运行（起小规模 CPU 作业，占用队列配额）、停止 1 次、重试 1 次、删除 2 条运行记录；确认唯一模板名、`resourcePoolId`、队列 ID、符合 RayJob 要求的镜像地址（需有 `python3`、Ray 和 `PATH` 中可执行的 `wget`，见[预置镜像选型](../aihc-devbox/references/preset-images.md)）与资源规格（默认 4 核 CPU、16 GiB 内存、4 GiB 共享内存，无 GPU）；**明确告知两项副作用与限制**：① 随附脚本不含删除模板，测试模板会保留在控制台；② 模板含 `autoCreatePVC: true`，运行时会自动创建 PVC，清理运行记录后是否残留未验证。
- **模板准备**：复制 `<skill目录>/templates/pipeline-cpu-smoke.yaml`（单 Head RayJob，打印后 `sleep 60` 留出停止窗口）到本地新文件，替换 `<队列ID>` 与 `<镜像地址>`，以 YAML 原文（`--manifest-input-format yaml`）提交。
- **15 步执行顺序与判定**：
  1. `DescribePipelines`：按唯一 `name` 查第 1 页 → 200 且逐条比对无同名冲突。
  2. `CreatePipeline`：body 含 `name`、`description`、`pipelineType: "normal"`、`resourcePoolId`、`manifest`（YAML 原文）→ 返回 `pipelineId`。
  3. `DescribePipeline`：双路回读（`workflow_api.py` + `describe_raw.py --decode`）→ 元数据一致，`manifest` 解码一次等于提交 YAML 且无 `_decodeNotes`。
  4. `UpdatePipeline`：query 传 `pipelineId`，body 改 `name`（如加 `-updated`）→ 再查 `DescribePipeline` 确认 `name` 更新。
  5. `CreatePipelineRun`：body 传 `pipelineId` → 返回运行 A 的 `runId`（不含 `pipelineId`）。
  6. `DescribePipelineRun`（运行 A）→ `pipelineId` 匹配，`status` 为 `running`/`pending`，`retryable=false`。
  7. `DescribePipelineRunNodes`（运行 A）→ `nodes` 非空，观察 `job-submitting` → `scheduled`（出现 `jobId`）。
  8. `StopPipelineRun`（运行 A，body `{"terminate": true, "message": "..."}`）→ 轮询 `DescribePipelineRun` 至 `status=terminated`（不等待滞后且稍后变为 `failed` 的 `argoPhase`），`retryable=true`，节点 `manualtermination`。
  9. `RetryPipelineRun`（运行 A，body `{"mode": "full"}`）→ 返回不同于 A 的新 `runId`（运行 B），A 记录保留（一次验证同时覆盖停止与重试）。
  10. `DescribePipelineRun`（运行 B，每 10～15 秒轮询，仅在四个明确终态结束，遇 `unknown` 或未识别状态继续观察或如实报告）→ 终态 `succeeded`（约 1 分 50 秒～2 分钟），`finishedAt` 出现。
  11. `DescribePipelineRunNodes`（运行 B）→ 节点 `succeeded`。
  12. `DescribePipelineRuns`（`pipelineId` 第 1 页；再带 `status=succeeded` 查一次）→ 无筛选 `total=2`（A `terminated` + B `succeeded`），筛选后仅剩 B。
  13. `DeletePipelineRun`（依次删 A、B）→ 各返 200 并回显 `runId`。
  14. `DescribePipelineRun`（再查 A、B）→ 均返 `404 pipelineRunNotFound`（退出码 1，预期证据）。
  15. `DescribePipelineRuns`（再查列表）→ `total=0`。
- **收尾清理**：删除本地临时请求体和原始回读文件，对外汇报前先隐藏 `pipelineId`、`runId`、`ResourcePoolID`、`CceClusterID`、`AccountID`。

---

### 步骤 7：官方模板选型、编写与改造提交

详细速查见 `<skill目录>/references/official-templates.md`。

1. **7 条完整管线与 43 个单步模板选型**

| 编号 | 场景 | 步数与拓扑 | 算力 | 存储挂载 | 关键特性 / 跳过开关 |
|---|---|---|---|---|---|
| P1 | 视觉清洗（去畸变→切分→元数据→清晰度→运动分→过滤） | 6 步串行 | 纯 CPU | BOS + PFS | `no_undistort`（随附 `<skill目录>/templates/official-p1-visual-clean.yaml`） |
| P2 | 人类演示视频转 LeRobot v3.0 | 6 步串行 | CPU + S2 GPU | BOS + PFS | `no_split`、`use_videos`、`vcodec` |
| P3 | 多模态 Caption 标注 | 8 步串行 | CPU + S3/S4/S5/S7 GPU | BOS + PFS | `no_split`、`perception_gpu_frac`、多卡 TP |
| P4 | RLDS/OXE 单源转 LeRobot v3.0 | 2 步串行 | 纯 CPU（高内存） | BOS + PFS | `num_splits`、`no_videos`、`no_cleanup` |
| P5 | 异构数据统一合并（RLDS / v2.1 → 统一 v3.0） | 6 步含并行分支（S3 ∥ S4 → S5 → S6） | 纯 CPU | BOS + PFS | `align` 可选跨本体对齐（随附 `<skill目录>/templates/official-p5-unify-merge.yaml`） |
| P6 | 视频策展（Lance 宽表） | 12 步含末端分叉（S10 ∥ S11） | CPU/GPU 双队列 | BOS + PFS | `cpu_queue_id`/`gpu_queue_id`、分数卡、多卡 TP、`Worker.replicas: 0`、`bos_env_file`（随附 `<skill目录>/templates/official-p6-cpu-gpu-split.yaml`） |
| P8 | 视频 Caption（切分→多卡 VLM→写出） | 3 步串行 | CPU/GPU 双队列 | 双 BOS（无 PFS） | `cpu_queue_id`/`gpu_queue_id`、多卡 VLM |

- **单步调试或从中间产物续跑**：选用对应单步独立模板（`pX_Y_*_workflow.yaml` 形态，例如仅调试 P1 S4 清晰度评分并复用 PFS 上已有 `s3_metadata.jsonl` 时用 `p1_4_sharpness_workflow.yaml` 形态），无需重跑整条管线。
- **仅测环境连通**：使用最小模板 `<skill目录>/templates/pipeline-cpu-smoke.yaml`，不要直接用多步业务模板冒烟。
- **模板起步规则**：一律从**发布态占位模板**起步——使用随插件附带的官方模板库时只从 `../pipeline-decompose/references/workflow-tpl-assets/template/online/` 起步，或直接复制本技能随附的 3 份发布态模板（`<skill目录>/templates/official-p1-visual-clean.yaml`、`<skill目录>/templates/official-p5-unify-merge.yaml`、`<skill目录>/templates/official-p6-cpu-gpu-split.yaml`；引用随附模板时逐个写明具体文件名，不使用通配符路径）。纯 CPU 管线（如 P1、P5）不要引入多余 GPU 队列或 GPU 资源。

2. **参数作用域、数据源与 RayJob `jobSpec` 编写规范**
   - **完整管线 vs 单步独立模板的参数作用域**：
     - **完整管线（P1～P6、P8）**：共参声明在顶层 `inputs`，在 `spec` 中用 `{{pipeline.parameters.<name>}}` 引用；单步独有参数声明在 `taskTemplates[].inputs`，用 `{{inputs.parameters.<name>}}` 引用，并在 `tasks[].inputs` 覆写。
     - **单步独立模板（`pX_Y_*`）**：顶层 `inputs` 通常仅保留 `image`（用 `{{pipeline.parameters.image}}` 引用），其余队列、存储、输入/输出路径等全部声明在 `taskTemplates[0].inputs`，在 `spec` 中用 `{{inputs.parameters.<name>}}` 引用，并在唯一的 `tasks[0].inputs` 中用 `name`/`value` 逐项赋值（如 `queue_id`、`pfs_id`、`input_file`、`output_file`、`tmp_dir`）。
   - **数据源挂载（`datasources`）两种模式**：
     - **BOS + PFS（P1～P6）**：`type: bos`（`name: ""`，挂脚本/模型/只读输入）+ `type: pfs`（`name: '{{pipeline.parameters.pfs_id}}'`，存跨步骤 JSONL/中间文件与输出）。
     - **双 BOS 无 PFS（P8）**：两个 `type: bos` 条目分别挂代码/模型桶（如 `/opt/aihc`）和数据/输出桶（如 `/mnt/bos`），无需 `pfs_id`。
     - **运行时凭据**：需访问对象存储 API（如 P6 Lance）时，在任务命令里 `source {{pipeline.parameters.bos_env_file}}` 读取挂载目录的环境文件，**严禁把 AK/SK 写进 YAML `manifest` 或 `envs`**。
   - **RayJob `jobSpec` 角色与平台公共字段**：
     - **标准步**：`Head`（`replicas: 1`）+ `Worker`（`replicas` 按并发），均设 `restartPolicy: Never`、`image`、`resources`（`cpu`、`memory`、`sharedMemory`）。
     - **轻量仅 Head 步**：直接省略 `Worker` 段或设 `Worker.replicas: 0`（如 P6 S10）。
     - **GPU 步**：在 `Worker.resources` 添加 `- name: baidu.com/<接口规格标识>` 与 `quantity`；**不要照搬示例里的 GPU 资源名**，先核对目标队列支持的接口规格标识（说明中统一用接口规格标识而非商品卡型名）；支持算子级分数卡（如 `--num-gpus 0.5`）及多卡张量并行（`worker_gpu: 2` 配 `CUDA_VISIBLE_DEVICES: "0,1"`）；异构管线（P6、P8）分绑 `cpu_queue_id` 与 `gpu_queue_id`；需本地缓存软链时在 `Worker.postStart` 配置命令。
     - **平台公共字段**：各 role `envs` 含 `LOG_COLLECTION: "true"`；`spec.labels` 含 `aijob.cce.baidubce.com/create-from-aihcp: "true"` 与 `aijob.cce.baidubce.com/log-collection: v3`；`autoCreatePVC: true`；`hostNetwork: false`。

3. **改造、本地校验与提交回读闭环**
   无论是完整管线还是单步独立模板改造，上线前均须完整走通以下 4 步闭环：
   1. **复制改造与本地 YAML 语法校验**：复制发布态模板到本地新文件（不直接改随附原件），替换全部 `<YOUR_*>` 占位符（如 `<YOUR_QUEUE_ID>`、`<YOUR_CPU_QUEUE_ID>`、`<YOUR_GPU_QUEUE_ID>`、`<YOUR_PFS_ID>`、`<YOUR_PATH>`、`<YOUR_BOS_SOURCE_PATH>`、`<YOUR_DATA_BOS_PATH>`、`<YOUR_IMAGE_URL>`、`<YOUR_IMAGE>`、`<YOUR_GPU_RESOURCE>`、`<YOUR_GPU_SPEC>`、`<YOUR_BUCKET>`、`<YOUR_TMP_PATH>`、`<YOUR_OUTPUT_PATH>`、`<YOUR_DATA_PATH>`）；首次冒烟可用跳过开关缩短链路（P1 `no_undistort="true"`、P2/P3 `no_split="true"`、P5 `align="false"`、P4 `no_videos="true"`）。增删 `tasks` 用 Python `yaml.safe_load` 结构化处理（勿文本切片），核对所有 `tasks[].dependencies` 仅指向同文档内存在的任务名（单步模板则清空 `dependencies`）；提交前执行本地 YAML 语法校验（依赖公开库 `PyYAML`，未安装可执行 `pip install pyyaml`）：
      ```bash
      python3 -I -c "import yaml, sys; yaml.safe_load(open(sys.argv[1], encoding='utf-8'))" ./my_template.yaml
      ```
   2. **提交前向用户逐项确认**：按步骤 4 先做同协议只读查重与 `CreatePipeline` 写前预览，向用户逐项展示模板名、`pipelineType`、`resourcePoolId`、队列、镜像、BOS/PFS 挂载与路径、GPU 接口规格、`tasks.dependencies`，以及 `autoCreatePVC: true` 副作用与测试模板会保留在控制台。
   3. **YAML 原文提交并同传 `resourcePoolId`**：`CreatePipeline` 请求体同时传入 `resourcePoolId` 与 YAML 原文 `manifest`（`workflow_api.py` 必须显式加 `--manifest-input-format yaml`），经用户逐项明确同意后，才用与预览完全相同的参数加 `--confirm <fingerprint>` 单次执行。
   4. **双路回读核对**：先用 `workflow_api.py DescribePipeline` 核对 `pipelineId`、`name`、`pipelineType`、`resourcePoolId` 等元数据（新建 `normal` 模板绑定 `resourcePoolId` 后回读 `disabled="true"`、`status="init"` 属正常），再用 `describe_raw.py DescribePipeline --decode` 核对 `manifest` 单次解码与提交 YAML 一致且无 `_decodeNotes`。未实际触发 `CreatePipelineRun` 验证时，结论仅写“已创建且回读一致，可运行性未验证”。

---

## 随附文件说明

所有随附脚本仅依赖 Python 3 标准库，凭据统一从环境变量 `AIHC_AK`、`AIHC_SK` 读取。默认北京地域，其他地域加 `--region <地域>`。

1. **`<skill目录>/scripts/workflow_api.py`**
   - **用途**：调用全部 11 个工作流 OpenAPI（默认北京，`--region` 切换地域），带参数与 JSON 重复键校验、写操作预览指纹绑定（绑定方法、协议、地域入口、query 与 body 哈希）及安全字段投影（只输出标识、状态、时间标量及 `hasFailureEvents`，不输出 `manifest`/`failureEvents` 原文）。
   - **环境变量**：`AIHC_AK`、`AIHC_SK`（成对注入；写预览不读凭据）。
   - **常用参数**：`<Action>` 子命令、各短横线查询参数（将 OpenAPI 驼峰 Query 参数映射为 `--pipeline-id`、`--run-id`、`--page-number`、`--page-size`、`--keyword`、`--name`、`--pipeline-type`、`--resource-pool-id`、`--status`、`--start-time`、`--end-time`）、`--body <UTF-8 JSON文件>`、`--manifest-input-format {base64,yaml}`（默认 `base64`；body 为 YAML 原文时传 `yaml`）、`--region <地域>`（默认 `bj`）、`--scheme {https,http}`（默认 `https`）、`--allow-plaintext-http`、`--confirm <fingerprint>`。
   - **用法示例**（默认 HTTPS；非北京地域每条命令加 `--region <地域>`）：
     ```bash
     # 只读列表（对应 GET /?action=DescribePipelines&pageNumber=1&pageSize=10）
     python3 <skill目录>/scripts/workflow_api.py DescribePipelines \
       --page-number 1 --page-size 10

     # 写操作第 1 步：预览获取 fingerprint（退出码 2，不发请求）
     python3 <skill目录>/scripts/workflow_api.py CreatePipeline \
       --body ./create.json --manifest-input-format yaml

     # 写操作第 2 步：核对字段并经用户逐项明确同意后，才用完全相同参数加 --confirm 只执行一次
     python3 <skill目录>/scripts/workflow_api.py CreatePipeline \
       --body ./create.json --manifest-input-format yaml --confirm <fingerprint>
     ```

2. **`<skill目录>/scripts/describe_raw.py`**
   - **用途**：5 个只读 `Describe*` 接口的原始响应查询工具（默认北京，`--region` 切换地域），用于查看完整 `manifest`、`originalManifest`、`inputParameters`、节点 `inputs`/`outputs` 与 `failureEvents`。
   - **环境变量**：`AIHC_AK`、`AIHC_SK`（成对注入）。
   - **全部支持参数**：位置参数 `action`（限 5 个 `Describe*`）、`--param KEY=VALUE`（可重复，KEY 使用 OpenAPI **原生驼峰参数名**，如 `pipelineId`、`runId`、`pageNumber`、`pageSize`）、`--region <地域>`（默认 `bj`）、`--scheme {https,http}`（默认 `https`）、`--allow-plaintext-http`、`--decode`（Base64 字段解码一次，JSON 字符串字段解析一次；解码一次后仍像 Base64 时在 `_decodeNotes` 记录提示）。
   - **重要边界**：**没有 `--output` 参数**（传入会在本地报参数错误、退出码 2），结果**只写到 stdout**，落盘必须用 shell 重定向（如 `> run.json`）；输出为上游原始响应，**不含 `scheme` 字段**，须凭实际命令行参数确认所用协议。
   - **用法示例**：
     ```bash
     umask 077
     python3 <skill目录>/scripts/describe_raw.py DescribePipeline \
       --param pipelineId=<模板ID> --decode > template_raw.json

     python3 <skill目录>/scripts/describe_raw.py DescribePipelineRun \
       --param runId=<运行ID> --decode > run_raw.json
     ```

3. **`<skill目录>/references/actions.md`**
   - **用途**：11 个工作流接口契约速查手册（入口协议以北京为例），汇总入口协议、签名步骤、参数位置、错误码、状态语义、脚本退出码与写前确认核实规则；遇到字段细节或错误码核对时查阅。

4. **`<skill目录>/references/official-templates.md`**
   - **用途**：官方工作流模板速查手册，包含 P1～P6、P8 完整管线选型表、43 个单步模板作用域差异、`datasources`/`jobSpec` 核心模式与改造提交前核对清单。

5. **`<skill目录>/templates/pipeline-cpu-smoke.yaml`**
   - **用途**：北京地域可运行的最小 CPU RayJob 冒烟模板（单 Head、无 GPU、`sleep 60`）；复制并替换 `<队列ID>` 与 `<镜像地址>` 后用于环境连通性验证或 11 接口端到端验证。

6. **`<skill目录>/templates/official-p1-visual-clean.yaml`**
   - **用途**：官方 P1 视觉清洗发布态模板（纯 CPU 6 步串行、BOS + PFS、支持 `no_undistort` 跳过开关）；复制并替换 `<YOUR_*>` 占位符后改造使用。

7. **`<skill目录>/templates/official-p5-unify-merge.yaml`**
   - **用途**：官方 P5 异构数据统一合并发布态模板（纯 CPU 6 步、S3 ∥ S4 并行分支与 S5 汇聚、BOS + PFS、支持 `align` 可选对齐开关）；复制并替换 `<YOUR_*>` 占位符后改造使用。

8. **`<skill目录>/templates/official-p6-cpu-gpu-split.yaml`**
   - **用途**：官方 P6 视频策展精简发布态模板（CPU/GPU 双队列、Lance 宽表、分数卡与多卡 TP、`Worker.replicas: 0`、末端分叉与 `bos_env_file` 凭据注入模式）；复制并替换 `<YOUR_*>` 占位符及 `baidu.com/<YOUR_GPU_RESOURCE>` 后改造使用。

---

## 输出要求

- 调用方要求结构化输出时，按调用方给出的格式输出。
- 给出接口查询或调用命令时，同步说明对应的 OpenAPI 方法、原生参数名与位置（Query 还是 JSON body）及随附脚本参数，便于核对契约或在 `workflow_api.py`、`describe_raw.py` 与自建客户端之间切换；展示原始 HTTP 请求或说明必备请求头时，采用标准 HTTP 报文头行格式（`Host: aihc.bj.baidubce.com`，其他地域为 `aihc.<地域>.baidubce.com`；`Version: v2`、`x-bce-date: <UTC>`、`Authorization: bce-auth-v1/...`，带请求体时加 `Content-Type: application/json`），避免仅用表格分列而省略标准请求头写法。
- 排错诊断时，必须写明实际协议（HTTP/HTTPS）、Action 名、HTTP 状态码与错误码、`requestId`、是否走 `/?action=` 根路径及下一步处理方式。
- 给出可执行命令时，明确凭据经 `AIHC_AK`/`AIHC_SK` 环境变量注入；各地域默认 HTTPS，不加协议参数；非北京地域加 `--region <地域>`。仅在告知明文传输风险并获得明确授权后，才同时加 `--scheme http --allow-plaintext-http`，不得自动降级。
- 涉及任何写操作，或给出模板选型、编写与单步改造方案时，同步交代上线前的完整核对闭环（占位符替换与本地 YAML 语法校验、向用户逐项展示目标/关键字段与影响并取得明确同意、以 YAML 原文传 `manifest` 并同传 `resourcePoolId` 提交、以及提交后的双路回读判定标准）；未实际触发运行时不得声称模板可运行。
- 引用随附的 3 份官方模板时，逐个写出具体文件名（`<skill目录>/templates/official-p1-visual-clean.yaml`、`<skill目录>/templates/official-p5-unify-merge.yaml`、`<skill目录>/templates/official-p6-cpu-gpu-split.yaml`），不使用带 `*` 的通配符写法。
- 引用原始详情或解码后的 `manifest`/`inputs` 时，先对 `AccountID`、`CceClusterID`/`cceClusterId`、`ResourcePoolID`/`resourcePoolId`、`pipelineId`、`runId` 及凭据路径做处理。
- 端到端验证完成后，汇报保留的测试模板 ID 与最终名称、两条运行的 `runId` 与终态、删除后 `404 pipelineRunNotFound` 证据及运行列表 `total=0` 证据。

---

## 常见误判

- **把北京 HTTPS `404 ResourceNotFound` 当成接口未上线、对象不存在或鉴权失败，或与 `keyword` 空结果混淆**：HTTPS `404 ResourceNotFound` 表示 HTTPS 入口此刻不可用，而 `keyword`/`name` 过滤无匹配仍返 HTTP 200 空列表（`items: []`）；排查列表 404 时先核对分页参数与 `action` 均在 Query 且对象 ID 位置正确，不因 404 反复重试或擅改业务参数，HTTPS 返回 404 时经用户确认可改用 HTTP 重发，不得自动切换；同时不要断言“北京只开放 HTTP”。
- **只传 `--allow-plaintext-http` 不传 `--scheme http`**：脚本不报错但仍静默走 HTTPS；或在 HTTPS 只读预查报 404 时拿着本地预览指纹直接 `--confirm` 写入。
- **把 HTTP 60 秒签名有效期当成服务端限制**：这是随附脚本的实现选择，自行构造请求时有效期由调用方设定。
- **混淆脚本短横线参数与 OpenAPI 原生驼峰参数，或漏交代参数位置**：`workflow_api.py` 用 `--pipeline-id`/`--page-number` 等短横线参数，而原始 HTTP 请求与 `describe_raw.py --param` 用 `pipelineId`/`pageNumber` 原生驼峰名；除 `CreatePipelineRun` 的 `pipelineId` 在 JSON body 外，其余对象 ID 均在 Query。
- **提交 Base64 字符串作为 `manifest`**：接口虽返 200 但会被二次编码导致模板不可用；必须以 YAML 原文提交（脚本加 `--manifest-input-format yaml`）。
- **把 `DescribePipelineRun` 解码出的 `manifest` 与提交 YAML 做逐字比对**：服务端会重排并自动注入 `CceClusterID`/`ResourcePoolID`/`AccountID`，不能逐字相等（并非异常或二次编码）；查提交快照看 `originalManifest`，查模板原文调 `DescribePipeline`；外发前须隐藏这些 ID。
- **给 `describe_raw.py` 加 `--output` 参数**：该脚本无 `--output` 参数（传入报退出码 2），仅写 stdout（用 `>` 落盘），且输出无 `scheme` 字段。
- **把模板级 `status: running` 当成当前正在运行**：模板级 `running` 只表示曾运行过（运行全删 `total=0` 仍为 `running`）；当前是否在跑要看无额外筛选的 `DescribePipelineRuns` 各条运行的 `status`。
- **把 `unknown` 当成运行终态、等 `argoPhase` 判停止完成，或把未识别节点状态改成 `failed`**：`unknown` 与未识别状态不判终态（轮询仅在四个明确终态结束）；停止后 `argoPhase` 会滞后并稍后变为 `failed`，判定一律以运行 `status=terminated` 为准；`job-submitting`/`scheduled`（正常中间状态，不代表失败）以及 `CreateFailed`/`manualtermination` 一律保留原值。
- **误认为 `succeeded`（`retryable=false`）不能全量重试、把 `400 InvalidRunStatus` 当瞬时故障重试，或混淆两种重试的 `runId`**：`mode=full` 不受 `retryable` 限制且返回新 `runId`；`mode=breakpoint` 仅限 `retryable=true`（`terminated`/`failed`）并返回原 `runId`，对 `succeeded` 或尚未停止生效的运行会报确定性错误 `400 InvalidRunStatus`（原样重试不会成功，应改用 `mode=full` 或等待停至 `terminated` 后再断点重试）。
- **翻完所有页找“最近一次运行”**：`DescribePipelineRuns` 按 `createdAt` 倒序，第 1 页第 1 条（`pageNumber=1`、`pageSize=1`）即最新，用 `createdAt` 核对即可。
- **写操作结果未知时原样重发 `--confirm`，或误判退出码 `1①`/`1④`**：JSON 语法/编码错误（`1①`）打印 Python 原生英文 `ValueError`（请求未发，不可仅以 stderr 是否为中文判别）；2xx 业务码或校验异常（`1④`）可能已生效，严禁重发 `--confirm`，先只读核实。
- **把不存在 ID 触发的 `500 InternalError` 当瞬时故障重试或当删除证据**：`CreatePipelineRun`、`DescribePipelineRunNodes`、`StopPipelineRun` 对不存在 ID 返回 500，先用 `DescribePipeline` / `DescribePipelineRun` 核对；删除证据须为 `DescribePipelineRun` 404 且列表无记录。
- **新建 `normal` 模板因 `disabled="true"` 而不敢触发，或漏传 `resourcePoolId`**：回读 `disabled="true"` 属正常可直接手动触发；漏传 `resourcePoolId` 触发会报 `403 AccessDenied`，须先经确认用 `UpdatePipeline` 绑定。
- **未停机直接删运行中实例**：直接删运行中实例后底层作业是否停止未验证，应先停至 `terminated` 再删；删除模板不在随附脚本范围内，需要时单独确认后调用 DeletePipeline。
- **用通配符引用随附官方模板或写错模板作用域/资源**：引用随附官方模板写明具体文件名、不用 `*` 通配符；勿为纯 CPU 管线（P1/P5）配 GPU、勿照搬示例 GPU 资源名、勿在 YAML 写密钥；切分清完整管线（`{{pipeline.parameters.*}}`）与单步独立模板（顶层仅 `image`，其余声明在 `taskTemplates[0].inputs` 并由 `tasks[0].inputs` 赋值）。
