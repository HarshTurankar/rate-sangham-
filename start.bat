@echo off
cd /d "%~dp0"
if not exist ".env" (
  echo Missing .env configuration.
  echo Run install.bat, then edit .env and set a secret key and admin password.
  pause
  exit /b 1
)
py -c "import flask, requests, bs4, openpyxl, waitress, dotenv, psycopg" >nul 2>&1
if errorlevel 1 (
  echo Installing missing dependencies...
  py -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
py app.py
if errorlevel 1 goto failed
pause
exit /b
:failed
echo RateSangam did not start. Review the error above and .env configuration.
pause
exit /b 1
