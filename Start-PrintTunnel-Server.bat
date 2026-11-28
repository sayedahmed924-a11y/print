@echo off
setlocal
cd /d "%~dp0"
set "PYTHONW="
for /f "delims=" %%P in ('where pythonw.exe 2^>nul') do if not defined PYTHONW set "PYTHONW=%%P"
if not defined PYTHONW (
  echo pythonw.exe not found. Install Python and add it to PATH.
  pause
  exit /b 1
)
start "Print Tunnel Server" "%PYTHONW%" "%~dp0PrintServer_V2.py"
