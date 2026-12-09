---
name: workflow-openapi
description: 指导调用百度智能云 AIHC 北京地域工作流 OpenAPI（根路径 `/?action=` 路由，默认走 HTTP，用户要求时可走 HTTPS），覆盖模板的创建、查询、更新，以及运行的触发、查询、停止、重试、删除；在确定 Action 与参数位置、诊断 404 等报错与脚本退出码、处理 manifest 编码、做写前确认与写后回读、判读运行或模板状态、查最近一次运行、端到端验证 11 个接口时使用。
---

<!-- aihc-plugins:version-check -->
> **开始前先检查版本**：运行 `python3 <skill目录>/scripts/version_check.py`，看公开插件市场上有没有更新的版本（结果缓存 10 小时）。
> - 结论是「有新版本」（退出码 1）：告诉用户新版本号和更新命令，然后照常继续。
> - 结论是「查不了」（退出码 3）：告诉用户这次没法检查版本，然后照常继续。
<!-- /aihc-plugins:version-check -->

# 工作流 OpenAPI 操作指南

## 适用场景

- **模板管理**（北京地域 `aihc.bj.baidubce.com`）：创建模板、查询模板详情、按条件筛选模板列表、更新模板（含定时模板的暂停与启用）。
- **运行管理**：触发运行；查询运行列表、运行详情和运行节点；停止、重试（全量或断点）、删除运行。
- **排障求助**：用户贴来请求、响应、日志或脚本报错。典型问题有：
  - "HTTPS 一直 404，接口是不是没上线"
  - "为什么默认用 HTTP？我们只允许 HTTPS 怎么办"
  - "创建成功了，为什么跑不起来"
  - "停止后到底算不算结束"
  - "已经 succeeded 的运行能不能再跑一次"
  - "模板 status 是 running，运行列表 total 却是 0"
  - "某个模板最近一次运行和各节点是什么状态"
  - "脚本退出码 1，这次写操作到底生效没有"
  - "这个字段怎么解析""同名模板怎么定位"
- **接入与回归**：新环境首次接入或升级后，需要证明 11 个接口都真实可用。

## 不适用场景

- **其他地域、其他云产品或其他接口族。**
  - "默认用 HTTP"的约定和 HTTPS 的实测情况，只对北京这组工作流接口成立。
  - 其他地域要单独实测。未实测前默认用 HTTPS，经操作人授权后才显式切换到 HTTP，不能自动降级。
  - 随附脚本固定为北京入口，不能用于其他地域。
- **以通用 REST 资源路由为前提的方案。** 本接口族不是这种形态，遇到时先纠正回 action 契约。典型写法：
  - 资源路径，如 `/openapi/v1/...`、`/v1/runs/{runId}`
  - 用 `PUT` / `DELETE` 修改资源
  - `Bearer` 令牌鉴权
  - 分页参数 `pageNum`
  - 状态值 `cancelling`、`Ready`
- **删除模板。** 11 个接口里没有删除模板的 Action，模板只能到控制台处理。不要编造删除模板的接口。
- **与工作流无关的 AIHC 功能**，例如直接提交单个训练作业。这里的 Action、字段和状态值不能套用过去。

## 判读步骤

### 0. 开始前先确认

1. **范围**：请求是北京地域，且属于下文 11 个 Action 之一。不是的话，按"不适用场景"处理。
2. **协议要求**：从用户描述判断，或直接问清，有没有"只允许 HTTPS"之类的安全要求。
   - 没有：按默认用 HTTP（第 1 节）。
   - 有：走第 1 节"用户要求 HTTPS 时"的流程。
3. **凭据**：只通过环境变量 `AIHC_AK`、`AIHC_SK` 提供，两者成对注入。
   - 优先由受信的密钥管理器注入。
   - 交互输入时用不回显的 `read`。不要写 `export AIHC_SK=<真实值>`，否则会留在 shell 历史里。下面写法 bash、zsh 通用：

   ```bash
   printf 'AIHC_AK: '; IFS= read -rs AIHC_AK; echo; export AIHC_AK
   printf 'AIHC_SK: '; IFS= read -rs AIHC_SK; echo; export AIHC_SK
   ```

   - AK/SK 不能写进代码、命令历史、日志或回答。
   - HTTP 下签名有效期只有 60 秒，本机时间要准确。
4. **操作性质**：
   - 只读的 `Describe*` 可以直接执行。
   - 写操作（创建、更新、触发、停止、重试、删除）先给方案，取得用户明确同意后再执行（第 6 节）。

### 1. 入口、协议与鉴权

#### 入口与请求头

- 所有操作都发往 `aihc.bj.baidubce.com` 的根路径 `/?action=<Action>`。Action 放在 query 里，**没有资源路径**。
- 请求头：
  - `Version: v2`
  - `x-bce-date: <UTC 时间，如 2026-01-01T00:00:00Z>`
  - `Authorization: bce-auth-v1/<AK>/<时间>/<有效期>/host;x-bce-date/<签名>`
  - 有请求体时加 `Content-Type: application/json`
- 签名时 host 一律用 `aihc.bj.baidubce.com`。SK 只在本地参与签名，不随请求发送。
- 方法：
  - `Describe*` 用 GET。
  - `Create*`、`Update*`、`Stop*`、`Retry*`、`Delete*` 用 POST。
  - 更新模板和删除运行也用 POST，不用 PUT / DELETE。

#### 协议：北京默认用 HTTP

**实测情况**

- **HTTP**：两次实测，11 个接口全部成功。
- **HTTPS 曾不可用**：实测中曾整天如此，同一条签名正确的请求走 HTTPS 返回 `404 ResourceNotFound`。从现象看，当时 HTTPS 入口未开放这组接口。
- **HTTPS 后来可用**：后续复测起，HTTPS 下 11 个接口端到端全部成功。不存在的 ID 返回的业务错误码与 HTTP 相同。此后数小时的只读监测中，HTTPS 一直可用。
- **没有官方承诺**：HTTPS 的开放状态变过，没有文档承诺它长期可用，也没有官方书面说明。不要写"北京只开放 HTTP"或"已确认不支持 HTTPS"。

**约定**

- 默认用 HTTP。用户问原因时，回答三点：
  - HTTPS 入口曾返回 `404 ResourceNotFound`，开放状态变过；
  - HTTP 在两次实测中都可用；
  - 所以本技能默认用 HTTP。
- 自己构造请求时，发往 `http://aihc.bj.baidubce.com/?action=<Action>`，签名规则不变。
- 用随附脚本时，**每一条命令**都同时加 `--scheme http --allow-plaintext-http`，包括写操作的预览和 `--confirm` 执行。脚本默认用 HTTPS，且不会自动降级。

**脚本协议参数组合（按脚本代码）**

| 给了什么 | 结果 |
|---|---|
| `--scheme http --allow-plaintext-http` | 走 HTTP |
| 只给 `--scheme http` | 本地报错，退出码 1，stderr 为"HTTP 会明文传输签名；获授权后须同时给 --allow-plaintext-http"。请求没有发出 |
| 只给 `--allow-plaintext-http` | **不报错**，但请求按 HTTPS 发出，输出里 `scheme` 为 `https` |
| 都不给 | 走 HTTPS |

判断实际用了哪个协议：

- 看输出 JSON 的 `scheme` 字段（写操作预览里也有），或者看命令行本身。
- stderr 行首的 `HTTP` 是固定前缀，不代表协议。

#### 用户要求用 HTTPS 时

1. 随附脚本不加协议参数，就是 HTTPS。
2. 先发一条只读探针（见下文）。返回 200 后，整次操作都用 HTTPS，包括写操作的预览和确认。
3. 探针返回 `404 ResourceNotFound` 时：
   - 自行构造请求的，先核对 Action 拼写；用随附脚本时 Action 拼错会在本地以退出码 2 拦下，不会走到这一步；
   - 告诉用户"HTTPS 入口此刻不可用"，由用户决定是否改用 HTTP；
   - **不要自动改回 HTTP**。
4. 同一次写操作里不混用两种协议。

#### 首次用 HTTP 前的明文告知

第一次替用户用 HTTP 调用前，必须写出下面四点。这段说明不需要用户逐次批准，但不能省略：

