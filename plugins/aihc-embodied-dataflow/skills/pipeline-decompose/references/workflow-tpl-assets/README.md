# 官方工作流与算子参考

从完整模板看 DAG、镜像、队列和数据挂载；需要改造某一步时，结合单步模板和对应脚本核对参数、输入和输出。此处是官方模板与步骤脚本的参考副本，不是插件执行工具，也不是平台全部内置镜像的目录。

## 按场景选模板

| 场景 | 完整在线模板 | 步骤数 |
| --- | --- | --- |
| P1 视觉数据清洗 | [p1_visual_clean_workflow.yaml](template/online/p1_visual_clean_workflow.yaml) | 6 |
| P2 人类演示视频转 LeRobot | [p2_human_video_to_lerobot_workflow.yaml](template/online/p2_human_video_to_lerobot_workflow.yaml) | 6 |
| P3 多模态标注 | [p3_caption_labeling_workflow.yaml](template/online/p3_caption_labeling_workflow.yaml) | 8 |
| P4 RLDS/OXE 转 LeRobot | [p4_rlds_to_lerobot_workflow.yaml](template/online/p4_rlds_to_lerobot_workflow.yaml) | 2 |
| P5 异构数据合并 | [p5_unify_merge_workflow.yaml](template/online/p5_unify_merge_workflow.yaml) | 6 |
| P6 Lance 视频策展 | [p6_video_curation_workflow.yaml](template/online/p6_video_curation_workflow.yaml) | 12 |
| P8 视频 Caption | [p8_video_caption_workflow.yaml](template/online/p8_video_caption_workflow.yaml) | 3 |

[在线模板目录](template/online/)收录 7 份完整管线、43 份单步模板（P1～P6、P8）；[脚本目录](script/)收录 43 个步骤脚本和 5 个独立的整管线入口。

## 开发机默认的 Daft 只读挂载

以下挂载仅适用于北京且运行身份有读取权限的情况。先核对开发机和工作流能否读取所需对象。其他地域或无权读取时，从[随附脚本目录](script/)选取对应脚本，按脚本要求从模型提供方取得有使用授权的权重，使用自有样本。在获准后按模板相对路径放入同地域自有桶，替换开发机和工作流的 `sourcePath`，仍只读挂到 `/opt/aihc`。换桶时同时替换模板参数的 `defaultValue` 和任务实参的 `value`，避免实参仍指向原桶。缺少授权或文件时先停止，不要跨地域挂载北京桶。

P1～P6、P8 的在线模板使用 `aihc-rdw-bj/aihc-daft` 挂到 `/opt/aihc`。这里是官方脚本、模型权重和示例数据的参考来源，不是项目输出目录，也不是用户自己的数据集。新建用于验证 P1～P6、P8 的开发机时，默认在建机 spec 中显式加入下面这段，核对访问权限和挂载冲突，随镜像、队列及项目数据挂载一起展示给用户确认；已有开发机先检查，不自动改挂载。建机后以实际入口所需的文件做只读核验。

```json
{
  "bos": {
    "sourcePath": "aihc-rdw-bj/aihc-daft",
    "mountPath": "/opt/aihc",
    "readOnly": true
  }
}
```

## 选择镜像

使用模板前，按[预置镜像查询](../../../aihc-devbox/references/preset-images.md)选择目标地域可拉取的完整镜像地址，替换 `<YOUR_IMAGE>`，同时核对模板默认值和任务实参。按[开发机验证步骤](../devbox-to-workflow.md#选择开发机和基础镜像)验证算子和依赖后再提交。

P6、P8 的模板需要按 GPU 架构选择镜像，模板里的 `image` 参数为 `<YOUR_IMAGE>`。按目标队列的 GPU 规格，在 `ccr-registry.baidubce.com/aihc/aihc-daft-gpu` 中选择对应的 tag（可选版本用 `DescribePresetImageVersions` 查，见 [查询预置镜像](../../../aihc-devbox/references/preset-images.md)），先在开发机验证算子能加载、能用 GPU，再填入模板的 `image` 参数。先确认运行身份有拉取权限。引用 `daft.aihc.functions` 的模板要求镜像已包含对应的平台算子；自有镜像也须满足这一条件。标签、依赖和验证步骤见[开发机默认镜像](../devbox-to-workflow.md#选择开发机和基础镜像)。

## 从模板定位算子

1. 在完整模板里找到目标 `tasks[]`，用 `taskTemplateName` 定位 `taskTemplates[]`，从 `spec.command` 确认它实际执行的脚本。例如 P6 的视频 Embedding 对应 [单步模板](template/online/p6_03_embed_video_workflow.yaml)和[入口脚本](script/p6_03_embed_video.py)。
2. 查看 `jobSpec`、`datasources` 和镜像参数，再看脚本导入的运行时模块。例如 [P1 清晰度脚本](script/p1_4_sharpness.py) 引用 `VideoSharpness`。用脚本中的导入路径在开发机实际镜像中核对算子签名与依赖。BOS 挂载的入口脚本和镜像内的算子不是同一个东西。
3. 按各步的 RayJob 拓扑设计测试。以 [P6 完整模板](template/online/p6_video_curation_workflow.yaml) 为例，视频 Embedding 使用 `DAFT_RUNNER=ray` 和可配置的 Worker 副本数，分片步骤则设 `Worker.replicas: 0`。每个节点单独核对资源和挂载，不能假定都需要 GPU 或者能共享前一步的 Ray 集群。
4. 参考文件不直接执行或提交。选型后按[从开发机迁移到工作流](../devbox-to-workflow.md)核对实际入口、镜像和挂载，先在开发机逐步验证并跑通全链路，再派生可提交模板，用同批小样本验收工作流产物。不把凭据写入 YAML。
