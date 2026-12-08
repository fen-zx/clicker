@echo off
chcp 65001 >nul
title 连点器（这个黑窗口不要关）
cd /d "%~dp0"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo 没有找到 Python。
  echo 请先安装 Python，安装时一定要勾选 Add python.exe to PATH。
  echo 下载页面：https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo 第一次运行，正在安装依赖，请稍候（需要联网）...
  %PY% -m venv .venv
  if errorlevel 1 goto :venvfail
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :pipfail
)

".venv\Scripts\python.exe" autoclicker.py
if errorlevel 1 (
  echo.
  echo 程序异常退出。如果看不懂上面的英文，可以把内容截图发给懂的人。
  pause
)
exit /b 0

:venvfail
echo.
echo 创建运行环境失败。请确认安装 Python 时勾选了 Add python.exe to PATH。
pause
exit /b 1

:pipfail
echo.
echo 安装依赖失败。请检查网络后，重新双击 start.bat。
pause
exit /b 1
