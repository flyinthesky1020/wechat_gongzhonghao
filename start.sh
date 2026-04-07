#!/bin/bash
set -e

# Change to script directory
cd "$(dirname "$0")"

# Check if venv exists
if [ ! -d "venv" ]; then
    echo "错误: 虚拟环境不存在"
    echo "请先运行 ./setup.sh"
    exit 1
fi

# Activate venv
source venv/bin/activate

# Open browser after 3 seconds and run Flask app
sleep 3 && open http://localhost:5000 &

# Run Flask app
python -m app.main
