# 工作流失败排查与重试

## 先定位失败节点

确认地域、`pipelineId` 和完整 `runId`。沿用[工作流接口指南](../SKILL.md)步骤 1 的协议和凭据设置，先只读查询：

```bash
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRun --region "$REGION" --run-id "$RUN_ID"
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRunNodes --region "$REGION" --run-id "$RUN_ID"
```

核对运行所属模板和 `status`。未到明确终态只观察，不重试；`terminated` 不等于业务失败。沿依赖关系找最先失败的节点，别把下游 `omitted` 当成根因。详情摘要的 `hasFailureEvents` 只是布尔值；需要原文时，按步骤 3 的脱敏要求读取 `failureEvents`：

```bash
python3 <skill目录>/scripts/describe_raw.py DescribePipelineRun --region "$REGION" --param "runId=$RUN_ID" --decode
```

| 看到的证据 | 判断与处理 |
| --- | --- |
| Pod 被拒绝或驱逐，事件明确指向 `DiskPressure` 或临时存储 `ephemeral-storage` 不足 | 记录为节点存储压力导致的驱逐。区分作业未启动和中途失败，核对已完成节点及部分输出；不能据此判定业务代码有错。 |
| `CreateFailed` 且事件写明 `Resource template mismatch` | 核对角色规格与队列模板，原样重试无效。 |
| 日志明确报告输入、程序或权限错误，或质检报告阻断下游 | 先解决对应问题，不绕过质检。在线任务状态由 `online-operators` 核对，表登记结果由 `lake-catalog` 核对。 |
| 只有失败状态、事件为空或证据相互矛盾 | 记录「原因未定」和缺失证据。按 [作业详情与 Pod 日志](../../pipeline-decompose/references/rayjob-acceptance.md)补查，不猜测、不自动重试。 |

## 决定是否重试

1. 保留原始失败记录、`nodeId`、`jobId` 和输出路径。按[管线产物保护规则](../../pipeline-decompose/references/devbox-to-workflow.md#重跑前保护已有产物)排除活动写入和覆盖风险；外部任务或元数据写入结果不明时先回读。
2. 仅在故障已排除或有证据表明是短暂故障时提议重试。可复用已完成节点且失败节点可安全重入时考虑断点重试；需要全量重跑时先核对输出路径。`retryable` 只表示断点重试资格，不保证写入安全。
3. 按[工作流接口指南](../SKILL.md)步骤 4 核对模式、预览、逐项确认、执行一次并回读。相同故障再次出现就停下排查；请求结果不明时禁止重发。记录本次 `runId` 和重跑节点的新标识，成功后按[产物判据](../../pipeline-decompose/references/devbox-to-workflow.md#用实际产物判断样本是否通过)验收。
