@echo off
title Pageon Studio - one-time setup
cd /d "%~dp0"
echo Installing free components (one time only)...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
  echo.
  echo Python is missing. Install Python 3.12 from https://www.python.org/downloads/ ^(tick "Add to PATH"^) and run this again.
  pause
  exit /b 1
)
where ffmpeg >nul 2>nul || winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
python -m videomaker.install
echo.
echo Done! Double-click "Pageon Studio" on your Desktop.
pause
