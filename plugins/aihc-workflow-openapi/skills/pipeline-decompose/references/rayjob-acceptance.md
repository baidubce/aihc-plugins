# 从工作流运行核验 RayJob 与 Pod 日志

用于工作流小样本验收，或只读排查已有运行。工作流的每个节点对应一个分布式训练任务，所以排查节点问题时可以直接查训练任务。工作流节点状态、底层作业状态、Pod 日志和业务产物是四类证据，不能互相替代。接口契约见百舸公开 API 的 [查询训练任务详情](https://cloud.baidu.com/doc/AIHC/s/Kmayvejf0) 和 [查询训练任务日志](https://cloud.baidu.com/doc/AIHC/s/Hmayvkw26)，字段结构见其[数据结构](https://cloud.baidu.com/doc/AIHC/s/Imb0gupts)；请求使用本插件的 `aihc_api.py`，不需要额外安装命令行工具。

## 1. 从运行记录定位作业

用同插件 [workflow-openapi](../../workflow-openapi/SKILL.md) 的 `DescribePipelineRunNodes` 查询完整 `runId`（如只有短前缀，先从运行列表核对完整 ID）。以下命令使用 HTTPS，工作流节点、Pod 和日志都查同一地域。

```bash
REGION=su  # 替换为运行所在地域
python3 '<同插件 workflow-openapi 目录>/scripts/workflow_api.py' DescribePipelineRunNodes \
  --run-id '<完整 runId>' --region "$REGION"
```

逐个记录 `nodeId`、节点名、`status`、`jobType`、`jobId`、`queueId`、`resourcePoolId`，只把确认使用训练作业接口的节点交给后续步骤。

- 没有 `jobId` 时，先看节点状态和 `DescribePipelineRun` 原始响应里的 `failureEvents`；例如 `job-submitting` 还未关联作业，`CreateFailed` 可能没有 Pod 可查。不要用节点名、`runId` 或模板名替代 `jobId`。
- 请求走作业所属地域的 HTTPS，不套用北京工作流接口的 HTTP 选项。训练查询虽然用 `POST`，但只读取数据。两接口都在 Query 传 `resourcePoolId` 和大小写敏感的 `queueID`，不要把工作流返回的 `queueId` 当成请求参数名，也不要假定节点中的池 ID 可原样传入。

| 作业所属资源池 | `resourcePoolId` | `queueID` |
| --- | --- | --- |
| 全托管 | `aihc-serverless` | 作业所属队列 ID |
| 自运维 | 实际资源池 ID | 作业所属队列名；如果只有 ID，先查队列元数据 |

### 只需要 Pod 列表和日志时：按节点直接查

工作流公开 API 提供按节点查 Pod 和日志的接口，不需要换算资源池和队列参数：[DescribePipelineRunNodePods](https://cloud.baidu.com/doc/AIHC/s/1mxilpp3p)（`GET`，Query 传 `runId`、`nodeName`，`nodeName` 取节点列表的 `name`）返回 `jobId`、`pods`、`historyPods`；[DescribePipelineRunNodePodLogs](https://cloud.baidu.com/doc/AIHC/s/fmxilyvju)（`POST`，Query 传 `runId`，body 传 `nodeName`、`podName`，可选 `keywords`、`startTime`/`endTime`（秒）、`maxLines`（1～1000）、`marker`）返回 `logs` 和 `nextMarker`。随附 `workflow_api.py` 不含这两个 Action，用 `aihc_api.py` 走 HTTPS 调用：

```bash
API='<同插件 aihc-devbox 目录>/scripts/aihc_api.py'
python3 "$API" call DescribePipelineRunNodePods --region "$REGION" --method GET \
  --param 'runId=<完整 runId>' --param 'nodeName=<节点 name>'
python3 "$API" call DescribePipelineRunNodePodLogs --region "$REGION" --method POST --param 'runId=<完整 runId>' \
  --body '{"nodeName":"<节点 name>","podName":"<Pod name>","maxLines":100}'
```

分页、空日志和敏感信息的判读同第 3 节。需要核对作业的镜像、PFS 配置和 `command` 时，仍按第 2 节查 `DescribeJob`。

## 2. 回读 `DescribeJob` 并定位 Pod

`POST /?action=DescribeJob`，JSON body 必传 `jobId`；`needDetail: true` 请求当前和历史 Pod 列表。下面的 `API` 指已安装的同插件 `aihc-devbox/scripts/aihc_api.py`，`REGION`、`POOL`、`QUEUE` 用上述已核对的值。客户端沿用 [aihc-devbox 凭证约定](../../aihc-devbox/SKILL.md#前置条件与凭证)，自动签名并为这两个 Action 设置 `X-API-Version: v2`。

```bash
API='<同插件 aihc-devbox 目录>/scripts/aihc_api.py'
REGION='<作业地域>'
POOL='<训练接口使用的池参数>'
QUEUE='<训练接口使用的队列参数>'
RUN_EVIDENCE=$(mktemp -d)  # 本机私有临时目录；不要建在仓库或共享盘

(umask 077; python3 "$API" call DescribeJob --region "$REGION" --method POST \
  --param "resourcePoolId=$POOL" --param "queueID=$QUEUE" \
  --body '{"jobId":"<节点返回的 jobId>","needDetail":true}' > "$RUN_EVIDENCE/job.json")
```

核对退出码、`http`、`error`、`requestId` 和返回的 `jobId`，出错先停在当前节点。CLI 的 `body` 是接口响应；作业字段可能在 `body.job` 下，也可能直接在 `body` 下，以实际响应为准。按作业回读：

- 核对实际 `status`、`command`、`jobSpec` 中 Head/Worker 对应镜像，以及 `dataSources` 的 PFS 实例、源目录、容器挂载点与读写方式（只记录响应确实返回的字段）。详情只能证明挂载配置，实际可读性用[挂载与样本摘要核验](resource-discovery.md#验证是同一个挂载而不是同名目录)。
- 从 `pods` 和 `historyPods` 收集实际 Pod `name` 与角色（例如 `replicaType`），结合运行时段区分本轮和历史尝试。没有 Pod 列表时标为未取证，不从作业名拼出 Pod 名。只核对一个 Worker 时不要写成已覆盖全部副本。

## 3. 按 Pod 查询 `DescribeJobLogs`

`POST /?action=DescribeJobLogs`，沿用同一作业的池和队列；JSON body 传 `jobId` 与实际 `podName`。先选执行目标算子的 Worker（排查入口问题时也查 Head），用小行数或关键词读一页：

```bash
(umask 077; python3 "$API" call DescribeJobLogs --region "$REGION" --method POST \
  --param "resourcePoolId=$POOL" --param "queueID=$QUEUE" \
  --body '{"jobId":"<同一 jobId>","podName":"<实际 Worker Pod name>","maxLines":"100"}' \
  > "$RUN_EVIDENCE/pod-page1.json")
```

- 对照响应 `jobId`、`podName` 和 `logs`。可用 `keywords`（字符串）或 `startTime`/`endTime`（字符串形式的 Unix 时间戳，按当前接口确认单位）限定范围。首查不传 `marker`；确需下一页时保持作业、Pod 与筛选条件不变，把返回的 `nextMarker` 作为下次 body 的 `marker`，用新文件保存。`nextMarker` 为空表示该查询已取完；游标重复、达到预算或查询出错时停止并标注部分覆盖。
- 日志返回 404、空列表或超出保留期都不证明作业不存在、已停止或从未运行。先核对同地域、资源池、队列、`needDetail` 返回的 Pod 和目标时段；服务端要求额外字段时按该地域的接口契约及实际 Pod 元数据处理，不猜测值。工作流进入终态也不能代替作业已停止写入的证据。
- 全运行验收逐节点汇总作业状态、镜像、PFS 配置、已查/未查 Pod、日志证据和实际产物。`failureEvents` 不是容器日志；loss 等训练指标不在这些接口里，要看训练程序自己的日志或产物。原始响应可能含镜像凭据、环境变量、签名 URL 或敏感业务日志；客户端对部分标识的打码不等于脱敏。只在本机私有目录保存必要原文，对外只给脱敏摘要，不将原文放进交付物或 Git。

## 4. 日志看不出原因时：事件与资源监控

工作流的每个节点就是一个分布式训练任务。日志为空、Pod 起不来、卡在调度或疑似资源不足时，沿用同一作业的 `resourcePoolId` 和 `queueID`，再查下面的只读接口。都是 `POST`，body 必传 `jobId`；`aihc_api.py` 会自动加 `X-API-Version: v2`，缺这个头时网关返回 HTML 404，不代表作业不存在。

| 接口 | 额外 body 参数 | 返回与用途 |
| --- | --- | --- |
| [DescribeJobEvents](https://cloud.baidu.com/doc/AIHC/s/fmayvjaeq) | 可选 `startTime`/`endTime`（Unix 时间戳） | `events[]`（`type`、`reason`、`message`、`count`、`firstTimestamp`、`lastTimestamp`）：作业级调度、创建、终止等事件 |
| [DescribePodEvents](https://cloud.baidu.com/doc/AIHC/s/mmayvm8tb) | `podName`；可选 `startTime`/`endTime` | 单个 Pod 的拉镜像、挂载、OOM、驱逐等事件，`podName` 取第 2 节的 Pod 列表 |
| [DescribeJobNodes](https://cloud.baidu.com/doc/AIHC/s/2mayvq994) | 无 | `nodes[]`：作业所在的 K8s 节点；作业结束后可能为空 |
| [DescribeJobMetrics](https://cloud.baidu.com/doc/AIHC/s/4mayvot8u) | `metricType`（如 `GpuUsage`、`GpuMemoryUsage`、`CpuUsage`、`MemoryUsage`）；`startTime`/`endTime`（字符串形式的 Unix 秒）、`timeStep`（秒，如 `"15"`） | `metrics[]`：按 Pod 的使用率曲线，值是相对该 Pod 申请量的百分比。已结束的作业不带 `timeStep` 时返回空；整份运行的调优报告用 [`tune_resources.py`](performance-tuning.md#跑通后按观测调整) |

```bash
(umask 077; python3 "$API" call DescribePodEvents --region "$REGION" --method POST \
  --param "resourcePoolId=$POOL" --param "queueID=$QUEUE" \
  --body '{"jobId":"<同一 jobId>","podName":"<实际 Pod name>"}' > "$RUN_EVIDENCE/pod-events.json")
```

- 已删除运行记录对应的作业，这些接口返回 `404 JobNotFound`；需要保留排查证据时，先查再删运行记录。
- 事件和监控只说明平台侧发生了什么，不能替代产物验收。`Warning` 事件写进验收记录，正常事件不必逐条摘录。
- 作业级的写操作（[StopJob](https://cloud.baidu.com/doc/AIHC/s/0mayvnkik)、[DeleteJob](https://cloud.baidu.com/doc/AIHC/s/rmayvfzxj)、[ModifyJob](https://cloud.baidu.com/doc/AIHC/s/Smayvhq0w)）不要绕过工作流直接用在工作流节点的作业上：停止运行用 `StopPipelineRun`，避免工作流状态和作业状态不一致。确需直接操作作业时，先单独征得用户同意。
