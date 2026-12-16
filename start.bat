@echo off
cd /d "%~dp0"
set "RECOVER="
set "RESTART_DELAY=5"
set "FAILURES=0"
:run
for /f %%t in ('.venv\Scripts\python.exe -c "import time; print(int(time.monotonic()))"') do set "STARTED=%%t"
.venv\Scripts\python.exe radio.py %RECOVER%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="75" goto done
for /f %%t in ('.venv\Scripts\python.exe -c "import time; print(int(time.monotonic()))"') do set /a ELAPSED=%%t-STARTED
if %ELAPSED% GEQ 300 (
    set "RESTART_DELAY=5"
    set "FAILURES=0"
)
set /a FAILURES+=1
if %FAILURES% GEQ 8 (
    echo Repeated short runs. Check radio.log and watchdog.log before restarting.
    goto done
)
echo Radio controller stopped unexpectedly. Restarting in %RESTART_DELAY% seconds...
timeout /t %RESTART_DELAY% /nobreak >nul
set /a RESTART_DELAY=RESTART_DELAY*2
if %RESTART_DELAY% GTR 60 set "RESTART_DELAY=60"
set "RECOVER=--recover"
goto run
:done
pause
