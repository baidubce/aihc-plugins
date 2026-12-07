---
name: embodied-eval-openapi
description: 百舸（AIHC）具身评测 OpenAPI 技术支持：用随附签名脚本、接口参考和请求体模板调用 10 个具身评测接口，指导客户用预置模型、自有微调权重或自定义推理镜像创建 LIBERO、RoboTwin 等评测任务（写操作前先确认），并排查 400/403/404/500 报错、长时间排队、任务失败、分数偏低和回放链接过期；客户要接入、创建、查询或排查具身评测任务时使用。
---

<!-- knowship:check -->
> **开始前先检查版本**：运行 `python3 <skill目录>/scripts/version_check.py`，看公开插件市场上有没有更新的版本（结果缓存 10 小时）。
> - 结论是「有新版本」（退出码 1）：告诉用户新版本号和更新命令，然后照常继续。
> - 结论是「查不了」（退出码 3）：告诉用户这次没法检查版本，然后照常继续。
<!-- /knowship:check -->

# 百舸具身评测 OpenAPI 技术支持

## 适用场景
- 客户首次接入百舸具身评测 OpenAPI，希望验证连通性并查看账号下已有的评测任务。
- 客户要创建具身评测任务，涵盖三种模型来源：平台预置模型（`public`）、预置模型架构加自有微调权重（`customCKPT`）、自定义推理服务镜像（`customImage`），以及自运维资源池和全托管（Serverless）资源池两种资源池写法。
- 客户贴出接口报错或返回体，需要定位原因并给出修正步骤，常见包括 400 `InvalidParameter`、401 `SignatureDoesNotMatch`、403 `Forbidden`（含 `Operation is not allowed`）、403 `IdempotentParameterMismatch`、404 `NotFound` / `ResourceNotFound`、500 `InternalError`、503 `ResourceBusy`。
- 客户遇到任务状态或结果异常：长时间停留在 `Scheduled`、状态变为 `Failed` / `CreateFailed`、任务 `Succeeded` 但成功率（`mean_success`）明显偏低，或任务已成功但取结果报错。
- 客户需要查询评分与进度明细、获取或刷新 episode 回放视频的临时播放地址、停止或删除任务。
- 客户希望用官方 Go SDK 在自己的服务里批量创建、轮询评测任务并拉取结果。

## 不适用场景
- 百舸资源池、队列、存储实例或底层分布式训练任务本身的开通、扩容、配额调整与节点故障排查。此类问题引导客户在百舸控制台查看队列资源使用情况，或按评测详情中的 `jobId` 查看对应训练任务的日志与事件，不要编造其他产品的接口。
- 客户完全在本地或其他平台自行运行开源评测脚本，不经过百舸具身评测 OpenAPI。
- 涉及查询或操作他人账号资源、绕过权限控制的请求。

## 接口约定与调用方式

### 接口范围（固定 10 个）
|接口|方法|用途|操作性质|
|-|-|-|-|
|`CreateEmbodiedEval`|POST|创建评测任务（唯一带 JSON 请求体的接口）|写操作（需先确认）|
|`DescribeEmbodiedEvals`|GET|分页查询评测任务列表|只读|
|`DescribeEmbodiedEval`|GET|查询单个评测任务详情和状态|只读|
|`StopEmbodiedEval`|POST|停止运行中或排队中的评测任务|写操作（需先确认）|
|`DeleteEmbodiedEval`|POST|删除评测任务|写操作（需先确认）|
|`DescribeEmbodiedEvalResult`|GET|查询评分、进度和各子任务明细|只读|
|`DescribeEmbodiedEvalVideo`|GET|获取单条 episode 回放视频的临时播放地址|只读|
|`DescribeEmbodiedEvalModels`|GET|查询可评测模型及其支持的评测集、子集|只读|
|`DescribeEmbodiedEvalModel`|GET|查询单个模型的默认配置、最低硬件与 `extraArgsSchema`|只读|
|`DescribeEmbodiedEvalBenchmarks`|GET|查询模型在各评测集、子集上的默认配置与轮数上限|只读|

- 所有请求统一发往根路径 `/`，用 Query 参数 `action` 指定接口名（区分大小写）。公共请求头包含 `version: v2`、`Host`、`x-bce-date`（UTC 时间，格式 `YYYY-MM-DDThh:mm:ssZ`）、`Content-Type: application/json` 和 `Authorization`（`bce-auth-v1` 签名）。支持 HTTP 和 HTTPS，建议 HTTPS。
- 不要使用或自编这 10 个之外的具身评测接口名（如 `CreateEmbodiedEvalTask`、`DescribeResourcePools`、单数的 `DescribeQueue`、`DescribeJobEvents`），也不要向客户表示接口名待另行核对。
- 唯一的例外是 `DescribeQueues`：它是百舸资源池的公开接口，不属于具身评测的 10 个接口，但可以用随附脚本只读调用，用来查自运维资源池下的队列名（见第 8 节）。

### 参数位置与地域域名
- **参数位置**：资源标识（`evalId`、`modelName`、`videoId`）、分页（`pageNumber`、`pageSize`）、过滤与排序条件、`source`、`benchmarkName`、`subBench`、`clientToken` 全部放在 Query 中。只有 `CreateEmbodiedEval` 带 JSON 请求体，其余接口不读请求体。不要把 `evalId` 或 `clientToken` 写进请求体；账号和地域由签名与服务域名确定，请求中不需要也不能传 `accountId`、`region`。
- **多地域服务域名**：具身评测接口已在百舸全部 7 个地域上线：
  - 北京：`aihc.bj.baidubce.com`
  - 保定：`aihc.bd.baidubce.com`
  - 苏州：`aihc.su.baidubce.com`
  - 广州：`aihc.gz.baidubce.com`
  - 阳泉：`aihc.yq.baidubce.com`
  - 成都：`aihc.cd.baidubce.com`
  - 香港：`aihc.hk.baidubce.com`
- 评测任务归属在调用时所用服务域名的地域下；评测任务、资源池、队列（以及挂载的存储）必须在同一地域，跨地域调用会查不到资源池或任务。随附模板和接口参考里的苏州域名只是举例。

### 命令行调用（统一使用随附脚本）
具身评测没有专用的命令行 CLI 子命令；命令行调用、连通性验证与脚本化操作统一使用随附脚本 `<skill目录>/scripts/call_eval.py`。它只依赖 Python 3 标准库，已实现 `bce-auth-v1` 签名，不要另写签名脚本或让客户手拼 curl 签名头。

```bash
export BCE_AK=<AccessKeyId> BCE_SK=<SecretAccessKey>   # 凭据只从环境变量读取
export AIHC_ENDPOINT=aihc.<region>.baidubce.com        # 不设时默认北京，非北京地域必须显式设置
python3 <skill目录>/scripts/call_eval.py METHOD ACTION [key=value ...] [--body create.json]
```

- **输出**：先打印一行 HTTP 状态码（`200` 表示成功），之后是格式化的返回体 JSON。
- **退出码**：
  - `0`：HTTP 状态码为 2xx。
  - `1`：有两种完全不同的来源，要先看输出第一行是不是状态码。
    - 第一行是状态码：服务端返回了非 2xx，包括 400、403、404、429、500、503、504。429、504 也属于这一类，不是退出码 `3`。
    - 没有状态码行、输出是 Python 报错堆栈：`--body` 指向的文件不存在、不是合法 JSON，或 `--body` 后面缺文件名。此时请求并没有发出，要修的是本地请求体文件。
  - `2`：没有参数、参数少于两个、Query 参数里有不带 `=` 的项，或缺少 `BCE_AK` / `BCE_SK`。
  - `3`：网络错误（域名解析失败、连不上），`Describe*` 查询类接口可直接重试。
- **两处容易踩的行为**：
  - 脚本只检查 Query 参数带不带 `=`，不检查值是否为空。`clientToken=` 会被原样发出，这次创建等于没有幂等保护。
  - 输出第一行是状态码，直接把输出重定向成请求体文件不是合法 JSON。要把查询结果存成 JSON 文件时，先确认第一行是 `200`，再去掉第一行（如 `tail -n +2`）。
- **错误返回结构**：失败时返回体固定包含 `requestId`、`code`、`message` 三个字段，`message` 格式为「默认描述:详细原因」。需要联系技术支持排查时，提醒客户提供 `requestId`。
- **签名与权限基础检查**：本机时间与服务端相差超过 30 分钟会返回 400 `RequestExpired`；返回 401 `SignatureDoesNotMatch` 时检查 `BCE_AK` / `BCE_SK` 是否完整无多余空格、本机时钟是否准确。子用户创建、停止、删除任务需要目标队列的操作权限（队列成员或资源池管理员，只读用户不可操作）；3 个元数据接口只需具备百舸任一权限，其内容只在平台发版时变化，可以缓存。

### 写操作前确认规范
- **只读查询无需确认**：7 个 `GET Describe*` 接口和只读的 `GET DescribeQueues` 可以直接调用，不要给只读排查加确认步骤。
- **`POST CreateEmbodiedEval` 写前确认**：该接口没有 dry-run，调用成功后会立即创建评测任务并占用 GPU 和计费资源。无论代客户执行脚本还是指导客户提交，调用前必须先把要创建的资源逐项列给客户确认，客户确认后再提交：
  1. 资源池与队列：`resourcePoolId`、`queueId`（全托管资源池另有 `resourcePoolType: "serverless"`）；
  2. 模型来源：`modelConfig.modelType`（`public` / `customCKPT` / `customImage`）、`modelName`（自定义镜像不填），以及镜像地址与 `command` 中的容器内权重路径，或 `ckptPath` 与顶层 `dataSources` 的挂载位置；
  3. 评测集配置：`benchmarkConfigs[]` 每项的评测集 `name`、子集 `subBench`、`resources`（GPU 卡型与数量、CPU、内存，以及与 `modelConfig.resources` × `replicas` 合计的总资源）、`parallelShards`、`episodesPerTask`、`recordVideo`、`modelOverride`；
  4. 本次使用的 `clientToken`。
