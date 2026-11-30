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

rem 1) May chu: chi bat neu chua chay (cong 8000 con trong)
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if not errorlevel 1 goto :server_running
start "Tro ly hoc tap - MAY CHU" cmd /c "%~dp0may-chu.bat"
timeout /t 5 >nul
goto :server_done
:server_running
echo May chu da dang chay, khong bat them.
:server_done

if not exist "%USERPROFILE%\.cloudflared\config.yml" goto :quick

rem 2) Duong ham co dinh: neu da co mot duong ham dang chay thi khong bat them
tasklist /fi "imagename eq cloudflared.exe" | find /i "cloudflared.exe" >nul
if errorlevel 1 goto :start_tunnel
echo Duong ham da dang chay. Link: https://eduassist.io.vn
timeout /t 8
exit /b
:start_tunnel
title Tro ly hoc tap - LINK CO DINH eduassist.io.vn (dung dong)
echo.
echo ================================================================
echo  LINK CO DINH:  https://eduassist.io.vn
echo  Giu ca hai cua so mo trong suot buoi hoc. Dong lai = tat link.
echo  Neu duong ham bi ngat, cua so nay tu ket noi lai.
echo ================================================================
echo.
:tunnel
rem Xoa cac ket noi cu con treo tren Cloudflare (sau khi may ngu / tat dot ngot) roi ket noi moi
timeout /t 5 >nul
"%CF%" tunnel cleanup eduassist >nul 2>nul
"%CF%" tunnel run eduassist
echo.
echo Duong ham vua bi ngat. Tu ket noi lai sau 5 giay...
timeout /t 5 >nul
goto :tunnel

:quick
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
