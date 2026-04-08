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

# Use configured port for both the browser URL and Flask
PORT="${PORT:-5000}"
HOST="${HOST:-127.0.0.1}"

# Open browser after 3 seconds and run Flask app
sleep 3 && open "http://${HOST}:${PORT}" &

# Run Flask app
python -m app.main
