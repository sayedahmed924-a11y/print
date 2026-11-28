@echo off
setlocal
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Could not install tray requirements.
  pause
  exit /b 1
)
echo Tray dependencies installed. Restart Print Tunnel.
pause
