# 工作流接口契约

## 0. 官方 API 文档

本手册覆盖的 11 个接口：[DescribePipelines](https://cloud.baidu.com/doc/AIHC/s/1mtmdsxbe)、[DescribePipeline](https://cloud.baidu.com/doc/AIHC/s/Tmtme5dq1)、[CreatePipeline](https://cloud.baidu.com/doc/AIHC/s/Pmtmec2jy)、[UpdatePipeline](https://cloud.baidu.com/doc/AIHC/s/qmtmkm1j1)、[DescribePipelineRuns](https://cloud.baidu.com/doc/AIHC/s/Pmtme8abk)、[DescribePipelineRun](https://cloud.baidu.com/doc/AIHC/s/Zmtmeb45p)、[DescribePipelineRunNodes](https://cloud.baidu.com/doc/AIHC/s/Dmtme6oar)、[CreatePipelineRun](https://cloud.baidu.com/doc/AIHC/s/Bmtmkry0d)、[StopPipelineRun](https://cloud.baidu.com/doc/AIHC/s/gmtmkqt30)、[RetryPipelineRun](https://cloud.baidu.com/doc/AIHC/s/Kmtmksxwc)、[DeletePipelineRun](https://cloud.baidu.com/doc/AIHC/s/8mtmkp5b7)。公开 API 另有 [DeletePipeline](https://cloud.baidu.com/doc/AIHC/s/Bmtmkncn7)（删除模板）、[DescribePipelineRunNodePods](https://cloud.baidu.com/doc/AIHC/s/1mxilpp3p)（节点 Pod 列表）、[DescribePipelineRunNodePodLogs](https://cloud.baidu.com/doc/AIHC/s/fmxilyvju)（节点 Pod 日志），本手册与随附脚本未收录。字段和取值以官方文档为准。

## 1. 入口、协议与鉴权

- **入口**：`aihc.<地域>.baidubce.com` 根路径 `/?action=<Action>`（北京为 `aihc.bj.baidubce.com`），Action 在 query 中，**无资源路径**。随附脚本默认北京，其他地域加 `--region <地域>`；签名里的 `host` 要与实际入口一致。
- **方法**：`Describe*` 用 GET；`Create*`、`Update*`、`Stop*`、`Retry*`、`Delete*`（含更新模板、删除运行）全部用 POST，不用 PUT/DELETE。
- **请求头**：
  - `Version: v2`
  - `x-bce-date: <UTC 时间，如 2026-01-01T00:00:00Z>`
  - `Authorization: bce-auth-v1/<AK>/<时间>/<有效期>/host;x-bce-date/<签名>`
  - 有请求体时加 `Content-Type: application/json`
- **凭据**：仅通过环境变量 `AIHC_AK`、`AIHC_SK` 成对注入（密钥管理器或不回显 `read`），不写进代码、历史、日志或 manifest。SK 只在本地参与签名。

### 工作流接口协议

- **现状**：11 个接口均支持签名调用；协议以[官方 API 文档](https://cloud.baidu.com/doc/AIHC/s/1mtmdsxbe)为准：建议优先使用 HTTPS；HTTPS 返回 `404 ResourceNotFound` 时，经用户确认后可改用 HTTP，不自动切换。切勿断言“北京只开放 HTTP”或“不支持 HTTPS”。
- **改用 HTTP 时**：随附脚本默认 HTTPS 且不自动降级，走 HTTP 时每条命令（含预览与 `--confirm`）须同时带 `--scheme http --allow-plaintext-http`。
  - 只给 `--scheme http`：本地报错退出码 1，请求不发出。
  - 只给 `--allow-plaintext-http`：不报错，仍按 HTTPS 发出。
- **用户要求 HTTPS**：脚本不带协议参数，先发一条只读探针；返回 200 后整次操作统一用 HTTPS；返回 `404 ResourceNotFound` 时告知“HTTPS 入口此刻不可用”，由用户决定，**不得自动改用 HTTP**。同一次写操作不混用协议。
- **首次 HTTP 明文告知**（必须写出）：明文 HTTP 传输；SK 本地签名不发送；随附脚本将 HTTP 签名有效期设为 60 秒（此为脚本实现选择，非服务端强制限制）；请求体与响应在链路上可见，manifest 不放密钥。
- **其他地域**：随附脚本加 `--region <地域>` 请求 `aihc.<地域>.baidubce.com`，默认 HTTPS。先用 `DescribePipelines --region <地域> --page-number 1 --page-size 1` 确认入口可用，各地域验证范围见[地域](../SKILL.md#地域)。需要 HTTP 时获授权后显式切换。

## 2. `bce-auth-v1` 签名步骤

1. `timestamp` 取 UTC `YYYY-MM-DDTHH:MM:SSZ`（同 `x-bce-date`）。
2. `prefix = bce-auth-v1/<AK>/<timestamp>/<有效秒数>`；`signingKey = hex(HMAC-SHA256(SK, prefix))`（取十六进制串字节）。
3. 规范化 query：含 `action` 在内的全部 query 键值做百分号编码（`safe=""`），按字典序以 `&` 拼接。
4. 规范化请求：`METHOD\n/\n<规范化query>\nhost:aihc.bj.baidubce.com\nx-bce-date:<编码后timestamp>`。
5. `signature = hex(HMAC-SHA256(signingKey, 规范化请求))`；`Authorization = <prefix>/host;x-bce-date/<signature>`。

## 3. 只读探针与错误码对照

只读探针：`GET /?action=DescribePipelines&pageNumber=1&pageSize=1`，返回 200 且含 `items`/`total`/`pageNumber`/`pageSize` 回显即入口与鉴权可用；`items: []` 也是成功。

| 状态与错误码 | 场景 | 含义与处理 |
|---|---|---|
| 404 `ResourceNotFound`（HTTPS） | 任意 | HTTPS 入口此刻未开放，或自构请求拼错 Action（随附脚本会先报退出码 2）。不代表对象不存在或鉴权失败；经用户确认后可改用 HTTP 重发，不自动切换 |
| 404 `ResourceNotFound`（HTTP） | 任意 | Action 拼错或路由不对，核对拼写与根路径，不再换协议 |
| 400 `InvalidParameter` | 已知 Action | 缺必填参数，按接口表补齐 |
| 403 `AccessDenied` | CreatePipelineRun | 常见于模板未绑定 `resourcePoolId`，先 `UpdatePipeline` 绑定后再触发 |
| 404 `pipelineNotFound` | DescribePipeline / DescribePipelineRuns / UpdatePipeline | 模板 ID 不存在，核对 `pipelineId` |
| 500 `InternalError` | CreatePipelineRun | 不存在的 `pipelineId` 也会回此码；先 `DescribePipeline` 核对，勿盲目重试 |
| 404 `pipelineRunNotFound` | DescribePipelineRun / RetryPipelineRun / DeletePipelineRun | runId 不存在或已删除（删除回查预期结果） |
| 500 `InternalError` | DescribePipelineRunNodes / StopPipelineRun | 不存在的 runId 也会回此码；先 `DescribePipelineRun` 核对，不可用作删除证据 |
| 400 `InvalidRunStatus` | RetryPipelineRun | 对 `retryable=false`（如 `succeeded`）执行了 `mode=breakpoint`，改用 `mode=full` |
| 429 / 超时 / 其他 5xx | 任意 | 瞬时故障：只读退避重试；写操作结果未知，禁止原样重发 `--confirm`，先只读核实 |

诊断结论需写明：协议、Action、HTTP 状态码与错误码、requestId、是否走 `/?action=` 根路径。

## 4. 11 个 Action 与参数位置

本手册不含删除模板；公开 API 有 [DeletePipeline](https://cloud.baidu.com/doc/AIHC/s/Bmtmkncn7)，随附脚本未收录。

| Action | 方法 | Query（action 外） | JSON body | 回读校验 |
|---|---|---|---|---|
| DescribePipelines | GET | `pageNumber`、`pageSize`、`keyword`、`pipelineId`、`name`、`pipelineType`、`resourcePoolId`（全可选） | 无 | 分页回显；`resourcePoolId` 精确，`keyword`/`name`/`pipelineId` 模糊 |
| DescribePipeline | GET | `pipelineId` 必填 | 无 | 核对 `pipelineId`、字段与 `manifest` |
| DescribePipelineRuns | GET | `pipelineId` 必填；`status`、`startTime`、`endTime`、`pageNumber`、`pageSize` 可选 | 无 | 核对 `pipelineId`；按 `createdAt` 倒序属实测观察 |
| DescribePipelineRun | GET | `runId` 必填 | 无 | `runId`、`pipelineId`、`status` |
| DescribePipelineRunNodes | GET | `runId` 必填 | 无 | `runId` 与 `nodes` 数组（空数组合法） |
| CreatePipeline | POST | 无 | `name`、`manifest` 必填；建议同传 `resourcePoolId`、`pipelineType`、`description` 等 | 响应仅返 `pipelineId`/`status`，须回读 `DescribePipeline` + 原文 `manifest` |
| UpdatePipeline | POST | `pipelineId` 必填 | 待改模板字段至少一项 | 回读 `DescribePipeline` 确认生效 |
| CreatePipelineRun | POST | 无 | `pipelineId` 必填；`isCronRunOnce` 可选布尔 | 响应不含 `pipelineId`，须回读 `DescribePipelineRun` |
| StopPipelineRun | POST | `runId` 必填 | `terminate` 可选布尔、`message` 可选 | 异步生效，轮询至 `status=terminated` |
| RetryPipelineRun | POST | `runId` 必填 | `mode` 可选（`full` 默认 / `breakpoint`） | `full` 返新 runId，`breakpoint` 返原 runId |
| DeletePipelineRun | POST | `runId` 必填 | 无 | `DescribePipelineRun` 返 404 且列表不存在 |

模板字段：`name`（1～255 字符）、`description`、`manifest`、`pipelineType`（`normal`/`cron`）、`cronExpression`（五段，仅 cron 给）、`disabled`（字符串 `"true"` 暂停 / `"false"` 启用，非布尔）、`resourcePoolId`、`concurrencyPolicy`（`Allow`/`Forbid`/`Replace`）。`isCronRunOnce` 语义未实测，需单次执行时建 `normal` 模板手动触发属保守推荐做法。

## 5. manifest 编码与回读差异

- **manifest 编码**：请求中的 `manifest` 必须是 **YAML 原文**（发 Base64 虽返 200 但会被二次编码，模板不可用）；响应中的 `manifest`、`originalManifest` 是 **Base64**，解码一次即原文。
- **模板级 vs 运行级回读**：`DescribePipeline` 的 `manifest` 解码一次与提交 YAML 逐字一致；`DescribePipelineRun` 的 `manifest` 会由服务端重新序列化并注入 `CceClusterID`、`ResourcePoolID`、`AccountID`，不能逐字相等比对（查提交快照看 `originalManifest`），对外引用前须脱敏这些 ID。
- **脚本格式参数**：`workflow_api.py` 默认 `--manifest-input-format base64`（本地解码后再发，传 YAML 会安全报错退出码 1）；传 YAML 原文时加 `--manifest-input-format yaml`（先确认文件不是 Base64）。
- 其他字段：`inputParameters` 与节点 `inputs`/`outputs` 是 JSON 字符串，非空时解析一次；`failureEvents` 为自由文本。

## 6. 状态、停止、重试与删除语义

- **运行 `status`**：`pending`、`running` 非终态；`succeeded`、`failed`、`error`、`terminated` 为终态；`unknown` 或未识别值**不判为终态**，保留原值并继续观察或如实报告。`argoPhase` 会滞后，以 `status` 为准。运行详情实测不返 `pipelineName`、`message`。
- **模板级 `status`（实测观察）**：`init` 表示从未运行过；`running` 表示运行过（即使运行删光 `total=0` 仍是 `running`）。查当前是否在跑须用完整 `pipelineId` 调 `DescribePipelineRuns` 看各条运行状态。新建 `normal` 模板绑定 `resourcePoolId` 后回读 `disabled="true"`、`status="init"` 属正常，可直接手动触发运行。
- **节点 `status`**：除常见值外还会出现 `job-submitting`（`jobId` 为空）、`scheduled`（出现 `jobId`）、`CreateFailed`、`manualtermination`，一律保留原值，不映射为 `failed`，并将失败节点与下游 `omitted`/`skipped` 区分。
- **`retryable` 与重试**：`succeeded` 为 `false`、`terminated`/`failed` 为 `true`、运行中为 `false`。`retryable` 只约束 `mode=breakpoint`（返回原 runId，`createdAt` 不变、`startedAt` 更新，重跑节点换新 nodeId/jobId）；`mode=full` 不受 `retryable` 限制（对 `succeeded` 也可用，返回新 runId，原记录保留）。
- **停止**：`StopPipelineRun` 异步生效，以轮询 `status=terminated` 为准（节点为 `manualtermination`、`retryable=true`、`failureEvents` 为空）；生效前若自然结束，结论写“已调用停止，生效未取得证据”。
- **删除**：不要求运行已结束，但删除后底层作业是否终止未验证；确保停机应先 `StopPipelineRun` 至 `terminated` 再删。删除证据须用 `DescribePipelineRun` 返 404 且运行列表不含该记录。

## 7. 随附脚本与官方模板

- **`scripts/workflow_api.py`**：覆盖 11 个 Action。写操作先不带 `--confirm` 预览（退出码 2，不读凭据不联网），打开 body 核对取值并经用户逐项明确同意后，用完全相同参数加 `--confirm <fingerprint>` 只执行一次。输出仅投影标量与 `hasFailureEvents`，不含 `manifest`/`failureEvents` 原文。
  - **退出码**：`0` 成功；`2` 预览（含 `"preview": true`）或 argparse 参数错误；`1①` 本地校验/JSON 语法或非 UTF-8 编码错误（`ValueError` 原文，请求未发）；`1②` 服务端非 2xx（`HTTP <码> code=<码> requestId=<ID>`）；`1③` 文件或传输错误（传输超时/中断时写结果未知）；`1④` 服务端已返 2xx 但响应校验失败或 `body.code` 非成功码（stderr 仍可能带 `HTTP 200 code=...`，**写操作可能已生效，严禁重发 `--confirm`**，先只读核实）。
- **`scripts/describe_raw.py`**：只读原文查询，支持 5 个 `Describe*`。全部参数：`action`、`--param KEY=VALUE`（可重复）、`--region`（默认 `bj`）、`--scheme`、`--allow-plaintext-http`、`--decode`（解码 Base64 与 JSON，二次编码提示写入 `_decodeNotes`）。**仅写 stdout、无 `--output` 参数**（落盘用 `> file.json`）；输出为原始响应，**无 `scheme` 字段**，须凭命令行核对协议。
- **模板资产**：最小连通模板 `templates/pipeline-cpu-smoke.yaml`；官方模板速查 `references/official-templates.md` 与 3 份脱敏官方模板 `templates/official-p1-visual-clean.yaml`、`templates/official-p5-unify-merge.yaml`、`templates/official-p6-cpu-gpu-split.yaml`（均含 `autoCreatePVC: true`，清理后 PVC 残留未验证，使用前告知用户）。

## 8. 写前确认与未知结果核实

每次写操作前须做同协议只读预查，并向用户逐项展示目标与关键字段（含 `UpdatePipeline` 修复模板时），获明确同意后再执行。写入结果未知时不得原样重发 `--confirm`，先只读核实：`CreatePipeline` 按 `name` 翻页精确比对；`UpdatePipeline` 查 `DescribePipeline`；`CreatePipelineRun` / `full` 重试查 `DescribePipelineRuns` 第一页；`StopPipelineRun` / `breakpoint` 重试 / `DeletePipelineRun` 查 `DescribePipelineRun`。
