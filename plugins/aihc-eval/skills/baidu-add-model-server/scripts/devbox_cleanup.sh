#!/usr/bin/env bash
# Copyright 2026 Baidu, Inc. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# 交付前清理（步 7「清理」/ 0c 保存第 1 层前）。在开发机上以 root 运行，经 SSH 管道传入：
#   <SSH_CMD> -o BatchMode=yes "MS_NAME=<name> MODE=list bash -s" < <skill目录>/scripts/devbox_cleanup.sh
#   G5 确认后：
#   <SSH_CMD> -o BatchMode=yes "MS_NAME=<name> MODE=delete bash -s" < <skill目录>/scripts/devbox_cleanup.sh
#
# 环境变量：
#   MODE        list（默认，只列不删）| delete
#   MS_NAME     服务名；给了就先停 /opt/ms-<name>/ 下的进程（第 1 层没有服务时不给）
#   MS_PORT     停服务后确认这个端口不再监听，默认 18000
#   EXTRA_PATHS 额外要删的路径（空格分隔，不支持含空格的路径），如本次构建的 /tmp/build-<name>
#   PLATFORM_LOG_DIR 用户确认的额外运行日志目录，只清理其中普通文件
#   CLEANUP_ROOT 只给本地演练用：所有路径加这个前缀，且不停进程
#
# 只删：/tmp 改造与自检残留、shell/python history、git/docker/netrc/HF 凭据、代理行（定点删行）、
# uv 安装器在 ~/.local/bin 留下的 uv/uvx/env、/root/.ssh/environment 和 /root/.ssh 下的私钥；
# 平台写进可写层的口令文件和运行日志（code-server 的 config.yaml、jupyter 的 runtime/、用户通过 PLATFORM_LOG_DIR 指定的日志目录中的普通文件、
# supervisor 子进程日志）；包源配置里带账号密码的整份删；验证产物（/tmp/ray、/tmp/torchinductor_root、
# /root/.triton、/root/.nv）。这几类平台下次开机会重建。
# 保留：SSH 公钥、平台辅助程序及主机密钥、SSH 服务配置、/opt/ms-*、/opt/*-cache、
# /opt/ray-py、/opt/uv-*、模型环境；不 uv cache prune。
#
# 不用 set -e：每一项都可能不存在，「不存在」不是错误。只在最后的复核不通过时以退出码 1 结束。
set -uo pipefail

MODE="${MODE:-list}"
R="${CLEANUP_ROOT:-}"
MS_NAME="${MS_NAME:-}"
MS_PORT="${MS_PORT:-18000}"
case "$MODE" in list|delete) ;; *) echo "MODE 只能是 list 或 delete：$MODE" >&2; exit 2 ;; esac

TARGETS=()
PROXY_FILES=()

add() { local p; for p in "$@"; do [ -e "$p" ] || [ -L "$p" ] && TARGETS+=("$p"); done; return 0; }

echo "== 模式：$MODE"

if [ -n "$MS_NAME" ] && [ -z "$R" ]; then
  echo "== 停服务 /opt/ms-$MS_NAME/"
  if [ "$MODE" = delete ]; then
    { [ -f /tmp/ms-selfcheck.pid ] && kill "$(cat /tmp/ms-selfcheck.pid)"; } 2>/dev/null || true
    pkill -f "[/]opt/ms-$MS_NAME/" 2>/dev/null || true   # [/] 防止匹配到执行它的 shell 自己
    for _ in $(seq 30); do curl -s -o /dev/null -m 2 "http://127.0.0.1:$MS_PORT/config" || break; sleep 1; done
  fi
  if curl -s -o /dev/null -m 2 "http://127.0.0.1:$MS_PORT/config"; then
    echo "  $MS_PORT 仍在监听$([ "$MODE" = list ] && echo '（list 模式不停服务）')"
  else
    echo "  $MS_PORT 无监听"
  fi
fi

shopt -s nullglob
add "$R"/tmp/setup-* "$R"/tmp/ms-selfcheck.* "$R"/tmp/ms-tools
add "$R/root/.bash_history" "$R/root/.python_history"
add "$R/root/.git-credentials" "$R/root/.netrc" "$R/root/.docker/config.json" \
    "$R/root/.cache/huggingface/token" "$R/root/.huggingface/token"
