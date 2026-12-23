# 提交前的作业规格检查：队列资源模板与私有镜像凭据

两类问题都在作业提交时才暴露，开发机上测不出来：队列资源模板不匹配时节点直接 `CreateFailed`；私有镜像缺凭据时节点显示在跑，Pod 却一直拉不到镜像。写 `jobSpec` 时按本文检查，冒烟运行后按本文读结果。

## 队列资源模板

### 报错和含义

```text
CreateJob failed: Resource template mismatch for queue <队列ID>, role <Head|Worker>
```

出现在 `describe_raw.py DescribePipelineRun --decode` 的 `failureEvents`。节点状态为 `CreateFailed`，`jobId` 为空，作业没有创建，也不计费，一般提交后 30 秒内就能看到。

资源池管理员可以给队列配置资源模板，提交时平台逐个角色检查 `jobSpec.<角色>.resources` 里的 CPU 和内存（带卡时含 GPU 数）是否命中模板，报错里的 `role` 就是没命中的那个角色。

### 模板的行为

| 规律 | 说明 |
| --- | --- |
| 按角色检查 CPU 和内存 | Head 和 Worker 分别检查；共享内存不参与检查，CPU 或内存任一项不在模板内就被拒 |
| 带卡 Worker 按每卡比例检查 | 模板通常按「每卡多少核、多少内存」定义，申请多卡时 CPU 和内存按卡数等比放大 |
| 模板配在队列上 | 同一资源池里各队列的模板可以不同，同一机型的队列也可能不同；有的队列没有配置模板 |
| 公开 OpenAPI 读不到模板 | `DescribeQueue`、`DescribeQueues`、`DescribeResourcePool` 都不返回模板内容，队列的 `updatedAt` 也不会随模板变更而变化 |
| 模板可能不通知就变更 | 以前被接受过的规格，之后也可能被拒；反过来也一样 |

所以历史运行成功只能当参考，不能证明当前规格仍然可用；查不到模板时，以最近一次真实提交的结果为准。

### 怎么避免

1. **写规格前先问清模板**：目标队列是共享或借用队列时，请用户向资源池管理员要允许的规格，或在控制台的队列配置里查看。拿不到时，说明规格要靠冒烟验证，不把示例值当成已知可用。
2. **按角色把资源参数化**：`head_cpu`、`head_memory`、`worker_cpu`、`worker_memory`、`worker_gpu` 等分别放进 `inputs`，命中模板问题时只改对应角色的 `defaultValue` 再 `UpdatePipeline`，不用改模板结构。
3. **参考同一队列最近被接受的规格**：没有模板清单时，用 `DescribePipelineRuns` 和 `describe_raw.py` 回读这个队列近期成功运行的 manifest 与参数，照着写起步规格。这些规格只是某个时间点的观察值，换池、换队列或隔了一段时间都要重新确认。
4. **用冒烟运行试出来**：小样本冒烟就是最便宜的检查，被拒时不建作业。看到报错后，只调整 `role` 指出的那个角色，向已知被接受的规格靠拢，经用户确认后重提。同一规格原样重试没有用，除非管理员确认改过模板。
5. **CPU 步骤放 CPU 队列**：纯 CPU 的 RayJob 放同池 CPU 队列，不占 GPU 队列的模板配额。

### RayJob 的 Head 只能申请 CPU

平台规定 RayJob 的 Head 节点不支持 GPU 资源，`jobSpec.Head.resources` 里出现 GPU 资源名就会在提交时被拒，节点 `CreateFailed`、没有 `jobId`：

```text
CreateJob failed: Invalid request param jobSpec.Head.resource.<GPU 资源名>=1, RayJob Head 节点不支持设置 GPU 资源，Head 节点仅支持设置 CPU 资源
```

GPU 只申请在 Worker 上，Head 只申请 CPU 和内存，由 Ray 把 GPU 计算派发给 Worker（见 SKILL 关键约束第 5 条）。参考已有模板时，发现 Head 带卡的写法要先改掉再提交。

