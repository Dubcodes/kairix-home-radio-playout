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
for %%D in ("Music" "Advertisements" "Specials" "Required Playouts") do (
    if not exist "%%~D\" mkdir "%%~D" || goto fail
)
echo Setup complete. Add audio to Music and run start.bat.
echo Use Settings.html for optional configuration.
pause
exit /b 0
:fail
echo Setup failed. Check write permissions, 64-bit Python and package installation output.
pause
exit /b 1
