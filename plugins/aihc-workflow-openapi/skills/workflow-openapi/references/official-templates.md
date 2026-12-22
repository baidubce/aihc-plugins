# 官方工作流模板速查手册

本手册整理百舸 AIHC 官方工作流模板库（发布态占位模板）的 7 条完整管线与 43 个单步模板选型、参数化写法、数据源配置与提交前核对清单。所有模板均遵循 `version: v1`、`kind: PipelineTemplate` 与 `jobType: RayJob`。

## 1. 7 条完整管线选型表

| 编号 | 场景 | 步骤与 DAG | 算力与队列 | 存储挂载 | 关键参数 / 跳过开关 |
|---|---|---|---|---|---|
| P1 | 视觉清洗 | 6 步串行（去畸变→切分→元数据→清晰度→运动分→过滤） | 纯 CPU，单 `queue_id` | BOS + PFS | `no_undistort`、`clarity_min`、`motion_min`、`min_duration` |
| P2 | 人类演示视频转 LeRobot v3.0 | 6 步串行（切分→3D手部重建→动作解算→平滑→原子切分→导出） | CPU + S2 GPU，单 `queue_id` | BOS + PFS | `no_split`、`use_videos`、`vcodec`、`model_dir` |
| P3 | 多模态 Caption 标注 | 8 步串行（切分→首帧→检测→标定→姿态→3D提升→Caption→写出） | CPU + S3/S4/S5/S7 GPU，单 `queue_id` | BOS + PFS | `no_split`、`perception_gpu_frac`、`qwenvl_tensor_parallel`、`qwenvl_model_name` |
| P4 | RLDS/OXE 转 LeRobot v3.0 | 2 步串行（分片转换→合并） | 纯 CPU（高内存 20G/24G），单 `queue_id` | BOS + PFS | `dataset`、`num_splits`、`no_videos`、`no_cleanup` |
| P5 | 异构数据统一合并（RLDS / v2.1） | 6 步含并行分支（解压→路由→[RLDS ∥ v2.1]→可选对齐→合并） | 纯 CPU，单 `queue_id` | BOS + PFS | `align`、`target_fps`、`normalize`、`num_splits` |
| P6 | 视频策展（Lance 宽表） | 12 步含末端分叉（S00～S09 串行 → [S10 分片 ∥ S11 导出]） | CPU/GPU 双队列（`cpu_queue_id`/`gpu_queue_id`） | BOS + PFS | `lance_uri`、`bos_env_file`、分数 GPU、多卡 TP、`Worker.replicas: 0` |
| P8 | 视频 Caption | 3 步串行（切分→多卡 VLM Caption→集成写出） | CPU/GPU 双队列（`cpu_queue_id`/`gpu_queue_id`） | 双 BOS（无 PFS） | `tensor_parallel_size`、`max_model_len`、`fps` |

本技能随附 3 份覆盖主要拓扑与资源模式的脱敏官方模板，可直接复制改造：

- `templates/official-p1-visual-clean.yaml`：纯 CPU 6 步串行 + BOS/PFS + `no_undistort` 跳过开关。
- `templates/official-p5-unify-merge.yaml`：纯 CPU 6 步并行分支汇聚 DAG（S3 ∥ S4 → S5）+ `align` 可选开关。
- `templates/official-p6-cpu-gpu-split.yaml`：CPU/GPU 双队列 + 分数卡/多卡 TP + `Worker.replicas: 0` + 末端分叉 + `bos_env_file` 凭据注入模式。
- 仅验证平台连通与接口可用时，仍使用最小模板 `templates/pipeline-cpu-smoke.yaml`。

## 2. 单步独立模板（43 个，按步骤调试与续跑）

每个完整管线的每个算子均对应一份单步模板（命名形如 `p1_4_sharpness_workflow.yaml`、`p2_2_hand_recon_workflow.yaml`、`p6_03_embed_video_workflow.yaml`），用于单独调试算子或从中间 JSONL / Lance 产物续跑。

与完整管线的唯一结构差异在**参数作用域**：

