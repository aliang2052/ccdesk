#!/bin/bash
# 服务没开就启动，然后打开网页
cd "$(dirname "$0")" || exit 1
PORT="${CS_PORT:-47821}"
URL="http://127.0.0.1:${PORT}/"
up() { [ "$(curl -s -m 2 "${URL}ping")" = "claude-sessions" ]; }
# 已装 macOS LaunchAgent 时交给 launchd 独立拉起，避免挂在终端或其它 App 的进程组里被一起带走
start_via_launchd() {
  local label="com.ccdesk.server"
  local plist="$HOME/Library/LaunchAgents/${label}.plist"
  local dom="gui/$(id -u)"
  [ "$PORT" = "47821" ] && [ -f "$plist" ] && command -v launchctl >/dev/null 2>&1 || return 1
  grep -Fq "<string>$(pwd -P)</string>" "$plist" || return 1
  launchctl print "${dom}/${label}" >/dev/null 2>&1 || launchctl bootstrap "$dom" "$plist" >/dev/null 2>&1 || return 1
  launchctl kickstart "${dom}/${label}" >/dev/null 2>&1 || return 1
}
# 要 Python 3.11 或更新；从双击图标启动时 PATH 很短，常见安装位置都看一遍。也可以用 CCDESK_PYTHON 指定
find_python() {
  local d n
  if [ -n "$CCDESK_PYTHON" ]; then fits "$CCDESK_PYTHON" && PY=$CCDESK_PYTHON; return; fi
  for d in /opt/homebrew/bin /usr/local/bin "$HOME/.local/bin" "$HOME/.pyenv/shims" /Library/Frameworks/Python.framework/Versions/Current/bin $(echo "$PATH" | tr ' :' '? '); do
    [ "$d" = /usr/bin ] && continue  # 系统自带的太旧，没装开发工具时碰它还会弹窗
    for n in python3.14 python3.13 python3.12 python3.11 python3; do
      fits "$d/$n" && { PY=$d/$n; return; }
    done
  done
  return 1
}
fits() { [ -x "$1" ] && "$1" -c 'import sys, tomllib, sqlite3, ssl' >/dev/null 2>&1; }
if ! up; then
  if ! start_via_launchd; then
    if ! find_python; then
      echo "启动失败：需要 Python 3.11 或更新的版本。可以从 python.org 下载安装，或运行 brew install python" >&2; exit 1
    fi
    nohup "$PY" server.py >server.log 2>&1 </dev/null &
  fi
  for _ in $(seq 50); do up && break; sleep 0.1; done
fi
up || { echo "启动失败：$(tail -1 server.log)" >&2; exit 1; }
open "$URL"