1. 这是明文 HTTP 传输。
2. SK 只在本地参与签名，不随请求发送。
3. 随附脚本在 HTTP 下会把签名有效期缩短为 60 秒。
4. 请求体（manifest、运行参数）和响应内容在链路上可见，manifest 里不要放密钥、口令等敏感值。

#### 只读探针（首次接入或排障时先做）

```http
GET /?action=DescribePipelines&pageNumber=1&pageSize=1 HTTP/1.1
Host: aihc.bj.baidubce.com
Version: v2
x-bce-date: <UTC 时间>
Authorization: bce-auth-v1/<AK>/<时间>/<有效期>/host;x-bce-date/<签名>
```

完整地址为 `http://aihc.bj.baidubce.com/?action=DescribePipelines&pageNumber=1&pageSize=1`。没有请求体，所以不加 `Content-Type`。

用随附脚本执行（默认 HTTP）：

```bash
python3 <skill目录>/scripts/workflow_api.py DescribePipelines --page-number 1 --page-size 1 \
  --scheme http --allow-plaintext-http
```

用户要求 HTTPS 时，去掉最后两个协议参数。

判定：

- 同时满足以下条件，说明入口和鉴权链路可用：
  - 退出码为 0；
  - 响应含 `items`、`total`、`pageNumber`、`pageSize`；
  - 页码与页大小回显为请求值。
- `items` 为空数组表示没有匹配对象。请求本身成功了，不能归因于筛选参数写错。
- 失败时，先按第 7 节"退出码"分清来源，再按第 2 节判读。

### 2. 报错与 404 判读

脚本退出码 1 有四类来源（见第 7 节）。只有 stderr 为 `HTTP <状态码> code=<错误码> requestId=<ID>` 的那一类是服务端错误，按本节判读。

#### 第一步：看协议

请求走的是 HTTPS，且错误码是 `ResourceNotFound`，原因有两种可能：

- HTTPS 入口此刻没有开放这组接口（实测中曾整天如此）；
- Action 名拼错。这只在自行构造请求时可能发生。随附脚本的 Action 是固定子命令，拼错会在本地以退出码 2 拦下，请求到不了服务端；所以用随附脚本拿到这个错误时，基本可以定性为 HTTPS 入口此刻不可用。

它**不代表**接口未上线、对象不存在、参数错误或鉴权失败，不要按这些方向排查，也不要反复重试 HTTPS 或改业务参数。处理方法：

- **用户没有 HTTPS 要求**：
  1. 自行构造请求的，先核对 Action 拼写；用随附脚本的跳过这一步。
  2. 同一条命令保持 Action 和参数不变，加上 `--scheme http --allow-plaintext-http` 重发一次。这是按默认约定用 HTTP，不是自动降级。
  3. 之后本次会话所有北京工作流调用都用 HTTP，并按第 1 节做明文告知。
- **用户要求 HTTPS**：告诉用户 HTTPS 入口此刻不可用，由用户决定，不要自动切换。

#### 第二步：看错误码

HTTPS 入口开放时，下列业务错误码在两种协议下相同。

| 返回 | 出现在 | 含义 | 处理 |
|---|---|---|---|
| 404 `ResourceNotFound`（HTTP 下） | 任意 | Action 名拼错或路由不对 | 自行构造请求时核对 Action 拼写和根路径 `/?action=`。用随附脚本时这种情况未观察到，如实报告命令行、stderr 原行和 requestId。不要再换协议 |
| 400 `InvalidParameter` | 已知 Action | 缺少必填参数 | 按第 4 节补齐 |
| 404 `pipelineNotFound` | DescribePipeline、DescribePipelineRuns、UpdatePipeline | 模板 ID 不存在 | 核对 `pipelineId` |
| 500 `InternalError` | CreatePipelineRun | 传入不存在的模板 ID 时也会这样返回 | 确定性错误，不是瞬时故障。先用 `DescribePipeline` 核对 `pipelineId`。ID 存在时按"写入结果未知"处理 |
| 404 `pipelineRunNotFound` | DescribePipelineRun、RetryPipelineRun、DeletePipelineRun | runId 不存在或已删除 | 核对 `runId`；删除后回查出现此码是预期结果 |
| 500 `InternalError` | DescribePipelineRunNodes、StopPipelineRun | 传入不存在的 runId 时也会这样返回 | 先用 `DescribePipelineRun` 核对 runId，不要盲目重试。runId 存在且是 Stop 时，按"写入结果未知"处理 |
| 400 `InvalidRunStatus` | RetryPipelineRun | 对 `retryable=false` 的运行做了断点重试 | 见第 10 节，改用全量重试或换目标 |
| 429、超时、其他 5xx | 任意 | 瞬时故障 | 见第三步，读写分开处理 |

`pipelineNotFound`、`pipelineRunNotFound` 在两种协议下都表示 ID 不存在，与协议无关。不能用来判断对象是否存在的，只有 HTTPS 下的 `ResourceNotFound`。

#### 第三步：瞬时故障，读写分开处理

- **只读的 `Describe*`**：退避后用相同参数重试，不改协议。
- **写请求**（带 `--confirm` 的创建、更新、触发、停止、重试、删除）：写入结果未知。
  - **不得原样重发 `--confirm` 命令。** 指纹是确定性的，重发就会真的再写一次，可能重复建模板或重复触发运行。
  - 按第 6 节的核实对照表，先用只读接口查实际状态。

#### 第四步：写诊断结论

诊断结论写明以下内容：

- 所用协议（HTTPS/HTTP）；
- Action 名；
- HTTP 状态码与错误码；
- requestId；
- 是否走的是 `/?action=` 根路径路由。

用户没有提供的值不要替用户填，请用户贴出 stderr 原行。

#### 涉及写操作时

只读预查在 HTTPS 下返回 404 失败时：

- 不能据此判断"对象不存在"。
- 不能拿 HTTPS 下得到的预览指纹去确认 HTTP 写入，因为指纹绑定了协议。

正确顺序：

1. 用 HTTP 重做预查，并且成功；
2. 用 HTTP 重新预览，取得新指纹；
3. 取得用户确认；
4. 只执行一次；
5. 回读核对。

### 3. 由需求定位 Action

| 需求 | Action | 方法 |
|---|---|---|
| 按名称/ID/类型/资源池查模板列表 | DescribePipelines | GET |
| 按 ID 查单个模板 | DescribePipeline | GET |
| 查某个模板的运行列表；查最近一次运行；查模板当前有没有运行在跑 | DescribePipelineRuns | GET |
| 按 runId 查运行详情 | DescribePipelineRun | GET |
| 按 runId 查运行节点 | DescribePipelineRunNodes | GET |
| 新建模板 | CreatePipeline | POST |
| 更新模板（含暂停/启用定时） | UpdatePipeline | POST |
| 触发一次运行 | CreatePipelineRun | POST |
| 停止运行 | StopPipelineRun | POST |
| 重试运行 | RetryPipelineRun | POST |
| 删除运行记录 | DeletePipelineRun | POST |

名字相近的 Action 是不同接口，回答里要写完整原名：

- DescribePipeline 与 DescribePipelines；
- DescribePipelineRun 与 DescribePipelineRuns、DescribePipelineRunNodes；
- CreatePipeline 与 CreatePipelineRun。

不要写出 `DescribeRun` 这类不存在的名字。

### 4. 参数位置与必填项

| Action | Query（action 之外） | JSON body |
|---|---|---|
| DescribePipelines | pageNumber、pageSize、keyword、pipelineId、name、pipelineType、resourcePoolId，均可选 | 无 |
| DescribePipeline | pipelineId 必填 | 无 |
| DescribePipelineRuns | pipelineId 必填；status、startTime、endTime、pageNumber、pageSize 可选 | 无 |
| DescribePipelineRun | runId 必填 | 无 |
| DescribePipelineRunNodes | runId 必填 | 无 |
| CreatePipeline | 无 | name、manifest 必填，其余模板字段可选 |
| UpdatePipeline | pipelineId 必填 | 要修改的模板字段，至少一项 |
| CreatePipelineRun | 无 | pipelineId 必填；isCronRunOnce 可选布尔 |
| StopPipelineRun | runId 必填 | terminate 可选布尔；message 可选备注 |
| RetryPipelineRun | runId 必填 | mode 可选，取 full 或 breakpoint，默认 full |
| DeletePipelineRun | runId 必填 | 无 |

位置上要特别注意：

