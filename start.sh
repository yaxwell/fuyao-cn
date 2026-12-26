#!/usr/bin/env bash
# 扶摇 FuYao 启动脚本（macOS / Linux）
# 用法：./start.sh [serve 的参数，例如 --port 9000 --demo]
set -euo pipefail

cd "$(dirname "$0")"

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      PY="$candidate"
      break
    fi
  done
fi

if [ -z "$PY" ]; then
  echo "未找到 Python。请先安装 Python 3.8 或更高版本。" >&2
  echo "  macOS:  brew install python3   或从 python.org 下载" >&2
  echo "  Ubuntu/UOS/Deepin/麒麟: sudo apt install python3" >&2
  exit 1
fi

if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null; then
  echo "当前 Python 版本过低：$("$PY" -V 2>&1)。扶摇需要 Python 3.8 及以上。" >&2
  exit 1
fi

exec "$PY" -m fuyao serve "$@"
