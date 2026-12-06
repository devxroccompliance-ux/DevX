@echo off
rem One-time: saves your free chat channels (Telegram / Teams / WhatsApp) on THIS PC only (chat_config.json, never uploaded).
cd /d "%~dp0"
git pull --rebase --autostash >nul 2>&1
set PY=
python --version >nul 2>&1 && set PY=python
if "%PY%"=="" (py --version >nul 2>&1 && set PY=py)
echo.
echo Je channel nathi vaparvi tene khali rakho ane Enter dabavo.
echo.
echo TELEGRAM bot token (BotFather e aapelo, jem ke 123456:ABC...):
set /p TGT=
echo TELEGRAM chat id (number, group hoy to - thi sharu thay):
set /p TGC=
echo TEAMS webhook URL (Workflows ni link):
set /p TMW=
echo WHATSAPP API key (CallMeBot e aapelo, nathi to khali):
set /p WAK=
%PY% -c "import json,os; c={}; t=os.environ.get('TGT','').strip(); g=os.environ.get('TGC','').strip(); w=os.environ.get('TMW','').strip(); k=os.environ.get('WAK','').strip(); c['telegram']={'token':t,'chat_ids':[x.strip() for x in g.split(',') if x.strip()]} if t and g else None; c['teams']={'webhook':w} if w else None; c['whatsapp']=[{'phone':'917041482004','apikey':k}] if k else []; json.dump({a:b for a,b in c.items() if b},open('chat_config.json','w'))"
echo.
%PY% fetch_filings.py --test-chat
echo.
pause
