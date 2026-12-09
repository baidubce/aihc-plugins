# 工作流接口契约（北京地域）

## 1. 入口、协议与鉴权

### 入口

- 域名：`aihc.bj.baidubce.com`。
- 路由：根路径 `/?action=<Action>`，Action 放在 query 里，没有资源路径。
- 模板、运行的资源路径只用来描述业务语义。对外调用一律按第 5 节给出的 action、方法和参数位置。

### 请求头

- `Version: v2`
- `x-bce-date: <UTC 时间，如 2026-01-01T00:00:00Z>`
- `Authorization: bce-auth-v1/<AK>/<时间>/<有效期>/host;x-bce-date/<签名>`
- 有请求体时，加 `Content-Type: application/json`

SK 只在本地参与签名，不随请求发送。AK/SK 不要写进代码、命令历史、日志或回答。

### 方法

- `Describe*` 用 GET。
- `Create*`、`Update*`、`Stop*`、`Retry*`、`Delete*` 用 POST。
- 更新模板、删除运行也用 POST，不是 PUT / DELETE。

### 协议（HTTP 与 HTTPS 实测）

#### 实测情况

- **HTTP**：两次实测，11 个接口全部成功。
- **HTTPS**：
  - 实测中曾整天如此（含晚间复测），同一条签名正确的请求走 HTTPS 返回 `404 ResourceNotFound`。从现象看，当时 HTTPS 入口未开放这组接口。
  - 后续复测起，HTTPS 下 11 个接口端到端全部成功；不存在的 ID 返回的业务错误码与 HTTP 相同。此后数小时的只读监测中，HTTPS 一直可用。
- HTTPS 的开放状态变过。没有文档承诺它长期可用，也没有官方书面说明。不要写"北京只开放 HTTP"或"已确认不支持 HTTPS"。

#### 调用约定

**默认用 HTTP。** 原因：HTTPS 入口曾返回 404、开放状态变过，而 HTTP 在两次实测中都可用。

- 请求地址：`http://aihc.bj.baidubce.com/?action=<Action>`。
- 签名用的 host 仍是 `aihc.bj.baidubce.com`。

**用户要求 HTTPS 时：**

1. 先发一条只读探针，返回 200 后，整次操作都用 HTTPS（含写操作的预览和确认）。
2. 如果返回 `404 ResourceNotFound`，告诉用户 HTTPS 入口此刻不可用，由用户决定是否改用 HTTP。不要自动改回 HTTP。

**同一次写操作里不混用两种协议。** 写操作指纹绑定协议，预览和确认必须用同一组协议参数。

#### 随附脚本的协议参数（默认 HTTPS，不自动降级）

| 给了什么 | 结果 |
|---|---|
| `--scheme http --allow-plaintext-http` | 走 HTTP |
| 只给 `--scheme http` | 本地报错（退出码 1），请求不发出 |
| 只给 `--allow-plaintext-http` | 不报错，但请求按 HTTPS 发出，输出里 `scheme` 为 `https` |
| 都不给 | 走 HTTPS |

判断实际协议，看输出 JSON 的 `scheme` 字段，或看命令行本身。stderr 行首的 `HTTP` 只是固定前缀，不代表协议。

### 首次用 HTTP 前的明文告知

这项告知必须写出，但不需要用户每次都批准。内容包括：

- 这是明文 HTTP。
- SK 只在本地参与签名，不发送。
- 随附脚本在 HTTP 下把签名有效期缩短为 60 秒。
- 请求体（manifest、运行参数）和响应在链路上可见，manifest 里不要放密钥、口令。

### 凭据注入

- 只通过环境变量 `AIHC_AK`、`AIHC_SK` 提供，两者成对注入。
- 优先由受信的密钥管理器注入。
- 交互输入时，用不回显的 `read`，不要写 `export AIHC_SK=<真实值>`：

```bash
printf 'AIHC_AK: '; IFS= read -rs AIHC_AK; echo; export AIHC_AK
printf 'AIHC_SK: '; IFS= read -rs AIHC_SK; echo; export AIHC_SK
```

### 适用范围

