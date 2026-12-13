@echo off
cd /d "%~dp0"
set "RECOVER="
:run
.venv\Scripts\python.exe radio.py %RECOVER%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="75" goto done
echo Radio controller stopped unexpectedly. Restarting in 5 seconds...
timeout /t 5 /nobreak >nul
set "RECOVER=--recover"
goto run
:done
pause
