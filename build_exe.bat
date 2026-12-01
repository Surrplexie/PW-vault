@echo off
cd /d "%~dp0"
set "PY=python"
%PY% -c "import sys" >nul 2>&1
if errorlevel 1 set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" (
  echo Python 3.11+ was not found. Install it from python.org, then run this again.
  exit /b 1
)
"%PY%" -m pip install -r requirements.txt pyinstaller --quiet
if errorlevel 1 exit /b 1
"%PY%" -m PyInstaller --clean --noconfirm --distpath build\onedir --workpath build\pyi VaultPass.spec
if errorlevel 1 exit /b 1
"%PY%" packaging\pack_single_exe.py
if errorlevel 1 exit /b 1
echo.
echo Built: dist\VaultPass.exe
echo First open unpacks once. Later opens start from that cache.
echo The vault file stays in the same folder as VaultPass.exe.