- **完整管线**：共享参数放在顶层 `inputs`，在 `spec` 中用 `{{pipeline.parameters.<参数名>}}` 引用；单步独有参数放在对应 `taskTemplates[].inputs`，用 `{{inputs.parameters.<参数名>}}` 引用，并在 `tasks[].inputs` 传值。
- **单步模板**：顶层 `inputs` 通常只保留 `image`，其余队列、存储、输入/输出路径全部声明在 `taskTemplates[0].inputs` 中，在 `spec` 内用 `{{inputs.parameters.<参数名>}}` 引用，并在唯一的 `tasks[0].inputs` 里逐项赋值。

## 3. 核心编写模式

### 数据源（`datasources`）

- **BOS + PFS（P1～P6）**：BOS 条目 `type: bos`、`name: ""` 挂代码/模型/只读输入；PFS 条目 `type: pfs`、`name: '{{pipeline.parameters.pfs_id}}'` 存跨步骤中间文件与最终输出。
- **双 BOS 无 PFS（P8）**：两个 `type: bos` 条目分别挂代码/模型与数据/输出，无需配置 PFS。
- **运行时凭据**：需访问对象存储 API（如 Lance 宽表）时，通过 `source {{pipeline.parameters.bos_env_file}}` 在任务命令内加载挂载目录中的环境文件，禁止把 AK/SK 写入 YAML。

### RayJob 角色与资源（`jobSpec`）

- **标准步**：`Head`（`replicas: 1`）+ `Worker`（`replicas` 按需），均设 `restartPolicy: Never`、`resources`（`cpu`、`memory`、`sharedMemory`）与 `envs`（含 `LOG_COLLECTION: "true"`）。
- **纯 Head 轻量步**：省略 `Worker`或设 `Worker.replicas: 0`（如 P6 S10）。
- **GPU 步**：在 `Worker.resources` 添加 `- name: baidu.com/<接口规格标识>` 与 `quantity`；算子支持分数 GPU（如 `--num-gpus 0.5`）或多卡张量并行（`worker_gpu: 2` 配 `CUDA_VISIBLE_DEVICES: "0,1"`）。
- **平台标签与附加字段**：`labels` 含 `aijob.cce.baidubce.com/create-from-aihcp: "true"` 与 `aijob.cce.baidubce.com/log-collection: v3`；`autoCreatePVC: true`；`hostNetwork: false`。

## 4. 改造与提交前核对清单

1. **从发布态占位模板起步**：只从发布态占位模板（同插件 `pipeline-decompose/references/workflow-tpl-assets/template/online/`）或随附的 3 份脱敏模板（`templates/official-p1-visual-clean.yaml`、`templates/official-p5-unify-merge.yaml`、`templates/official-p6-cpu-gpu-split.yaml`）起步；引用随附文件时必须逐个写明具体文件名、禁止使用带 `*` 的通配符路径，避免带入测试队列或存储 ID。
2. **全部占位符已替换**：核对 `<YOUR_QUEUE_ID>`、`<YOUR_CPU_QUEUE_ID>`、`<YOUR_GPU_QUEUE_ID>`、`<YOUR_PFS_ID>`、`<YOUR_PATH>`、`<YOUR_BOS_SOURCE_PATH>`、`<YOUR_DATA_BOS_PATH>`、`<YOUR_IMAGE_URL>`、`<YOUR_GPU_RESOURCE>` 无残留。
3. **GPU 规格按目标队列确认**：`baidu.com/<接口规格标识>` 必须与目标 GPU 队列支持的规格一致，不使用商品型号名。
4. **结构化修改与语法校验**：增删步骤用 YAML 解析器（`yaml.safe_load` / `yaml.dump`），确认 `tasks[].dependencies` 只引用同文档内已有任务，并用 `yaml.safe_load` 校验通过。
5. **创建请求体绑定资源池**：`CreatePipeline` 请求体传入 `resourcePoolId` 且 `manifest` 传 YAML 原文（`--manifest-input-format yaml`），预览并获用户确认后执行，再用 `DescribePipeline` 与 `describe_raw.py DescribePipeline --decode` 回读核对。
