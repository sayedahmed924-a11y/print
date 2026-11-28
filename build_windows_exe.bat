@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================
echo Print Tunnel - Windows EXE Builder
echo ============================================

where py >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python Launcher (py) was not found.
    echo Install Python 3.10 or newer for Windows and enable Add to PATH.
    pause
    exit /b 1
)

py -3 -m pip install --upgrade pip
if errorlevel 1 goto :failed

py -3 -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :failed

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist PrintTunnel_Server.spec del /q PrintTunnel_Server.spec
if exist PrintTunnel_Client.spec del /q PrintTunnel_Client.spec

echo.
echo [1/2] Building server EXE...
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name PrintTunnel_Server ^
  --collect-all cryptography --collect-all PIL --collect-all pystray ^
  --hidden-import print_tunnel_protocol ^
  --hidden-import print_tunnel_identity ^
  --hidden-import print_tunnel_auth ^
  PrintServer_Tunnel.py
if errorlevel 1 goto :failed

echo.
echo [2/2] Building client EXE (includes silent bridge mode)...
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name PrintTunnel_Client ^
  --collect-all cryptography --collect-all PIL --collect-all pystray ^
  --hidden-import print_tunnel_protocol ^
  --hidden-import print_tunnel_client_deployment ^
  --hidden-import print_tunnel_health ^
  --hidden-import print_tunnel_client_proxy ^
  PrintClient_Tunnel.py
if errorlevel 1 goto :failed

echo.
echo ============================================
echo BUILD COMPLETED
echo Files:
echo   dist\PrintTunnel_Server.exe
echo   dist\PrintTunnel_Client.exe
echo ============================================
echo Copy the server EXE only to printer-host computers.
echo Copy the client EXE only to client computers.
echo Keep enrollment credentials in ProgramData; never bundle private keys.
pause
exit /b 0

:failed
echo.
echo BUILD FAILED. Read the error above and check the Python dependencies.
pause
exit /b 1
