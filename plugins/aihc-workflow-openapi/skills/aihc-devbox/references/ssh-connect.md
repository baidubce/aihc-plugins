# 连接已有百舸开发机与远端执行规范

当用户手头已有运行中的百舸开发机（给出公网 `<host>:<port>` 或完整 `ssh` 命令）时，按「探端口 → 取授权 → 验登录」三步顺序接入，不得颠倒。

## 1. 连接参数收集与规范化

- 用户给出 `<host>:<port>` 时，补齐为 `ssh -p <port> [-i <key_path>] root@<host>`；若只给 `host` 未给 `port`，向用户确认公网监听端口，不默认 `22`。
- 用户给出整条 `ssh` 命令时直接解析连接参数；若命令中夹带远端命令、管道、分号或重定向，先剥离为纯连接参数，无法安全剥离时请用户重新提供。

## 2. 本地 TCP 探测 → 授权确认 → 登录验证

1. **本地 TCP 探测**（不读取私钥、不发起远端执行）：
   ```bash
   nc -z -w 5 <host> <port> && echo "tcp open" || echo "tcp unreachable"
   ```
   若无 `nc`，用 `curl -s --connect-timeout 5 -o /dev/null telnet://<host>:<port>` 替代。端口不通时直接向用户报告并请其检查开发机状态、BLB 监听或安全组。
2. **远端执行授权**：向用户展示规范化后的 SSH 命令（私钥只显示路径）及 `tcp open` 结果，请用户选择：
   - **授权远端执行（推荐）**：后续只读排查直接执行，修改环境、清理与保存镜像前仍按阶段确认；
   - **仅生成命令（dry-run）**：全程只输出待执行命令，不在远端执行。
3. **登录验证**（仅授权远端执行后运行）：
   ```bash
   <SSH_CMD> -o StrictHostKeyChecking=accept-new -o BatchMode=yes "echo connected"
   ```
   输出含 `connected` 且退出码为 `0` 视为连通。常见失败处理：

| 现象 | 原因与处理建议 |
|---|---|
| 新建或刚重启后短时间内 `Connection refused` | 容器内 `sshd` 仍在启动，每 10 秒重试一次，最多等待 3 分钟 |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | 开发机重启或 `ModifyDevInstance` 重建了 Pod，提示执行 `ssh-keygen -R "[<host>]:<port>"` 后重试一次 |
| `Permission denied (publickey)` | 核对私钥路径、公钥是否已注入开发机，以及 `/root/.ssh/get_authorized_keys.sh` 是否完好 |
| 私钥带口令导致 `BatchMode` 失败 | 提示用户在本机执行 `ssh-add <key_path>` 后再试 |

## 3. 远端执行安全纪律

- 多行脚本统一通过 stdin 传递：`<SSH_CMD> -o BatchMode=yes 'bash -s' <<'REMOTE' ... REMOTE`，不对 `SSH_CMD` 使用 `eval`。
- 读取 `/proc/1/environ` 检查镜像原始 `PATH` 时，只筛选 `PATH|HOME|LD_LIBRARY_PATH|CONDA|UV_` 等非敏感键，严禁全量回显环境变量。
- 不在开发机可写层写入云账号 `AK/SK`、镜像仓库永久密码或个人私钥。
