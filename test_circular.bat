@echo off
rem Sends a sample new-circular e-mail (BSE circular of 2 Dec 2026, PDF attached) to your Outlook.
cd /d "%~dp0"
git pull --rebase --autostash >nul 2>&1
set PY=
python --version >nul 2>&1 && set PY=python
if "%PY%"=="" (py --version >nul 2>&1 && set PY=py)
%PY% fetch_filings.py --test-circular-mail
echo.
echo Outlook ma "TEST - Dev Accelerator Limited - New Circular: BSE" mail PDF sathe aavvo joiye.
pause
