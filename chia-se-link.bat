@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "CF=cloudflared"
where cloudflared >nul 2>nul && goto :have_cf
set "CF=%ProgramFiles(x86)%\cloudflared\cloudflared.exe"
if exist "%CF%" goto :have_cf
set "CF=%ProgramFiles%\cloudflared\cloudflared.exe"
if exist "%CF%" goto :have_cf
echo Chua co cong cu cloudflared. Dang cai dat bang winget...
winget install --id Cloudflare.cloudflared -e
echo.
echo Cai dat xong. Hay dong cua so nay va chay lai chia-se-link.bat
pause
exit /b

:have_cf
if exist .venv goto :have_venv
echo Dang cai dat thu vien lan dau...
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
:have_venv
if not exist .env copy .env.example .env >nul
set TRUST_PROXY=1
start "Tro ly hoc tap - MAY CHU (dung dong)" .venv\Scripts\python app.py run
timeout /t 4 >nul
echo.
echo ================================================================
echo  Dang tao link cong khai. Tim dong co dang:
echo      https://xxxx-xxxx.trycloudflare.com
echo  trong khung ben duoi. Mo link do, dang nhap giang vien,
echo  vao Tong quan de sao chep LINK MOI SINH VIEN.
echo  Giu ca hai cua so mo trong suot buoi hoc. Dong lai = tat link.
echo ================================================================
echo.
"%CF%" tunnel --url http://localhost:8000
pause
