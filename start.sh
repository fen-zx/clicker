#!/usr/bin/env bash
# 连点器启动脚本（macOS 和 Linux）。
# 第一次运行会自动安装依赖，需要联网。之后再运行就会直接打开窗口。

cd "$(dirname "$0")" || exit 1

die() {
  echo ""
  echo "$1"
  if [ -t 0 ]; then
    echo ""
    echo "按回车键关闭。"
    read -r _
  fi
  exit 1
}

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  die "没有找到 Python。请先安装 Python 3。macOS 可到 https://www.python.org/downloads/macos/ 下载。Ubuntu 可运行：sudo apt install python3 python3-tk python3-venv python3-pip python3-dev gcc"
fi

# 已经创建过虚拟环境，就一直用它。
if [ -x ".venv/bin/python" ]; then
  exec .venv/bin/python autoclicker.py
fi

# 系统里已经装好 tkinter 和 pynput 时，直接运行。
# Ubuntu 可以用：sudo apt install python3-tk python3-pynput
if "$PY" -c "import tkinter, pynput" >/dev/null 2>&1; then
  exec "$PY" autoclicker.py
fi

echo "第一次运行，正在安装依赖，请稍候（需要联网）..."
if ! "$PY" -m venv .venv; then
  die "创建运行环境失败。Ubuntu / Debian 请先执行：
  sudo apt install python3-venv python3-tk python3-dev gcc
然后重新运行 ./start.sh"
fi

if ! .venv/bin/python -m pip install -r requirements.txt; then
  die "安装依赖失败。Ubuntu / Debian 请先执行：
  sudo apt install python3-tk python3-venv python3-dev gcc
然后重新运行 ./start.sh"
fi

exec .venv/bin/python autoclicker.py
