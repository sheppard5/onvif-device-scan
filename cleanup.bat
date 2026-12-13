@echo off
cd /d "%~dp0"
echo Removing temporary build files...
del /q jdk17.zip patch.zip build-log.txt apply-patch.bat 2>nul
del /q build-android.bat build-android2.bat build-android3.bat build-android4.bat 2>nul
del /q onvif-android-src.zip onvif-device-scan-android.zip 2>nul
rmdir /s /q "jdk-17.0.12+7" 2>nul
echo.
echo Done. Kept: onvif-android (the working project) and the desktop app files.
echo You can delete this cleanup.bat too.
pause