- 对象 ID 的位置不统一，要按上表逐条确认，不能按 REST 习惯把 ID 放进路径。
- `CreatePipelineRun` 是例外：`pipelineId` 放在 JSON body，query 里只有 action。
- `UpdatePipeline` 的 `pipelineId` 在 query，要改的字段在 body。
- `isCronRunOnce` 是可选布尔值，接口文档没有说明语义，也没有实测，不要按字面推断用法。需要"只跑一次"时，建一个 normal 模板，再手动调用一次 `CreatePipelineRun`。

随附脚本对 body 的处理（按脚本代码）：

- `--body` 是否必填：
  - `CreatePipeline`、`UpdatePipeline`、`CreatePipelineRun` 必填；
  - `StopPipelineRun`、`RetryPipelineRun` 可省，省略时不发 body，重试按默认 full 处理；
  - `DeletePipelineRun` 没有 `--body`。
- 字段校验：
  - body 字段按 action 白名单校验，多余字段或缺必填字段都会报错；
  - `terminate`、`isCronRunOnce` 必须是 JSON 布尔值，其余字段是字符串；
  - JSON 里有重复键会被拒绝。

模板字段：

- `name`：1 至 255 字符。
- `description`
- `manifest`
- `pipelineType`：`normal` 或 `cron`。
- `cronExpression`：五段表达式。cron 模板必须给，normal 模板不要给。
- `disabled`：字符串 `"true"` 表示暂停，`"false"` 表示启用，不是布尔值。
- `resourcePoolId`
- `concurrencyPolicy`：描述上一次运行尚未结束时怎么处理，不是开关。
  - `Allow`：允许并发；
  - `Forbid`：已有运行时跳过本次调度；
  - `Replace`：用本次运行替换当前运行。

### 5. 处理 manifest 编码

**请求里的 `manifest` 必须是 YAML 原文。** 如果按官网参数表发 Base64 字符串，接口照样返回 200，但回读时要解码两次才是 YAML，模板也跑不起来。

**响应里的 `manifest`、`originalManifest` 是 Base64**，解码一次就是模板原文。如果解码一次后仍是一段 Base64，说明当初提交的是 Base64，模板不可用。修复办法二选一：

- 用 `UpdatePipeline` 以 YAML 原文重新提交 manifest；
- 用 YAML 原文另建模板。注意没有删除模板的接口，旧模板只能到控制台处理。

**官网文档自相矛盾，以实测为准。** 官网参数表写的是 Base64，示例里展示的却是 YAML。实测结论是：请求发 YAML 原文，响应返回 Base64。回答时要向用户说明这一差异。

**脚本输入格式必须与文件内容一致。** 注意，"命令行输入文件里放 Base64"和"请求体里放 Base64"是两回事。

- **默认 `base64` 格式**：脚本把 body 文件里的 `manifest` 当作 Base64，发送前解码成 YAML 原文。
  - 如果文件里其实是 YAML，本地解码会失败，退出码 1，请求不会发出。这种失败是安全的。
  - 如果文件里是被编码了两次的 Base64，解码一次后仍是 Base64，预览照样通过，同样会建出坏模板。所以用默认格式时，也要确认文件里的内容解码一次后是 YAML。
- **加 `--manifest-input-format yaml`**：脚本把 manifest 原样发送。
  - 如果文件里其实是 Base64，服务端照样返回 200，结果建出"要解码两次"的坏模板，而且没有任何报错。
  - 所以加这个参数前，先打开文件确认 manifest 确实是 YAML 原文。
- **最稳妥的做法**：直接从 `.yaml` 文件生成 body，这样文件里一定是原文：

```bash
python3 -I -c 'import json,sys; json.dump({"name": sys.argv[2], "pipelineType": "normal", "resourcePoolId": sys.argv[3], "manifest": open(sys.argv[1], encoding="utf-8").read()}, open(sys.argv[4], "w", encoding="utf-8"), ensure_ascii=False, indent=2)' ./template.yaml <模板名> <资源池ID> ./pipeline.json
```

用这条命令生成的 `pipeline.json`，配合 `--manifest-input-format yaml` 使用。给用户的请求体示例只写 YAML 原文。

其他注意事项：

- 北京走明文 HTTP 时，manifest 在链路上可见，里面不要放密钥、口令。
- 编码规则只针对 `manifest`：
  - `inputParameters` 和节点 `inputs` / `outputs` 是 JSON 字符串，解析一次；
  - `failureEvents` 是自由文本。

### 6. 写操作前的预查与确认

#### 先做同协议只读预查

任何写入前，先用同一协议完成一次只读预查，并且要成功：返回 200 且含分页字段，或者返回目标对象。

- 预查失败（404、超时、5xx）时，不得提交写入，也不能据此判断对象不存在。
- 按名称判断"不存在"时，`name` 是模糊匹配：取回列表后要逐条比对，要求完全相等；`total` 超过页大小时要翻完所有页。
- 停止前先用 `DescribePipelineRun` 查一次：已处于终态的运行不需要停止；只有 `pending` / `running` 才进入确认和预览。

#### 创建或更新模板前

逐项展示下列内容，并取得用户明确同意：

- 模板名 `name`、`pipelineType`、`resourcePoolId`；
- `manifest` 内容或摘要，包括队列、镜像、权重路径、`jobSpec` 各 role 的规格，以及 `autoCreatePVC` 等会产生附带资源的设置；
- `tasks.dependencies` 指向的任务；
- 定时模板还要展示 `cronExpression`、`disabled`、`concurrencyPolicy`。

"照抄一条已成功步骤的 role 规格"会把原模板的资源池、镜像、权重路径一起带过来，必须确认这些值适用于本次创建。

#### 触发、停止、重试、删除前

- **触发运行**：确认模板名、资源池、是否为测试环境、是否允许实际执行。
  - 实际运行会占用配额、产生真实作业，cron 模板还可能被调度。
  - 预览里的 `target` 只有 pipelineId，不能作为确认依据。
- **停止**：确认目标 `runId`，以及 `terminate` 的取值：`true` 为强制终止，`false` 为优雅停止。
- **重试**：确认目标 `runId` 和模式。
  - `mode=full` 生成新运行；`mode=breakpoint` 在原运行上续跑。
  - 两种模式都会真实起作业。
- **删除**：确认目标 `runId`。说明两点：删除只移除记录；删除后作业是否终止未经验证（见第 10 节）。

规则：

- 只读的 `Describe*` 可以先行。
- 任何写操作，在取得明确同意前只给方案，不执行。
- 用户对整体方案表示同意后，每个写步骤仍要单独展示预览和 body 取值，并逐一确认。
- 预览指纹、字段名列表都不等于用户同意。

#### 写入结果未知时

下列情况都属于写入结果未知：

- 传输错误或超时；
- 写接口返回 429 或 5xx；
- 脚本退出码 1 的第 ④ 类：服务端已返回 2xx，但脚本校验失败。

处理步骤：

1. 先用只读接口查实际状态，再决定下一步。不要原样重发 `--confirm`。
2. 如果重查也失败，记录 requestId 并停止。不要重复 Create，也不要重复触发运行。

各写接口的核实方式（按接口语义推导，未逐一实测）：

| 写接口 | 用什么核实 | 看什么 |
|---|---|---|
| CreatePipeline | DescribePipelines 按 `name` 查 | 逐条比对是否已出现该名称的模板 |
| UpdatePipeline | DescribePipeline | 目标字段是否已是新值 |
| CreatePipelineRun、RetryPipelineRun（`full`） | DescribePipelineRuns 按 `pipelineId` 查 | 是否多出新运行（新运行排在第一页前面） |
| StopPipelineRun | DescribePipelineRun | 轮询 `status` 是否变为 `terminated`。暂时仍是 `running` 不代表请求没送达 |
| RetryPipelineRun（`breakpoint`） | DescribePipelineRun | 是否回到 `running`、`startedAt` 是否更新 |
| DeletePipelineRun | DescribePipelineRun | 返回 404 `pipelineRunNotFound` 即已删除 |

不要用 `DescribePipelineRunNodes` 判断运行是否已删除，它对不存在的 runId 返回的是 500 `InternalError`。

### 7. 用随附脚本执行

凭据按第 0 节注入。北京工作流的每条命令默认都带 `--scheme http --allow-plaintext-http`；用户要求 HTTPS 时，每条都去掉这两个参数。

