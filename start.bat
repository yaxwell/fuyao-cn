@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)

if not defined PY (
  echo.
  echo 未找到 Python。请先安装 Python 3.8 或更高版本：
  echo   https://www.python.org/downloads/windows/
  echo 安装时请勾选 "Add Python to PATH"。
  echo.
  pause
  exit /b 1
)

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo 当前 Python 版本过低，扶摇需要 Python 3.8 及以上。
  %PY% -V
  echo.
  pause
  exit /b 1
)

%PY% -m fuyao serve %*
if errorlevel 1 (
  echo.
  echo 扶摇已退出（可能启动失败）。可将上面的错误信息反馈给开发者。
  pause
)
endlocal
