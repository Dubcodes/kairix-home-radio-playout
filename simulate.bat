@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe radio.py --simulate
pause
