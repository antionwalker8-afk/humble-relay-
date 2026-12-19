@echo off
setlocal
cd /d "%~dp0"
echo ============================================
echo   Humble Relay Guest - Windows EXE Builder
echo ============================================
py -3.11 -m pip install --upgrade pip
if errorlevel 1 goto :failed
py -3.11 -m pip install -r requirements_guest.txt
if errorlevel 1 goto :failed
py -3.11 -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name HumbleRelayGuest ^
  --collect-all aiortc --collect-all aioice --collect-all av ^
  --collect-all PyQt6 --collect-all pygame ^
  --hidden-import=websocket ^
  HumbleRelayGuest.py
if errorlevel 1 goto :failed
echo.
echo Build complete: dist\HumbleRelayGuest.exe
pause
exit /b 0
:failed
echo.
echo Build failed. Check the error above.
pause
exit /b 1
