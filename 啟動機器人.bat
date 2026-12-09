@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo 第一次執行，正在安裝需要的套件，大約 2 到 5 分鐘...
  py -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not exist .env (
  copy .env.example .env >nul
  echo 已建立 .env，請用記事本打開，在 BOT_TOKEN= 後面貼上 @BotFather 給你的 token，存檔後再雙擊一次。
  pause
  exit /b
)
.venv\Scripts\python -m app
pause