```bash
python3 <skill目录>/scripts/workflow_api.py --help
python3 <skill目录>/scripts/workflow_api.py DescribePipelines --help
```

只读示例：

```bash
python3 <skill目录>/scripts/workflow_api.py DescribePipelines --page-number 1 --page-size 10 --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelines --name train --resource-pool-id <资源池ID> --page-number 1 --page-size 20 --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipeline --pipeline-id <模板ID> --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRuns --pipeline-id <模板ID> --status failed --page-number 1 --page-size 10 --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRun --run-id <运行ID> --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRunNodes --run-id <运行ID> --scheme http --allow-plaintext-http
```

#### 筛选、分页与排序

**匹配方式**

- `keyword`：模糊匹配模板名或模板 ID。
- `name`、`pipelineId`：模糊匹配。
- `resourcePoolId`：精确匹配，必须传完整 ID。
- 需求是"名称包含某词"时，用 `name` 更准确，因为 `keyword` 还会额外匹配 ID。

**分页**

- 分页从 1 开始，未指定时每页 10 条。
- `DescribePipelineRuns` 的时间范围用 ISO 8601。
- 已知 ID 查单个模板时，用 `DescribePipeline`，不要用列表接口凑。

**排序（实测观察，不是文档承诺，接口也没有排序参数）**

- `DescribePipelineRuns` 按运行 `createdAt` 倒序返回，新的在前，第二页接着第一页继续倒序。
- `DescribePipelines` 按模板 `createdAt` 倒序返回。
- 引用这条观察时注明出处，并用 `createdAt` 核对。发现顺序不符时如实报告，改为自行比对 `createdAt`。
- 大小写处理和 `LIKE` 语义仍未知，不要推测。

**查某模板最近一次运行**：取第一页第一条即可，不需要翻完所有页。

```bash
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRuns --pipeline-id <模板ID> --page-number 1 --page-size 1 --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRun --run-id <第一条的runId> --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py DescribePipelineRunNodes --run-id <第一条的runId> --scheme http --allow-plaintext-http
```

- `total` 为 0 表示这个模板没有运行记录。
- 想核对顺序时，把 `--page-size` 调到 5～10，看 `createdAt` 是否递减。
- 断点重试不改变 `createdAt`，只更新 `startedAt`。用户问的是"最近被执行的运行"时，对比 `startedAt`，并说明所用的口径。

注意区分：判断"某名称的模板不存在"时，仍要逐条比对并翻完所有页，因为 `name` 是模糊匹配。这和找最近一次运行是两回事。

#### 写操作：预览 → 核对 → 确认执行

1. **预览**：先不带 `--confirm` 运行。
   - 脚本先做本地校验，通过后打印 `action`、`scheme`、`target`、`bodyFields`、`fingerprint`，退出码为 2。
   - 预览不读取凭据，也不发请求。
2. **确认执行**：核对后，用**完全相同的参数**（包括协议参数）加上 `--confirm <fingerprint>` 执行。
   - `--confirm` 的值与当前指纹不一致时，脚本只会重新打印预览，不会执行。
3. **改动即重来**：query、body、协议任何一项改动，都会改变指纹，需要重新预览。带不带 `--body` 的指纹也不同，Stop、Retry 省略 body 和显式给出 body 要各自预览。

```bash
# 创建模板（pipeline.json 由第 5 节命令从 .yaml 生成，manifest 是 YAML 原文）
python3 <skill目录>/scripts/workflow_api.py CreatePipeline --body ./pipeline.json --manifest-input-format yaml --scheme http --allow-plaintext-http
python3 <skill目录>/scripts/workflow_api.py CreatePipeline --body ./pipeline.json --manifest-input-format yaml --scheme http --allow-plaintext-http --confirm <fingerprint>

# 触发运行（pipelineId 在 body）
printf '{"pipelineId": "<模板ID>"}' > run.json
python3 <skill目录>/scripts/workflow_api.py CreatePipelineRun --body ./run.json --scheme http --allow-plaintext-http

# 停止运行（runId 在 query，body 放 terminate / message）
printf '{"terminate": true, "message": "manual stop"}' > stop.json
python3 <skill目录>/scripts/workflow_api.py StopPipelineRun --run-id <运行ID> --body ./stop.json --scheme http --allow-plaintext-http

# 重试运行（runId 在 query，body 放 mode）
printf '{"mode": "full"}' > retry_full.json
python3 <skill目录>/scripts/workflow_api.py RetryPipelineRun --run-id <运行ID> --body ./retry_full.json --scheme http --allow-plaintext-http

# 删除运行（runId 在 query，无 body）
python3 <skill目录>/scripts/workflow_api.py DeletePipelineRun --run-id <运行ID> --scheme http --allow-plaintext-http

# 暂停定时模板（disabled 是字符串 "true"；启用时改为 "false"）
printf '{"disabled": "true"}' > pause.json
python3 <skill目录>/scripts/workflow_api.py UpdatePipeline --pipeline-id <模板ID> --body ./pause.json --scheme http --allow-plaintext-http
```

以上每条预览命令核对后，都要再执行一次"相同参数 + `--confirm <fingerprint>`"，并且只执行一次。

#### 预览的边界

预览只能说明本地生成的请求没被改动，不能代替取值核对和用户确认：

- `bodyFields` 只是字段名列表，不含取值。
- `fingerprint` 只能证明预览后内容没被改动，不能证明取值正确。
- 预览完全在本地完成，不发请求、不读凭据，不能证明接口连通或凭据就绪。
- 预览输出的 `scheme` 就是执行时要用的协议。如果默认口径下这里显示 `https`，说明协议参数没给全。

因此在传 `--confirm` 之前，必须打开 body 文件逐项核对取值，包括：

- `resourcePoolId`、`pipelineType`、`disabled`、`cronExpression`；
- manifest 中的队列与镜像、`tasks.dependencies`；
- `terminate`、`mode` 等。

#### 退出码

退出码要和 stdout、stderr 合起来判读。只看退出码，容易把本地校验错误当成接口故障，或者把已经生效的写入当成失败而重发。

| 退出码 | 来源 | 怎么认 | 处理 |
|---|---|---|---|
| 0 | 成功 | 输出 JSON 含 `httpStatus`、`requestId`、`scheme` | 写操作仍要回读（第 8 节） |
| 2 | 写操作预览 | stdout 含 `"preview": true`。`--confirm` 值与当前指纹不一致时，也只重新预览，同样退出码 2 | 核对取值、取得同意后确认 |
| 2 | 命令行参数错误 | 没有 preview 字段，stderr 为用法提示。例如：Action 子命令拼错（stderr 含 invalid choice）、缺必填 query 参数（如 `--run-id`）、query 枚举值非法、分页参数不是整数、给 `Describe*` 带了 `--confirm` | 修正命令 |
| 1 ① | 本地校验失败，请求未发出 | stderr 是中文说明，不带 HTTP 状态码。例如：body 字段与 action 不匹配；类型或枚举错误（如 `disabled` 写成布尔值）；name 长度不合规；cron 模板缺表达式或表达式不是五段；默认 base64 格式下传了 YAML；JSON 有重复键或解析失败；分页参数小于 1；只给了 `--scheme http`；`AIHC_AK` / `AIHC_SK` 没有成对注入 | 修正后重新预览。没有写入 |
| 1 ② | 服务端返回非 2xx | stderr 为 `HTTP <状态码> code=<错误码> requestId=<ID>` | 按第 2 节判读 |
| 1 ③ | 文件或传输错误 | stderr 为"文件或传输错误 (<异常类型>)，写操作请先查询实际状态" | 读 body 文件失败（如 FileNotFoundError）时，请求没有发出；超时、连接类异常时，写入结果未知，按第 6 节核实 |
| 1 ④ | 服务端已返回 2xx，但脚本判定失败 | stderr 带 `HTTP 2xx`。例如："响应中的 runId 缺失或与请求对象不一致，HTTP 200 requestId=…"、"全量重试未返回新的 runId…"、"HTTP 200 缺有效 requestId"、"HTTP 200 响应不是 JSON 对象" | **写操作可能已经生效，严禁重发**，先按第 6 节回读核实 |

注意：只给 `--scheme http` 时，stderr 也以"HTTP"开头（"HTTP 会明文传输签名…"）。它属于 ①，不是服务端返回。

#### 轮询运行状态

