---
name: online-operators
description: 在 AIHC 工作流中编排具身数据质检、手部姿态估计和具身语义标注在线算子，提交异步任务并将结果接入下游步骤
---

# AIHC 在线算子与工作流编排

## 适用场景

当工作流需要处理第一视角操作视频、手部三维姿态、动作语义或具身数据质量时使用本 skill：

- **具身数据质检**：检查视频质量、手部活动、IMU 质量和跨流时序。
- **手部姿态估计**：输出左右手检测框、21 个关键点、相机坐标；双目任务还可输出深度和世界坐标。
- **具身语义标注**：输出整段中文概述、动作片段起止时间、动作标签、交互物品和描述。
- **在线算子后处理**：把 JSON 结果落到工作流共享的可写 BOS/PFS 交接路径，供 Daft、Ray 或导出步骤消费。

在线算子不是工作流内的 RayJob。工作流节点只负责向在线算子提交异步任务、轮询状态和保存结果；算子计算由 AIHC 在线服务完成。

## 能力选择

| 目标 | `operatorId` | 模板 | 主要输出 |
| --- | --- | --- | --- |
| 手部姿态 | `aihc_handpose_estimation` | `mono_video@v1`、`stereo_video@v1`、`stereo_world_video@v1` | `result.json`，逐帧手部关键点 |
| 具身语义 | `aihc_embodied_caption` | `embodied_action_captioning_atomic@v1`、`embodied_action_captioning_hierarchical@v1`、`embodied_action_captioning_hierarchical_precision@v1` | `overallDescription`、`segments`、`subtasks` |
| 具身质检 | `aihc_embodied_data_inspection` | `data_inspect@v1` | `summary` 和 `report.json` |

选择模板后，以四篇算子 API 文档中的请求体为准，不自行改字段层级。随附脚本不会替用户补齐相机内参、双目外参、IMU 或质检 checks。

## 前置条件

1. 工作流地域、输入 BOS 桶和输出 BOS 桶必须一致；在线算子读取输入和写入 `data.output.destination` 需要对应的服务角色权限。
2. 在线算子服务已开通，目标算子有可用配额，且已确认模板单价。算子按成功处理时长计费，失败任务不计费；提交前先核对本次小样本和最低计费粒度。
3. 使用具有在线算子开发权限的 API Key。只通过运行时环境变量 `AIHC_OPERATOR_API_KEY` 注入，不能写入 YAML、代码、日志、BOS 或命令行历史。它与工作流使用的 AK/SK 是两套凭据。
4. `scripts/online_operator.py` 本身只需要 Python 3.10+ 标准库。在工作流中作为 RayJob 运行时，镜像还须包含 Ray，且 `PATH` 中要有可执行的 `wget`。见[预置镜像选型](../aihc-devbox/references/preset-images.md)。
5. 先在开发机用小样本逐步验证，再迁移为工作流节点；工作流创建、修改和触发仍遵守 `pipeline-decompose` 的用户确认门禁。

## 工作流接线

**先核对凭据注入条件**：请管理员确认目标队列能在节点运行时安全注入 `AIHC_OPERATOR_API_KEY`，且不会把明文写入模板或日志。无法确认或不支持时，只在开发机验证在线算子，不提交该工作流节点。

推荐使用一个 CPU `RayJob` 节点调用在线算子，避免为外部 API 请求申请 GPU：

```text
输入视频（同地域 BOS）
        │
        ▼
online-operator-step：POST /v1/tasks → poll taskId → 下载 artifact
        │
        ▼
共享可写 BOS/PFS：run_id/operator/result.json
        │
        ▼
下游质量门禁、切片、特征、导出或报告节点
```

