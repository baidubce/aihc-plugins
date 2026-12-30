---
name: lake-catalog
description: 将 Lance 表登记到数据湖目录，自动创建或复用 catalog、database 和表元数据并等待首扫完成，支持开发机、AIHC 工作流和后续元数据检索
---

# Lance 数据湖元数据登记

## 适用场景

当用户需要“把 Lance 表变成可检索的数据湖元数据”“创建数据目录”“把主表登记到某个 catalog/database”时使用。登记后，数据湖中的 catalog、database、table 元数据会指向该 Lance 表，后续可按元数据检索和消费。

本 skill 直接调用数据湖控制面 OpenAPI（bce-auth-v1 签名，仅用 Python 标准库，不依赖镜像内模块）：按输入路径调用 BOS ListObjects 发现 `*.lance` 表，再依次调用：

- `POST /catalog/v1/catalog/list` → `/catalog/v1/catalog/create`（同名已存在则复用）
- `POST /catalog/v1/database/list` → `/catalog/v1/database/create`
- `POST /catalog/v1/table/list` → `/catalog/v1/table/create`（`format=1`，`managedMode=2` 登记已写好的 Lance 表；同名表指向不同路径时报错不覆盖）
- `POST /catalog/v1/table/get`（轮询 `currentVersion` 等待首扫完成）