add "$R"/etc/apt/apt.conf.d/*proxy*
add "$R/root/.local/bin/uv" "$R/root/.local/bin/uvx" "$R/root/.local/bin/env" "$R/root/.local/bin/env.fish"
add "$R/root/.ssh/environment"
for k in "$R"/root/.ssh/id_*; do case "$k" in *.pub) ;; *) add "$k" ;; esac; done
# 平台口令文件与运行日志：code-server 的 config.yaml 带登录口令（code-server 缺它时自己生成），
# jupyter 的 runtime/ 带 token 和 cookie secret（每次启动重建），日志只删文件、留目录（开机 mkdir -p）。
add "$R/root/.config/code-server/config.yaml"
add "$R/root/.local/share/jupyter/runtime"
add "$R/root/.local/share/code-server/logs" "$R/root/.local/share/code-server/coder-logs"
add "$R"/tmp/*---supervisor-*.log
if [ -n "${PLATFORM_LOG_DIR:-}" ]; then
  case "$PLATFORM_LOG_DIR" in /*) ;; *) echo "PLATFORM_LOG_DIR 必须是绝对目录" >&2; exit 2 ;; esac
  while IFS= read -r -d '' f; do add "$f"; done < <(find "$R$PLATFORM_LOG_DIR" -type f -print0 2>/dev/null)
fi
# 验证产物：编译产物由 setup.sh 建到 /opt 并断言（三条底线 2、3），$HOME 和 /tmp 里的缓存不是镜像内容的来源。
add "$R/tmp/ray" "$R/tmp/torchinductor_root" "$R/root/.triton" "$R/root/.nv"
for p in ${EXTRA_PATHS:-}; do add "$R$p"; done

PIP_FILES=("$R/root/.pip/pip.conf" "$R/root/.config/pip/pip.conf" "$R/etc/pip.conf" "$R/root/.pydistutils.cfg")
for f in "${PIP_FILES[@]}"; do
  [ -f "$f" ] && grep -q -E '://[^/@[:space:]]+:[^/@[:space:]]+@' "$f" 2>/dev/null && add "$f"   # 源地址带账号密码
done
for f in "$R/root/.bashrc" "$R/root/.profile" "$R/etc/environment" "$R"/etc/profile.d/* "${PIP_FILES[@]}"; do
  [ -f "$f" ] || continue
  case " ${TARGETS[*]-} " in *" $f "*) continue ;; esac   # 已整份删的不再删行
  if grep -q -i -E '^\s*(export\s+)?(http|https|all|no)_proxy\s*=|^\s*proxy\s*=' "$f" 2>/dev/null; then
    PROXY_FILES+=("$f")
  fi
done
shopt -u nullglob

KEEP_PATHS=()
for p in "$R"/root/.ssh/*; do
  [ -e "$p" ] || [ -L "$p" ] || continue
  case "$p" in */environment) continue ;; */id_*) case "$p" in *.pub) ;; *) continue ;; esac ;; esac
  KEEP_PATHS+=("$p")
done

echo "== 要删的路径（只列路径，不打印内容）"
if [ "${#TARGETS[@]}" -eq 0 ]; then echo "  无"; else printf '  %s\n' "${TARGETS[@]}"; fi
echo "== 要删代理行的文件（只删匹配行，不删文件）"
if [ "${#PROXY_FILES[@]}" -eq 0 ]; then echo "  无"; else printf '  %s\n' "${PROXY_FILES[@]}"; fi
echo "== 保留"
for p in "${KEEP_PATHS[@]+"${KEEP_PATHS[@]}"}"; do
  [ -e "$p" ] && echo "  $p"
done
others=$(ls -A "$R/root/.ssh" 2>/dev/null | grep -vxE 'authorized_keys|environment|id_.*|known_hosts(\.old)?' || true)
[ -n "$others" ] && echo "== /root/.ssh 下其他文件（不自动删，列给用户看）" && printf '  %s\n' $others
lb=$(ls -A "$R/root/.local/bin" 2>/dev/null | grep -vxE 'uv|uvx|env|env\.fish' || true)
[ -n "$lb" ] && echo "== /root/.local/bin 下其他文件（不自动删，列给用户看）" && printf '  %s\n' $lb

if [ "$MODE" = list ]; then
  echo "CLEANUP_LIST_DONE"
  exit 0
fi

echo "== 执行删除"
for p in "${TARGETS[@]+"${TARGETS[@]}"}"; do rm -rf -- "$p" && echo "  已删 $p"; done
for f in "${PROXY_FILES[@]+"${PROXY_FILES[@]}"}"; do
  sed -i -E '/^\s*(export\s+)?(http|https|all|no)_proxy\s*=/Id; /^\s*proxy\s*=/Id' "$f" && echo "  已删代理行 $f"
done

echo "== 复核"
rc=0
for p in "${TARGETS[@]+"${TARGETS[@]}"}"; do
  if [ -e "$p" ] || [ -L "$p" ]; then echo "  ❌ 仍在：$p"; rc=1; fi
done
for f in "${PROXY_FILES[@]+"${PROXY_FILES[@]}"}"; do
  if grep -q -i -E '^\s*(export\s+)?(http|https|all|no)_proxy\s*=' "$f" 2>/dev/null; then echo "  ❌ 仍有代理行：$f"; rc=1; fi
done
if [ -e "$R/root/.ssh/environment" ]; then echo "  ❌ /root/.ssh/environment 仍在"; rc=1; else echo "  /root/.ssh/environment 不在"; fi
for p in "${KEEP_PATHS[@]+"${KEEP_PATHS[@]}"}"; do
  if [ ! -e "$p" ] && [ ! -L "$p" ]; then echo "  ❌ 受保护 SSH 文件丢失：$p"; rc=1; fi
done
[ "$rc" = 0 ] && echo "CLEANUP_OK" || echo "CLEANUP_FAIL"
exit "$rc"
