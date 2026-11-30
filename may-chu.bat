@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Tro ly hoc tap - MAY CHU (dung dong)
set TRUST_PROXY=1
rem Chay may chu; neu may chu bi dung bat ngo thi tu bat lai sau 5 giay.
:loop
.venv\Scripts\python app.py run
echo.
echo May chu vua dung. Tu khoi dong lai sau 5 giay (dong cua so nay de tat han)...
timeout /t 5 >nul
goto :loop