该步骤不执行分布式计算，不需要 GPU 或 Worker。在工作流中运行时，仍需满足 [RayJob 镜像要求](references/workflow-integration.md#最小节点模板片段)。

## 前置条件

1. 输入 `--root` 是已经存在的 Lance 表 URI 或路径，例如 `bos://<bucket>/<prefix>/episodes.lance`；不要指向普通目录或尚未写完的表。
2. 目标 `--catalog`、`--database`、`--name-prefix` 已与用户确认。若目标不存在会自动创建；使用唯一且可识别的名前缀，避免与已有表撞名。登记会写入数据湖元数据，属于写操作。
3. 登记脚本本身只需 Python 3（标准库），无需安装 `daft` / `bce_lake` 等额外依赖；能访问数据湖控制面（`LAKE_ENDPOINT`）和 BOS（发现表、列表用同一组 AK/SK）。
4. 仅支持已开通北京（`bj`）数据湖的账号。
   - 默认入口：`http://aihc-dl.bj.baidubce.com`。
   - HTTP 不加密传输。仅在可信网络中、经用户明确同意后使用；不符合安全要求时停止。
   - `LAKE_ACCESS_KEY` / `LAKE_SECRET_KEY` 未设置时默认复用 `AIHC_AK` / `AIHC_SK`（也可通过环境变量或授权环境文件单独提供 `LAKE_ENDPOINT`、`LAKE_ACCESS_KEY`、`LAKE_SECRET_KEY`，临时凭证可加 `LAKE_SESSION_TOKEN`）。凭据不能写入命令、模板、输出或日志。
   - 账号须能列举目标 BOS 前缀，查询目录、库和表，并具备创建缺失元数据的权限。
5. 工作流中的 Lance 表与登记服务需要网络可达，且凭据与服务在同一授权范围。跨地域或跨账号的输入路径先确认可读。

## 只读核验权限

先用 BOS `ListObjects` 核对目标前缀。按上述签名方式请求 `POST /catalog/v1/catalog/list`，请求体为 `{"pageNo":1,"pageSize":200}`。确认响应无业务错误；已有目标时，用 `catalogId` 调用 `database/list`，用 `databaseId` 调用 `table/list`，核对目标库和表。无权访问时请账号管理员核查授权，不通过创建资源来试权限。列表成功不代表有写权限；脚本的本地预览也不验证权限。

## 执行步骤

1. **准备目标参数**：确认 Lance 表 URI、catalog、database、name-prefix、`--wait` 秒数和 `--lake-env-file` 路径（或已注入环境变量）。
2. **生成预览（不发写请求）**：

   ```bash
   python3 <lake-catalog skill目录>/scripts/lake_catalog.py \
     --root bos://<bucket>/<prefix>/episodes.lance \
     --catalog catalog_name --database database_name --name-prefix run_prefix \
     --wait 120 \
     --lake-env-file /secure/path/lake.env
   ```

   脚本退出码为 2，输出 JSON 预览，包括 `endpointHost`、`api`（将调用的 OpenAPI 列表）、`ready`、缺失凭据和 `fingerprint`。预览不会发起任何请求，也不会输出 AK/SK 原文。`--root`、catalog、database、name-prefix、wait 或 endpoint 改变后指纹会变化。
3. **向用户确认**：逐项展示将扫描的 Lance 路径、catalog、database、name-prefix、等待秒数，以及“会创建缺失的元数据并触发首扫”。确认后再执行。
4. **执行登记**：把预览得到的指纹填入 `--confirm`：

   ```bash
   python3 <lake-catalog skill目录>/scripts/lake_catalog.py \
     --root bos://<bucket>/<prefix>/episodes.lance \
     --catalog catalog_name --database database_name --name-prefix run_prefix \
     --wait 120 \
     --lake-env-file /secure/path/lake.env \
     --confirm <fingerprint>
   ```

   脚本按上面的 OpenAPI 顺序幂等创建/复用 catalog、database、table 并等待首扫，结果以 JSON 打印（`catalogId`、`databaseId`、`tables`、`unscanned`）。成功返回 0；缺少凭据、`--confirm` 不匹配、参数不合法、同名表指向不同路径或接口返回错误时不会执行/直接失败并保留错误信息。`--bos-region` 可指定 BOS 地域（默认从 `LAKE_ENDPOINT` 主机名推断，如北京地域标记 `bj`）。
5. **验证元数据**：登记成功后，数据湖控制面会按 `catalog/database/table` 保存元数据并完成首次扫描。使用有权限的数据湖控制台或 catalog API 查询目标 catalog 和 database，确认表元数据指向输入的 Lance 路径、扫描完成；检索/查询时使用目标 catalog/database 和登记出的表名。未完成扫描前不要把元数据当作可用。
6. **工作流接入**：把登记步骤接在生成 Lance 表的节点之后，用 CPU 节点运行，不申请 GPU，也不需要 Worker。模板片段、参数化方式和确认指纹回填见[工作流接入参考](references/workflow-integration.md)。

## 凭据与诊断

- `LAKE_ACCESS_KEY` / `LAKE_SECRET_KEY` 未单独配置时复用 `AIHC_AK` / `AIHC_SK`；`LAKE_ENDPOINT` 默认值见[前置条件](#前置条件)。不要打印任何凭据。
- `--lake-env-file` 只解析 `LAKE_ENDPOINT`、`LAKE_ACCESS_KEY`、`LAKE_SECRET_KEY`、`LAKE_SESSION_TOKEN` 四类键，不执行 Shell 语法；进程中同名环境变量优先于文件中的值。
- `endpointHost` 只显示 scheme 和主机，不显示可能包含参数的完整地址；指纹绑定的是 `endpointHost`，不会把凭据值写入输出或指纹。
- 脚本只依赖 Python 3 标准库，不依赖镜像内模块；若 BOS ListObjects 失败，检查 `--root` 是否 `bos://`/`s3://` URI、AK/SK 是否有该桶读权限以及 `--bos-region` 是否正确。
- 数据湖目前只开放 bj 地域；若 `LAKE_ENDPOINT` 主机带非 `bj` 地域标记，脚本会在预览前拒绝并提示改用北京地域入口；预览输出中的 `endpointRegion` / `supportedRegions` 会显示当前 endpoint 识别到的地域与支持列表。
- 若返回数据湖权限错误，核对 `LAKE_ACCESS_KEY` 对应的目录权限、目标 catalog/database 是否可写、服务端点和地域；权限问题不自动重试。
- 若返回超时，可能仍在服务端扫描。先通过数据湖控制台或 API 查询目标元数据状态，确认未创建后再重试，避免重复登记。
- 登记结果只说明元数据已创建/复用；继续验证表内容是否可检索、是否可由下游读取时，需另行执行只读查询。

## 随附文件

- `scripts/lake_catalog.py`：参数校验、环境文件解析、预览指纹、确认门禁、子进程执行和输出脱敏。
- `references/workflow-integration.md`：工作流 CPU 节点命令、模板参数、共享位置、凭据注入和失败处理。
