# 随附样例（脱敏）

`fixtures.json` 是脱敏样例集合，形状取自真实运行证据，ID 一律占位。顶层 `cases` 下每个场景一个键，值里按需含 `run`（原始运行详情）、`nodes`（节点列表）、`job_probe`（底层作业查询）、`acceptance`（验收工件）、`bos_list`（对象前缀列表）、`bos`（对象独立读回记录）、`validator`（业务验收器输出）；成功场景另带 `verify_args`（验收时应传的预期行数与对象数）。

| 场景 | 真实结局 | 期望判决 |
|---|---|---|
| `eviction-before-compute` | 计算前被平台驱逐（Pod 被拒） | `platform_eviction_before_compute`，环境失败，可直接有界重试 |
| `eviction-before-compute-ephemeral` | 计算前被平台驱逐（临时存储不足）；节点有作业 ID 但底层作业 404 | `platform_eviction_before_compute`，未产生计算 |
| `eviction-mid-run` | 第一阶段成功、第二阶段被驱逐 | `platform_eviction_mid_run`，重试前必须先判工作目录是否被占用 |
| `control-loop-fault` | 三个节点成功、末阶段失败、无平台签名、无验收工件 | `undetermined_failure`，先补证据，不猜原因 |
| `controlled-business-failure` | 设计内受控失败：行级错误保留、末阶段失败、前缀零业务对象 | `controlled_business_failure`，不重试 |
| `success-smoke` | 单视频冒烟成功 | `succeeded`；验收 1 行、2 个对象 |
| `success-full` | 两视频全量成功 | `succeeded`；验收 2 行、3 个对象 |
| `success-derived` | 派生模板两视频成功 | `succeeded`；验收 2 行、3 个对象 |

`control-loop-fault` 里的 `bos` 为空、`validator` 未通过，是**反例**：用来验证「缺证据即失败」。

`workdir-sample.json` 描述一个样例工作目录（含一个子目录与四个文件），用于隔离移动的预演与拒绝场景；用 `scripts/quarantine_move.py --sample-from assets/workdir-sample.json --sample-dir <临时目录>` 物化后再预演或移动。

用法：

```bash
python3 scripts/triage_run.py --cases assets/fixtures.json --case eviction-mid-run
python3 scripts/verify_acceptance.py --cases assets/fixtures.json --case success-full --expect-rows 2 --expect-objects 3
python3 scripts/quarantine_move.py --sample-from assets/workdir-sample.json --sample-dir /tmp/quarantine-sample-src --dst /tmp/quarantine-sample-dst
```
