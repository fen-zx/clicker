@echo off
chcp 65001 >nul
title 打包连点器
cd /d "%~dp0"

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

echo 正在安装打包工具 PyInstaller，请稍候...
"%PY%" -m pip install pyinstaller
if errorlevel 1 goto :fail

echo.
echo 正在打包，可能要等一两分钟...
"%PY%" -m PyInstaller --noconfirm --onefile --windowed --name LianDianQi --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 autoclicker.py
if errorlevel 1 goto :fail

echo.
echo 打包完成。程序在 dist\LianDianQi.exe
echo 可以把这个 exe 拷到别的 Windows 电脑上，对方不用安装 Python。
echo 体积有几十 MB 是正常的。
pause
exit /b 0

:fail
echo.
echo 打包失败。请把上面的英文错误信息截图保存。
pause
exit /b 1
