@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto dependencies
call py -3 -m venv .venv
if not errorlevel 1 goto dependencies
python -m venv .venv
if errorlevel 1 goto fail
:dependencies
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto fail
if not exist config.json copy /y config.example.json config.json >nul
if errorlevel 1 goto fail
echo Setup complete. Edit config.json before running.
pause
exit /b 0
:fail
echo Setup failed. Install 64-bit Python 3.11 or 3.12 and try again.
pause
exit /b 1
