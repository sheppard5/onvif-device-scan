@echo off
cd /d "%~dp0"
set "LOG=%~dp0exe-build-log.txt"
set "PY=python"
where python >nul 2>nul || set "PY=py"
> "%LOG%" echo === ONVIF Device Scan - EXE build %DATE% %TIME% ===
>> "%LOG%" echo using %PY%

echo Installing build tools (pyinstaller + pillow), one time...
%PY% -m pip install --upgrade pyinstaller pillow >> "%LOG%" 2>&1

echo Building ONVIF Device Scan.exe (this takes a minute or two)...
>> "%LOG%" echo === pyinstaller ===
%PY% -m PyInstaller --noconfirm --onefile --windowed --icon "icon.ico" --add-data "icon.ico;." --name "ONVIF Device Scan" app.py >> "%LOG%" 2>&1
set RC=%ERRORLEVEL%
>> "%LOG%" echo === exit code %RC% ===

if exist "dist\ONVIF Device Scan.exe" (
  >> "%LOG%" echo OK: dist\ONVIF Device Scan.exe
  echo.
  echo DONE. The app is here:  dist\ONVIF Device Scan.exe
  explorer "dist"
) else (
  echo.
  echo BUILD FAILED - see exe-build-log.txt
)
pause
