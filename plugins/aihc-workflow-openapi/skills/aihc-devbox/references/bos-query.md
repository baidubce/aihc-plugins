# 查询 BOS Bucket 并配置到开发机或工作流

为开发机 spec 的 `bos` 字段或工作流模板的 `datasources`（`type: bos`）找到项目可用的桶和前缀。`scripts/bos.py` 只发 `GET` / `HEAD`，不创建、修改或删除 BOS 资源；凭证读取顺序同 [前置条件与凭证](../SKILL.md#前置条件与凭证)，请求走 HTTPS 并使用 bce-auth-v1 签名。接口契约见 BOS 官方文档 [ListBuckets](https://cloud.baidu.com/doc/BOS/s/bkcacfjvi)、[HeadBucket](https://cloud.baidu.com/doc/BOS/s/Mkc4eqkiz)、[ListObjects](https://cloud.baidu.com/doc/BOS/s/Ekc4epj6m)。

```bash
python3 <skill_dir>/scripts/bos.py buckets [--region bj] [--name <关键字>]
python3 <skill_dir>/scripts/bos.py head <bucket> [--region <地域>]
python3 <skill_dir>/scripts/bos.py ls <bucket> --prefix <项目前缀/> [--max-keys 100] [--max-pages 1]
```

退出码 0 表示请求成功且可访问，1 表示查询失败、无权或地域未知，2 表示参数错误。

## 三个子命令

| 子命令 | 接口 | 说明 |
| --- | --- | --- |
| `buckets` | `ListBuckets`（`GET /`，Host `<地域>.bcebos.com`） | 列出**当前 AK/SK 所属账号拥有**的桶，返回 `name`、`location`、`creationDate`、`enableMultiAz`。结果不随请求地域变化。`total` 是账号桶总数，`count` 是过滤后数量。不包含其他账号授权给你的桶 |
| `head` | `HeadBucket`（`HEAD /`，Host `<bucket>.<地域>.bcebos.com`） | `200` 存在且可访问；`403` 存在但无权，或地域填错；`404` 该地域没有这个桶。HEAD 没有响应体，只看状态码 |
| `ls` | `ListObjects`（`GET /`，Query `prefix`、`delimiter`、`marker`、`maxKeys`） | 默认 `delimiter=/`，只看一层：`commonPrefixes` 是子目录，`contents` 是本层对象（含 `key`、`size`、`lastModified`、`storageClass`）。`--delimiter ''` 递归列举。`isTruncated=true` 时按 `nextMarker` 翻页，`--max-pages` 用完仍未取全时输出 `complete=false` 和 `nextMarker`，可用 `--marker` 续查 |

`head` 和 `ls` 不给 `--region` 时自动确定地域：先在 `ListBuckets` 里找同名桶，找不到（例如其他账号授权的桶）再用 bj 域名调 `GetBucketLocation`（`GET /?location`），输出 `regionSource` 说明来源。两者都拿不到时不猜地域，直接返回 `region: null`。

## 判读规则

- **只能挂同地域的桶**。开发机和工作流作业只能挂载与自己同地域的 BOS 桶，不支持跨地域挂载。工作流接口限北京，所以工作流只能挂 `bj` 的桶；开发机只能挂与开发机同地域的桶。桶在别的地域时，换用该地域的桶或把数据复制过来，不要尝试挂载。
- **查询时也要对上地域**。同一个桶用错地域的域名时，`HeadBucket` 返回 `403`，`ListObjects` 返回 `404 NoSuchBucket`，都不代表桶不存在或权限不足。先确认 `region` 再下结论。
- **桶名只写名字**。`bucket` 参数只接受 BOS 命名（3～63 位小写字母、数字和 `-`），不接受 `https://`、`bos://`、`<bucket>.bj.bcebos.com` 或带前缀的路径；`--prefix` 是桶内对象键前缀（如 `project/data/`），不是容器挂载路径 `/opt/aihc`。
- **能列出不等于作业能读写**。`bos.py` 用的是本机 AK/SK 的身份；开发机和工作流作业通过平台挂载访问 BOS，实际身份和权限可能不同。查到的路径只作为候选，按 [挂载核验](../../pipeline-decompose/references/resource-discovery.md#验证是同一个挂载而不是同名目录)在容器里确认同一份对象可读，需要写入时另行授权验证。
- **只做最小范围列举**。对已知项目前缀用 `ls`，默认一页 100 条；不要递归扫整个桶，也不要浏览与项目无关的桶。输出已去掉 `owner` 并打码 32 位账号标识，但桶名和对象键仍可能暴露业务信息，对外汇报时只摘录需要的路径。

## 配置到开发机或工作流

`ls` 输出的 `mount.sourcePath` 是 `<bucket>/<prefix>`（去掉首尾 `/`），下面三种场景都用它作挂载源。挂载前先用 `bos.py head <bucket> --expect-region <目标地域>` 核对：开发机填开发机所在地域，工作流填 `bj`。输出 `sameRegion=false` 表示桶在别的地域，不能挂；`sameRegion=true` 且 `http=200` 才可以继续。

| 场景 | 地域检查 |
| --- | --- |
| 新建开发机 | `create` 逐个查 spec 里 BOS 桶的地域，与 spec 的 `region` 不同或 `HeadBucket` 非 200 时拒绝建机，不写台账 |
| 已有开发机追加挂载 | `add-bos` 预览前检查，与开发机地域不同时拒绝 |
| 工作流模板 | `add_bos_datasource.py` 只改本地文件，不查地域；必须先用 `head --expect-region bj` 确认 |

| 场景 | 做法 | 写操作门禁 |
| --- | --- | --- |
| 新建开发机 | spec 中写 `"bos": {"sourcePath": "<bucket>/<prefix>", "mountPath": "/mnt/bos", "readOnly": true}`（可传列表挂多条），再 `devbox.py create`。`create` 校验路径与挂载点冲突，默认只读 | 按入口 A 把挂载与其他建机参数一起确认 |
| 已有开发机追加挂载 | `devbox.py add-bos <台账名称> --source <bucket>/<prefix> --mount /mnt/bos [--read-write]` | 先预览（退出码 2），确认后带 `--confirm <fingerprint>` 执行 |
| 工作流模板 | `add_bos_datasource.py` 改写 manifest，再用 `workflow-openapi` 的 `UpdatePipeline` / `CreatePipeline` 提交 | 按 `workflow-openapi` 预览、逐项确认后 `--confirm` |

### 已有开发机：`add-bos`

只操作本地台账里自建、未删除的实例（与 `delete` 相同）；裸 `dv-*` ID 或他人实例直接拒绝。脚本调 `DescribeDevInstance` 回读当前配置，在 `volumnConfs` 末尾追加一条 BOS，其余字段（资源池、规格、镜像、SSH 访问、调度、启动命令、工作目录、环境变量）原样带回，构造 `ModifyDevInstance` 请求体：

1. **预览**：输出实例状态、现有挂载、要追加的挂载、桶检查结果和 `fingerprint`，退出码 2，不发写请求。桶与开发机不同地域、`HeadBucket` 非 200、挂载点已被占用、回读缺少 cds 系统盘时直接拒绝（退出码 1）。
2. **确认**：把预览内容列给用户。已停止（状态 `5`）的实例变更后短暂显示 `7` 再回到 `5`，不会自动开机，挂载在下次开机时生效。运行中实例变更是否重启或中断进程未经验证，变更前确认没有要保留的前台任务，或先停机再改。
3. **执行**：用同样的参数加 `--confirm <fingerprint>`。脚本重新回读，配置与预览不一致时拒绝并要求重新预览；一致才调 `ModifyDevInstance`，随后回读 `readBackMounted`。返回错误或超时时结果未知，先用 `inspect` 回读，不重复提交。
4. **验证**：需要立即使用时，经用户同意调 `StartDevInstance`（`aihc_api.py call StartDevInstance --method POST --param devInstanceId=<dv-*> --confirm`，状态 `5`、`18` 才可开机），`wait` 到运行后 SSH 登录，按[挂载核验](../../pipeline-decompose/references/resource-discovery.md#验证是同一个挂载而不是同名目录)确认：`findmnt -T <挂载点>` 显示 `fuse.bosfs2`，只读挂载带 `ro`；能看到预期前缀下的目录；同一对象在容器内和 BOS 接口下载的 sha256 一致。原本停机的实例，验证后经同意用 `StopDevInstance` 停回去，避免持续计费。

### 工作流：`add_bos_datasource.py`

脚本在同插件 `pipeline-decompose/scripts/`，需要 PyYAML，只改本地文件，不调接口，也不检查地域。先确认桶在北京：

```bash
python3 <skill_dir>/scripts/bos.py head <bucket> --expect-region bj
```

`sameRegion=true` 且 `http=200` 后再改模板：

```bash
python3 <pipeline-decompose 目录>/scripts/add_bos_datasource.py <原模板.yaml> --out <新模板.yaml> \
  --source <bucket>/<prefix> --mount /mnt/bos [--template <任务模板名> ...] [--param bos_extra]
```

- 默认给全部 `taskTemplates` 的 `spec.datasources` 追加 `type: bos`、`name: ""`，并在顶层 `inputs` 声明 `<param>_source_path`、`<param>_mount_path`（默认前缀 `bos_extra`），数据源用 `{{pipeline.parameters.…}}` 引用，与官方模板写法一致，运行时可覆写。`--param ''` 写字面量；`--template` 只改指定模板。
- 挂载点按参数默认值解析后查重（例如官方模板 `bos_mount_path` 默认 `/opt/aihc`），冲突、模板不存在、同名参数已存在时拒绝，不输出文件。`--out` 必须是新文件，原模板不动。PyYAML 重新序列化会丢掉注释、改变引号风格，提交前用 diff 核对只多了预期的数据源和参数。
- 线上模板先用 `describe_raw.py DescribePipeline --decode` 取解码一次的 YAML，改完把新 YAML 原文放进请求体 `manifest`，按 `workflow-openapi` 走 `UpdatePipeline`（`--manifest-input-format yaml`）预览、确认、回读。已有运行不受影响，新挂载从下一次运行生效。
- **工作流 BOS 数据源默认可写**：作业详情 `DescribeJob` 回读的 `dataSources` 中该条 `options.readOnly` 为 `false`，与开发机 `add-bos` 默认只读不同。脚本不写只读选项，官方模板也没有；需要防止误写时，在作业命令里只读访问并把输出写到独立目录，不要在挂载的输入前缀下写文件。
- **验证**：用小样本运行，按 [RayJob 只读验收](../../pipeline-decompose/references/rayjob-acceptance.md) 由节点 `jobId` 查 `DescribeJob`，确认 `dataSources` 中有该桶前缀和挂载点；在作业命令里打印挂载点目录和一个已知对象的 sha256，再用 `DescribeJobLogs` 按 Pod 读日志，与 BOS 接口下载结果对照。
