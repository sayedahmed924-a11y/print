@echo off
setlocal
cd /d "%~dp0"
set "PYTHONW="
for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do if not defined PYTHONW set "PYTHONW=%%P"
if not defined PYTHONW (
  echo pythonw.exe was not found. Install Python and add it to PATH.
  pause
  exit /b 1
)
schtasks /Create /F /SC ONLOGON /TN "PrintTunnelServer" /RL HIGHEST /IT /TR "\"%PYTHONW%\" \"%~dp0PrintServer_V2.py\""
if errorlevel 1 (
  echo Could not create the scheduled task. Run this file as Administrator.
  pause
  exit /b 1
)
echo Print Tunnel server will start when this Windows user logs on.
pause