用于停止后或触发运行后，固定间隔并设次数上限：

```bash
for i in $(seq 1 40); do
  out=$(python3 <skill目录>/scripts/workflow_api.py DescribePipelineRun --run-id <运行ID> --scheme http --allow-plaintext-http) || { echo "第 $i 次查询失败，先按退出码与第 2 节判读"; break; }
  st=$(printf '%s' "$out" | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  echo "#$i status=$st"
  case "$st" in pending|running) sleep 15 ;; *) break ;; esac
done
```

#### 需要原文时

`workflow_api.py` 的输出不含以下原文：

- `manifest`、`cronExpression`
- `message`、`failureEvents`
- `inputParameters`
- 节点 `inputs` / `outputs`

运行详情只额外给出 `hasFailureEvents` 布尔值。回答时要先说明这一输出边界。

需要原文时，用随附的只读原文查询脚本：

```bash
python3 <skill目录>/scripts/describe_raw.py DescribePipeline --param pipelineId=<模板ID> --scheme http --allow-plaintext-http --decode > template_raw.json
python3 <skill目录>/scripts/describe_raw.py DescribePipelineRun --param runId=<运行ID> --scheme http --allow-plaintext-http --decode > run_raw.json
```

加 `--decode` 后：

- `manifest`、`originalManifest` 被 Base64 解码一次；
- `inputParameters` 和节点 `inputs` / `outputs` 被 JSON 解析一次；
- 解码一次后仍像 Base64 的，会在 `_decodeNotes` 里提示。

**`describe_raw.py` 尚未经过真实调用验收**，行为以代码为准，`_decodeNotes` 只是启发式判断。关键核对时，可以去掉 `--decode` 取原始响应，自己解码一次比对：

```bash
python3 <skill目录>/scripts/describe_raw.py DescribePipeline --param pipelineId=<模板ID> --scheme http --allow-plaintext-http > template_resp.json
python3 -I -c 'import base64,json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); t=base64.b64decode(d["manifest"]).decode("utf-8"); print("一致" if t==open(sys.argv[2],encoding="utf-8").read() else "不一致")' ./template_resp.json ./template.yaml
```

该脚本出错时，argparse 参数错误退出码为 2，其余错误退出码为 1；传输类错误的 stderr 为"传输错误 (<异常类型>)"。它是只读脚本，出错后修正参数重查即可。

客户自己实现调用时，按 `references/actions.md` 的签名步骤生成 `bce-auth-v1` 头。不要自行发明鉴权方式，也不要在回答里点名未经核实的 SDK 模块。

### 8. 写后回读与可运行性验证

写接口返回成功，不代表业务已完成，必须回读。

#### CreatePipeline

- 响应只返回 `pipelineId` 和 `status: init`，**不含 `resourcePoolId`**。不要因此判定该字段没生效。
- 用返回的 `pipelineId` 调 `DescribePipeline`，核对 `name`、`pipelineType`、`resourcePoolId`、`disabled` 与提交内容一致。
- 新建的 normal 模板，`disabled` 回读为字符串 `"true"`，模板 `status` 为 `init`。这都属于正常，不影响手动触发运行，不要判为异常，也不要为此自动修改。
- 用第 7 节的原文查询回读 `cronExpression` 与 `manifest`。`manifest` 解码一次后，应与提交的 YAML 原文逐字一致。

#### UpdatePipeline

- 响应就是更新后的模板，body 只给 `name` 也可以。
- 仍要用同一 `pipelineId` 调 `DescribePipeline`，确认目标字段已变更。

#### CreatePipelineRun

- 响应只有 `runId`（另有 requestId、argoWorkflowUid），**不含 `pipelineId`**。
- 必须用 `runId` 调 `DescribePipelineRun`，核对所属模板。

#### 创建成功不等于可运行

创建和更新接口都**不校验模板语义**：

- `jobSpec` 要给完整的 role 规格；
- `tasks.dependencies` 只能指向同一份模板内已有的任务。

这类错误要到运行阶段才暴露，报错为 `invalid spec` 或 `CreateJob failed ... unmarshal ... role specs`，节点状态为 `CreateFailed`。哪些字段组合会导致 `CreateFailed`，没有系统实测，不要枚举猜测。

#### 怎么验证可运行性

- **用户自己的模板**：在取得第 6 节所需的同意后触发一次运行，用 `DescribePipelineRun` 轮询到终态，再用 `DescribePipelineRunNodes` 查看节点。
  - 一次性模板的这次运行就是正式运行。如果另跑一次测试，运行次数会变成两次，由用户决定。
- **只想验证环境或接口是否可用**：用随附的 `templates/pipeline-cpu-smoke.yaml`，不要临时拼 role 规格。
  - smoke 跑通只能证明环境与接口可用，不能证明用户自己的模板可运行。
- **运行失败时**：
  1. 用节点列表定位 `CreateFailed` 等失败节点；
  2. 用原文查询查看 `failureEvents`；
  3. 修正 manifest，用 `UpdatePipeline` 提交 YAML 原文；
  4. 回读一致后，经确认再重新触发。
- **用户不允许实际执行**：结论只能写"已创建，字段与 manifest 回读一致，可运行性未验证"。

### 9. 状态与字段判读

#### 运行状态

- `status` 常见值：`pending`、`running`、`succeeded`、`failed`、`error`、`terminated`、`unknown`。
- `pending`、`running` 不是终态，需要轮询。

#### 模板级 status（实测观察，不是文档承诺）

模板级 `status` 出现在 `DescribePipelines` 的 items 和 `DescribePipeline` 的返回里，实测只出现过 `init` 和 `running`：

- **`init`**：模板从未触发过运行，包括刚创建的模板。
- **`running`**：模板**已经运行过**（至少触发过一次），**不表示当前有运行在跑**。
  - 运行记录全部删除后，模板 `status` 仍是 `running`。
  - 所以"模板 `status=running`，运行列表 `total=0`"是正常组合，不是数据异常，也不是接口出错。
- **要知道当前有没有运行在跑**：
  1. 用 `DescribePipelineRuns` 按完整的 `pipelineId` 查，先不加 `status` 和时间筛选。`DescribePipelines` 的 `pipelineId` 筛选是模糊匹配，要从结果里取完整 ID 再查。
  2. 看各条运行的 `status`，只有 `pending`、`running` 才算在跑。`total` 超过页大小时要翻完所有页，较早创建的长作业也可能还在跑。
  3. 必要时用 `DescribePipelineRun` 逐条确认。
  4. 之前查到 `total=0`、现在不带筛选查到大于 0 的，多半是之前带了筛选条件或用了不完整的 ID。
- 运行中的记录如果被删除，删除后作业是否终止未验证，这 11 个接口也查不到它。需要时到控制台核对。
- 遇到 `init`、`running` 以外的值，保留原值，并说明含义未知。

#### 节点状态

- `status` 常见值：`pending`、`running`、`succeeded`、`failed`、`error`、`terminated`、`skipped`、`omitted`（因依赖条件未执行）。
- 还会出现官方未列出的值：
  - 正常推进时依次为 `job-submitting`（此时 `jobId` 为空）→ `scheduled`（出现 `jobId`、`jobType`、`queueId`）→ `running` → `succeeded`；
  - `CreateFailed`：作业提交失败；
  - `manualtermination`：人工终止。
- 遇到未识别的状态，保留原值并说明未知。不要用闭集判定响应非法，也不要映射成 `failed`。

#### `retryable` 取值（实测）

| 运行状态 | `retryable` |
|---|---|
| `succeeded` | false |
| `terminated`、`failed` | true |
| 运行中 | false |

- 它只约束断点重试，不约束全量重试，见第 10 节。
- 接口文档示例里 `failed` 配 `retryable=false`，那只是示意数据，以实测为准。

#### 运行详情的其他字段

- **`manifest`、`originalManifest`**
  - 接口文档定义：`manifest` 是本次运行使用的工作流定义，`originalManifest` 是提交运行时保存的模板快照。
  - 两者都是 Base64，解码一次即原文。实际内容差异没有实测对比。
  - 用户问"提交时的定义"，优先看 `originalManifest`，可以再与 `manifest` 对比。
  - 要看模板现在的内容，用 `DescribePipeline`。
