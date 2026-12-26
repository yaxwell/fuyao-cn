#!/usr/bin/env bash
# 可选安装脚本：把 fuyao 命令放到 ~/.local/bin，并在 Linux 上安装桌面菜单项。
# 不复制程序文件、不写系统目录、不需要 root；卸载时删除下面两个文件即可。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
WRAPPER="$BIN_DIR/fuyao"
DESKTOP_FILE="$DESKTOP_DIR/fuyao.desktop"

if [ "${1:-}" = "--uninstall" ]; then
  rm -f "$WRAPPER" "$DESKTOP_FILE"
  echo "已移除：$WRAPPER"
  echo "已移除：$DESKTOP_FILE"
  echo "程序目录未删除：$ROOT"
  exit 0
fi

PYTHON="$(command -v python3 || command -v python || true)"
if [ -z "$PYTHON" ]; then
  echo "未找到 Python 3.8+，请先安装。" >&2
  exit 1
fi
if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
  echo "Python 版本过低：$("$PYTHON" -V 2>&1)" >&2
  exit 1
fi

mkdir -p "$BIN_DIR"
cat > "$WRAPPER" <<EOF
#!/usr/bin/env bash
# 由 fuyao-cn/scripts/install.sh 生成
export PYTHONPATH="$ROOT\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PYTHON" -m fuyao "\$@"
EOF
chmod 755 "$WRAPPER"
echo "已安装命令：$WRAPPER"

if [ "$(uname -s 2>/dev/null)" = "Linux" ]; then
  mkdir -p "$DESKTOP_DIR"
  cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=扶摇 FuYao
Name[zh_CN]=扶摇 FuYao
Comment=国产桌面语音智能体：说一句，它看着屏幕替你点
Comment[zh_CN]=国产桌面语音智能体：说一句，它看着屏幕替你点
Exec=$ROOT/start.sh
Path=$ROOT
Icon=$ROOT/fuyao/web/favicon.svg
Terminal=false
Categories=Utility;Accessibility;
StartupNotify=false
EOF
  chmod 644 "$DESKTOP_FILE"
  echo "已安装桌面菜单项：$DESKTOP_FILE"
fi

echo
echo "接下来可以："
echo "  fuyao --version"
echo "  fuyao doctor"
echo "  fuyao serve"
echo
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "提示：$BIN_DIR 不在 PATH 中，请把下面一行加入 shell 配置："
     echo "  export PATH=\"$BIN_DIR:\$PATH\"" ;;
esac
