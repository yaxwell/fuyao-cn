#!/bin/bash
# macOS 双击启动入口：会在“终端”中打开并运行扶摇控制台。
cd "$(dirname "$0")" || exit 1
./start.sh "$@"
status=$?
if [ $status -ne 0 ]; then
  echo
  read -r -p "启动失败（退出码 $status）。按回车关闭窗口…" _
fi
exit $status