- 以上只适用于北京这组工作流接口。
- 其他地域、其他接口族要单独实测。实测前沿用保守流程：默认 HTTPS，获得操作人授权后再显式切换到 HTTP，不自动降级。

## 2. 签名步骤（与随附脚本实现一致）

1. **时间戳**：`timestamp` 取 UTC 时间，格式为 `YYYY-MM-DDTHH:MM:SSZ`，同时作为 `x-bce-date` 请求头的值。
2. **前缀**：`prefix = bce-auth-v1/<AK>/<timestamp>/<有效秒数>`。
3. **签名密钥**：`signingKey = hex(HMAC-SHA256(SK, prefix))`。取这个十六进制字符串的字节，作为下一步的密钥。
4. **规范化 query**：
   - 包含 `action` 在内的全部 query 参数，键和值都做百分号编码，不保留任何安全字符。
   - 拼成 `键=值` 后按字典序排序，用 `&` 连接。
5. **规范化请求**，以下各项用 `\n` 连接：
   - 方法（`GET` / `POST`）
   - `/`
   - 规范化 query
   - `host:aihc.bj.baidubce.com`
   - `x-bce-date:<百分号编码后的 timestamp>`
6. **签名**：`signature = hex(HMAC-SHA256(signingKey, 规范化请求))`。
7. **请求头**：`Authorization = <prefix>/host;x-bce-date/<signature>`。

实际发送时，请求路径为 `/?<规范化 query>`。

## 3. 只读探针

```http
GET /?action=DescribePipelines&pageNumber=1&pageSize=1 HTTP/1.1
Host: aihc.bj.baidubce.com
Version: v2
x-bce-date: <UTC 时间>
Authorization: bce-auth-v1/<AK>/<时间>/<有效期>/host;x-bce-date/<签名>
```

- 默认地址为 `http://aihc.bj.baidubce.com/?action=DescribePipelines&pageNumber=1&pageSize=1`。用户要求 HTTPS 时，换成 `https://`。
- 没有请求体，所以不加 `Content-Type`。

判定方法：

- **入口可用**：返回 200，响应含 `items`、`total`、`pageNumber`、`pageSize`，且页码和页大小回显为请求值。
- **`items` 为空数组**：空结果，请求本身是成功的。

## 4. 错误码对照

### HTTPS 下的 404 ResourceNotFound

出现原因有两种：

- HTTPS 入口此刻没有开放这组接口；
- Action 名拼错了。

它不代表接口未上线、对象不存在、参数错误或鉴权失败。处理方式：

- **没有 HTTPS 要求**：先核对 Action 拼写，再保持 Action 和参数不变，用 HTTP 重发一次。之后本次会话都用 HTTP。
- **用户要求 HTTPS**：告诉用户，由用户决定，不要自动切换。

### 业务错误码

HTTPS 入口开放时，以下错误码在两种协议下相同。

| 返回 | 出现在 | 含义与处理 |
|---|---|---|
| 404 `ResourceNotFound`（HTTP 下） | 任意 | Action 名拼错或路由不对，核对 Action 拼写和根路径，不要再换协议 |
| 400 `InvalidParameter` | 已知 Action | 缺少必填参数，按接口表补齐 |
| 404 `pipelineNotFound` | DescribePipeline、DescribePipelineRuns、UpdatePipeline | 模板 ID 不存在，核对 pipelineId |
| 500 `InternalError` | CreatePipelineRun | 模板 ID 不存在时也这样返回。属于确定性错误，先用 DescribePipeline 核对 |
| 404 `pipelineRunNotFound` | DescribePipelineRun、RetryPipelineRun、DeletePipelineRun | runId 不存在或已删除。删除后再查出现此码属于预期 |
| 500 `InternalError` | DescribePipelineRunNodes、StopPipelineRun | runId 不存在时也这样返回。不是瞬时故障，先用 DescribePipelineRun 核对 runId |
| 400 `InvalidRunStatus` | RetryPipelineRun | 对 `retryable=false` 的运行做了断点重试。改用全量重试，或换目标运行 |

### 瞬时故障（429、超时、上表以外的 5xx）

- **只读 `Describe*`**：退避后用相同参数重试，不改协议。
- **写请求**：写入结果未知。先按第 13 节用只读接口核实实际状态，不得原样重发带 `--confirm` 的命令，否则可能重复建模板或重复触发运行。