- 节点命令使用 `--request` 读取 JSON 请求体；模板中只保留 `operatorId`、模板、输入 URI、输出目录等非敏感参数。
- `--client-token` 用稳定的 `run_id + step_name` 生成。网络超时后用相同 token 重试相同请求，避免重复创建计费任务；不要用随机 token 重试同一请求。
- 提交成功后只轮询返回的完整 `taskId`，不要再次 POST 视频。脚本会在 `Succeeded`、`Failed` 或 `Timeout` 停止。
- 使用 `--result-file` 把 `result.artifacts[0].url` 下载到共享挂载；平台托管链接成功后保留 7 天，必须在任务完成后及时落盘。若使用 `data.output.destination`，下游按自己的 BOS 权限读取结果。
- 后续步骤读取结果前检查 `taskStatus == Succeeded`；质检还必须检查 `result.summary.complete == true` 和 `result.summary.conclusion`，`warn` 不等于 `pass`，`fail` 不得静默放行。脚本默认按 pass 放行，可用 `--inspection-gate warn` 明确放宽；不完整报告始终阻断。
- 按 `run_id` 隔离输出前缀，不覆盖历史结果。失败后保留脱敏请求、状态文件和已有产物，先按[失败处理](references/workflow-integration.md#失败处理)核对在线任务，避免重复提交。
- 完整节点命令、共享目录、凭据注入和下游读取约定见[工作流接入参考](references/workflow-integration.md)。

## 调用示例

在工作流节点中：

```bash
python3 <online-operators skill目录>/scripts/online_operator.py \
  --region "$REGION" \
  --request /work/request.json \
  --state-file "/mnt/shared/${RUN_ID}/semantic/state.json" \
  --result-file "/mnt/shared/${RUN_ID}/semantic/result.json"
```

`request.json` 应来自算子详情页的 Submit 示例。具身语义最小结构如下，输入 URI 需由用户确认且服务角色可读：

```json
{
  "operatorId": "aihc_embodied_caption",
  "operatorVersion": "v1",
  "data": {
    "taskTemplate": "embodied_action_captioning_atomic@v1",
    "input": {
      "mediaType": "video",
      "uri": "bos://<同地域桶>/<输入视频>"
    }
  }
}
```

手部姿态和具身质检的请求体字段较多，分别按官方文档填写：手部姿态的双目/世界坐标必须提供与视频匹配的相机、外参、时间戳和 IMU；质检的多路流必须保证 `name` 唯一并正确声明独立文件或 MCAP `source/topic`。

## 结果判读

- 任务查询 HTTP 200 只表示查询成功，必须继续看 `taskStatus`。
- 常见提交问题：`Unauthorized` / `AccessDenied` 检查 API Key 权限；`OperatorNotActivated` 检查开通状态；`TooManyRequests` 等待未完成任务；`MediaRoleNotAuthorized` 检查在线服务访问 BOS 的角色；`MediaUnsupported` 检查编码、时长、大小和输入结构。
- 手部姿态：下载 `result.json` 后按 `frames[].sourceFrameIndex` 或 `frames[].time` 对齐源视频；`keypoints3dCamera.valid=false` 的点不能当作有效三维标注。
- 语义标注：`--result-file` 写入完整成功响应；读取 `result.overallDescription`、`result.segments` 和 `result.subtasks`。`segments[].start/end` 是相对视频起点的秒数，层级模板用 `subtasks[].segment_ids` 关联原子动作。
- 质检：查询响应读取 `result.summary`，按流查看 `checks[].status` 和 reason；保存的 `report.json` 顶层为核心结论和完整问题明细。`summary.complete=false`、`summaryTruncated=true` 或报告 URL 过期时不能当作完整通过。

## 随附文件

- `scripts/online_operator.py`：校验请求体、提交或恢复任务、轮询、流式下载结果、记录安全状态和质检门禁。只依赖 Python 标准库；需要 `AIHC_OPERATOR_API_KEY`。
- `references/workflow-integration.md`：工作流节点命令示例、共享目录接线、凭据和 IAM 边界、下游读取字段及失败处理。

## 安全与计费边界

- 不在日志打印 API Key、完整预签名 URL、AK/SK 或业务视频地址；脚本只输出任务 ID、状态和结果路径。
- 不把 Key 放入 `manifest`、`imageConfig`、请求 JSON、BOS 结果或镜像层。Secret/环境变量的具体注入方式由工作流运行环境管理员配置。
- 提交任务是外部写操作并可能产生费用；创建或修改工作流、触发线上运行、改变 BOS 数据前逐项取得用户确认。只读查询和本地 JSON 校验不需要确认。
- 取消或超时不会自动删除服务端任务；保留 `taskId`、`requestId` 和错误信息，按服务状态确认是否需要后续处理。

## 官方依据

- 在线算子首次调用与通用接口：`https://cloud.baidu.com/api/doc/wmxxexpvx.md`
- 手部姿态估计：`https://cloud.baidu.com/api/doc/qmxxfb7ch.md`
- 具身语义标注：`https://cloud.baidu.com/api/doc/imxxf651o.md`
- 具身数据质检：`https://cloud.baidu.com/api/doc/Lmy05vhzl.md`
- AIHC API 签名与权限说明：`https://cloud.baidu.com/api/doc/4maz04s1c.md`
