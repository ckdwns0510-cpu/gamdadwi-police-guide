@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo =========================================
echo  Gamdadwi Police - Citizen Guide
 echo =========================================
echo.
echo Installing dependencies if needed...
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Failed to install. Please install Python 3.11 or newer.
  pause
  exit /b 1
)
echo.
echo Website: http://127.0.0.1:8000
echo Admin:   http://127.0.0.1:8000/admin/login
echo Stop:    CTRL+C
python app.py
pause