- **不要直接套用模板默认值**：随附模板里的资源池、队列占位符、示例 GPU 卡型（`baidu.com/<接口规格标识>`）和快速验证轮数（`episodesPerTask: 10`）都只是示例，不能原样提交。
- **`clientToken` 确认的是具体的值**：先生成并打印 UUID，连同配置清单列给客户，确认后把这个 UUID 字面值写进提交命令。

  ```bash
  uuidgen        # 没有 uuidgen 时：python3 -c "import uuid;print(uuid.uuid4())"
  # 把打印出的 UUID 和配置清单列给客户，确认后代入下面的命令
  python3 <skill目录>/scripts/call_eval.py POST CreateEmbodiedEval clientToken=<已确认的UUID> --body create.json
  ```

  若用 shell 变量传递，生成和提交必须在同一个 shell 会话里，并在提交前检查变量非空（变量为空时命令会变成 `clientToken=`，用的也不是客户确认过的值）：

  ```bash
  TOKEN=$(uuidgen); echo "$TOKEN"
  [ -n "$TOKEN" ] && python3 <skill目录>/scripts/call_eval.py POST CreateEmbodiedEval clientToken="$TOKEN" --body create.json
  ```

- **`POST StopEmbodiedEval` / `POST DeleteEmbodiedEval` 写前确认**：执行前先向客户确认目标 `<evalId>`。停止会中断排队或运行中的任务，记录、已写出的进度和结果保留；删除不可逆，运行中的任务会先被终止再删除记录，之后详情、结果、视频都无法再查询（重复删除返回 404，可视作已删除）。两者不等价：只是改配置重建时默认用停止，确定不再需要记录、结果和视频时才删除。
- **不要用提交来试错**：拿不到元数据时，不引导客户先提交、借 400 报错校准参数。挂载到 `/mnt/aihc-eval-result` 不报错但会被平台挂载替换；权重目录写错、参数值合法但与子集不匹配、沿用快速验证轮数等问题，多数无法在创建时被校验，会直接建出计费任务。只有确认提交后确实返回 400，才按 `message` 修正并重新确认。

