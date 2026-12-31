#!/bin/sh
# 发布当前提交。可指定旧版本提交作为回滚目标，后台由运行环境重启。
set -eu
cd "$(dirname "$0")/.."
exec python3 tools/deploy.py "$@"
