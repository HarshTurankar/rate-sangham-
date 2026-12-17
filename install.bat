@echo off
cd /d "%~dp0"
py -m pip install -r requirements.txt
if errorlevel 1 goto failed
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo Dependencies installed.
echo IMPORTANT: Open .env and replace CHANGE_ME values before running start.bat.
echo Generate a secret with:
echo py -c "import secrets; print(secrets.token_urlsafe(48))"
pause
exit /b
:failed
echo Installation failed. Check your internet connection and Python installation.
pause
exit /b 1
