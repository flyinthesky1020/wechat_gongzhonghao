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
    echo "警告: 虚拟环境已存在，将使用现有的虚拟环境"
else
    python3 -m venv venv
fi

# Activate venv and install dependencies
echo "正在安装依赖..."
source venv/bin/activate
pip install --upgrade pip -q
pip install -r requirements.txt

# Create output directory
mkdir -p output

echo ""
echo "=========================================="
echo "安装完成！"
echo "=========================================="
echo "下一步: 运行 ./start.sh 启动应用"
echo "=========================================="
