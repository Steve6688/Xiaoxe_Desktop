#!/bin/bash
set -e
cd "$(dirname "$0")"

echo "======================================================"
echo "  正在启动【销售个人工作台】，请稍候..."
echo "  （首次启动需要 10~30 秒安装组件，之后每次都是秒开）"
echo "======================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo ""
  echo "❌ 你的 Mac 尚未安装 Python3。"
  echo "请在弹窗中点击“安装”命令行开发者工具，或前往 https://www.python.org/downloads/ 下载安装后重新双击本文件。"
  xcode-select --install 2>/dev/null || true
  read -p "按回车键退出..."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "📦 首次运行：正在创建运行环境..."
  python3 -m venv .venv
  echo "📦 正在安装依赖（使用国内高速源）..."
  .venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
fi

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")

echo ""
echo "======================================================"
echo "  ✅ 销售个人工作台已启动！（请勿关闭此黑色窗口）"
echo ""
echo "  💻 Mac 访问地址：    http://127.0.0.1:8899"
echo "  📱 iPhone 访问地址： http://${LAN_IP}:8899"
echo "  🔑 默认登录密码：    8888"
echo "======================================================"
echo ""

# 2秒后自动用默认浏览器打开工作台
(sleep 2 && open "http://127.0.0.1:8899") &

exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8899
