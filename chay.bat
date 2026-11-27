@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo Dang cai dat lan dau...
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
)
if not exist .env copy .env.example .env >nul
.venv\Scripts\python app.py run
pause