### 诊断时写明

协议、Action、HTTP 状态码与错误码、requestId，以及请求是否走了 `/?action=` 路由。

## 5. 接口表

| Action | 方法 | Query（action 以外） | JSON body | 校验 |
|---|---|---|---|---|
| DescribePipelines | GET | pageNumber、pageSize、keyword、pipelineId、name、pipelineType、resourcePoolId，均可选 | 无 | items、total、pageNumber、pageSize |
| DescribePipeline | GET | pipelineId 必填 | 无 | 回传 pipelineId |
| DescribePipelineRuns | GET | pipelineId 必填；status、startTime、endTime、pageNumber、pageSize 可选 | 无 | items 内的 pipelineId 与请求一致 |
| DescribePipelineRun | GET | runId 必填 | 无 | runId、pipelineId、status |
| DescribePipelineRunNodes | GET | runId 必填 | 无 | 回传 runId 和 nodes 数组 |
| CreatePipeline | POST | 无 | 模板字段，name 与 manifest 必填 | 返回新模板 pipelineId，再读详情 |
| UpdatePipeline | POST | pipelineId 必填 | 模板字段，至少改一项 | 同一 pipelineId，再读详情 |
| CreatePipelineRun | POST | 无 | pipelineId 必填；isCronRunOnce 为可选布尔值 | 返回新运行 runId，随后查详情 |
| StopPipelineRun | POST | runId 必填 | terminate 为可选布尔值；message 为可选备注 | 回传 runId，随后轮询状态 |
| RetryPipelineRun | POST | runId 必填 | mode 可选，full 或 breakpoint，默认 full | full 返回新 runId，breakpoint 返回原 runId |
| DeletePipelineRun | POST | runId 必填 | 无 | 回传 runId，再核对对象已删除 |

- `isCronRunOnce` 的语义接口文档没有说明，也未实测，不要按字面推断。
- 需要"只跑一次"时：建 normal 模板，再手动调用一次 `CreatePipelineRun`。

## 6. 模板字段

| 字段 | 说明 |
|---|---|
| `name` | 1 至 255 字符 |
| `description` | 描述 |
| `manifest` | 模板定义，编码规则见第 7 节 |
| `pipelineType` | `normal` 或 `cron` |
| `cronExpression` | 五段表达式。cron 模板必填，normal 模板不要给 |
| `disabled` | 字符串 `"true"` 表示暂停，`"false"` 表示启用，不是布尔值 |
| `resourcePoolId` | 资源池 ID |
| `concurrencyPolicy` | 上一次运行尚未结束时的处理方式：`Allow` 允许并发；`Forbid` 已有运行时跳过本次调度；`Replace` 用本次运行替换当前运行 |

暂停或启用定时模板：

1. 调用 `UpdatePipeline`（POST），`pipelineId` 放在 query。
2. body 传 `{"disabled":"true"}` 暂停，或传 `{"disabled":"false"}` 启用。
3. 用同一 `pipelineId` 回读，确认已变更。

## 7. manifest 编码

公开参数表规定 `manifest` 用 Base64，但官网的创建、更新示例展示的是 YAML 原文。两者矛盾，以北京实测为准。

### 结论

- 请求中的 `manifest` 必须是 YAML 原文。
- 响应中的 `manifest`、`originalManifest` 是 Base64，解码一次即得原文。

### 实测依据

- 发送 Base64 字符串时，`CreatePipeline` 仍返回 200。但回读的 `manifest` 解码一次后仍是一段 Base64，要解码两次才是 YAML，模板也跑不通。
- 改为发送 YAML 原文后，回读解码一次即等于提交内容，模板能正常运行。创建和更新都已复测确认。
- 回读时如果解码一次后仍是 Base64，说明模板不可用。用 `UpdatePipeline` 以 YAML 原文重新提交，或者另建模板。这组接口没有删除模板的接口。

### 随附脚本的输入格式

