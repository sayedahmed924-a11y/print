@echo off
setlocal
cd /d "%~dp0"
python PrintServer_V2.py
if errorlevel 1 pause
