# 查询百舸预置镜像

百舸提供一组预置镜像，不用自己打镜像或导入 CCR，就能直接用于开发机和工作流节点。用户没有配套镜像，或项目对 Python、CUDA、Ray 版本有要求时，先在预置镜像里找能用的版本，再决定要不要自己打镜像。

两个接口都是只读的，不需要用户确认：

| 接口 | 作用 | 关键参数 |
| --- | --- | --- |
| `DescribePresetImages` | 列出预置镜像，返回 `imageId`、`imageName`、`repo`、`scopeBusiness` | `keyword`：按名称或仓库地址模糊匹配；`scopeBusiness`：`aibox`（开发机）、`train`（训练作业，含工作流节点）、`infer`（推理），只能传一个值；`verbose=true` 时返回 `introduction` |
| `DescribePresetImageVersions` | 列出某个预置镜像的版本，`url` 是可以直接拉取的完整镜像地址（`repo:imageVersion`） | `imageId`（必填，取自上一个接口）；`keyword`：按版本号模糊匹配，例如 `py3.12`、`cu12.8` |

```bash
REGION=bj  # 替换为目标地域
# 列出全部预置镜像（空页终止，complete=true 表示已取全）
python3 <skill_dir>/scripts/aihc_api.py list DescribePresetImages --region "$REGION" --key images
# 只看开发机可用的镜像
python3 <skill_dir>/scripts/aihc_api.py list DescribePresetImages --region "$REGION" --key images --param scopeBusiness=aibox
# 列出某个镜像的版本，按版本号过滤
python3 <skill_dir>/scripts/aihc_api.py list DescribePresetImageVersions --region "$REGION" --key imageVersions \
  --param imageId=<im-*> --param keyword=py3.12
```

## 和数据管线相关的预置镜像

当前查询北京、苏州、广州三地域返回的列表相同（以现查为准）：

| 镜像名 | 仓库 | 适用范围 | 用途 |
| --- | --- | --- | --- |
| `aihc-daft-gpu` | `ccr-registry.baidubce.com/aihc/aihc-daft-gpu` | 开发机、训练 | 默认的管线镜像，内置 Daft 和算子库 |
| `ray-cpu` | `ccr-registry.baidubce.com/aihc/rayproject/ray/ray-cpu` | 训练 | 纯 CPU 节点，镜像不到 1 GiB，拉取快 |
| `ray-gpu` | `ccr-registry.baidubce.com/aihc/rayproject/ray/ray-gpu` | 训练 | 用户自己的 Ray 代码，版本多，可按 Python、CUDA 组合选 |
| `pytorch` / `pytorch-ngc` | `ccr-registry.baidubce.com/aihc/aibox-pytorch` / `.../nvcr.io/nvidia/pytorch` | 开发机 / 训练 | 依赖 PyTorch 的模型推理步骤 |
| `cuda` | `ccr-registry.baidubce.com/aihc/aibox-cuda` / `.../nvidia/cuda` | 开发机 / 训练 | 只需要 CUDA 运行时，其余依赖自己装 |

列表和版本会更新，使用前按上面的命令现查，不要照抄本表的版本号。

## 怎么用

- **按项目环境选版本**：对照项目要求的 Python、CUDA、Ray 版本，用 `keyword` 过滤版本号。例如项目用 Python 3.12 加 Ray 时，查 `ray-gpu` 中带 `py3.12` 的版本，选 CUDA 不高于目标卡驱动支持的版本。
- **开发机和工作流用同一个镜像**：`scopeBusiness` 同时含 `aibox` 和 `train` 的镜像（如 `aihc-daft-gpu`）可以在开发机验证后直接填进工作流模板。只含 `train` 的镜像（如 `ray-cpu`、`ray-gpu`）适合工作流节点；建开发机前先确认用户接受用它建机，并在开发机上核对能正常启动。
- **镜像地址取 `url` 字段**：完整地址直接填进建机 spec 的 `image` 或模板的 `image` 参数。预置镜像在公共仓库，可以匿名拉取，不需要配置镜像仓库用户名和密码；填之前用 `image_ref.py <url>` 核对能取到 manifest 和 digest。
- **工作流节点仍要满足 RayJob 要求**：镜像里要有 Ray，`PATH` 中要有可执行的 `wget`（KubeRay 探针要用）。`pytorch`、`cuda` 这类镜像不带 Ray，只适合开发机调试，或在它上面补齐依赖后保存成自己的镜像。
- **预置镜像不够用时**：在预置镜像上建开发机，补齐依赖后按 [保存为镜像](../SKILL.md#环境改造与保存为镜像打镜像) 打成自己的镜像。
