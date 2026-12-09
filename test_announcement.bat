@echo off
rem Sends your newest BSE announcement (equity or debt) as a sample e-mail with the PDF attached.
cd /d "%~dp0"
git pull --rebase --autostash >nul 2>&1
set PY=
python --version >nul 2>&1 && set PY=python
if "%PY%"=="" (py --version >nul 2>&1 && set PY=py)
%PY% fetch_filings.py --test-announcement
echo.
pause
