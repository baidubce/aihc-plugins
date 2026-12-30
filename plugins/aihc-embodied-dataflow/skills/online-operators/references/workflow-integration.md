# 把在线算子接入工作流

在线算子的模型和推理不在工作流容器内运行。工作流用 CPU 节点调用 REST API，提交成功后只轮询任务、下载结果，再把结果交给下游 RayJob 步骤。不要把在线算子节点写成 GPU 步骤；它只是在消费一个外部处理服务。

## 节点接法

1. 准备同地域的输入 BOS 和项目可写的输出 BOS 或 PFS 挂载。`run_id` 必须进入共享输出目录，不能覆盖历史结果。
2. 将 `online-operators/scripts/online_operator.py` 与请求 JSON 放入作业实际可读的位置，例如共享 BOS/PFS 挂载，不能依赖开发机上的临时文件。
3. 用工作流节点执行下面命令。该命令不提交 Ray 任务，节点只配 Head CPU，不申请 GPU；如果同节点还要运行 Ray/Ray Data，则必须配置至少 1 个 Worker。

```bash
python3 /opt/aihc/online_operator.py \
  --region "$REGION" \
  --request /opt/aihc/requests/semantic.json \
  --state-file /mnt/shared/run/${RUN_ID}/online/semantic/state.json \
  --result-file /mnt/shared/run/${RUN_ID}/online/semantic/result.json
```

具身数据质检把结果保存为 `report.json`，并按结论阻断下游：

```bash
python3 /opt/aihc/online_operator.py \
  --region "$REGION" \
  --request /opt/aihc/requests/inspection.json \
  --state-file /mnt/shared/run/${RUN_ID}/online/inspection/state.json \
  --result-file /mnt/shared/run/${RUN_ID}/online/inspection/report.json \
  --inspection-gate pass
```

- `--inspection-gate pass`（默认）仅在 `summary.complete=true` 且 `summary.conclusion=pass` 时返回 0；`warn` 需显式改为 `--inspection-gate warn`；`fail`、`error` 或不完整始终返回非 0。下游节点通过 `dependencies` 依赖这个节点，不需要额外 shell 包裹，也不要用 `|| true` 吞掉阻断。
- 每个运行的 `state-file` 必须独立，不能把多个 run 的 token 写进同一个文件。同一 `run_id` 重试时复用对应状态文件：没有 `taskId` 时沿用原 `clientToken`；已有 `taskId` 时只轮询或下载，不重复提交。
- 结果文件写入共享持久化路径后，下游 Ray 步骤按路径读取。下游不要复用提交节点的环境变量、内存或本地临时目录。

## 凭据与 IAM

- `AIHC_OPERATOR_API_KEY` 是在线算子 API Key，不是工作流 OpenAPI 的 AK/SK。两种凭据不能互相替代。
- Key 需要「百舸 > 在线算子 > 开发权限」以提交和查询任务；缺少配额或服务未开通时，在线服务会返回相应错误。
- 节点运行时必须通过平台已确认的 Secret 或环境变量注入方式提供 `AIHC_OPERATOR_API_KEY`。不要在 `envs` 里写明文 `value`，不要写进请求 JSON、状态文件、结果、镜像层、日志或命令行历史。若当前集群/队列没有验证过 Secret 注入方式，保留为开发机验证，不要把未验证的 secretRef 语法当成可用配置。
- 在线服务读取 BOS 输入和写入 `data.output.destination` 使用自己的服务角色权限；工作流节点的 AK/SK 权限不能替代该授权。

## 下游读取约定

### 具身语义标注

`--result-file` 写入**完整成功响应**（顶层含 `taskId`、`taskStatus`、`result`、`usage`）。下游按以下字段读取：

| 字段 | 用法 |
| --- | --- |
| `result.overallDescription` | 全片中文概述 |
| `result.segments[]` | 原子动作列表，含 `start`、`end`（秒，相对视频起点）、`actions`、`objects`、`description` |
| `result.subtasks[]` | 层级模板的子任务，`segment_ids` 是 `result.segments` 的零基下标 |
| `result.videoDuration` | 视频时长（秒） |
| `usage.processedDurationHours` | 计费时长（小时） |

### 手部姿态估计

`--result-file` 写入在线服务返回的 `result.json` 文件。已核对的顶层字段包括 `schemaVersion`、`taskId`、`taskTemplate`、`mediaType`、`views`、`sampling`、`skeleton`、`coordinateSystems`、`tracks`、`warnings`、`frames`。`frames[]` 包含 `frameIndex`、`sourceFrameIndex`、`time`、`timestampNs`、`hands`；下游按 `sourceFrameIndex` 或 `time` 对齐源视频，并在使用前检查每只手和每个关键点对象的 `valid` 与 `reason`，不能把 `null` 三维点当成有效标注。单目或双目未提供对应标定/IMU 时，世界坐标字段可能不可用。

### 具身数据质检

`--result-file` 写入在线服务返回的 `report.json` 文件。报告顶层包含 `conclusion`、`complete`、`streamCount`、`passedStreamCount`、`warnedStreamCount`、`failedStreamCount`、`errorCheckCount`、`checkStats`、`streams` 等字段；`streams[]` 按 `name` 关联输入流，`checks[]` 给出 `checkId`、`status`、`reason` 和异常片段。查询响应中的 `result.summary` 与报告摘要对应，放行判断以查询响应为准，但完整问题定位读取 `report.json`。

## 失败处理

- `HTTP 429` 或 `5xx` 由脚本在本地有界重试；`HTTP 400/401/403/404` 不自动重试，按错误码修正权限、输入、模板或配额。
- `Failed`、`Timeout` 会保留任务 ID、请求 ID 和状态文件；确认原因后再决定是否新建任务。不要用随机 token 重试同一业务提交。
- 平台托管结果链接在任务成功后保留 7 天，工作流必须在任务成功后下载；`data.output.destination` 写入自有 BOS 的路径也需要在模板中显式配置并确认服务角色可写。
- 质检阻断时保留 `report.json` 和查询摘要，按 `checks[]` 定位异常，不重提任务来绕过质检。
- 若工作流节点失败，带上地域、`pipelineId`、完整 `runId`、节点名、已有的 `taskId` 和结果路径，按 `workflow-openapi` 的[运行排查步骤](../../workflow-openapi/references/run-failures.md)核对。工作流失败不代表在线任务失败。
