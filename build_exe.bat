@echo off
REM Builds dist\AeroClick.exe  (needs Python 3.9+ from python.org, "Add to PATH" ticked)
cd /d "%~dp0"
python -m pip install --upgrade -r requirements.txt pyinstaller || goto :fail
python -m PyInstaller --noconfirm --clean aeroclick.spec || goto :fail
echo.
echo  Done!  Your exe is at:  %~dp0dist\AeroClick.exe
explorer dist
pause
exit /b 0
:fail
echo.
echo  Build failed - scroll up for the error.
pause
exit /b 1