- **`inputParameters`**：JSON 字符串，解析一次。空字符串表示未记录。
- **`runType`**：`manual` 手动运行；`cron` 定时运行；`cron_sync` 同步得到的定时运行。
- **`failureEvents`**：
  - 为空只表示没有失败事件，不能据此推测根因，也不能据此判定成功。停止生效后它本来就是空的。
  - 定位失败节点时，用同一 `runId` 调 `DescribePipelineRunNodes`，同时核对 `nodeId`、`name`、`status`。
  - 把 `failed`、`error`、`CreateFailed` 与下游的 `omitted`、`skipped` 区分开。
- **`argoPhase`**：底层执行阶段，会滞后，不能替代业务 `status`。
- **`pipelineName`、`message`**：接口文档列出了这两个字段，但实测运行详情不返回。模板名需要拿 `pipelineId` 调 `DescribePipeline` 获取。
- **`finishedAt`**：运行未结束时可能缺失。

#### 节点字段

- `jobId`、`queueId`、`resourcePoolId` 为空，只说明没有关联对象。运行总体成败以运行详情为准。
- `nodeType` 例如 Pod、DAG、Steps、Retry。
- `inputs`、`outputs` 有内容时才解析。

### 10. 停止、重试、删除

#### 停止：异步生效

- 执行 `StopPipelineRun`（`terminate=true`）后，接口返回时运行仍是 `running`。生效时间不固定，观测到的秒级耗时只是样例。
- 生效后：
  - `status` 变为 `terminated`；
  - `retryable` 变为 true；
  - `failureEvents` 为空；
  - 节点状态为 `manualtermination`。
- `argoPhase` 会滞后，可能仍停在 `running`，稍后才变为 `failed`，`finishedAt` 随之更新。
- 判定停止完成以运行 `status=terminated` 为准，不要等 `argoPhase`。
- `terminate=false` 是优雅停止，收敛时间没有实测，同样要轮询。
- 轮询到上限仍未进入终态时，报告当前 `status` 和已等待时长，不要宣布已停止。
- 如果停止生效前运行已自然结束，按实际终态报告，结论写"已调用停止，生效未取得证据"。
- 停止后想接着重试：先轮询到 `terminated`。生效前 `retryable` 仍为 false，此时做断点重试会返回 400 `InvalidRunStatus`。

#### 重试：两种模式

`retryable` 只约束断点重试。

**`mode=full`（默认）**

- 可用对象：已结束的运行，**不受 `retryable` 限制**。对 `succeeded`（`retryable=false`）和 `terminated` 都返回 200。
- 返回**新 runId**，原记录保留。
- 核对：
  - 新 runId 不等于原 ID；
  - 用新 runId 调 `DescribePipelineRun`，核对 `pipelineId`，并轮询到终态；
  - 原运行仍可查到。

**`mode=breakpoint`**

- 可用对象：只限 `retryable=true` 的运行，即 `terminated`、`failed`。
  - 对 `retryable=false` 的运行（如 `succeeded`）返回 400 `InvalidRunStatus`，不产生新运行。
- 返回**原 runId**。这条运行回到 `running`，`createdAt` 不变，`startedAt` 更新。
- 核对：
  - 返回的 runId 等于原 ID；
  - 轮询该运行到终态；
  - 用 `DescribePipelineRunNodes` 查看重新执行的节点，它们以新的 nodeId、新的 jobId 执行。

**怎么选**

- `succeeded` 的运行想再跑一次，只能用 `full`。
- `terminated` 或 `failed` 的运行：
  - 想重新完整跑一次，用 `full`；
  - 想在原运行上续跑未完成的节点，用 `breakpoint`。
- 对仍在运行中的运行做全量重试，没有实测过。先等它进入终态，或者先停止。

**随附脚本的校验**

- `full`：返回的 runId 与原 ID 相同时会报错（退出码 1 的第 ④ 类）。此时不要重复提交，先查运行列表。
- `breakpoint`：返回原 runId 是正常的。

两种重试都会真实起作业，执行前要确认目标 runId 和模式。

#### 删除：只移除记录

- `DeletePipelineRun` 返回 200 并回显 `runId`。
- **删除不要求运行已结束。** 实测对 `running` 的运行删除也返回 200，随后按 ID 查询返回 404，列表 `total` 为 0。
- **删除后底层作业是否随之终止，没有验证。** 删除之后，这 11 个接口都查不到它的节点和作业。
  - 不要写"删除一定会终止作业"，也不要写"删除一定不会终止作业"。
  - 要确保作业停止：先 `StopPipelineRun`，轮询到 `terminated`，再删除。不要用删除代替停止。
- 删除完成的核对依据：
  - 用 `DescribePipelineRun` 按 ID 查询，返回 404 `pipelineRunNotFound`（脚本退出码 1，这是预期结果）；
  - 运行列表中不再出现这条运行。
- 回查时不要用 `DescribePipelineRunNodes`，它对不存在的 runId 返回 500 `InternalError`，不能作为删除证据。

### 11. 端到端验证 11 个接口

适用于新环境首次接入、升级后回归，或要证明"每个接口都真实可用"的情况。

做法：

1. 用一个专用测试模板，把 11 个接口按顺序各真实调用一次。
2. 以回读结果判定成败，不以写接口返回 200 为准。
3. 最后清理掉产生的运行记录。

执行要求：

- **协议**：默认全程 HTTP，每条命令都带 `--scheme http --allow-plaintext-http`。用户要求 HTTPS 时，先做 HTTPS 只读探针，返回 200 后整轮都用 HTTPS；返回 404 时告诉用户，由用户决定。
- **写操作**：先预览，核对后再 `--confirm`。每个写步骤只确认执行一次。

#### 开始前与用户确认

本流程会真实执行以下操作，会占用所选队列的配额并产生费用：

- 创建 1 个模板；
- 产生两条运行：先触发得到运行 A，再对 A 做全量重试得到运行 B；
- 停止 1 次；
- 删除 2 条运行记录。

需要用户确认的取值：

- 模板名：建议带日期的唯一名称，便于事后识别；
- 资源池 ID、队列 ID、镜像地址（镜像里要有 python3）；
- 作业资源规格：smoke 模板为 4 核 CPU、16 GiB 内存、4 GiB 共享内存，不用 GPU；
- 是否为测试环境。

smoke 模板的副作用，需要请用户决定接受还是修改：

- 模板里固定写有 `autoCreatePVC: true`，运行时会自动创建 PVC；
- 还带有 `create-from-aihcp`、`log-collection` 标签和 `priority: normal`；
- 本流程只删除运行记录，PVC 等附带资源在清理后是否残留，没有验证；
- 改动这些字段后的模板没有实测能否跑通。

其他说明：

- 测试模板会**保留**。11 个接口里没有删除模板的接口，只能事后到控制台处理。
- 首次运行后，模板 `status` 会变为 `running`，删光运行记录后也不会变回。
- 用户对整体方案表示同意后，每个写步骤仍要单独展示预览和 body 取值，逐一确认。

#### 准备请求体

```bash
cp <skill目录>/templates/pipeline-cpu-smoke.yaml ./smoke.yaml
# 把 smoke.yaml 里的 <队列ID>、<镜像地址> 换成用户确认过的值
python3 -I -c 'import json,sys; json.dump({"name": sys.argv[2], "description": "workflow openapi e2e", "pipelineType": "normal", "resourcePoolId": sys.argv[3], "manifest": open(sys.argv[1], encoding="utf-8").read()}, open(sys.argv[4], "w", encoding="utf-8"), ensure_ascii=False, indent=2)' ./smoke.yaml <唯一模板名> <资源池ID> ./pipeline.json
```

#### 步骤与判定

