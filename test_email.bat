@echo off
rem Sends a test alert e-mail and a sample reminder e-mail to your Outlook.
cd /d "%~dp0"
git pull --rebase --autostash >nul 2>&1
set PY=
python --version >nul 2>&1 && set PY=python
if "%PY%"=="" (py --version >nul 2>&1 && set PY=py)
%PY% fetch_filings.py --test-mail
%PY% fetch_filings.py --test-reminder
%PY% fetch_filings.py --test-backup
%PY% fetch_filings.py --test-chat
echo.
echo Outlook ma 3 mail aavva joiye: TEST e-mail, Compliances Reminder, ane Weekly Backup (attachment sathe).
pause
