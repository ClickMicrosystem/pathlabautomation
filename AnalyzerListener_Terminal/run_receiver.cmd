@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo Python 3 was not found on PATH. Install Python 3 and try again.
    pause
    exit /b 1
)

python -u receive_packets.py %*
if errorlevel 1 pause