| 序 | Action | 做什么 | 判定 |
|---|---|---|---|
| 1 | DescribePipelines | 按唯一模板名 `name` 查询 | 200；逐条比对，必要时翻页，确认没有同名模板 |
| 2 | CreatePipeline | 提交 `pipeline.json`，加 `--manifest-input-format yaml` | 返回 `pipelineId` |
| 3 | DescribePipeline | 回读该模板；用原文查询核对 manifest | `name`、`pipelineType`、`resourcePoolId` 与提交一致；manifest 解码一次等于 smoke.yaml |
| 4 | UpdatePipeline | `pipelineId` 放 query；body 只改 `name`，例如加 `-updated` 后缀 | 再调 DescribePipeline，`name` 已是新值 |
| 5 | CreatePipelineRun | body 为 `{"pipelineId": "<模板ID>"}` | 返回新 `runId`，记为运行 A |
| 6 | DescribePipelineRun | 查运行 A | `pipelineId` 等于模板 ID；`status` 为 `pending`/`running`；`retryable` 为 false |
| 7 | DescribePipelineRunNodes | 查运行 A 的节点 | `nodes` 非空；出现 `jobId` 表示作业已提交 |
| 8 | StopPipelineRun | 运行 A，body 为 `{"terminate": true, "message": "..."}` | 轮询 DescribePipelineRun 到 `terminated`；`retryable` 变为 true；节点为 `manualtermination` |
| 9 | RetryPipelineRun | 运行 A，body 为 `{"mode": "full"}` | 返回与 A 不同的新 `runId`，记为运行 B；A 的记录保留 |
| 10 | DescribePipelineRun | 按固定间隔轮询运行 B | 到达 `succeeded`，出现 `finishedAt`；这一步同时证明可运行性 |
| 11 | DescribePipelineRunNodes | 查运行 B | 节点为 `succeeded` |
| 12 | DescribePipelineRuns | 按 `pipelineId` 查第一页，可再加 `status=succeeded` | 不加筛选时含 A（terminated）和 B（succeeded），`total` 为 2；加筛选时只剩 B |
| 13 | DeletePipelineRun | 依次删除 A、B，分别预览、分别确认 | 各返回 200 并回显 runId |
| 14 | DescribePipelineRun | 再查 A、B | 都返回 404 `pipelineRunNotFound` |
| 15 | DescribePipelineRuns | 再查该模板的运行列表 | `total` 为 0 |

#### 要点

- **同一条运行先停止、再全量重试**：一次就覆盖了"停止"和"重试"两个接口。
- **第 5～8 步要连着做**：smoke 作业一两分钟就结束，拿到运行 A 后，立即做第 6、7 步的只读查询，同时生成停止预览，一并请用户确认。
- **A 在停止生效前已经 `succeeded` 时**：
  - 如实报告"已调用停止，生效未取得证据"；
  - 是否再触发一条运行补证，由用户决定；补证要重新确认，运行计数也随之变化。
- **不要停止运行 B**，否则证明不了可运行性。B 没有到达 `succeeded` 时：
  - 先查节点和 `failureEvents` 原文；
  - 结论写"可运行性未得证"；
  - 照常执行清理，后续怎么做与用户商量。
- **删除前，A、B 都应已进入终态**：删除接口本身不要求终态，但删除后作业去向未经验证。
- **删除后回查**用 `DescribePipelineRun`，不要用 `DescribePipelineRunNodes`。
- **写入结果不明时**，按第 6 节的对照表用只读接口查实际状态，不要重复创建或重复触发。

#### 结束时汇报

- 模板 ID 与最终名称（模板保留）；
- 两个 runId 及各自的终态；
- 两次删除后的 404 证据（附 requestId）；
- 运行列表 `total` 为 0；
- manifest 回读是否一致；
- 提醒用户到控制台核对测试模板和 PVC 等附带资源。

## 随附文件说明

### `references/actions.md`

本接口族的完整契约参考。确定参数位置、字段取值、协议、错误码和状态时以它为准，不要凭通用 REST 经验推断。内容包括：

- 入口与协议：HTTP / HTTPS 实测情况、默认用 HTTP 的约定、用户要求 HTTPS 时的流程；明文告知；
- `bce-auth-v1` 签名步骤（与随附脚本一致）；
- 只读探针、错误码对照；
- 11 个 Action 的方法与参数位置、模板字段；
- manifest 编码与脚本输入格式；
- 筛选、分页与排序观察；
- 写接口响应与回读；
- 运行详情和模板 status 的语义；停止、重试、删除的行为；
- 脚本退出码、写入结果未知时的核实方式、端到端流程。

### `scripts/workflow_api.py`

命令行客户端，固定北京入口。负责拼 query、生成签名、校验字段类型与枚举、写操作预览确认，并对响应做投影。

- **查看入参**：用 `--help` 或 `<Action> --help`。驼峰字段对应连字符参数，例如 `pipelineId` → `--pipeline-id`，`pageNumber` → `--page-number`。Action 是固定子命令，拼错会在本地报参数错误（退出码 2）。
- **凭据**：只从环境变量 `AIHC_AK`、`AIHC_SK` 读取，两者需成对注入；缺失时本地报错（退出码 1）。注入方式见第 0 节。
- **协议**：
  - 默认 HTTPS，不自动降级。
  - 默认口径下，每条命令都同时加 `--scheme http --allow-plaintext-http`。
  - 只给 `--allow-plaintext-http` 时仍走 HTTPS。
  - HTTP 下签名有效期为 60 秒。
- **请求体**：
  - `--body` 指向 UTF-8 JSON 文件。
  - `manifest` 默认按 Base64 输入，发送前解码。
  - 文件里已是 YAML 原文时加 `--manifest-input-format yaml`，加之前先确认文件内容。
- **写操作**：`CreatePipeline`、`UpdatePipeline`、`CreatePipelineRun`、`StopPipelineRun`、`RetryPipelineRun`、`DeletePipelineRun`。先预览取 `fingerprint`，再用相同参数加 `--confirm <fingerprint>` 执行。
- **退出码**：0 成功；2 为预览或命令行参数错误；1 有四类来源，见第 7 节。第 ④ 类不要重发。
- **输出边界**：
  - 只投影标识、状态、时间与标量字段，运行详情额外给出 `hasFailureEvents`。
  - 不输出 `message`、`failureEvents` 原文、`manifest`、`cronExpression`、`inputParameters`、节点 `inputs` / `outputs`。

### `scripts/describe_raw.py`

只读原文查询，只支持 5 个 `Describe*`。

- **签名、协议与凭据**：规则同 `workflow_api.py`，凭据同样来自 `AIHC_AK`、`AIHC_SK`。
- **参数**：用 `--param key=value` 传 query 参数，可以重复。输出完整响应 JSON。
- **`--decode`**：Base64 字段解码一次，JSON 字符串字段解析一次，异常情况写入 `_decodeNotes`。
- **用途**：回读 manifest、originalManifest、cronExpression；查看 failureEvents、message、inputParameters 原文。
- **注意**：
  - 该脚本**尚未经过真实调用验收**，行为以代码为准。关键核对时，用不加 `--decode` 的原始输出自行解码比对（见第 7 节）。
  - 输出含模板与运行内容，不要整段贴到公开渠道。

### `templates/pipeline-cpu-smoke.yaml`

实测可跑通的最小模板。结构如下：

- 一个 `CustomTask` 任务模板，`jobType: RayJob`；
- 只有 `Head` 一个角色：1 副本，`restartPolicy: Never`，4 核 CPU、16 GiB 内存、4 GiB 共享内存；
- 一条 `python3 -c` 命令，打印后 `sleep 60` 再退出；
- `tasks` 中一个任务引用这个任务模板。

用法：复制一份，把 `<队列ID>`、`<镜像地址>` 换成用户确认过的值，整份作为 YAML 原文放进 `manifest`。

副作用：模板固定写有 `autoCreatePVC: true`、`create-from-aihcp` 标签和 `priority: normal`，会自动创建 PVC。清理后是否残留没有验证，使用前要告知用户。

用途：可运行性验证和端到端验证。它不能证明用户自己的模板可运行。

## 输出要求

**结论先行**

开头先给结论，再展开细节。

**基本信息**

写明所用 Action 名、HTTP 方法、参数位置（query 还是 body）、必填字段和字段原名，让对方可以直接照做。

**可执行的下一步（二选一）**

- 随附脚本命令：默认带 `--scheme http --allow-plaintext-http`；用户要求 HTTPS 时不带，并先做探针。
- 直接请求：
  - 地址为 `http://aihc.bj.baidubce.com/?action=<Action>...`；
  - 请求头为 `Version: v2`、`x-bce-date`、`Authorization: bce-auth-v1/...`；
  - 有 body 时加 `Content-Type: application/json`。

**凭据**

命令示例里，凭据用密钥管理器注入或不回显的 `read`，不要写 `export AIHC_SK=<值>`。

**协议说明**

- 第一次替用户用 HTTP 调用前，写出明文告知的四点。
- 用到 HTTP 时一句话说明原因：HTTPS 入口曾返回 404、开放状态变过；HTTP 两次实测都可用。
- 不要写"北京只开放 HTTP""已确认不支持 HTTPS"。

