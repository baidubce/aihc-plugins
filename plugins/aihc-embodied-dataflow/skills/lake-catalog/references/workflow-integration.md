# 工作流接入：在 Lance 管线后登记数据湖元数据

## 节点位置

把登记节点接在生成或更新最终 Lance 表的节点之后。确认表已写完后，按下方[最小节点模板片段](#最小节点模板片段)把 `lake-register` 的上游依赖设为实际产出表的节点。

```text
Lance 表生成/清洗节点
        │
        ▼
lake-register 节点（CPU Head，无 GPU、无 Worker）
        │
        ▼
数据湖 catalog / database / table 元数据（后续按元数据检索）
```

在线算子、GPU 推理、Caption 等上游步骤完成后，必须确认 Lance 输出已经关闭并提交，再把该路径传给登记节点。

## 节点命令

```bash
python3 /opt/aihc/lake_catalog.py \
  --root "$LANCE_URI" \
  --catalog "$LAKE_CATALOG" \
  --database "$LAKE_DATABASE" \
  --name-prefix "$LAKE_NAME_PREFIX" \
  --wait "$LAKE_WAIT" \
  --lake-env-file /mnt/shared/lake.env \
  --confirm "$LAKE_FINGERPRINT"
```

- `/opt/aihc/lake_catalog.py` 是随插件提供的 `lake-catalog/scripts/lake_catalog.py`，必须在作业镜像中自带或放到作业实际可读的共享挂载；不要引用开发机临时路径。
- `LAKE_FINGERPRINT` 来自开发机或准备阶段用同一组目标参数、同一 endpoint 运行 `lake_catalog.py` 预览得到的值。参数或 endpoint 改变时指纹失效，节点会拒绝执行；不要把指纹硬编码成与参数无关的常量。
- 推荐使用环境变量或 Secret 注入 `LAKE_ENDPOINT`、`LAKE_ACCESS_KEY`、`LAKE_SECRET_KEY`；也可以通过 `--lake-env-file` 指向只有授权用户可读的共享文件。不要把 Key 明文写进 `manifest`、请求参数、镜像层或日志。
- `--wait` 是轮询 `/catalog/v1/table/get` 等待服务端首扫完成的秒数，不是整个节点的超时。

## 最小节点模板片段

登记脚本只依赖 Python 3 标准库，但此节点按 RayJob 启动。镜像必须包含 Ray，且 `PATH` 中要有可执行的 `wget`。按[预置镜像选型](../../aihc-devbox/references/preset-images.md)确认版本与拉取权限。

以下片段用于在现有 PipelineTemplate 的 `inputs`、`taskTemplates`、`tasks` 中追加登记步骤。占位符由准备阶段替换，不能直接提交。

```yaml
inputs:
- name: lake_uri
  type: string
  defaultValue: bos://<bucket>/<prefix>/episodes.lance
- name: lake_catalog
  type: string
  defaultValue: <catalog-name>
- name: lake_database
  type: string
  defaultValue: <database-name>
- name: lake_name_prefix
  type: string
  defaultValue: <run-name-prefix>
- name: lake_wait
  type: int
  defaultValue: 120
- name: lake_fingerprint
  type: string
  defaultValue: <fingerprint-from-preview>
- name: lake_env_file
  type: string
  defaultValue: /mnt/shared/lake.env
- name: lake_image
  type: string
  defaultValue: <any-python3-image>

taskTemplates:
- name: lake-register
  type: CustomTask
  spec:
    queue: '{{pipeline.parameters.cpu_queue_id}}'
    priority: '{{pipeline.parameters.priority}}'
    jobType: RayJob
    command: >-
      python3 /opt/aihc/lake_catalog.py
      --root {{pipeline.parameters.lake_uri}}
      --catalog {{pipeline.parameters.lake_catalog}}
      --database {{pipeline.parameters.lake_database}}
      --name-prefix {{pipeline.parameters.lake_name_prefix}}
      --wait {{pipeline.parameters.lake_wait}}
      --lake-env-file {{pipeline.parameters.lake_env_file}}
      --confirm {{pipeline.parameters.lake_fingerprint}}
    jobSpec:
      Head:
        replicas: 1
        restartPolicy: Never
        image: '{{pipeline.parameters.lake_image}}'
        resources:
        - name: cpu
          quantity: 1
        - name: memory
          quantity: 2
        - name: sharedMemory
          quantity: 2

tasks:
- name: step-lake-register
  taskTemplateName: lake-register
  dependencies:
  - <lance-producer-step>
```

- 只使用 CPU Head；这个控制面步骤不需要 Worker，也不要申请 GPU。若同节点还包含 Ray 数据计算，则按 Ray 规则配置 Worker。
- 登记脚本只依赖 Python 标准库，直接调用数据湖控制面 OpenAPI（`/catalog/v1/catalog|database|table/*`，bce-auth-v1 签名）。仅支持北京地域；入口、HTTP 使用条件与权限见[数据湖前置条件](../SKILL.md#前置条件)。
- 节点是数据湖写操作。创建/修改工作流、触发运行前，按 `pipeline-decompose` 的确认门禁逐项展示目标 catalog/database/table、Lance 路径、凭据来源和可撤销范围；用户确认后才提交。

## 失败与验收

- 登记成功不等于元数据可检索：先用数据湖控制台或已授权的 catalog API 按 catalog/database/table 查询目标元数据，核对路径和首扫完成状态，再交给下游检索步骤。
- 同一次重试沿用相同 `root`、`catalog`、`database`、`name-prefix` 和 fingerprint；如果上一次已创建了同名元数据，先只读确认，避免重复登记。
- 权限错误、接口失败、BOS 列举失败或指纹不匹配时节点失败并保留日志，不能以 `|| true` 吞掉。先回读已有元数据和首扫状态，不直接删除或重建。排查工作流节点时，将地域、`pipelineId`、完整 `runId`、节点名、目标表路径和脱敏错误交给 `workflow-openapi`，按[运行排查步骤](../../workflow-openapi/references/run-failures.md)定位。
