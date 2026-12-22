---
name: aihc-gpu-pool-finder
description: 按百舸（AIHC）接口规格标识查找有空闲卡的资源池、队列及同池配对 CPU 队列；汇总卡数、CPU 和内存余量，用于提交工作流、任务或创建开发机前选池选队列。只读调用公开 OpenAPI，支持北京、苏州等地域。用户提到找资源池、空闲卡、可用卡、卡资源、队列余量、配对 CPU 队列、接口规格或 GPU 资源池时使用。
---

# 按接口规格标识查找资源池与队列

只读，只依赖 Python 3.10+ 标准库。扫描指定地域下 running 状态的自运维（common）和全托管（dedicatedV2）资源池，只调用百舸公开 OpenAPI（`aihc.<地域>.baidubce.com`）的查询接口，不建、不改资源。

所有筛选、报告和回答均使用接口规格标识，例如 `<YOUR_GPU_SPEC>` 或完整资源名 `baidu.com/<YOUR_GPU_SPEC>`。不转换、不推断或展示商品名称及对应关系。用户没有提供规格标识时，先省略 `--card` 查询所有可见规格。用于管线或建机时，根据目标池、单节点余量、同池 CPU 队列、算子和挂载约束推荐可行候选；不要求用户抄录能自查的规格，不擅自替换指定规格或分配资源。分数卡调度能力不能从整卡余量推断。

```bash
python3 <skill_dir>/scripts/find_gpu_pools.py --region bj --card <YOUR_GPU_SPEC> --min-free 1
python3 <skill_dir>/scripts/find_gpu_pools.py --region bj --card <YOUR_GPU_SPEC> --min-free 1 --include-cpu-queues
python3 <skill_dir>/scripts/find_gpu_pools.py --region bj,su --format json
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--region` | `bj` | 地域缩写，逗号分隔；也认 `beijing`、`suzhou`、`北京`、`苏州` |
| `--card` | 所有可见接口规格 | 精确匹配接口规格标识，逗号分隔。完整资源名与短规格标识等价，忽略大小写；不使用商品名称、别名或模糊匹配 |
| `--min-free` | 0（全部列出） | 只列空闲卡不少于 N 张的资源池和开放队列 |
| `--free-only` | 关 | 同 `--min-free 1` |
| `--include-cpu-queues` | 关 | 附带列出命中资源池内的开放纯 CPU 队列及核数/内存余量，用于异构工作流同池配对 `cpu_queue_id` 与 `gpu_queue_id` |
| `--format` | `md` | `json` 输出结构化结果 |
| `--output` | 标准输出 | 输出文件路径 |
| `--aksk` / `--account` | 无 | 兼容 `~/.aihc/aksk.yaml` 格式的凭证文件；多个账号时用 `--account` 选定 |

## 凭证

查找顺序：`--aksk` 文件 → 环境变量 `BCE_AK` + `BCE_SK` → `AIHC_AK` + `AIHC_SK` → `AIHC_AKSK_PATH` 指向的文件 → `~/.aihc/aksk.yaml`。

- 找不到时询问用户凭证路径，不猜路径。
- 用户提供 env 文件时，在同一条命令里加载再运行：`( set -a; . <env 文件>; set +a; python3 <skill_dir>/scripts/find_gpu_pools.py --region bj )`。
- 不读取或打印凭证内容，不 `cat` 凭证文件、不执行 `env`，不将凭证写入仓库或报告。
- 文件格式见 `references/aksk.example.yaml`。

## 回答空闲卡查询

1. 仅接受接口规格标识。省略 `--card` 可列出账号可见的规格，确认后用 `--card <接口规格标识> --min-free N` 查询。
2. 按空闲卡数降序列出接口规格、地域、资源池 ID、队列 ID、空闲卡数。脚本不输出可能夹带商品名称的资源显示名；`pool_name`、`queue_name` 兼容字段填对应 ID，供用户在控制台定位。
3. 单机或单 Worker 需要 N 张卡时，再检查「单节点最多空闲」不少于 N；队列总空闲够不等于一台节点放得下。
4. 为 CPU/GPU 分离工作流选队列时，加 `--include-cpu-queues` 在同一全托管资源池下同时选定 GPU 队列与配对 CPU 队列。
5. 没有满足条件的队列时如实报告，不换别的规格凑数。
6. 不复述接口描述字段、资源显示名里的商品名称；不提供对应关系或猜测实际硬件。

## 输出口径

报告依次包含接口规格×地域汇总、资源池和队列明细（开启 `--include-cpu-queues` 时含同池 `CPU队列` 行）、空闲卡达标的开放队列、余量未知节点、可见接口规格、查询错误。JSON 中 `cards[].card`、`matches[].card`、`card_types[].spec` 均为短接口规格标识。不输出接口 descriptor、品牌或商品描述。

| 字段 | 来源与规则 |
|---|---|
| 规格标识 | 从 `DescribeNodes.nodeStatus.nodeResource` 的 `accleratorDescriptor` / `acceleratorDescriptor` 读取完整资源规格；仅接受符合接口规格格式的值，再检查 `accleratorType` / `acceleratorType`。去掉 `baidu.com/` 前缀后精确匹配，不输出未通过格式检查的值 |
| 可用节点 | `statusPhase` 为 running / ready、`nodeHealth` 为真且没有 cordon |
| 资源池卡数、CPU、内存 | 可用节点余量之和；优先用 `DescribeNodes.nodeResource.remaining`，缺失时取 `DescribeResourcePoolOverview` 同名节点统计 |
| 单节点最多空闲 | 命中规格节点的最大空闲卡数 |
| 队列 | `DescribeQueues` 的顶层队列；全托管池返回物理队列下的 Elastic 子队列 ID，资源量取物理队列 |
| 队列卡数 | `capability` / `remaining` 的 `acceleratorCardList`；必要时通过节点和队列的接口字段关联计数，描述字段只参与内存中的接口关联，不进入报告 |
| 队列 CPU、内存 | 队列整体余量，不按规格拆分；`-` 表示接口未返回 |
| 未入队节点 | 全托管池中可用但未绑定队列的节点 |

全托管池中创建中或未就绪的节点可能没有余量统计，标为「余量未知」，不计入空闲，也不估算。资源池总览的 `acceleratorsStatistic.idle` 不用于空闲统计，按节点统计。

## 注意事项

- 自运维池的 Physical / Regular 队列是配额，可能大于节点实有卡数，以资源池行为准。
- 余量是查询时快照；提交前可能变化。驱动、完整资源名、RDMA 等运行要求另行确认。
- 资源显示名不在报告中展示；是否属于借用队列等使用限制应在控制台通过队列 ID 确认。
- 查询错误不回显接口的描述原文，避免把商品描述或敏感信息带入报告；检查账号权限、地域和网络后重试。
- 偶发超时、429、5xx 自动重试 3 次。扫描北京全部资源池约需 1～2 分钟。