- **默认 `base64` 格式**：把文件中的 manifest 当作 Base64，发送前解码。文件里如果是 YAML，本地会报错（退出码 1），请求不会发出，属于安全的失败。
- **`--manifest-input-format yaml`**：原样发送。文件里如果其实是 Base64，服务端仍返回 200，最终得到坏模板，属于静默失败。加这个参数前，先确认文件内容确实是 YAML 原文。
- **最稳妥的做法**：用 `python3 -I` 读取 `.yaml` 文件，再用 `json.dump` 生成 body。

### 安全提示

走明文 HTTP 时，manifest 在链路上可见，里面不要放密钥、口令。

## 8. 查询筛选、分页与排序

### DescribePipelines 的匹配规则

| 参数 | 匹配方式 |
|---|---|
| `keyword` | 模糊匹配模板名或模板 ID |
| `name` | 模糊匹配 |
| `pipelineId` | 模糊匹配 |
| `pipelineType` | normal 或 cron |
| `resourcePoolId` | 精确匹配 |

需求是"名称包含某词"时，用 `name` 更准确。

### 分页

- 页码从 1 开始，未指定时每页 10 条。
- 返回中会回显页码和页大小。
- `DescribePipelineRuns` 的时间范围参数用 ISO 8601，`status` 筛选实测生效。

### 排序

以下为实测观察，不是文档承诺，接口也没有排序参数：

- `DescribePipelineRuns` 按运行 `createdAt` 倒序返回，分页时继续倒序。要找最近一次运行，取第一页第一条即可，再用 `createdAt` 核对。
- `DescribePipelines` 按模板 `createdAt` 倒序返回。
- 断点重试不改变 `createdAt`，只更新 `startedAt`。
- 大小写处理和 `LIKE` 语义未知，不要推测。

### 定位单个模板

- 已知 ID 时，用 `DescribePipeline`。
- 按名称判断"不存在"时，要逐条比对 `name`，并翻完所有页。

## 9. 写接口响应与回读

### CreatePipeline

- 响应只有 `pipelineId` 和 `status: init`，不含 `resourcePoolId`。
- 用 `DescribePipeline` 回读，核对 `name`、`pipelineType`、`resourcePoolId`、`disabled`。
- `cronExpression` 和 `manifest` 要用原文查询核对，`manifest` 解码一次应等于提交的 YAML。
- 新建的 normal 模板，`disabled` 回读为字符串 `"true"`。这不影响手动触发。

### UpdatePipeline

- 响应就是更新后的模板，body 只给 `name` 也可以。
- 仍需用同一 `pipelineId` 回读。

### CreatePipelineRun

- 响应只有 `runId`（另有 requestId、argoWorkflowUid），不含 `pipelineId`。
- 必须用 `runId` 调 `DescribePipelineRun`，核对所属模板。

### 模板语义校验

创建和更新接口不校验模板语义：

- `jobSpec` 必须给出完整的 role 规格。
- `tasks.dependencies` 只能指向同一份模板内已有的任务。

这类错误要到运行时才暴露，报 `invalid spec` 或 `CreateJob failed ... unmarshal ... role specs`，节点状态为 `CreateFailed`。因此创建成功不等于可运行。

## 10. 运行侧行为

### 运行与节点状态

- **运行 status**：`pending`、`running` 是非终态；终态为 `succeeded`、`failed`、`error`、`terminated`、`unknown`。
- **节点 status**：常见值为 `pending`、`running`、`succeeded`、`failed`、`error`、`terminated`、`skipped`、`omitted`。实测还会出现：
  - `job-submitting`（`jobId` 为空）→ `scheduled`（出现 `jobId`、`jobType`、`queueId`）
  - `CreateFailed`：作业提交失败
  - `manualtermination`：人工终止
- 遇到未识别的状态，保留原值，不要映射成 `failed`。

### retryable（实测）

| 运行状态 | retryable |
|---|---|
| `succeeded` | false |
| `terminated`、`failed` | true |
| 运行中 | false |

`retryable` 只约束断点重试。文档示例里 `failed` 配 `false` 只是示意数据。

### 模板级 status（实测观察）

- 只出现过 `init` 和 `running` 两个值：
  - `init`：从未触发过运行；
  - `running`：已经运行过，不表示当前有运行在跑。运行记录全部删除后，仍是 `running`。
