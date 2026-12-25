# 总览示例：给工作流模板增加 BOS 数据源

本示例按 [总览模板](../templates/overview.md) 填写，场景是：给已有开发机追加 BOS 挂载，并给工作流模板加 BOS 数据源。这是一次已交付的小改动，没有代码改动和资源模板问题，所以第 3、4、6 节很短。资源 ID 已打码，真实项目逐项写全。

## 1. 当前进度

| 阶段 | 状态 | 产物 |
| --- | --- | --- |
| Phase 1 分析 | 完成 | `phase1/analysis-report.md` |
| Phase 2 方案 | 已确认 | `phase2/design-proposal.md` |
| Phase 3 开发机验证 | 完成 | `phase3/dev-verify-log.md` |
| Phase 3 工作流验证 | 完成 | `phase3/workflow-verify-log.md` |
| 交付 | 已交付 | 本文第 4、9 节 |

- **资源池与队列**：已确认：资源池 `aihc-****`，CPU 队列 `aihcq-****`；本次不需要 GPU
- **现在卡在哪**：没有
- **下一步**：无；不再需要这条挂载时，按第 8 节去掉

## 2. 需求与结论

- **需求**：工作流作业和开发机都能只读访问 BOS 上的 Daft 脚本目录 `aihc-rdw-bj/aihc-daft`。
- **交付物**：带 BOS 数据源的工作流模板 1 个；开发机上新增的 BOS 挂载 1 条；本总览。
- **结论**：

| 状态 | 范围 |
| --- | --- |
| 已验证 | 开发机内挂载类型为 BOS 且只读，目录可列；工作流作业挂上同一前缀；容器内、作业内与 BOS 接口下载的同一文件 sha256 一致 |
| 未验证 | 运行中开发机修改挂载是否会重启；工作流里写 BOS；大文件读取性能 |

## 3. 方案摘要

| 节点 | 包含的步骤 | 资源（Head / Worker × 副本） | Ray 用法 | 预计业务耗时 | 为什么单独成节点 |
| --- | --- | --- | --- | --- | --- |
| 冒烟节点 | 列挂载目录、算已知文件的 sha256 | Head 4C/16G，无 Worker | 不用 Ray，只跑一条普通命令 | 几秒 | 只有这一步 |

- **节点数**：1 个，固定开销约 1 分钟。
- **节点间交接**：无，只有一个节点。

## 4. 改动内容

### 4.1 入口对照

| 原来 | 现在 | 说明 |
| --- | --- | --- |
| 开发机只有系统盘和 PFS `/mnt/pfs` | 增加 BOS `aihc-rdw-bj/aihc-daft` → `/opt/aihc`，只读 | 原有存储和其余配置保持不变 |
| 冒烟模板没有数据源 | 增加 BOS 数据源，源路径和挂载点作为模板参数 `bos_extra_source_path`、`bos_extra_mount_path` | 运行时可以覆盖参数换成别的前缀 |

### 4.2 修改的文件

没有代码改动；模板只增加了数据源和两个参数，作业命令以外的结构未改动。

## 5. 怎么运行

- **模板**：`bos-datasource-smoke-<日期>`，ID `pipe-****`，北京，资源池 `aihc-****`
- **参数**：

| 参数 | 默认值 | 含义 | 每次运行是否要改 |
| --- | --- | --- | --- |
| `bos_extra_source_path` | `aihc-rdw-bj/aihc-daft` | BOS 桶和前缀 | 按需 |
| `bos_extra_mount_path` | `/mnt/bos-extra` | 作业容器内的挂载点 | 否 |

- **成功判据**：节点成功，并且作业日志里能看到挂载目录列表和已知文件的 sha256。

## 6. 跑出来的结果

- **运行**：`runId <完整 ID>`，succeeded
- **结果位置**：这次没有输出文件；结果打印在冒烟节点的 Head 日志里
- **数量**：挂载目录下 3 个子目录，1 个已知文件的 sha256

| 结果 | 抽查内容 | 和预期对照 | 来源 |
| --- | --- | --- | --- |
| 挂载目录列表 | `data`、`model`、`workflow` | 与开发机 `/opt/aihc` 下一致 | 冒烟节点 Head 日志（`DescribePipelineRunNodePodLogs`） |
| `workflow/p1_1_undistort.py` sha256 | `8a11a52c…af42` | 与开发机、BOS 接口下载结果一致 | 同上 |

## 7. 依赖的资源与验证结果

| 类别 | 取值 | 备注 |
| --- | --- | --- |
| 镜像 | `ccr-registry.baidubce.com/aihc/aihc-daft-gpu:0.5.4-cu12.9-py3.12-ubuntu22.04` | 默认 Daft 镜像 |
| 计算 | 资源池 `aihc-****`，CPU 队列 `aihcq-****`，4 核 16 GiB，无 GPU | |
| 存储 | BOS `aihc-rdw-bj/aihc-daft`，北京 | 开发机只读；工作流作业详情显示可写 |

| 项目 | 开发机 | 工作流作业 | 是否一致 |
| --- | --- | --- | --- |
| 挂载 | `/opt/aihc`，`fuse.bosfs2`，`ro` | `/mnt/bos-extra`，`readOnly=false` | 挂载源一致，读写方式不同 |
| 目录 | `data`、`model`、`workflow` | `data`、`model`、`workflow` | 是 |
| `workflow/p1_1_undistort.py` sha256 | `8a11a52c…af42` | `8a11a52c…af42` | 是，也与 BOS 接口下载结果一致 |

## 8. 账号内的云资源变更

| 资源 | ID | 当前状态 | 持续计费 | 后续处理 |
| --- | --- | --- | --- | --- |
| 开发机（改挂载、开机核对、关机） | `dv-****` | 已停止，保留 BOS 挂载 | 否（停机期间） | 不需要时去掉这条挂载 |
| 工作流模板 | `pipe-****` | 保留 | 否 | 需要时在控制台删除，或经确认调用 DeletePipeline |
| 工作流运行 | `<runId>` | 成功后已删除（详情 404，列表为空） | 否 | 可能残留自动创建的 PVC，可在控制台核对 |

## 9. 维护与排错

- **换 BOS 前缀**：运行时覆盖 `bos_extra_source_path`；长期修改用 `UpdatePipeline` 更新模板默认值。
- **防止作业误写 BOS**：作业里只读访问挂载目录，产物写到单独的输出目录。

## 10. 详细文件

| 文件 | 内容 |
| --- | --- |
| `phase3/dev-verify-log.md` | 开发机挂载核对与 sha256 对照 |
| `phase3/workflow-verify-log.md` | 运行 ID、节点结果、作业详情里的数据源 |
| `phase3/change-ledger.md` | 6 次写操作的原始记录 |
| `phase3/pipelinetemplate.yaml` | 带 BOS 数据源的模板原文 |
