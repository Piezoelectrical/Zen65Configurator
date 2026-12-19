@echo off
REM Builds Zen65Configurator.exe (Windows). Double-click this file or run it from a terminal.
REM Needs Python 3.9 or newer from https://www.python.org (tick "Add python.exe to PATH").
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python was not found. Install it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)

echo [1/4] Creating a private Python environment in .venv ...
%PY% -m venv .venv || goto :fail
call ".venv\Scripts\activate.bat" || goto :fail

echo [2/4] Checking that Tkinter is available ...
python -c "import tkinter" || (
  echo Tkinter is missing. Re-run the Python installer, choose Modify, and tick "tcl/tk and IDLE".
  goto :fail
)

echo [3/4] Installing hidapi and PyInstaller ...
python -m pip install --upgrade pip >nul
python -m pip install "hidapi>=0.14" "pyinstaller>=6.0" || goto :fail

echo [4/4] Building the EXE ...
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name Zen65Configurator ^
  --hidden-import hid ^
  zen65_configurator.py || goto :fail

echo.
echo Done!  Your app is at:  %~dp0dist\Zen65Configurator.exe
pause
exit /b 0

:fail
echo.
echo Build failed - see the messages above.
pause
exit /b 1
