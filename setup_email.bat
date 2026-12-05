@echo off
rem One-time: saves the sender Gmail + App Password on THIS PC only (mail_config.json, never uploaded) and sends a test mail to your Outlook.
cd /d "%~dp0"
git pull --rebase --autostash >nul 2>&1
set PY=
python --version >nul 2>&1 && set PY=python
if "%PY%"=="" (py --version >nul 2>&1 && set PY=py)
if "%PY%"=="" (
  echo Python malyu nathi.
  pause
  exit /b
)
echo.
echo Mail MOKLNAR Gmail: devxroccompliance@gmail.com
set GM=devxroccompliance@gmail.com
echo.
echo Google App Password (16 akshar) paste karo ane Enter dabavo:
set /p APW=
set TO=anjan.trivedi@devx.work
%PY% -c "import json,os; json.dump({'from':os.environ['GM'].strip(),'to':os.environ['TO'].strip(),'app_password':os.environ['APW'].strip()}, open('mail_config.json','w'))"
echo.
%PY% fetch_filings.py --test-mail
echo.
echo Jo upar "Test e-mail sent" lakhyu hoy to Outlook ma test mail aavyo hashe. Pachhi window band karo.
pause