## 私有镜像的仓库凭据

### 配置位置

私有 CCR 镜像要在**每个使用该镜像的角色**下配置 `imageConfig`，Head 和 Worker 分别配置：

```yaml
jobSpec:
  Head:
    image: ccr-xxxxxxxx-vpc.cnc.bj.baidubce.com/<命名空间>/<镜像名>:<tag>
    imageConfig:
      username: <仓库用户名>
      password: <仓库密码>   # 提交前从本机私有文件注入，仓库里的模板只留占位符
    resources: [...]
  Worker:
    image: ...               # 同一镜像
    imageConfig: {...}       # Worker 同样要配
```

`ccr-registry.baidubce.com/aihc/...` 这类公开镜像不需要 `imageConfig`。私有镜像地址用 CCR 企业版实例的 VPC 域名（`-vpc.`）。

### 配与不配的区别

| 配置 | 结果 |
| --- | --- |
| 不配 `imageConfig` | 节点 `running`、有 `jobId`，但 `DescribePodEvents` 是 `ErrImagePull`、`ImagePullBackOff`，作业会一直挂着占资源，要手动 `StopPipelineRun` |
| `imageConfig` 填 CCR 用户名和密码 | Pod 事件出现 `Pulled`，容器正常启动 |

缺凭据**不会**报 `CreateFailed`。冒烟时节点长时间 `running` 却没有日志，先按 [RayJob 只读验收](rayjob-acceptance.md#4-日志看不出原因时事件与资源监控)查 Pod 事件。

### 凭据从哪来、怎么注入

- **用临时密码**：经用户同意后，用同插件 `aihc-devbox` 的 `ccr_temp_password.py --registry <VPC域名> --hours <N> --out <本机私有文件> --confirm` 签发，用户名是文件里的 `CCR_EE_USERNAME`，密码是 `CCR_EE_PASSWORD`。临时密码签出后不能提前吊销，到期自动失效；有效期要覆盖这次运行，包括可能的重试（每次作业启动都要重新拉镜像，过期后会拉取失败）。长期运行的模板改用用户提供的长期凭据，由用户决定。
- **提交时再注入**：仓库里的 `pipelinetemplate.yaml` 只留 `<REGISTRY_USERNAME>` / `<REGISTRY_PASSWORD>` 占位符，生成请求体时从私有文件读出并填进所有角色，请求体文件权限设为 `0600`，提交后删除：

```bash
( set -a; . /path/to/ccr.env; set +a; python3 -I - ./pipelinetemplate.yaml /tmp/create-body.json <<'EOF'
import json, os, sys, yaml
doc = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
for tpl in doc["taskTemplates"]:
    for role in (tpl["spec"].get("jobSpec") or {}).values():
        if isinstance(role, dict) and "imageConfig" in role:
            role["imageConfig"] = {"username": os.environ["CCR_EE_USERNAME"],
                                   "password": os.environ["CCR_EE_PASSWORD"]}
body = {"name": "<管线名>", "pipelineType": "normal", "resourcePoolId": "<资源池ID>",
        "manifest": yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)}
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(body, f, ensure_ascii=False)
EOF
)
# 之后按 SKILL 3c 用 --manifest-input-format yaml 预览、确认、提交，提交完删除 /tmp/create-body.json
```

### 回读时的泄露面

- `DescribePipeline` 返回的模板原文里，`imageConfig.password` 是**明文**；有这个账号工作流查询权限的人都能读到。这也是要用临时密码、不用长期密码的原因。
- 运行快照（`DescribePipelineRun` 的 `manifest`）里没有 `password` 字段，`DescribeJob` 返回的 `password` 为空。
- 回读模板、写验证记录和交付说明时，不输出 `imageConfig` 原文；只记录「已配置 / 未配置」和用户名来源。

控制台创建的部分模板使用了平台生成的拉取凭据，写法和上面不同；派生这类模板时保留原有的凭据配置，本文不涉及它的创建方式。