- 要判断当前是否有运行在跑，用 `DescribePipelineRuns` 查各条运行的 `status`。
- 出现其他值时保留原值。

### 运行详情字段

| 字段 | 语义与解析方式 |
|---|---|
| `manifest` | 文档定义为本次运行使用的工作流定义。Base64，解码一次 |
| `originalManifest` | 文档定义为提交运行时保存的模板快照。Base64，解码一次。与 `manifest` 的实际差异未实测 |
| `inputParameters` | JSON 字符串，解析一次；空字符串表示未记录 |
| `runType` | `manual` 手动运行；`cron` 定时运行；`cron_sync` 同步得到的定时运行 |
| `failureEvents` | 自由文本。为空只表示没有失败事件，不能据此推测根因或判定成功 |
| `argoPhase` | 底层阶段，会滞后，不能替代 `status` |
| `pipelineName`、`message` | 文档列出，但实测不返回。模板名需用 `pipelineId` 调 `DescribePipeline` 获取 |
| `finishedAt` | 运行未结束时可能缺失 |

### 节点字段

- `nodeType` 的取值例如 Pod、DAG、Steps、Retry。
- `inputs`、`outputs` 是 JSON 字符串，有内容时才解析。
- `jobId`、`queueId`、`resourcePoolId` 为空，只说明缺少关联对象。
- 定位失败节点时，同时核对 `nodeId`、`name`、`status`，把 `failed`、`error`、`CreateFailed` 与下游的 `omitted`、`skipped` 区分开。

### 停止

- 停止是异步的。`terminate=true` 返回时，运行仍是 `running`，生效时间不固定。
- 生效后：`status` 变为 `terminated`，`retryable` 变为 true，`failureEvents` 为空，节点变为 `manualtermination`。
- `argoPhase` 会滞后，可能仍是 `running`，稍后才变为 `failed`。判定停止完成以 `status=terminated` 为准。
- 轮询要固定间隔、设次数上限。到上限仍未进入终态时，报告当前状态和已等待时长。
- 停止生效前运行已自然结束的，结论写"已调用停止，生效未取得证据"。
- `terminate=false` 的收敛时间未实测。
- 停止生效前做断点重试，会返回 400 `InvalidRunStatus`。

### 重试

**`mode=full`**

- 不受 `retryable` 限制，对 `succeeded`、`terminated` 都返回 200。
- 返回新 runId，原记录保留。
- 核对：新 runId 与原 ID 不同；用新 runId 查到的 `pipelineId` 一致；轮询到终态。
- 对运行中的运行做全量重试，未实测。

**`mode=breakpoint`**

- 只对 `retryable=true` 的运行可用。对 `retryable=false` 的运行返回 400 `InvalidRunStatus`。
- 成功时返回原 runId：
  - 运行回到 `running`；
  - `createdAt` 不变，`startedAt` 更新；
  - 被终止的节点以新的 nodeId、新的 jobId 重新执行。

两种模式都会真实起作业，执行前要确认目标 runId 和模式。

### 删除

- 返回 200 并回显 runId。删除后用 `DescribePipelineRun` 查询返回 404 `pipelineRunNotFound`，运行列表中也不再出现。
- 删除不要求运行已结束。实测对 `running` 的运行删除也返回 200。
- 删除后底层作业是否终止未验证，删除后这些接口也查不到它的节点和作业。要确保作业停止，先 `StopPipelineRun` 并轮询到 `terminated`，再删除。不要用删除代替停止。
- 回查删除不要用 `DescribePipelineRunNodes`，它对不存在的 runId 返回 500。

## 11. 最小可运行模板与端到端验证

### 最小可运行模板

`templates/pipeline-cpu-smoke.yaml` 是实测能跑通的最小结构：

- 一个 `CustomTask` 任务模板，`jobType: RayJob`；
- 只有 `Head` 一个角色，1 副本，`restartPolicy: Never`，CPU、内存、共享内存资源，不用 GPU；
- 一条 `python3 -c` 命令，打印后 `sleep 60` 退出；
- 一个任务引用该任务模板。

