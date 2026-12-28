#!/bin/bash
# 服务没开就启动，然后打开网页
cd "$(dirname "$0")" || exit 1
URL="http://127.0.0.1:47821/"
up() { [ "$(curl -s -m 2 "${URL}ping")" = "claude-sessions" ]; }
if ! up; then
  for PY in /opt/homebrew/bin/python3.1{4,3} /usr/local/bin/python3 /usr/bin/python3; do [ -x "$PY" ] && break; done
  nohup "$PY" server.py >server.log 2>&1 </dev/null &
  for _ in $(seq 50); do up && break; sleep 0.1; done
fi
up || { echo "启动失败：$(tail -1 server.log)"; exit 1; }
open "$URL"
