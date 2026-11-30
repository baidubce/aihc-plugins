---
name: aihc-gpu-pool-finder
description: 需要找某卡型有空闲卡的百舸（AIHC）资源池或队列时使用：查账号下哪些资源池 / 队列有指定接口规格（如 rtx_rpbzzz6_96g_cgpu）的卡、哪里还有空闲卡及 CPU / 内存余量、选池选队列跑任务或建开发机前找资源。只读，走百舸公开 OpenAPI，支持北京、苏州等地域。触发词：找资源池、有卡的资源池、空闲卡、可用卡、卡资源、哪个池有卡、哪个队列有卡、GPU 资源池。
---

# 按卡型查找有空闲卡的资源池与队列

只读，只依赖 Python 3.10+ 标准库。扫描指定地域下 running 状态的自运维（common）和全托管（dedicatedV2）资源池，调用的都是百舸公开 OpenAPI（`aihc.<地域>.baidubce.com`）的查询接口，不建、不改任何资源。

```bash
python3 <skill_dir>/scripts/find_gpu_pools.py [--region bj,su] [--card <接口规格标识>[,...]] [--min-free N | --free-only] [--format md|json] [--output <文件>]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--region` | `bj` | 地域缩写，逗号分隔，如 `bj`、`su`；也认 `suzhou`、`苏州`、`beijing` |
| `--card` | `rpbzzz6` | 卡型关键字（接口规格标识），按子串匹配 descriptor 或卡型名，忽略大小写和符号 |
| `--min-free` | 0（全部列出） | 只列空闲卡不少于 N 张的资源池和开放队列；报告末尾另列「空闲卡不少于 N 张的开放队列」 |
| `--free-only` | 关 | 同 `--min-free 1` |
| `--format` | `md` | `json` 输出结构化结果，字段见下文 |
| `--output` | 标准输出 | 输出文件路径 |
| `--aksk` / `--account` | 无 | 用 `~/.aihc/aksk.yaml` 格式的凭证文件时指定；文件里只有一个账号时可以不传 `--account` |

## 凭证

查找顺序：`--aksk` 文件 → 环境变量 `BCE_AK` + `BCE_SK` → `AIHC_AK` + `AIHC_SK` → `AIHC_AKSK_PATH` 指向的文件 → `~/.aihc/aksk.yaml`。

- 都没有时停下来问用户凭证放在哪里，不要猜路径。
- 用户给的是 env 文件时，在同一条命令里加载再运行，例如 `( set -a; . <env 文件>; set +a; python3 <skill_dir>/scripts/find_gpu_pools.py --region bj )`。
- 不读取、不打印凭证内容（不 `cat` 凭证文件，不 `echo $BCE_SK`，不 `env`），不把凭证写进仓库或报告。
- 凭证文件格式见 `references/aksk.example.yaml`。

## 怎么回答「哪里有 N 张空闲的某卡」

1. 用 `--card <卡型> --min-free N` 跑一次，看报告末尾「空闲卡不少于 N 张的开放队列」。
2. 给用户列出资源池名、队列名、队列 ID 和空闲卡数，按空闲卡从多到少排。
3. 要在单台机器上用 N 张卡（如单机多卡训练、开发机）时，再看资源池行的「单节点最多空闲」是否不少于 N：队列总空闲够，不代表有一台节点空出这么多。
4. 没有满足条件的队列时如实说没有，再给出这个卡型空闲最多的几个队列，不要换成别的卡型凑数。

## 输出口径

报告依次是：汇总表（卡型 × 地域的 GPU 余/总及池数）、每个卡型一张明细表、空闲卡达标的开放队列（给了 `--min-free` 时）、余量未知的节点、各地域出现的 GPU 卡型、扫描失败。明细表每个资源池一组行，`行` 列区分资源池 / 队列 / 未入队节点；资源量都是「余/总」，只统计命中卡型的节点。

| 列 | 含义与来源 |
|---|---|
| 可用节点/总 | 节点 `statusPhase` 为 running / ready、`nodeHealth` 为真且没有 cordon 才算可用（`DescribeNodes`） |
| 资源池 GPU / CPU / 内存 | 可用节点余量之和。自运维池取 `DescribeNodes` 的 `nodeResource.remaining`；全托管池 `DescribeNodes` 不返回余量，取 `DescribeResourcePoolOverview` 里同名节点的 `remaining` |
| 单节点最多空闲 | 资源池里空闲卡最多的那台节点的空闲卡数 |
| 队列 | `DescribeQueues` 的顶层队列中配置了该卡的；全托管池的队列 ID 是物理队列下的 Elastic 子队列（提交作业用这个），资源取物理队列；`(根队列)` 是池级默认队列 |
| 队列 GPU | `capability` / `remaining` 的 `acceleratorCardList`；`remaining` 没给该卡时用 `capability - allocated` |
| 队列 CPU / 内存 | 队列整体余量，不按卡型拆分；`-` 表示接口没返回 |
| 未入队节点 | 只有全托管池有：可用、但还没绑定队列的节点，可以拿来建队列 |

`--format json` 的结构：`cards[].summary.<地域>`（`pools`、`gpu_free`、`gpu_total`、`nodes_unknown`）、`cards[].pools[]`（资源池汇总、`max_node_free`、`queues[]`、`unqueued`）、`matches[]`（空闲卡达标的开放队列）、`card_types[]`、`errors[]`。

## 公开接口给不了的，脚本不估算

- **余量未知的节点**：全托管池里创建中或未就绪的节点，总览接口没有它们的统计，脚本记为「余量未知」，单列出来，不计入空闲，也不估算。
- **池级总览的空闲数不能用**：`DescribeResourcePoolOverview` 里池级 `acceleratorsStatistic.idle` 实测一直是 0，脚本按节点汇总，不读这个字段。
- **卡型关键字**：用接口规格标识（如 `RPBZZZ6` / `baidu.com/rtx_rpbzzz6_96g_cgpu`）。明细显示「无匹配资源池」时，对照「各地域出现的 GPU 卡型」确认关键字。

## 注意事项

- 自运维池的 Physical / Regular 队列是配额，总量可以大于节点实有卡数，以资源池行为准。
- 余量是查询那一刻的快照，提交前可能被别人占走；余量够只是必要条件，驱动版本、卡型资源名、RDMA 等是否满足任务要求要另外确认。
- 借用队列（队列名里带「借用」「随时清理」等字样）上的资源会被回收，跑长任务前告诉用户。
- 「扫描失败」里单个资源池的 403 通常是账号对该池没有权限，不影响其他池；整个地域失败多半是凭证错误或网络不通，按错误摘要处理。偶发的超时、429、5xx 脚本已自动重试 3 次。
- 扫描北京全部资源池约需 1～2 分钟。
