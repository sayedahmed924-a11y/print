@echo off
schtasks /Delete /F /TN "PrintTunnelServer"
echo Print Tunnel automatic startup task removed.
pause
