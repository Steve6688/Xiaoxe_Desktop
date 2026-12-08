#!/bin/bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "正在创建 Python 虚拟环境并安装依赖..."
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")

echo ""
echo "======================================================"
echo "  销售个人工作台已启动！"
echo "  Mac 访问：    http://127.0.0.1:8899"
echo "  iPhone 访问： http://${LAN_IP}:8899  (同一WiFi下，Safari可添加到主屏幕)"
echo "  Swagger 文档：http://127.0.0.1:8899/docs"
echo "  默认 PIN：8888  |  WorkBuddy API Key：wb_sales_2026_secret"
echo "======================================================"
echo ""

exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8899
