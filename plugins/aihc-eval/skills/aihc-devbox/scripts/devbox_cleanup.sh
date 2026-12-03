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

# 保存开发机为镜像前的可写层清理与探针自检脚本。在开发机上以 root 运行（经 SSH 管道传入）：
#   ssh <name> 'MODE=list bash -s' < <skill_dir>/scripts/devbox_cleanup.sh
#   用户确认清单后：
#   ssh <name> 'MODE=delete bash -s' < <skill_dir>/scripts/devbox_cleanup.sh
#
# 环境变量：
#   MODE              list（默认，只列不删）| delete
#   EXTRA_PATHS       额外待删路径（空格分隔，不支持含空格的路径），如 /tmp/build-cache
#   PLATFORM_LOG_DIR  用户确认的额外运行日志目录，只清理其中普通文件
#   CLEANUP_ROOT      本地演练前缀（正常开发机上留空）
#
# 保留：SSH 登录公钥、平台辅助程序及主机密钥、SSH 服务配置、/opt/* 业务环境。
set -uo pipefail

MODE="${MODE:-list}"
R="${CLEANUP_ROOT:-}"
case "$MODE" in list|delete) ;; *) echo "MODE 只能是 list 或 delete：$MODE" >&2; exit 2 ;; esac

TARGETS=()
PROXY_FILES=()

add() { local p; for p in "$@"; do [ -e "$p" ] || [ -L "$p" ] && TARGETS+=("$p"); done; return 0; }

echo "== 模式：$MODE"

if [ -z "$R" ] && [ -r /proc/1/environ ]; then
  IMG_PATH="$(tr '\0' '\n' < /proc/1/environ | sed -n 's/^PATH=//p' | head -1)"
  if [ -n "$IMG_PATH" ] && env -i PATH="$IMG_PATH" bash -c 'command -v wget' >/dev/null 2>&1; then
    echo "== KubeRay 探针检查：镜像 PATH 中已存在 wget"
  else
    echo "== ⚠️ KubeRay 探针检查：镜像 PATH 中未检测到 wget（若用于百舸工作流 RayJob，请先补装 wget）"
  fi
fi

shopt -s nullglob
add "$R"/tmp/setup-* "$R/root/.bash_history" "$R/root/.python_history"
add "$R/root/.git-credentials" "$R/root/.netrc" "$R/root/.docker/config.json" \
    "$R/root/.cache/huggingface/token" "$R/root/.huggingface/token"
add "$R"/etc/apt/apt.conf.d/*proxy*
add "$R/root/.local/bin/uv" "$R/root/.local/bin/uvx" "$R/root/.local/bin/env" "$R/root/.local/bin/env.fish"
add "$R/root/.ssh/environment"
for k in "$R"/root/.ssh/id_*; do case "$k" in *.pub) ;; *) add "$k" ;; esac; done
add "$R/root/.config/code-server/config.yaml"
add "$R/root/.local/share/jupyter/runtime"
add "$R/root/.local/share/code-server/logs" "$R/root/.local/share/code-server/coder-logs"
add "$R"/tmp/*---supervisor-*.log
if [ -n "${PLATFORM_LOG_DIR:-}" ]; then
  case "$PLATFORM_LOG_DIR" in /*) ;; *) echo "PLATFORM_LOG_DIR 必须是绝对目录" >&2; exit 2 ;; esac
  while IFS= read -r -d '' f; do add "$f"; done < <(find "$R$PLATFORM_LOG_DIR" -type f -print0 2>/dev/null)
fi
add "$R/tmp/ray" "$R/tmp/torchinductor_root" "$R/root/.triton" "$R/root/.nv"
for p in ${EXTRA_PATHS:-}; do add "$R$p"; done

PIP_FILES=("$R/root/.pip/pip.conf" "$R/root/.config/pip/pip.conf" "$R/etc/pip.conf" "$R/root/.pydistutils.cfg")
for f in "${PIP_FILES[@]}"; do
  [ -f "$f" ] && grep -q -E '://[^/@[:space:]]+:[^/@[:space:]]+@' "$f" 2>/dev/null && add "$f"
done
for f in "$R/root/.bashrc" "$R/root/.profile" "$R/etc/environment" "$R"/etc/profile.d/* "${PIP_FILES[@]}"; do
  [ -f "$f" ] || continue
  case " ${TARGETS[*]-} " in *" $f "*) continue ;; esac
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
echo "== 要删代理行的文件（只删匹配行，不删整个文件）"
if [ "${#PROXY_FILES[@]}" -eq 0 ]; then echo "  无"; else printf '  %s\n' "${PROXY_FILES[@]}"; fi
echo "== 保留的登录支持文件"
for p in "${KEEP_PATHS[@]+"${KEEP_PATHS[@]}"}"; do
  [ -e "$p" ] && echo "  $p"
done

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
