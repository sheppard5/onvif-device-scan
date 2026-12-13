@echo off
rem ONVIF Device Manager 2 - launcher
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo Python not found. Install it from https://www.python.org/downloads/
    echo During install check the box: "Add python.exe to PATH"
    pause
    exit /b 1
)
start "" pythonw app.py
if errorlevel 1 (
    python app.py
    pause
)
