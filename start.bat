@echo off
cd /d "%~dp0"
set "RECOVER="
set "RESTART_DELAY=5"
:run
.venv\Scripts\python.exe radio.py %RECOVER%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="75" goto done
echo Radio controller stopped unexpectedly. Restarting in %RESTART_DELAY% seconds...
timeout /t %RESTART_DELAY% /nobreak >nul
set /a RESTART_DELAY=RESTART_DELAY*2
if %RESTART_DELAY% GTR 60 set "RESTART_DELAY=60"
set "RECOVER=--recover"
goto run
:done
pause
