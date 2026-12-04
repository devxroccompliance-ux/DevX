@echo off
rem One-time: saves your Gmail address and App Password on THIS PC only (mail_config.json, never uploaded) and sends a test mail.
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
set /p GM=Tamaro Gmail address lakho ane Enter dabavo: 
echo.
echo Google App Password (16 akshar) paste karo ane Enter dabavo:
set /p APW=
%PY% -c "import json,os; json.dump({'from':os.environ['GM'].strip(),'to':os.environ['GM'].strip(),'app_password':os.environ['APW'].strip()}, open('mail_config.json','w'))"
echo.
%PY% fetch_filings.py --test-mail
echo.
echo Jo upar "Test e-mail sent" lakhyu hoy to Gmail inbox ma test mail aavyo hashe. Pachhi window band karo.
pause
