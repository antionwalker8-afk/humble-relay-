@echo off
cd /d "%~dp0"
py -m pip install -r requirements_humble_relay.txt -r requirements_humble_companion_relay.txt
if errorlevel 1 pause & exit /b 1
py -m unittest -v test_humble_relay.py test_humble_rtc.py test_companion_e2e.py test_launcher_hook.py
pause
