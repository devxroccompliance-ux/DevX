@echo off
rem Re-creates the 15-minute sync so it runs hidden (no black window).
cd /d "%~dp0"
schtasks /Create /F /SC MINUTE /MO 15 /TN "DevX BSE Sync" /TR "wscript.exe \"%~dp0run_hidden.vbs\""
echo.
echo Done. The sync now runs every 15 minutes without any window.
pause
