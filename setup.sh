#!/bin/bash
set -e

# Check if Python 3 exists
if ! command -v python3 &> /dev/null; then
    echo "错误: 找不到 Python 3"
    echo "请先安装 Python 3.8 或更高版本"
    exit 1
fi

# Change to script directory
cd "$(dirname "$0")"

# Create virtual environment
echo "正在创建虚拟环境..."
if [ -d "venv" ]; then
    echo "提示: 虚拟环境已存在，将使用现有环境"
else
    python3 -m venv venv
fi

# Install Python dependencies
echo "正在安装 Python 依赖..."
source venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt -q

# Install Playwright browser (Chromium only, ~150MB)
echo "正在安装 Playwright 浏览器（首次约需下载 150MB，请耐心等待）..."
venv/bin/playwright install chromium

# Create output directory
mkdir -p output

echo ""
echo "=========================================="
echo "安装完成！"
echo "=========================================="
echo "运行 ./start.sh 启动工具"
echo "=========================================="
