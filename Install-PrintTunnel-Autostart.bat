@echo off
setlocal
cd /d "%~dp0"
python -c "import PrintTunnel_Tray as t; print('Server startup:', t.set_startup(r'%~dp0PrintServer_V2.py', True))"
if errorlevel 1 pause
echo Server will start hidden at your Windows logon.
pause
