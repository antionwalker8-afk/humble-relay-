@echo off
cd /d "%~dp0"
py -m pip install -r requirements_humble_companion_relay.txt
if errorlevel 1 pause & exit /b 1
py HumbleRelayCompanion.py
pause