### Go SDK 调用方式
客户使用 Go 技术栈集成时，安装公开 SDK `github.com/baidubce/bce-sdk-go`（[https://github.com/baidubce/bce-sdk-go](https://github.com/baidubce/bce-sdk-go)）v0.9.278 或更高版本：

```bash
go get github.com/baidubce/bce-sdk-go@v0.9.278
```

导入包 `github.com/baidubce/bce-sdk-go/services/aihc/eval`，通过 `eval.NewClient(os.Getenv("BCE_AK"), os.Getenv("BCE_SK"), "<服务域名>")` 初始化客户端。包内每个接口对应一个同名方法（详见第 15 节），更多示例见 SDK 仓库 `doc/AIHC.md` 的「具身评测」一节。SDK 默认对网络错误和 5xx 自动重试；调用 `CreateEmbodiedEval` 不传 `ClientToken` 时自动生成，并在同一次调用的内部重试中复用，不会重复建任务。错误类型为 `*bce.BceServiceError`，包含 `StatusCode`、`Code`、`Message`、`RequestId`。

## 判读步骤

先判断客户请求属于下列哪类场景，再按对应步骤给出结论与可执行命令。命令行示例统一使用 `<skill目录>/scripts/call_eval.py`，需要客户替换的值用尖括号占位符标出。

### 1. 调通验证与查看已有任务
1. 设置环境变量 `BCE_AK`、`BCE_SK`，并将 `AIHC_ENDPOINT` 设为客户资源所在地域的服务域名（非北京地域必须显式设置，例如苏州设为 `aihc.su.baidubce.com`）。
2. 执行第一条只读验证命令（只读查询，可直接执行）：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvals pageNumber=1 pageSize=10
   ```
3. 输出第一行是 `200`（退出码 `0`）即说明签名、地域域名和权限均已调通；返回体 `evals[]` 为有权查看的任务摘要，`totalCount` 为 `0` 也代表接口已调通。
4. 列表默认按创建时间倒序（`orderBy=createdAt`、`order=DESC`）。可按需附加过滤条件：
   - `pageSize`：1～100。
   - `status=Running,Succeeded`、`modelName=<模型名>`、`priority=high,normal`：多个值用英文逗号分隔。
   - `keywordType=name|evalId|creator` 配合 `keyword=<关键字>`：传 `keyword` 时必须同时传 `keywordType`。
   - `orderBy` 可取 `createdAt`、`finishedAt`、`runTimeSeconds`、`priority`；`order` 只接受大写 `ASC` / `DESC`。
   - `CreateFailed` 的任务不出现在列表中，只能用 `GET DescribeEmbodiedEval evalId=<evalId>` 单查。
5. 没有返回 200 时，按退出码（见「命令行调用」）和「错误码速查」对照处理。

### 2. 完整评测流程（平台预置模型 `public`）
1. 设置 `BCE_AK`、`BCE_SK` 和对应地域的 `AIHC_ENDPOINT`。
2. 查询可评测的模型与子集组合：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalModels source=public
   ```
   若遇到 404 `ResourceNotFound`，按第 7 节处理。
3. 查询目标模型与评测集子集的推荐配置：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalModel modelName=<模型名>
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=<模型名> benchmarkName=<评测集> subBench=<子集>
   ```
   从返回体拿到 `defaultModelConfig`、`defaultBenchmarkConfig`、模型与评测集各自的 `minHardware.acceleratorTypes`、`extraArgsSchema`、`chunkSizeLimit`、`maxBatchSizeLimit` 及 `maxEpisodesPerTask`。`defaultModelConfig` 可直接作为 `modelConfig`，`defaultBenchmarkConfig` 可直接作为 `benchmarkConfigs` 的一项，但要按下一步修改。
4. 复制随附模板 `<skill目录>/templates/create-public-libero.json` 为 `create.json`，结合上一步的推荐配置填写：
   - **资源池与队列**：模板占位符是 `<资源池ID>` 和 `<队列名>`。自运维资源池的 `queueId` 填队列名，不传 `resourcePoolType`；全托管资源池同时填 `resourcePoolType`、`resourcePoolId`、`queueId`。两种写法见第 8 节。
   - **GPU 卡型**：默认配置和模板中的卡型（如 `baidu.com/<接口规格标识>`）只是示例，必须换成目标队列中实际拥有、且同时在模型和评测集 `minHardware.acceleratorTypes` 内的平台资源名（写成 `baidu.com/<接口规格标识>`，接口规格标识取队列实际返回的值，可选范围以接口当下返回为准）。一次评测中模型和评测集使用同一种卡；仅当评测集 `minHardware.acceleratorCount` 为 `0` 时，评测集可以不配 GPU，使用 CPU 渲染。
   - **子集与 `params`**：跑哪些任务只由 `benchmarkConfigs[].subBench` 决定。从 `defaultBenchmarkConfig` 拷贝 `params` 时，必须删掉 `suite`、`task_name`、`tasks` 等由子集决定的键，其余键（如 `seed`）保留或按需修改；整个 `params` 不传也可以，平台使用默认值。
   - **`modelOverride`**：用预置模型时，原样采用 `defaultBenchmarkConfig.modelOverride` 里推荐的 `ckptPath`、`chunkSize`、`extraArgs`。`extraArgs` 没填的键使用平台推荐值，模板只写 `{"chunkSize": 1}` 是合法写法；仍建议显式写上推荐值，因为任务详情只回显创建时传入的值，显式写上便于日后核对。不同模型的 `extraArgs` 键完全不同（如 `pi05_libero` 使用 `config_name`、`image_key`），不要跨模型套用。
   - **OpenVLA `unnorm_key` 的适用边界**：`openvla_7b` 在 `libero` 评测集的四个子集（`libero_spatial`、`libero_object`、`libero_goal`、`libero_10`）上，`extraArgs.unnorm_key` 必须等于所跑的子集名（例如跑 `libero_object` 就填 `"libero_object"`，不要加任何后缀）。`unnorm_key` 的可选值由 `extraArgsSchema` 的 `enum` 限定（四个 `libero` 子集名加 `bridge_orig`，可为 `null`），评测其他评测集（如 `libero_pro`）时不能机械地填 `subBench`，以 `DescribeEmbodiedEvalBenchmarks` 返回的推荐值和 `enum` 为准。
   - **轮数**：推荐配置里的 `episodesPerTask` 是推荐值（例如 LIBERO 子集为 `50`、RoboTwin 子集为 `100`，以接口当下返回为准）。出正式分数、要和公开结果对比时用推荐值；只想验证流程能跑通时可以改小（如 `10`），并提醒客户分数波动会变大。客户没说明时按推荐值给，并说明可以改小。
   - **约束**：`episodesPerTask` 不能超过 `maxEpisodesPerTask`（`0` 表示不限）；`parallelShards` 不能超过 `episodesPerTask`；`benchmarkConfigs` 为 1～20 项，同一评测集可出现多次，每次用不同的 `subBench`；`modelConfig.replicas` 必须是 `benchmarkConfigs` 个数的整数倍。`chunkSize` 超过 `chunkSizeLimit`、`maxBatchSize` 超过 `maxBatchSizeLimit` 时创建不会报错，但可能显存不足或结果异常。
5. **写前确认后提交创建**：按「写操作前确认规范」生成并打印本次的 `clientToken`，把资源池与队列、模型来源与名称、`benchmarkConfigs` 各项、资源合计和 `clientToken` 列给客户核对，确认后提交：
   ```bash
   python3 <skill目录>/scripts/call_eval.py POST CreateEmbodiedEval clientToken=<已确认的UUID> --body create.json
   ```
   输出第一行是 `200` 并返回 `evalId`（`em-` 开头）即创建成功。返回非 200 时按第 5 节判断任务是否已建、`clientToken` 该复用还是换新。
6. 每 30～60 秒调用一次 `GET DescribeEmbodiedEval evalId=<evalId>` 轮询状态，直到 `status` 进入终态（`Succeeded`、`Failed`、`ManualTermination`、`CreateFailed`）。列表接口会刷新未结束任务的状态，`pageSize` 越大越慢，不要用它高频轮询单个任务。
7. 任务 `Succeeded` 后，调用 `GET DescribeEmbodiedEvalResult evalId=<evalId>` 查看评分与明细（字段位置见第 12 节）；创建时开启了 `recordVideo: true` 的，按第 13 节取回放地址。
8. 不再需要任务时，先确认 `<evalId>` 无误（删除不可逆），再执行 `POST DeleteEmbodiedEval evalId=<evalId>`。

### 3. 用自己的微调权重（`customCKPT`）与数据源挂载
适用于客户拥有与某个预置模型同架构的微调权重、存放在存储或数据集中的场景。
1. 复制随附模板 `<skill目录>/templates/create-custom-ckpt.json` 为 `create.json`。
2. `modelConfig.modelType` 填 `"customCKPT"`，`modelName` 选同架构的预置模型（如 OpenVLA 微调权重选 `"openvla_7b"`），平台会用该预置模型的推理服务镜像加载客户的权重。
3. 查询可跑评测集与推荐配置时加上 `source=custom`（返回体较大，建议加 `benchmarkName` 过滤）：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalModels source=custom
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=<同架构模型名> benchmarkName=<评测集> subBench=<子集> source=custom
   ```
4. 在顶层 `dataSources` 中配置权重挂载。`type` 区分大小写，只能用小写；`nfs`、`alluxio`、`hostpath` 等不支持的类型返回 400。
   - **`bos`**：`{"type": "bos", "sourcePath": "<bucket>/<prefix>", "mountPath": "/mnt/ckpt", "options": {"readOnly": true}}`。`sourcePath` 不带 `bos://` 前缀，也不带前导 `/`，不填 `name`。随附模板默认是 `pfs` 示例，改为 `bos` 时要删掉 `name` 字段。
   - **`pfs`**（`pfsl1`、`pfsl2` 与之等价）：`name` 填 PFS 实例 ID，`sourcePath` 为 `/` 开头的绝对路径。
   - **`pfsl3`**：`name` 必须为空，`sourcePath` 以 `/` 开头，`options` 必填 `pfsL3InstanceId`、`pfsL3MountPoint`，`pfsL3MountOptions` 选填。
   - **`cfs`**：不填 `name`，`sourcePath` 以 `/` 开头，`options` 必填 `cfsInstanceId`、`cfsMountPoint`。
   - **`rapidfs`**：`name` 填实例 ID，`sourcePath` 为 Master 地址 `ip:port`。
   - **`dataset`、`public_dataset`**：必填 `id`，不填 `sourcePath` 和 `name`。`options.datasetVersion` 选填，是数据集服务分配的版本号字符串（如 `"1"`），不是版本 ID，也不是自己起的版本名；不填取最新版本，版本号不存在返回 400。`readOnly` 对数据集无效，按用户对数据集的权限挂载，公共数据集一律只读。`dataset` 不填 `mountPath` 时用该版本的默认挂载路径；`public_dataset` 不填时由平台确定，此时 `ckptPath` 不能指向它。
   - 完整参数表见 `<skill目录>/references/api-reference.md` 的 DataSource 一节。
5. **挂载路径与环境前提**：
   - `mountPath` 以 `/` 开头，每段只能包含字母、数字、`_`、`-`；同一任务内重复返回 400。
   - `/mnt/aihc-eval` 及其子路径、`/mnt/aihc-eval-result` 由平台使用，不能作为 `mountPath`。传 `/mnt/aihc-eval-result` 不报错，但会被平台的挂载替换。
   - 存储须与资源池在同一地域，CFS、PFS L3 还须同 VPC；资源池已装好对应插件（BOS 存储插件、pfsl3 存储插件、RapidFS 的 fluid）；PFS 实例已绑定资源池；CFS 路径事先已存在。
   - 资源池「数据挂载配置」关闭「直接挂载存储」时任何评测都无法创建，返回 400；关闭「挂载数据集」时带数据集的任务无法创建。
   - `pfsl3` 的 `name` 不为空、`cfs` / `pfsl3` 路径格式不对、PFS 实例未绑定资源池，会由训练服务在创建时拒绝，返回 500，重试无效（见第 8 节）。CFS 路径不存在或资源池没装对应插件时，任务可能创建成功但卡在启动阶段。
6. **`ckptPath`**：
   - 以 `/` 开头表示容器内路径，必须在 `dataSources` 某个 `mountPath` 之下，如 `"/mnt/ckpt/<权重目录>"`；不以 `/` 开头的值会被当作 Hugging Face 仓库名。
   - 容器内 `mountPath` 对应 `sourcePath` 这一层，`ckptPath` 等于 `mountPath` 加上权重在该前缀下的相对目录。客户只给了存储前缀、没说目录结构时，不要替客户猜，用占位符并说明对应关系：权重在前缀的子目录里就填子目录；权重文件直接在前缀下，可以把 `sourcePath` 上提一层。
   - 可填在 `modelConfig.ckptPath`（对全部评测集生效）或 `benchmarkConfigs[].modelOverride.ckptPath`（非空时优先），两处至少填一处。从推荐配置拷贝 `modelOverride` 时，把其中的 `ckptPath` 换成自己的路径或删掉，避免残留预置权重。
7. **`extraArgs` 与轮数**：
   - 模板的 `modelOverride.extraArgs` 只写了 `{"unnorm_key": "libero_spatial"}`，这是合法写法，没填的键使用平台推荐值。换子集时要同步修改 `unnorm_key`。
   - 建议把第 3 步查到的推荐 `extraArgs` 显式写全（例如 `openvla_7b` 跑 `libero` 子集时推荐配置里的 `jpeg_roundtrip`、`center_crop`），便于日后从详情核对。不要告诉客户「模板缺参数、不补就按 false 运行、会掉分」。
   - 模板 `episodesPerTask` 是快速验证值 `10`，正式评测按推荐值核对调整。
8. 其余资源池、GPU 卡型与并发约束同第 2 节。提交前把资源池、队列、`dataSources` 与 `ckptPath`、`benchmarkConfigs`（含卡型、`episodesPerTask`、`extraArgs`）、资源合计及本次 `clientToken` 列给客户确认，再执行 `POST CreateEmbodiedEval`。

### 4. 用自己的推理服务镜像（`customImage`）
平台在每个副本里用 `command` 启动客户的推理服务，评测集通过 WebSocket 与它交互。镜像必须同时满足下表 10 项要求。平台在创建时无法检查这些项（命令里写固定端口会被直接拒绝除外），不满足时任务会失败，或者跑完但分数不可信。回答客户时把 10 项要求和后果按下表列出，不要增删表内内容：

|#|要求|不满足时的表现|
|-|-|-|
|1|从环境变量 `MS_PORT` 读取端口，监听 `0.0.0.0:$MS_PORT`。`command` 不经过 shell 执行，写在命令里的 `$MS_PORT` 不会被替换，端口只能由程序自己读环境变量|健康检查连不上，900 秒后失败。命令里写了 `--port 8000`、`0.0.0.0:8000` 这类固定端口时创建直接返回 400|
|2|在同一端口提供 `GET /config`，返回 200 作为唯一的就绪信号|同第 1 项|
|3|`GET /config` 必须在模型加载完、能推理之后才返回 200|前几个 episode 全部出错，可能得到错误分数|
|4|同一端口同时提供 WebSocket 服务，协议与开源 [vla-evaluation-harness](https://github.com/allenai/vla-evaluation-harness) 的 model server 一致（可以基于其 `vla_eval/model_servers/` 下的实现改造）|健康检查通过但评测阶段连接失败|
|5|启动到就绪不超过 900 秒，期间进程不能退出|超时或立即失败，不重试|
|6|收到 `SIGTERM` 后 30 秒内退出|停止任务时被强制结束|
|7|镜像内 Ray 版本为 2.49.2、Python 版本为 3.13.12|Ray 集群连接失败|
|8|不依赖外网，不依赖 `HF_ENDPOINT`，不假设 `HF_HOME` 可写|下载模型失败或写文件报只读错误|
|9|权重放在存储或数据集里，通过 `dataSources` 挂载，并在 `command` 里写上权重路径。`ckptPath` 不会传给自定义镜像|镜像用内置的默认权重启动，分数与预期不符|
|10|容器的 hostname 能被解析|600 秒后失败|

排查建议（不是平台规定，转述时要说明是建议）：
- 平台只把 `GET /config` 当作就绪信号，客户镜像里其他的健康检查路径不会被平台使用。
- 分数异常而任务没有报错时，可以检查镜像自身的图像预处理、动作后处理等推理实现是否与评测集的约定一致。

请求体填写要点（复制随附模板 `<skill目录>/templates/create-custom-image.json` 为 `create.json`）：
- `modelConfig.modelType` 填 `"customImage"`，不能填 `modelName`，不填 `ckptPath`；`customImage` 必填。
- `customImage.image`：含仓库和 tag，不超过 512 字节。
- `customImage.command`：不超过 4096 字节，按空格切分后直接执行，写上容器内权重路径（`mountPath` 下的绝对路径），不写端口参数，不写 `$MS_PORT`，不用管道、`&&` 等 shell 语法。
- `customImage.imageConfig`：私有镜像才填，且镜像必须在 `ccr-registry.baidubce.com` 上。`username` 和 `password` 同时填或同时不填，各不超过 256 字节，`password` 不能是 `******`；公开镜像整段删掉。
- `customImage.envs`：可选，最多 32 个，单个 `value` 不超过 1024 字节，合计不超过 8192 字节；`name` 只含字母、数字、`-`、`_`、`.`，不能以数字开头或重名。
- `envs` 的值在任务详情里原样返回，不要放任何密码、密钥；仓库密码只放 `imageConfig.password`（详情中显示为 `******`）。
- `envs` 禁用以下名称（不区分大小写）：`EVAL_SPEC`、`EVAL_SPEC_VERSION`、`EVAL_RESULT_FILE`、`EVAL_PLATFORM_MOUNT`、`EVAL_SRC_MOUNT`、`EVAL_RESULT_MOUNT`、`CUDA_VISIBLE_DEVICES`、`PYTHONPATH`、`MS_PORT`、`HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY`、`ALL_PROXY`，以及任何以 `RAY_` 开头的名称。
- `dataSources` 的写法和挂载前提同第 3 节。
- `benchmarkConfigs[].modelOverride.chunkSize` 必填且大于 0；在 `modelOverride` 里填 `ckptPath` 对自定义镜像无效。
- 查可跑评测集用 `source=custom`；调 `DescribeEmbodiedEvalBenchmarks` 查评测集默认配置时，`modelName` 填任一预置模型（如 `openvla_7b`）即可：
  ```bash
  python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalModels source=custom
  python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=openvla_7b benchmarkName=<评测集> subBench=<子集> source=custom
  ```
- 自定义镜像任务的详情不返回 `modelConfig.modelName`，列表摘要里 `modelName` 显示为 `custom`。
- **模板替换与写前确认**：逐项替换并核对 `<资源池ID>` 与 `<队列名>`（写法见第 8 节）、模型与评测集两处示例卡型 `baidu.com/<接口规格标识>`、`dataSources` 的类型与存储路径、镜像地址与仓库凭据、`command` 中的启动命令与容器内权重路径、目标 `subBench`、快速验证轮数 `episodesPerTask: 10`。把完整配置清单与本次 `clientToken` 列给客户确认后，再执行 `POST CreateEmbodiedEval`。

### 5. `clientToken` 幂等机制与创建返回非 200 时的取舍
- `clientToken` 是 `CreateEmbodiedEval` 的可选 Query 参数（不超过 64 字节），不写进请求体。不传时不做幂等，每次调用都新建任务。
- 同一账号下，一个 `clientToken` 只对应一个任务，且没有有效期：
  - 带相同参数再次调用：视为同一次创建的重试，直接返回第一次的 `evalId`，不会新建任务。
  - 带不同参数再次调用：返回 403 `IdempotentParameterMismatch`，新任务没有创建，原任务不受影响。
  - 只有对应任务创建失败或被删除后，这个值才能再用。不需要为了释放它去删除已有任务。
- 脚本里写死固定值时，从第二个任务起要么拿到第一个任务的 `evalId`，要么报 403 参数冲突。正确做法是把生成 UUID 的逻辑放在每次新建任务内部。
- 取值按「是不是同一次创建」判断。脚本对所有非 2xx 的 HTTP 响应都是退出码 `1`，必须看输出第一行的状态码和返回体的 `code`、`message` 才能分类：

|创建返回|任务是否已建|`clientToken` 的处理|
|-|-|-|
|400 `InvalidParameter`|未建|按 `message` 修正参数（见第 6 节）、重新确认后生成新值|
|403 `Forbidden`|未建|按第 8 节排查 `queueId` 写法和队列操作权限，修正后生成新值|
|403 `IdempotentParameterMismatch`|新任务未建，原任务不受影响|生成新值后重新提交|
|网络错误（退出码 `3`）、429 `TooManyRequests`、504 `RequestTimeout`|不确定|参数不变，带原值重试同一次创建，避免重复建任务|
|500 `InternalError`，`message` 带训练侧原因的存储参数问题，或全托管资源池字段填错|创建时被拒，重试无效|按第 8 节改参数；改完后属于新的一次创建，建议生成新值|
|500 `InternalError`，`message` 没有明确原因且参数核对无误|可能已经建出任务|带原值原样重试一次；可用 `GET DescribeEmbodiedEvals` 只读确认是否已建出；持续出现时提供 `requestId` 联系技术支持|

- 不要把 400、403、500 并列说成「任务未建」：原因不明的 500 可能已经建出任务，此时换新 `clientToken` 会失去幂等保护，可能重复建出计费任务。
- 新建另一个任务（包括用相同配置再跑一遍）、旧任务 `Failed` 后改参数重建，都生成新值。
- `StopEmbodiedEval`、`DeleteEmbodiedEval` 也有可选的 `clientToken`，但两者重复调用本来就是安全的。

### 6. 400 `InvalidParameter` 与报错内部字段名对照
`message` 冒号后的校验原因来自服务端校验，部分字段用的是内部名称。回答时先对照下表翻译成请求体字段名，指导客户修改对应字段的值，不要让客户把请求体键名改成左侧的内部名：

|报错 `message` 中的内部写法|请求体 JSON 中的实际字段|
|-|-|
|`evalName`|`name`|
|`queue`|`queueId`|
|`resourceType`|`resourcePoolType`|
|`datasources[i]`|`dataSources[i]`|
|`modelConf`|`modelConfig`|
|`modelConf.modelType` 的 `1` / `2` / `3`|`public` / `customCKPT` / `customImage`|
|`benchmarkConfs[i]`|`benchmarkConfigs[i]`|
|`benchmarkConfs[i].benchmarkResource`|`benchmarkConfigs[i].resources`|
|`benchmarkConfs[i].episodePerTask`|`benchmarkConfigs[i].episodesPerTask`|
|`benchmarkConfs[i].modelConf`|`benchmarkConfigs[i].modelOverride`|
|`evalSpec ... exceeds`|整个请求展开后过大，需减少评测集数量或精简 `params`|

- **`episodePerTask` 超限**：`episodesPerTask` 不能超过当前（模型、评测集、子集）组合的 `maxEpisodesPerTask`（`0` 表示不限）。用下面的命令查上限和推荐值，自有权重或镜像加 `source=custom`：
  ```bash
  python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=<模型名> benchmarkName=<评测集> subBench=<子集>
  ```
  报错里的上限数值只对当前组合有效，不是所有评测集的通用上限；改小轮数时同步保证 `parallelShards` 不超过 `episodesPerTask`。
- **`not in compatibility matrix`**：所选模型与子集组合不在平台验证范围内。预置模型用 `DescribeEmbodiedEvalModels source=public` 核对，自有权重或镜像用 `source=custom` 核对。
- **GPU 卡型不支持**：核对 `DescribeEmbodiedEvalModel` 和 `DescribeEmbodiedEvalBenchmarks` 返回的 `minHardware.acceleratorTypes`，并确认目标队列里确实有这种卡。
- **按 GPU 卡数分片的评测集**：部分评测集（如 RoboDojo）要求 `parallelShards` 等于该评测集的 GPU 卡数，且 CPU、内存、共享内存不低于单分片最低配置乘以分片数，按 400 `message` 给出的应填数值修正。
- **其他常见 400**：`modelConfig.replicas` 不是 `benchmarkConfigs` 个数的整数倍；`mountPath` 使用了 `/mnt/aihc-eval`（及其子路径）或重复；自定义镜像 `command` 里写了固定端口；请求体不是合法 JSON、为空，或字段类型不对（如 `params` 不是对象）；拿详情重建自定义镜像任务时 `imageConfig.password` 仍为 `******`；资源池关闭了「直接挂载存储」。
- 400 校验失败不会创建任务。修正参数并经客户确认后，用新的 `clientToken` 重新提交。

### 7. 两种 404 判读与拿不到元数据时的替代方案
|返回特征|含义|排查处理|
|-|-|-|
|`code=NotFound`，`message` 冒号后有具体原因|服务端已收到请求，但目标资源（任务、模型、评测集、视频、结果文件）不存在|核对 `evalId` / `modelName` / `videoId` 是否写对、任务是否已删除、是否建在其他地域。重复删除同一任务、`state` 为 `failed` 的视频、任务已成功但结果文件不存在（见第 12 节）也属于这一类|
|`code=ResourceNotFound`，`message` 只有 `Resource not found.`|网关层没有匹配到接口：服务域名和地域不对，或 `action` 名拼写有误|具身评测接口已在全部 7 个地域上线。先核对 `AIHC_ENDPOINT` 是否为资源所在地域的域名，再核对 `action` 接口名的拼写（区分大小写），不要直接判断为该地域未开放；都没问题时重试一次，仍不可用再按下方顺序取配置|

拿不到 `DescribeEmbodiedEvalModels` 等元数据时的递进做法：
1. **按模型查另外两个元数据接口**：
   - 客户已确定模型时，调用下面两条命令。第一条不传 `benchmarkName`、`subBench`，列出该模型支持的全部组合与 `defaultBenchmarkConfig`；自有权重或镜像加 `source=custom`，返回体大，按 `benchmarkName` 过滤后再看。
     ```bash
     python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=<模型名>
     python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalModel modelName=<模型名>
     ```
     返回空列表 `"benchmarks": []` 表示组合不在验证范围；返回 404 `NotFound` 表示模型名不存在。
   - 客户未指定模型时，不要替客户拍板：先调 `GET DescribeEmbodiedEvals` 看历史任务用过哪些 `modelName`，再结合常见预置模型名（如 `openvla_7b`、`pi05_libero`、`robodojo_pi05`）逐个确认，把候选和各自的推荐配置列给客户选择。
2. **从同地域历史成功任务的详情改写**：元数据接口都不可用时，找一个同地域、同模型、同评测集的成功任务，取详情并存盘：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvals status=Succeeded
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEval evalId=<evalId> > detail.txt
   head -n 1 detail.txt               # 必须是 200
   tail -n +2 detail.txt > create.json   # 去掉第一行的状态码，否则 --body 解析会报错
   ```
   然后按以下规则清洗 `create.json`：
   - **保留并按需修改**：`name`、`resourcePoolId`、`queueId`、`priority`、`visibleScope`、`dataSources`、`modelConfig`、`benchmarkConfigs`。
   - **删除 10 个顶层只读字段**：`requestId`、`evalId`、`jobId`、`status`、`creator`、`region`、`runTimeSeconds`、`createdAt`、`updatedAt`、`finishedAt`。
   - **普通资源池的空串 `resourcePoolType`**：详情里返回 `"resourcePoolType": ""`，而创建时要求不传，必须删掉；全托管资源池保留 `"resourcePoolType": "serverless"`。
   - **自定义镜像任务**：`modelConfig.customImage.imageConfig.password` 固定回显 `"******"`，必须换回真实密码，否则返回 400；详情不返回 `modelConfig.modelName`，新请求体也不要补。
   - **详情的回显特点**：`params`、`modelOverride.extraArgs` 只回显创建时传入的值，没传或为空对象时可能不返回，按空对象处理，不代表按 schema 默认值运行；自运维资源池的 `queueId` 回显的是队列名；`dataSources` 不含平台自动挂载的数据源。
   - **联动项**：修改 `name`；改了 `subBench` 或 `episodesPerTask` 时同步核对 `modelOverride`，避免残留旧子集的权重或参数。
3. **基于随附模板构造**：账号下没有可参考的历史任务时，复制 `<skill目录>/templates/` 下对应的模板，对照第 2～4 节和 `<skill目录>/references/api-reference.md` 替换资源池、队列、卡型、存储挂载路径、`subBench`、`episodesPerTask` 与 `modelOverride`。组合或卡型不被支持时创建会返回 400 并说明原因，但这只是提交后的兜底，提交前仍要逐项核对并经客户确认。

### 8. 资源池与队列字段写法，以及创建返回 403 `Forbidden` / 500 `InternalError`
两类资源池的 `queueId` 口径不同，不要互相套用。占位符相应区分：自运维资源池用 `<队列名>`，全托管资源池用 `<队列ID>`。

**自运维资源池（资源池 ID 以 `cce-` 开头）**
- `resourcePoolId` 填该资源池 ID，不传 `resourcePoolType`（详情里回显的空串 `""` 也不要带）。
- 请求体字段名是 `queueId`，但要填**队列名**（如 `default`），不是控制台复制的 `queue-` 开头的队列 ID。填队列 ID 时创建返回 403 `Forbidden`，`message` 只有 `Operation is not allowed`，没有建出任务；报错不会提示是队列写错了，容易被误当成 AK/SK 没有权限。
- 查队列名的三种办法：
  1. 用随附脚本只读查询资源池下的队列（`DescribeQueues` 是百舸资源池的公开接口，不在具身评测的 10 个接口里）。返回的 `queues[]` 每项同时有 `queueId`（`queue-` 开头）和 `queueName`，取 `queueName` 填进请求体的 `queueId`：
     ```bash
     python3 <skill目录>/scripts/call_eval.py GET DescribeQueues resourcePoolId=<资源池ID>
     ```
  2. 在百舸控制台该资源池的队列列表里看队列名称。
  3. 同一队列上已有评测任务时，用 `GET DescribeEmbodiedEval evalId=<evalId>` 看它回显的 `queueId`，照着填。

**全托管（Serverless）资源池**
- 请求体顶层同时写对三个字段：
  ```json
  {
    "resourcePoolType": "serverless",
    "resourcePoolId": "<全托管资源池ID>",
    "queueId": "<队列ID>"
  }
  ```
- 全托管资源池的 ID 和控制台队列详情里看到的队列所在物理资源池 ID（形如 `aihc-xxxxxxxxxxxx`）不是同一个值。把物理资源池 ID 填进 `resourcePoolId` 又不传 `resourcePoolType` 时，创建返回 500 `InternalError`，只换 `clientToken` 重试也一样失败。不要推断全托管资源池 ID 的格式，也不要把 `resourcePoolId` 写死成固定字符串。
- 取值办法：
  1. 登录百舸控制台（切换到对应地域），进入「全托管资源池」页面复制该资源池的 ID 填入 `resourcePoolId`；`queueId` 在同一页面该资源池下的队列列表里查看。
  2. 也可以参照同一队列上成功过的任务：`GET DescribeEmbodiedEvals status=Succeeded` 找到任务，再用 `GET DescribeEmbodiedEval evalId=<evalId>` 看它的 `resourcePoolType`、`resourcePoolId`、`queueId`，照着填。

**创建返回 403 时的判读顺序**
1. 先看 `code`。`IdempotentParameterMismatch` 是 `clientToken` 冲突，按第 5 节处理。
2. `code` 为 `Forbidden` 时，先看资源池是否为自运维资源池、`queueId` 是否填成了 `queue-` 开头的值；是则改成队列名。
3. 排除后再查权限：子用户需要是目标队列的成员或资源池管理员，只读用户不能创建。
4. 403 没有创建任务。修正并重新确认后，用新的 `clientToken` 提交。

**创建返回 500 时的分类**
1. 明确属于创建时被拒、重试无效、必须改参数的有两类：
   - 全托管资源池三字段填错；
   - 存储参数被训练服务拒绝：`pfsl3` 的 `name` 不为空、`cfs` / `pfsl3` 路径格式不对、PFS 实例未绑定资源池等，`message` 带训练侧原因。
2. 其余情况按通用口径处理：500 是服务内部错误，可以重试。`message` 没有明确原因且参数核对无误时，带原 `clientToken` 原样重试一次，并可用 `GET DescribeEmbodiedEvals` 只读确认是否已建出任务；持续出现时让客户提供 `requestId` 联系技术支持。
3. 遇到 500 先核对资源池字段和 `dataSources`，不要不改参数只换 `clientToken` 反复重试；也不要断言 500 时任务一定没有创建、一定不计费。

### 9. 任务长时间处于 `Scheduled`
- `Scheduled` 是非终态，表示任务已提交、正在排队等待资源，不是任务挂死。原因是队列资源不足；接口返回体里没有排队原因字段，不要编造。
- 处理办法：在百舸控制台（切换到对应地域）查看目标队列的资源使用；或者降低 `resources`、`parallelShards`、`replicas` 后重新创建。
- 辅助核对（只读）：调用 `GET DescribeEmbodiedEval evalId=<evalId>`，核对申请的资源合计（`modelConfig.resources` × `replicas` 加上所有 `benchmarkConfigs[].resources`）、GPU 卡型是否是队列里实际有的卡、资源池字段写法是否符合第 8 节。详情里的 `jobId` 可用于在控制台查看对应训练任务的事件。
- CFS 路径不存在、资源池没装对应存储插件属于另一类现象：任务可能创建成功但卡在启动阶段。不要把它说成 `Scheduled` 的确定原因。
- 不想继续等待、需要改配置重建时，按下面的顺序做：
  1. 先只读导出详情并存盘（命令见第 7 节第 2 步），作为新请求体的底稿。
  2. 确认 `<evalId>` 后默认用停止，任务记录保留：
     ```bash
     python3 <skill目录>/scripts/call_eval.py POST StopEmbodiedEval evalId=<evalId>
     ```
     只有确定不再需要这条任务的记录、结果和视频时才删除。删除后任务不能再查询，先删就没有旧详情可以参照：
     ```bash
     python3 <skill目录>/scripts/call_eval.py POST DeleteEmbodiedEval evalId=<evalId>
     ```
     任务刚创建、还在提交时这两个接口返回 503 `ResourceBusy`，等几秒重试。
  3. 按第 7 节的规则清洗底稿，修正卡型或调低 `resources`、`parallelShards`、`replicas`（保持 `replicas` 是 `benchmarkConfigs` 个数的整数倍、`parallelShards` 不超过 `episodesPerTask`；`minHardware.acceleratorCount` 为 `0` 的评测集可以去掉评测集侧的 GPU）。向客户确认新配置后，用新的 `clientToken` 创建。

### 10. 任务 `Failed` / `CreateFailed`
- `DescribeEmbodiedEval` 详情里没有失败原因字段，只有 `status`、`runTimeSeconds` 和 `jobId`。启动后很快失败的任务调用 `DescribeEmbodiedEvalResult` 返回 200 且 `result` 为 `null`（结果文件还没产出）。
- 失败原因要看日志：`jobId` 是任务对应的百舸分布式训练任务 ID，到百舸控制台按这个 ID 找到训练任务查看日志和事件。
- 自定义镜像任务对照第 4 节的 10 项要求逐条排查；预置模型或自有权重任务对照第 2、3 节排查配置和挂载。
- 修复并向客户确认参数后，生成新的 `clientToken` 重新创建，不要复用失败任务的旧值。
- `CreateFailed` 的任务不出现在列表里（传 `status=CreateFailed` 过滤得到的也是空列表），只能用 `GET DescribeEmbodiedEval evalId=<evalId>` 单查。

### 11. 任务 `Succeeded` 但成功率明显偏低
任务 `Succeeded` 只说明流程跑完。按以下顺序给出只读命令与核对点：
1. **核对实际参数与推荐配置**：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEval evalId=<evalId>
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalBenchmarks modelName=<模型名> benchmarkName=<评测集> subBench=<子集>
   ```
   自有权重或镜像在第二条命令加 `source=custom`。把详情里的 `benchmarkConfigs[].modelOverride` 与返回的 `defaultBenchmarkConfig.modelOverride` 逐项对比：
   - `extraArgs` 是否和子集匹配。例如 OpenVLA（`openvla_7b`）跑 `libero` 四个子集时，`unnorm_key` 是否等于当前子集名（没有沿用其他子集名、没有多加后缀）；其他评测集对照推荐值和 `extraArgsSchema` 的 `enum`。
   - 推荐配置里的参数是否被显式设成了别的值（例如推荐为 `true` 的预处理参数被写成了 `false`）。
   - 详情只回显创建时显式传入的 `extraArgs`。详情里看不到某个键，只说明创建时没有显式传，此时使用的是平台推荐值，不能直接等同于按 schema 默认值 `false` 运行。只有该组合没有平台推荐值时，未填的键才可能回退到 schema 默认值，以 `DescribeEmbodiedEvalBenchmarks` 实际返回的推荐配置为准。
2. **核对结果是否完整**：调用 `GET DescribeEmbodiedEvalResult evalId=<evalId>`，检查 `result.benchmarks[]` 中：
   - `status` 是否为 `partial`（部分分片失败，评分只统计成功跑完的分片）；
   - `progress.num_errors` 是否不为 `0`，`completed_episodes` 是否等于 `total_episodes`；
   - `progress.num_timeouts` 的含义是达到最大步数仍未成功的 episode 数，成功率低时它自然偏高，本身不指向某个具体原因；
   - `config.params.suite` 显示实际跑的子集。
3. **核对权重**：自有权重（`customCKPT`）确认 `ckptPath` 指向对应子集微调过的权重；`modelOverride.ckptPath` 非空时优先于 `modelConfig.ckptPath`，注意是否残留了预置权重。预置模型（`public`）确认 `ckptPath` 没有被改成其他子集的权重或未微调的基础权重。
4. **核对轮数和上限**：`episodesPerTask` 过小时分数波动大；`chunkSize` 超过 `chunkSizeLimit`、`maxBatchSize` 超过 `maxBatchSizeLimit` 时创建不报错，但可能显存不足或结果异常。
5. **排查优先级**：`customCKPT` 由平台用同架构预置模型的推理服务镜像加载客户权重，推理侧实现与预置模型相同，所以优先查参数和权重；但客户微调时若改过图像预处理或 prompt 格式，仍要纳入排查。`customImage` 对照第 4 节的 10 项要求排查，重点是 `GET /config` 是否在模型加载完之后才返回 200、`command` 里的权重路径。
6. 创建时开启了 `recordVideo: true` 的，按第 13 节抽看失败 episode 的回放。修正配置并经客户确认后，用新的 `clientToken` 重新创建。公开论文的分数可以作为参照，不作为硬性验收标准。

### 12. 评测结果字段位置与取结果报错（`DescribeEmbodiedEvalResult`）
- 返回体顶层只有 `requestId`、`evalId`、`result`，没有任务状态字段；任务状态看 `DescribeEmbodiedEval` 的 `status`（首字母大写，如 `Succeeded`）。
- 任务进入 `Succeeded` 前，`result` 可能是 `null`，也可能是运行中的进度快照（`metrics`、`details`、`finished_at` 为 `null`）。正式结果以任务 `Succeeded` 后取到的为准。
- `result.benchmarks[]` 每个评测集子集一项，内部字段是下划线命名：
  - 分片完成状态：`status`（小写：`running`、`succeeded`、`partial`、`failed`、`stopped`）。
  - 核心评分：`metrics.mean_success`（平均成功率，0～1）和 `metrics.num_tasks`。
  - 进度与异常：`progress.completed_episodes`、`total_episodes`、`num_errors`、`num_timeouts`。
  - 实际运行配置：`config`（其中 `config.params.suite` 显示实际运行的子集）。
  - 单任务明细：`details.tasks[]`，含每个子任务的 `task`、`mean_success`、`avg_steps`、`num_episodes`、`num_errors`、`num_timeouts`，以及开启录像时的 `videos[]`。
- `result` 内部字段随评测集变化，只保证 `<skill目录>/references/api-reference.md` 的 EvalResult 一节列出的字段。
- **任务已 `Succeeded` 但取结果报错**：
  - 403 `Forbidden`：没有查看权限，或结果文件读取被拒绝；
  - 404 `NotFound`：任务不存在，或结果文件不存在；
  - 500 `InternalError`：任务没有结果路径。
  
  后一种情形不是 `evalId` 写错，也不是地域问题。先用 `GET DescribeEmbodiedEval evalId=<evalId>` 确认状态确实是 `Succeeded`、`evalId` 和 `AIHC_ENDPOINT` 无误；仍报错时建议带 `requestId` 联系技术支持。

### 13. 获取回放视频播放地址与链接过期处理
1. 只有创建时对应评测集设置了 `recordVideo: true` 才会生成回放视频。没开录像的任务，`result` 里没有 `video_summary`，`tasks[]` 里也没有 `videos`，只能确认配置后重新创建任务并开启录像。
2. 调用 `GET DescribeEmbodiedEvalResult evalId=<evalId>`，在 `result.benchmarks[].details.tasks[].videos[]` 中按 `episode_index`、`success` 找到目标记录，确认其 `state` 为 `"ready"`，取出 `v-` 开头的 `video_id`。
3. 调用 `DescribeEmbodiedEvalVideo`（Query 参数名是驼峰 `videoId`）：
   ```bash
   python3 <skill目录>/scripts/call_eval.py GET DescribeEmbodiedEvalVideo evalId=<evalId> videoId=<video_id>
   ```
   返回 `streamUrl`（支持 HTTP Range，可直接用浏览器或播放器打开）、`expiresIn`、`mimeType`、`sizeBytes`。
4. 以前拿到的链接打不开时：
   - `streamUrl` 是临时地址，有效期为 `expiresIn` 秒（目前为 `900` 秒），过期属正常现象。用原来的 `evalId` 和 `videoId` 重新调用 `DescribeEmbodiedEvalVideo` 即可拿到新地址。
   - `videos[].state` 为 `"failed"` 的条目没有视频文件，调用返回 404 `NotFound`；`videoId` 格式不对或不属于该任务返回 400。
   - `streamUrl` 自带访问凭证，持有链接即可下载，不要转发给无关人员，也不要长期保存。集成到业务系统时只保存 `evalId` 和 `videoId`，每次播放前实时获取。

### 14. 停止、删除与权限说明
- **停止任务（`StopEmbodiedEval`）**：先确认 `<evalId>` 再执行。可停止运行中或排队中的任务，状态先进入 `Stopping`，随后变为终态 `ManualTermination`；停止前已写出的进度与结果仍可通过 `DescribeEmbodiedEvalResult` 查询。已是 `ManualTermination` 时重复调用仍返回成功；已是 `Succeeded`、`Failed`、`CreateFailed` 时返回 400；任务刚创建、还在提交时返回 503 `ResourceBusy`，等几秒重试；返回 500 表示停止失败，可重试。
- **删除任务（`DeleteEmbodiedEval`）**：删除不可逆，先确认 `<evalId>` 再执行。运行中的任务会先被终止再删除记录，删除后详情、结果、视频都无法再查询。重复删除返回 404，重试时可视作已删除；还在提交中同样返回 503 `ResourceBusy`；返回 500 表示删除失败，可重试。任务删除后，它用过的 `clientToken` 可以重新使用。
- **停止与删除的选择**：只是改配置重建时默认用停止，并先导出详情存盘（见第 9 节）；确定不再需要记录、结果和视频时才删除。
- **数据权限**：资源池管理员可停止或删除池内任意任务；队列成员只能停止或删除自己创建的任务；只读用户不能操作。`visibleScope=1`（默认）的任务对同队列成员可见，`visibleScope=0` 的任务只对创建人和资源池管理员可见。同账号但没有权限返回 403；任务不存在、已删除或属于其他账号返回 404。

### 15. Go SDK 服务端批量创建与轮询
客户用 Go 服务做批量评测调度时，按以下结构组织代码与流程：
1. **工具分工**：服务端集成用 Go SDK `github.com/baidubce/bce-sdk-go`（v0.9.278 及以上）的 `services/aihc/eval` 包。具身评测没有专用 CLI 子命令，前期手工验证连通性、查推荐配置用随附脚本 `<skill目录>/scripts/call_eval.py`。
2. **已给出签名的调用**（示例代码只用下面这些）：从环境变量读 AK/SK，服务域名与资源池、队列同地域。
   ```go
   client, err := eval.NewClient(os.Getenv("BCE_AK"), os.Getenv("BCE_SK"), "aihc.<region>.baidubce.com")
   model, err := client.DescribeEmbodiedEvalModel(&eval.DescribeEmbodiedEvalModelArgs{ModelName: "<模型名>"})
   benches, err := client.DescribeEmbodiedEvalBenchmarks(&eval.DescribeEmbodiedEvalBenchmarksArgs{
       ModelName: "<模型名>", BenchmarkName: "<评测集>", SubBench: "<子集>",
   })
   created, err := client.CreateEmbodiedEval(&eval.CreateEmbodiedEvalArgs{
       Name:           "<任务名称>",
       ResourcePoolId: "<资源池ID>",
       QueueId:        "<队列名>", // 自运维资源池填队列名；全托管资源池的写法见第 8 节
       ModelConfig: &eval.ModelConfig{
           ModelType: "public", ModelName: "<模型名>", Replicas: 1, MaxBatchSize: 1,
           Resources: []eval.Resource{{Name: "<GPU卡型>", Quantity: 1}, {Name: "cpu", Quantity: 8}, {Name: "memory", Quantity: 32}},
       },
       BenchmarkConfigs: []eval.BenchmarkConfig{{
           Name: "<评测集>", SubBench: "<子集>",
           Resources: []eval.Resource{{Name: "<GPU卡型>", Quantity: 1}, {Name: "cpu", Quantity: 8}, {Name: "memory", Quantity: 32}},
           ParallelShards: 1,
           EpisodesPerTask: 50, // 示例值，按 DescribeEmbodiedEvalBenchmarks 返回的推荐值填写
           ModelOverride: &eval.ModelOverride{ChunkSize: 1},
       }},
   })
   detail, err := client.DescribeEmbodiedEval(created.EvalId) // 用 detail.Status 判断状态
   ```
3. **不要猜没有给出的 Go 细节**：`DescribeEmbodiedEvalResult` 等其余接口的 Go 入参形式和返回结构体，以及资源池类型、`ModelOverride` 的权重路径和 `extraArgs`、`dataSources` 等字段的 Go 字段名，都不要自行编写。需要用到时，说明对应的公开 JSON 字段（如 `resourcePoolType`、`result.benchmarks[].status`、`metrics.mean_success`、`progress.num_errors`），并请客户对照 `services/aihc/eval` 包源码或 SDK 仓库 `doc/AIHC.md` 的「具身评测」一节。错误类型 `*bce.BceServiceError` 的导入与断言写法同样对照 SDK 仓库。
4. **写前核对与幂等**：
   - 批量提交前核对资源池与队列（第 8 节）、队列实际 GPU 卡型、`SubBench`、`EpisodesPerTask` 与推荐的 `ModelOverride`。可以让程序先打印待创建配置、人工核对后才真正创建；这个开关是业务代码自己的约定，不是 SDK 功能，转述时要说明。
   - 每个新建任务对应独立的 `ClientToken`。不显式传时，SDK 为每次调用自动生成新值，并在同一次调用的内部重试中复用。
   - 业务层自己持久化 `ClientToken` 做外层重试时，只在同一次创建遇到网络或临时错误时传回同一个值；400 修正参数后换新值。不要在批量循环外写死同一个值。
5. **定时单查轮询至终态**：保存每次创建返回的 `EvalId`，用定时器每 30～60 秒遍历未结束任务调用 `client.DescribeEmbodiedEval(evalId)`，直到 `detail.Status` 进入终态（`Succeeded`、`Failed`、`ManualTermination`、`CreateFailed`）。不要用大 `pageSize` 的列表接口高频刷状态。
6. **结果采集与异常记录**：`Succeeded` 后调用 `eval` 包的 `DescribeEmbodiedEvalResult` 方法取结果（`result` 是随评测集变化的 JSON 对象）。解析时同时看 `result.benchmarks[]` 每项的 `status`（区分 `succeeded` 与 `partial`）、`metrics.mean_success`、`progress.num_errors`、`progress.num_timeouts`。进入 `Failed` 或 `CreateFailed` 时记录 `evalId`、详情里的 `jobId`；接口报错时从 `*bce.BceServiceError` 取 `StatusCode`、`Code`、`Message`、`RequestId`，便于到百舸控制台查训练任务日志或联系技术支持。

## 错误码速查

**通用**

|HTTP 状态码|code|含义与处理|
|-|-|-|
|400|`InvalidParameter`|参数不合法，`message` 冒号后是具体原因（字段名对照见第 6 节）|
|400|`InvalidHTTPAuthHeader`、`RequestExpired` 等|签名头格式不对或时间戳过期，由网关返回；校准本机时间|
|401|`SignatureDoesNotMatch`|签名不一致，检查 AK/SK 和本机时钟|
|403|`Forbidden` / `AccessDenied`|没有操作该资源的权限；创建时先按第 8 节排查 `queueId` 写法|
|403|`IdempotentParameterMismatch`|同一个 `clientToken` 带了不同的参数创建（见第 5 节）|
|404|`NotFound`|任务不存在或已删除；模型、评测集、视频或结果文件不存在|
|404|`ResourceNotFound`|网关层没有对应接口，核对服务域名和 `action` 名（见第 7 节）|
|429|`TooManyRequests`|请求过于频繁，稍后重试|
|500|`InternalError`|服务内部错误，可重试；持续出现时提供 `requestId` 联系技术支持。创建接口的两类例外见第 8 节|
|503|`ResourceBusy`|任务还在创建中，暂时不能停止或删除，稍后重试|
|504|`RequestTimeout`|服务处理超时，可重试|

重试建议：`Describe*` 查询类接口可以直接重试；`CreateEmbodiedEval` 重试同一次创建时带同一个 `clientToken`；`StopEmbodiedEval`、`DeleteEmbodiedEval` 重复调用是安全的。

**分接口**

|接口|状态码与场景|
|-|-|
|`CreateEmbodiedEval`|400：必填缺失、取值超范围、模型或评测集不存在、模型与评测集不兼容、卡型不支持、挂载点被占用，请求体不是合法 JSON、为空或字段类型不对。403 `Forbidden`：没有该队列的操作权限，或自运维资源池的 `queueId` 填成了队列 ID。403 `IdempotentParameterMismatch`：同一个 `clientToken` 带了不同参数。500：见第 8 节|
|`DescribeEmbodiedEvals`|400：`pageSize` 超出 1～100、`order` 不是大写、`orderBy` / `keywordType` / `status` 取值不合法、只传了 `keyword` 没传 `keywordType`|
|`DescribeEmbodiedEval`|400：没传 `evalId`。403：同账号但没有查看权限。404：任务不存在、已删除或属于其他账号|
|`StopEmbodiedEval`|400：没传 `evalId`，或任务已经是 `Succeeded`、`Failed`、`CreateFailed`。403、404 同上。503：任务还在提交中。500：停止失败，可重试|
|`DeleteEmbodiedEval`|400：没传 `evalId`。403、404 同上（重复删除的 404 可视作已删除）。503：任务还在提交中。500：删除失败，可重试|
|`DescribeEmbodiedEvalResult`|400：没传 `evalId`。403：没有查看权限，或任务已成功但结果文件读取被拒绝。404：任务不存在，或任务已成功但结果文件不存在。500：任务已成功但没有结果路径|
|`DescribeEmbodiedEvalVideo`|400：缺 `evalId` 或 `videoId`，`videoId` 格式不对或不属于该任务。403：没有查看权限。404：任务不存在，或视频文件不存在（如 `state` 为 `failed`）|
|`DescribeEmbodiedEvalModels`|400：`source` 不是 `public` / `custom`|
|`DescribeEmbodiedEvalModel`|400：没传 `modelName`。404：模型不存在|
|`DescribeEmbodiedEvalBenchmarks`|400：没传 `modelName` 或 `source` 取值不合法。404：模型不存在。模型存在但过滤后没有组合时返回空列表，不是 404|

## 任务状态速查
- **非终态**：`Created`（已创建，正在提交）、`ToBeSubmitted`（等待提交）、`Scheduled`（已提交，排队等待资源）、`Running`（运行中）、`Scaling`（扩缩容中）、`Restarting`（重启中）、`Preempted`（被高优先级任务抢占，等待重新调度）、`Stopping`（停止中）、`Abnormal`（运行异常，或底层任务已不存在）、`Unknown`（状态未知，稍后再查）。
- **终态**：`Succeeded`（运行成功，可查结果）、`Failed`（运行失败）、`ManualTermination`（已手动停止）、`CreateFailed`（创建失败，只在详情中出现，不出现在列表中）。

## 随附文件说明
- `<skill目录>/scripts/call_eval.py`：调用具身评测 10 个接口（以及只读的 `DescribeQueues`）的 Python 签名脚本，只依赖 Python 3 标准库。
  - 环境变量：`BCE_AK`、`BCE_SK` 必填；`AIHC_ENDPOINT` 选填，不设时默认北京 `aihc.bj.baidubce.com`，其他地域必须显式设置。
  - 用法：`python3 <skill目录>/scripts/call_eval.py METHOD ACTION [key=value ...] [--body 文件.json]`，`--help` 查看说明。只有 `CreateEmbodiedEval` 需要 `--body`。
  - 输出与退出码见「命令行调用」：第一行是 HTTP 状态码；退出码 `1` 要先看第一行是不是状态码；`clientToken=` 这样的空值会被原样发出。
  - 调用 `POST` 写接口前须先经客户确认。
- `<skill目录>/references/api-reference.md`：10 个接口的请求结构、请求参数表、响应参数表、返回示例，以及 `ModelConfig`、`CustomImage`、`BenchmarkConfig`、`ModelOverride`、`DataSource`、`Resource`、`EvalSummary`、`EvalResult`、`ModelItem`、`MinHardware`、`ParamSchema`、`BenchmarkMetadata` 等数据结构和任务状态表。需要核对字段类型、长度限制、挂载选项或返回体层级时查阅。各接口的错误码场景不在这个文件里，见本文「错误码速查」。
- `<skill目录>/templates/create-public-libero.json`：平台预置模型（`public`）的创建请求体模板（`openvla_7b` 跑 `libero` 的 `libero_spatial`，`recordVideo` 为 `true`）。复制为 `create.json` 后：
  - 替换 `<资源池ID>`、`<队列名>`（全托管资源池按第 8 节改为三字段写法）；
  - 替换模型与评测集两处示例卡型 `baidu.com/<接口规格标识>`；
  - 按需修改 `subBench`，把只含 `{"chunkSize": 1}` 的 `modelOverride` 换成 `DescribeEmbodiedEvalBenchmarks` 返回的完整推荐值；
  - 把快速验证轮数 `episodesPerTask: 10` 按推荐值核对调整；
  - 经客户确认后用 `--body create.json` 提交。
- `<skill目录>/templates/create-custom-ckpt.json`：自有微调权重（`customCKPT`）的创建请求体模板，含 `pfs` 示例的 `dataSources`、`/mnt/ckpt/<权重目录>` 形式的 `ckptPath`，`extraArgs` 只写了 `unnorm_key`。复制后：
  - 权重在 BOS 上时，把 `dataSources[0]` 改为 `type: "bos"`，删掉 `name`，`sourcePath` 填 `<bucket>/<prefix>`；
  - 换子集时同步修改 `subBench` 和 `unnorm_key`，建议把推荐的 `extraArgs` 显式写全；
  - 替换资源池、队列、两处示例卡型、权重目录，核对 `episodesPerTask`；
  - 经客户确认后提交。
- `<skill目录>/templates/create-custom-image.json`：自定义推理服务镜像（`customImage`）的创建请求体模板，含 `bos` 示例的 `dataSources` 和 `modelConfig.customImage`（`image`、`command`、`envs`、`imageConfig`），没有 `modelName` 和 `ckptPath`。复制后：
  - 替换资源池、队列、两处示例卡型、存储路径 `<bucket>/<权重所在前缀>`；
  - 替换镜像地址、`command` 中的启动命令与容器内权重路径、镜像仓库凭据（公开镜像删掉 `imageConfig`）；
  - 修改目标 `subBench`、`modelOverride.chunkSize`，核对 `episodesPerTask`；
  - 经客户确认后提交。

## 输出要求
- 用中文直接回答客户：先给出明确的结论或问题原因（客户判断有误时先纠正，例如报错并非权限问题、任务并没有挂死），再给出按顺序可执行的步骤。
- 每个需要调用接口的步骤都写出可直接运行的实际命令（`<skill目录>/scripts/call_eval.py` 形式，或客户要求的 Go SDK 代码）及关键 Query 参数、请求体字段。需要构造请求体时，指明基于哪个 `<skill目录>/templates/*.json` 模板、要改哪些字段。
- 需要客户自行填写的值统一用语义清晰的占位符标出（如 `<AccessKeyId>`、`<SecretAccessKey>`、`<资源池ID>`、`<全托管资源池ID>`、`<队列名>`、`<队列ID>`、`<evalId>`、`<video_id>`、`<bucket>/<prefix>`），不在回答或代码中写入真实凭据。
- 只读查询说明可以直接执行；所有 `POST` 写接口在代客户执行或指导客户提交前，都要先列出关键信息请客户确认：创建任务时逐项确认资源池与队列、模型来源、镜像地址或权重路径与挂载位置、`benchmarkConfigs` 各项及本次 `clientToken`；停止或删除时确认 `<evalId>` 并说明中断或不可逆的影响。
- 创建返回非 200 时，说明这次是否建出了任务、`clientToken` 该复用还是换新。
- 把排查建议和推测说成建议或推测，不要说成平台规定或平台承诺。
- 需要进一步排查时，请客户提供返回体里的 `requestId`、`code`、`message`，以及 `evalId`、`jobId`。
- 调用方要求结构化输出时，按调用方给出的格式输出。

## 常见误判
- 自编 10 个接口之外的接口名或不存在的请求体字段、编造评测 CLI 子命令、另写签名脚本或手拼 curl 签名头；或者反过来把只读的 `DescribeQueues` 也当成禁用接口，不给客户查队列名的命令。
- 在 Go SDK 示例里自行猜测 `DescribeEmbodiedEvalResult` 等方法的入参签名和嵌套结构体字段名。
- 没有向客户逐项展示并确认资源池、队列、模型 / 权重 / 镜像、评测集资源、`episodesPerTask` 与 `clientToken` 就执行 `CreateEmbodiedEval`；直接套用模板里的示例卡型或快速验证轮数去创建；拿不到元数据时引导客户提交未核对的模板、借 400 报错试错。
- 自运维资源池（`cce-` 开头）上把 `queue-` 开头的队列 ID 填进 `queueId`；或者遇到 403 `Operation is not allowed` 就让主账号客户去查 AK/SK 权限；或者把「填队列名」套到全托管资源池上。
- 全托管资源池场景下让客户直接使用队列详情里 `aihc-` 开头的物理资源池 ID，或把 `resourcePoolId` 写死成固定字符串，或漏传 `"resourcePoolType": "serverless"`。
- 把创建接口的 400、403、500 并列说成任务未建；对原因不明的 500 换新 `clientToken` 重提；把所有 500 都说成重试无效；遇到 400/500 不改参数只换 `clientToken` 反复重试。
- 在脚本里写死同一个 `clientToken` 创建多个任务；让确认和提交依赖跨会话的 shell 变量，导致发出空的 `clientToken=`。
- 把 429、504 归为脚本退出码 `3`；看到退出码 `1` 就让客户查服务端报错，而实际是本地请求体文件不存在或不是合法 JSON；让客户把查询输出原样重定向成请求体文件（第一行是状态码）。
- 复用任务详情创建新任务时，漏删 10 个顶层只读字段或普通资源池的空串 `"resourcePoolType": ""`，或没有把自定义镜像的 `imageConfig.password` 从 `"******"` 换回真实密码。
- 非北京地域漏设 `AIHC_ENDPOINT`；遇到 404 `ResourceNotFound` 不先核对服务域名和 `action` 名就说该地域未开放；把结果接口的 404 一律解释为任务不存在；把 `DescribeEmbodiedEvalBenchmarks` 返回的空列表当成模型不存在。
- 把 `evalId`、`clientToken` 等 Query 参数写进请求体，或在请求里传 `accountId`、`region`。
- 在 `benchmarkConfigs[].params` 中传 `suite`、`task_name`、`tasks`；OpenVLA 跑 `libero` 四个子集时 `unnorm_key` 与子集不一致或多加后缀；在其他评测集上机械地把 `subBench` 填进 `unnorm_key`；把一个模型的 `extraArgs` 套到另一个模型上。
- 说 `extraArgs` 没填的键「默认 false、会掉分」，或说随附模板缺参数必须补；排查低分时看到详情里没有某个键就断定预处理没开。没填的键使用平台推荐值，详情只回显创建时传入的值。
- BOS 的 `sourcePath` 带 `bos://` 前缀或前导 `/`；从 `pfs` 模板改成 `bos` 时漏删 `name`；`pfsl3` 填了非空 `name`；挂载到 `/mnt/aihc-eval` 及其子路径或 `/mnt/aihc-eval-result`；`ckptPath` 缺少前导 `/` 或不在任何 `mountPath` 之下。
- 自定义镜像在 `command` 里写固定端口或指望 `$MS_PORT` 被展开、在模型加载完成前就让 `GET /config` 返回 200、把密码放进 `envs`、填了 `modelName`、以为 `ckptPath` 会传给镜像；或者把 10 项要求之外的排查建议当成平台规定转述给客户。
- 让客户按 400 报错里的内部字段名（如 `benchmarkConfs`、`episodePerTask`）修改请求体键名，或把单次报错里的上限数值当作所有评测集的通用上限。
- 把 `Scheduled` 当成任务挂死；把 CFS 路径不存在、插件未装说成排队的确定原因；改配置重建时先删除旧任务，或把停止和删除当成等价选项。
- 只看 `mean_success` 而忽略 `partial` 状态和 `num_errors`；在结果返回体顶层找任务状态；把 `num_timeouts` 偏高直接解释成某个具体原因。
- 断言预置模型或自有权重场景下预处理、prompt 格式一定不需要排查；把论文分数写成硬性验收标准；让客户长期保存或转发 `streamUrl`。
- 把某个地域查到的模型清单、卡型清单、轮数推荐值说成各地域的固定事实，而不是以接口当下返回为准。
