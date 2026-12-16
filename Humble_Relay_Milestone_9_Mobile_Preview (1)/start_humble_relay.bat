@echo off
cd /d "%~dp0"
py -m pip install -r requirements_humble_relay.txt
if errorlevel 1 (
  echo Failed to install relay requirements.
  pause
  exit /b 1
)
py humble_relay_server.py
pause
