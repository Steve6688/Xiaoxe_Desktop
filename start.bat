@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo 正在创建 Python 虚拟环境并安装依赖...
    python -m venv .venv
    .venv\Scripts\pip.exe install -r requirements.txt
)
echo.
echo ======================================================
echo   销售个人工作台已启动！
echo   本机访问：http://127.0.0.1:8899
echo   接口文档：http://127.0.0.1:8899/docs
echo   默认 PIN：8888  |  WorkBuddy API Key：wb_sales_2026_secret
echo ======================================================
echo.
.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8899
pause