**副作用**：模板固定写有 `autoCreatePVC: true`、`create-from-aihcp` 标签和 `priority: normal`，运行时会自动创建 PVC。清理后 PVC 是否残留未验证；改动这些字段后能否跑通也未实测。使用前要告知用户。

### 端到端验证

**开始前与用户确认**

- 本流程会创建 1 个模板，产生两条运行（触发得到 A，对 A 全量重试得到 B），停止 1 次，删除 2 条运行记录，会占用配额。
- 需确认的取值：模板名、资源池、队列、镜像、资源规格、是否为测试环境，以及上述 PVC 副作用。
- 测试模板会保留，因为没有删除模板的接口。
- 整体同意后，每个写步骤仍要单独确认。

**执行顺序**

1. 按名称预查。
2. 创建模板（YAML 原文）。
3. 回读并核对 manifest。
4. 改名后回读。
5. 触发运行 A。
6. 核对 A 的 `pipelineId`。
7. 查看 A 的节点。
8. 停止 A，轮询到 `terminated`。
9. 对 A 做 `mode=full` 重试，得到 B。
10. 轮询 B 到 `succeeded`。
11. 查看 B 的节点。
12. 查运行列表，`total` 应为 2。
13. 删除 A、B。
14. 再查 A、B，均应返回 404。
15. 再查运行列表，`total` 应为 0。

**注意**

- 第 5～8 步要连着做。
- 不要停止 B。B 未到达 `succeeded` 时，结论写"可运行性未得证"，照常清理。

**结束时汇报**

- 模板 ID 与最终名称；
- 两个 runId 及各自终态；
- 删除后的 404 证据；
- `total` 为 0；
- manifest 回读是否一致；
- 提醒用户到控制台核对 PVC 等附带资源。

## 12. 命令行客户端

### scripts/workflow_api.py

**请求体**：`--body` 指向 UTF-8 JSON 文件。

| 用途 | body |
|---|---|
| 触发运行 | `{"pipelineId":"<模板ID>"}` |
| 优雅停止 | `{"terminate":false}` |
| 全量重试 | `{"mode":"full"}` |
| 断点续跑 | `{"mode":"breakpoint"}` |

- `--body` 必填：CreatePipeline、UpdatePipeline、CreatePipelineRun。
- `--body` 可省：StopPipelineRun、RetryPipelineRun。
- DeletePipelineRun 没有 `--body`。
- `terminate`、`isCronRunOnce` 必须是 JSON 布尔值，其余字段是字符串。重复键会被拒绝。

**写操作预览**

- 预览会输出 `action`、`region`、`scheme`、`target`、`bodyFields`、`fingerprint`。
- 预览不读取凭据，也不发请求。
- `bodyFields` 只有字段名。`fingerprint` 绑定 method、scheme、host、query 和 body 哈希，只能证明内容没被改动。
- 传 `--confirm` 前，必须打开 body 文件逐项核对取值。
- `--confirm` 的值与当前指纹不一致时，只会重新预览。

**退出码**

| 退出码 | 来源 |
|---|---|
| 0 | 成功 |
| 2 | 写操作预览（stdout 含 `"preview": true`），或 argparse 参数错误：缺必填 query 参数、query 枚举非法、分页参数不是整数、给 `Describe*` 带了 `--confirm` |
| 1 ① | 本地校验失败，请求没有发出。stderr 为中文说明，不带 HTTP 状态码。常见原因：body 字段、类型或枚举不对；name 长度不合规；cron 表达式缺失或不是五段；默认 base64 格式下传了 YAML；JSON 有重复键或解析失败；分页小于 1；只给了 `--scheme http`；凭据没有成对注入 |
| 1 ② | 服务端返回非 2xx。stderr 为 `HTTP <状态码> code=<错误码> requestId=<ID>` |
| 1 ③ | 文件或传输错误，stderr 为"文件或传输错误 (<异常类型>)，写操作请先查询实际状态"。读文件失败时请求没有发出；超时或连接异常时写入结果未知 |
| 1 ④ | 服务端已返回 2xx，但脚本判定失败：ID 缺失或不一致、full 重试返回了相同 runId、缺有效 requestId、响应不是 JSON 等。写操作可能已经生效，严禁重发，先回读 |

**输出边界**

只投影标识、状态、时间和标量字段。不显示以下内容：

