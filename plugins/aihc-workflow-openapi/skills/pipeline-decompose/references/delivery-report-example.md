# 交付说明示例：给工作流模板增加 BOS 数据源

本示例按 [交付说明模板](../templates/delivery-report.md) 填写，场景是：给已有开发机追加 BOS 挂载，并给工作流模板加 BOS 数据源。资源 ID 已打码。真实交付时逐项写全，并附上验证记录。

## 1. 摘要

- **需求**：工作流作业和开发机都能只读访问 BOS 上的 Daft 脚本目录 `aihc-rdw-bj/aihc-daft`。
- **交付物**：带 BOS 数据源的工作流模板 1 个；开发机上新增的 BOS 挂载 1 条；本说明。
- **结论**：

| 状态 | 范围 |
| --- | --- |
| 已验证 | 开发机内挂载类型为 BOS 且只读，目录可列；工作流作业挂上同一前缀；容器内、作业内与 BOS 接口下载的同一文件 sha256 一致 |
| 未验证 | 运行中开发机修改挂载是否会重启；工作流里写 BOS；大文件读取性能 |

## 2. 改动内容

| 原来 | 现在 | 说明 |
| --- | --- | --- |
| 开发机只有系统盘和 PFS `/mnt/pfs` | 增加 BOS `aihc-rdw-bj/aihc-daft` → `/opt/aihc`，只读 | 原有存储和其余配置保持不变 |
| 冒烟模板没有数据源 | 增加 BOS 数据源，源路径和挂载点作为模板参数 `bos_extra_source_path`、`bos_extra_mount_path` | 运行时可以覆盖参数换成别的前缀 |

没有修改作业命令以外的模板结构。

## 3. 怎么运行

- **模板**：`bos-datasource-smoke-<日期>`，ID `pipe-****`，北京，资源池 `aihc-****`
- **参数**：

| 参数 | 默认值 | 含义 | 每次运行是否要改 |
| --- | --- | --- | --- |
| `bos_extra_source_path` | `aihc-rdw-bj/aihc-daft` | BOS 桶和前缀 | 按需 |
| `bos_extra_mount_path` | `/mnt/bos-extra` | 作业容器内的挂载点 | 否 |

- **成功判据**：节点成功，并且作业日志里能看到挂载目录列表和已知文件的 sha256。

## 4. 依赖的资源与配置

| 类别 | 取值 | 备注 |
| --- | --- | --- |
| 镜像 | `ccr-registry.baidubce.com/aihc/aihc-daft-gpu:0.5.4-cu12.9-py3.12-ubuntu22.04` | 默认 Daft 镜像 |
| 计算 | 资源池 `aihc-****`，CPU 队列 `aihcq-****`，4 核 16 GiB，无 GPU | |
| BOS | `aihc-rdw-bj/aihc-daft`，北京 | 开发机只读；工作流作业详情显示可写 |

## 5. 验证结果

| 项目 | 开发机 | 工作流作业 | 是否一致 |
| --- | --- | --- | --- |
| 挂载 | `/opt/aihc`，`fuse.bosfs2`，`ro` | `/mnt/bos-extra`，`readOnly=false` | 挂载源一致，读写方式不同 |
| 目录 | `data`、`model`、`workflow` | `data`、`model`、`workflow` | 是 |
| `workflow/p1_1_undistort.py` sha256 | `8a11a52c…af42` | `8a11a52c…af42` | 是，也与 BOS 接口下载结果一致 |

## 6. 账号内的云资源变更

示例按操作顺序编号；真实交付时第一列写台账里的时间。

| 顺序 | 操作 | 资源 | ID | 当前状态 | 持续计费 | 后续处理 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 修改挂载（ModifyDevInstance） | 开发机 | `dv-****` | 已停止，保留 BOS 挂载 | 否（停机期间） | 不需要时去掉这条挂载 |
| 2 | 开机（StartDevInstance） | 开发机 | `dv-****` | — | 运行期间计费 | 核对挂载后关机（第 3 行） |
| 3 | 关机（StopDevInstance） | 开发机 | `dv-****` | 已停止 | 否 | 无需处理 |
| 4 | 新建模板（CreatePipeline） | 工作流模板 | `pipe-****` | 保留 | 否 | 需要时在控制台删除，或经确认调用 DeletePipeline |
| 5 | 触发运行（CreatePipelineRun） | 工作流运行 | `<runId>` | 成功，随后删除 | 否 | 可能残留自动创建的 PVC，可在控制台核对 |
| 6 | 删除运行（DeletePipelineRun） | 工作流运行 | `<runId>` | 已删除（详情 404，列表为空） | 否 | 无需处理 |

## 7. 维护与排错

- 换 BOS 前缀：运行时覆盖 `bos_extra_source_path`；长期修改用 `UpdatePipeline` 更新模板默认值。
- 需要防止作业误写 BOS：作业里只读访问挂载目录，产物写到单独的输出目录。