**涉及写操作时**

- 先列出需要用户确认的目标与取值。
- 给出回读或轮询的核对动作和判定条件，例如：
  - 回读的 ID 与请求一致；
  - manifest 解码一次等于提交内容；
  - 状态到达终态；
  - 删除后返回 404 `pipelineRunNotFound`。
- 不要只报告 HTTP 200。
- 写出写入结果未知时的处理：先只读核实，不原样重发。

**报错诊断**

- 先按退出码与 stderr 分清来源。
- 再写明协议、Action、HTTP 状态码与错误码、requestId，以及是否走的是 `/?action=` 路由。

**区分"已确认"、"实测观察"和"未验证"**

标"需核对"之前，先查本技能和 `references/actions.md` 是否已有定义。

- **实测观察**（可以作为默认做法，注明是观察并给出核对办法）：
  - 列表按 `createdAt` 倒序；
  - 模板 `status` 的 `init` / `running` 含义；
  - `retryable` 的取值；
  - HTTPS 曾不可用、后来可用。
- **未验证**：
  - 优雅停止的收敛时间；
  - 对运行中的运行做全量重试的表现；
  - 哪些字段组合会导致 `CreateFailed`；
  - `manifest` 与 `originalManifest` 的实际内容差异；
  - `isCronRunOnce` 的语义；
  - 删除运行中的运行后，作业是否终止；
  - smoke 模板创建的 PVC 在清理后是否残留；
  - `describe_raw.py` 的真实调用表现；
  - HTTPS 能否长期可用；
  - 写入结果未知时核实对照表的实际效果。

**其他**

- 不补造字段、路径、鉴权方式、SDK 模块名、CLI 子命令、Action 名或删除模板的接口。
- 调用方要求结构化输出时，按调用方给出的格式输出。

## 常见误判

### 协议相关

- 写"北京只开放 HTTP""已确认不支持 HTTPS"。实际情况是 HTTPS 开放状态变过，默认用 HTTP 是本技能的约定。
- 回答"为什么默认用 HTTP"时，没讲 HTTPS 曾返回 404、HTTP 两次实测都可用。
- 用户要求 HTTPS 时，遇到 404 就自动改回 HTTP。
- 无 HTTPS 要求时，先按脚本默认协议发请求，失败后再"降级"。
- 把 HTTPS 的 `404 ResourceNotFound` 当成接口未上线、对象不存在、参数错误或鉴权失败。
- 以为"两个协议参数只给一个都会报错"。只给 `--allow-plaintext-http` 不报错，请求会照常走 HTTPS，要看输出的 `scheme`。
- 预览和确认用了不同的协议参数；拿 HTTPS 下的预览指纹去确认 HTTP 写入。
- 首次用 HTTP 时没做明文告知；在 manifest 里放了密钥或口令。
- 把北京的协议结论外推到其他地域或其他接口族。

### 凭据相关

- 示例写成 `export AIHC_SK=<签名密钥>`，用户照抄后 SK 进入 shell 历史。

### 错误码与退出码相关

- HTTP 下遇到 `ResourceNotFound` 还去换协议。应该查 Action 拼写和根路径。
- 用随附脚本拿到 `ResourceNotFound` 后，还让用户去查 Action 拼写。脚本里 Action 拼错会在本地以退出码 2 拦下，请求到不了服务端。
- 说"只有 HTTP 下的 `pipelineNotFound` 才表示不存在"。两种协议下业务错误码相同，不能说明对象是否存在的只有 HTTPS 下的 `ResourceNotFound`。
- 遇到 `pipelineNotFound` / `pipelineRunNotFound` 去换协议。应该核对 ID。
- 把以下确定性的 500 `InternalError` 当成瞬时故障反复重试：
  - `DescribePipelineRunNodes`、`StopPipelineRun` 对不存在 runId 返回的 500；
  - `CreatePipelineRun` 对不存在模板 ID 返回的 500。
- 写请求遇到超时、429、5xx 时，原样重发 `--confirm` 命令。
- 把退出码 2 一律当成预览；把 body 字段错误、只给 `--scheme http` 归为退出码 2（实际都是 1）。
- 把退出码 1 一律当成"请求失败"。第 ④ 类（服务端已返回 2xx）下写入可能已生效，重发会重复写。

### 请求构造相关

- 把 action 契约改写成通用 REST：自造资源路径、Bearer 令牌、`pageNum`、用 `PUT` / `DELETE` 更新资源。
- 把 `CreatePipelineRun` 的 `pipelineId` 放进 query；把查询类接口的 `pipelineId` / `runId` 放进 body。
- manifest 编码：
  - 请求里的 `manifest` 发 Base64，看到 200 就认为创建成功；
  - 对实际是 Base64 的文件加 `--manifest-input-format yaml`，静默建出坏模板；
  - 把响应里的 `manifest` 当 YAML 直接读。
- 把 `inputParameters`、节点 `inputs` / `outputs` 当对象直接取字段。
- 按字面推断 `isCronRunOnce` 的用法；用 cron 模板实现"只跑一次"。

### 回读相关

- 创建或更新返回成功，就认为模板可用。
- 因为 `CreatePipeline` 响应里没有 `resourcePoolId`，就判定该字段没生效。
- 把 normal 模板回读出的 `disabled="true"`、`status=init` 当成创建异常。
- 写入结果未知时直接重发 Create 或重复触发运行，没有先用只读接口核实。

### 预览与写操作相关

- 把写操作预览正常当成接口连通或凭据就绪。
- 只凭预览打印的字段名和指纹就执行写入，没有核对 body 里的取值。
- 未做同协议只读预查就写入；预查失败时断言对象不存在。
- 未取得用户明确同意，就触发运行、停止、重试或删除；把整体同意当成每个写步骤的同意。

### 停止与删除相关

- 停止接口返回 200 就宣布已停止。
- 一定要等 `argoPhase=failed` 才判定停止完成。应以运行 `status=terminated` 为准。
- 运行在停止生效前已自然结束，仍报告"停止已生效"。
- 停止还没生效就做断点重试。
- 用 `DeletePipelineRun` 代替停止。
- 断言"删除一定不会终止作业"或"删除会终止作业"。实际情况是未验证。
- 以为删除必须等运行结束。
- 用 `DescribePipelineRunNodes` 回查删除结果。

### 重试相关

- 把 `retryable` 套到全量重试上，声称 `succeeded` 的运行不能再跑。
- 对 `succeeded` 的运行用 `breakpoint`，结果返回 400 `InvalidRunStatus`。
- 期待 `full` 沿用原 runId；以为 `breakpoint` 会生成新 runId；把 `breakpoint` 返回原 runId 当成异常。

### 状态与字段判读相关

- 把模板 `status=running` 当成"当前有运行在跑"。
- 把"模板 `status=running`、运行列表 `total=0`"说成数据异常。
- 用模糊匹配得到的部分 `pipelineId`，或带着 `status` / 时间筛选去判断"当前有没有运行在跑"。
- 把模板 `status` 标成"未定义、需核对"。
- 把模板 `status` 和运行 `status` 混为一谈。
- 用固定状态集合判定响应非法；把 `CreateFailed`、`manualtermination`、`job-submitting`、`scheduled` 强行映射成 `failed`。
- 把 `job-submitting` 阶段 `jobId` 为空当成异常。
- `failureEvents` 为空时编造根因，没有先查节点列表。
- 把接口文档已有定义的字段说成"没有说明"，例如 `manifest` 与 `originalManifest` 的区别、`runType` 的取值。
- 照搬文档示例里 `failed` 配 `retryable=false` 的示意数据。

### 筛选、排序与模板字段相关

- 为找最近一次运行而翻完所有页再排序，或者声称无法确定最近一次。实际取第一页第一条，再用 `createdAt` 核对即可。
- 把"按 `createdAt` 倒序"说成文档承诺。
- 把 `name`、`pipelineId` 当精确匹配，或忘了 `resourcePoolId` 是精确匹配。
- 用未证实的大小写处理或 `LIKE` 语义解释筛选结果。
- 把 `disabled` 写成布尔值，或把 `"true"` / `"false"` 的语义写反（`"true"` 是暂停）。
- 给 normal 模板附 `cronExpression`；把 `concurrencyPolicy` 当成开关。