- `message`、`failureEvents` 原文
- `manifest`、`cronExpression`
- `inputParameters`
- 节点 `inputs` / `outputs`

运行详情额外给出 `hasFailureEvents`。

### scripts/describe_raw.py

- 只读脚本，只支持 5 个 `Describe*`。
- 用 `--param key=value` 传 query 参数，输出完整响应 JSON。
- `--decode`：
  - Base64 字段解码一次，JSON 字符串字段解析一次；
  - 解码一次后仍像 Base64 时，写入 `_decodeNotes`（启发式判断）。
- 协议参数与凭据规则同 `workflow_api.py`。
- 退出码：argparse 错误为 2，其余错误为 1。
- **尚未经过真实调用验收**，行为以代码为准。关键核对时，用不加 `--decode` 的原始输出自行解码比对。

## 13. 写操作前预查与确认

### 预查

- 写入前，先用同一协议完成一次成功的只读预查。
- 预查在 HTTPS 下返回 404 失败时，不能判断对象不存在，也不能用 HTTPS 下的指纹确认写入。
- 停止前先查运行状态，已处于终态的运行不需要停止。

### 需要用户逐项确认的内容

**创建或更新模板前**

- 模板名、`pipelineType`、`resourcePoolId`；
- manifest 内容或摘要：队列、镜像、权重路径、role 规格、`autoCreatePVC` 等附带资源设置；
- `tasks.dependencies`；
- 定时模板还要确认 `cronExpression`、`disabled`、`concurrencyPolicy`。

照抄已有的成功步骤，会把原模板的资源池、镜像、权重路径一起带过来，必须确认这些值适用。

**触发、停止、重试、删除前**

- 触发运行：确认模板名、资源池、是否为测试环境、是否允许实际执行。
- 停止：确认 runId 和 `terminate` 的取值。
- 重试：确认 runId 和 mode。
- 删除：确认 runId，并说明作业的去向未经验证。

未取得明确同意，不得执行写操作。预览指纹不等于同意。

### 写入结果未知时的核实方式

以下情况都视为写入结果未知：

- 传输错误、超时；
- 写接口返回 429 或 5xx；
- 退出码 1 的第 ④ 类。

处理步骤：

1. 先用只读接口查实际状态。不要原样重发 `--confirm`。
2. 重查也失败时，记录 requestId，然后停止。

下表按接口语义推导，未逐一实测：

| 写接口 | 核实接口 | 看什么 |
|---|---|---|
| CreatePipeline | DescribePipelines 按 `name` 查 | 逐条比对是否已出现该名称的模板 |
| UpdatePipeline | DescribePipeline | 目标字段是否已是新值 |
| CreatePipelineRun、RetryPipelineRun（full） | DescribePipelineRuns 按 `pipelineId` 查 | 是否多出新运行 |
| StopPipelineRun | DescribePipelineRun | 轮询 `status` 是否变为 `terminated` |
| RetryPipelineRun（breakpoint） | DescribePipelineRun | 是否回到 `running`、`startedAt` 是否更新 |
| DeletePipelineRun | DescribePipelineRun | 返回 404 `pipelineRunNotFound` 即已删除 |

## 来源

- 百度智能云公开接口页：
  - [创建模板](https://cloud.baidu.com/doc/AIHC/s/Pmtmec2jy)
  - [查询模板](https://cloud.baidu.com/doc/AIHC/s/Tmtme5dq1)
  - [更新模板](https://cloud.baidu.com/doc/AIHC/s/qmtmkm1j1)
  - [运行模板](https://cloud.baidu.com/doc/AIHC/s/Bmtmkry0d)
  - [运行列表](https://cloud.baidu.com/doc/AIHC/s/Pmtme8abk)
  - [停止运行](https://cloud.baidu.com/doc/AIHC/s/gmtmkqt30)
  - [重试运行](https://cloud.baidu.com/doc/AIHC/s/Kmtmksxwc)
  - [删除运行](https://cloud.baidu.com/doc/AIHC/s/8mtmkp5b7)
  - [公共请求头和错误返回](https://cloud.baidu.com/doc/AIHC/s/Amaz0pqhn)
