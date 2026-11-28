@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================
echo Print Tunnel - Windows EXE Builder
echo Python 3.8 / Windows 7 baseline
echo ============================================

where py >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python Launcher (py) was not found.
    echo Install Python 3.8.10 for Windows and enable Add to PATH.
    pause
    exit /b 1
)

py -3.8 --version
if errorlevel 1 (
    echo ERROR: Python 3.8 is required for the Windows 7-compatible build.
    pause
    exit /b 1
)

py -3.8 -m pip install --upgrade "pip<25"
if errorlevel 1 goto :failed

py -3.8 -m pip install -r requirements.txt pyinstaller==5.13.2
if errorlevel 1 goto :failed

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist PrintTunnel_Server.spec del /q PrintTunnel_Server.spec
if exist PrintTunnel_Client.spec del /q PrintTunnel_Client.spec

echo.
echo [1/2] Building server EXE...
py -3.8 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name PrintTunnel_Server ^
  --collect-all cryptography --collect-all PIL --collect-all pystray ^
  --hidden-import print_tunnel_protocol ^
  --hidden-import print_tunnel_identity ^
  --hidden-import print_tunnel_auth ^
  PrintServer_Tunnel.py
if errorlevel 1 goto :failed

echo.
echo [2/2] Building client EXE...
py -3.8 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name PrintTunnel_Client ^
  --collect-all cryptography --collect-all PIL --collect-all pystray ^
  --hidden-import print_tunnel_protocol ^
  --hidden-import print_tunnel_client_deployment ^
  --hidden-import print_tunnel_health ^
  --hidden-import print_tunnel_client_proxy ^
  PrintClient_Tunnel.py
if errorlevel 1 goto :failed

echo.
echo BUILD COMPLETED
echo   dist\PrintTunnel_Server.exe
echo   dist\PrintTunnel_Client.exe
echo Keep enrollment credentials in ProgramData; never bundle private keys.
pause
exit /b 0

:failed
echo.
echo BUILD FAILED. Read the error above.
pause
exit /b 1
