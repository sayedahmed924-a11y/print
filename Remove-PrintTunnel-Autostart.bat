@echo off
setlocal
cd /d "%~dp0"
python -c "import PrintTunnel_Tray as t; t.set_startup(r'%~dp0PrintServer_V2.py', False); print('Server startup removed.')"
pause
