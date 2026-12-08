@echo off
rem Build dist\GTA6Presence.exe from the source tree with PyInstaller.
rem PyInstaller is a build tool only; the exe itself still needs nothing but Windows and Discord.
setlocal EnableExtensions
pushd "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo build: python was not found on PATH. Install Python 3.11 or newer and retry.
    goto :fail
)

python -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo build: installing PyInstaller ...
    python -m pip install --disable-pip-version-check pyinstaller
    if errorlevel 1 goto :fail
)

python -m unittest discover -s tests
if errorlevel 1 (
    echo build: the test suite failed - not building.
    goto :fail
)

python -m PyInstaller --noconfirm --clean --onefile --noupx --version-file version_info.txt --name GTA6Presence bridge.py
if errorlevel 1 goto :fail
if not exist "dist\GTA6Presence.exe" (
    echo build: PyInstaller finished but dist\GTA6Presence.exe is missing.
    goto :fail
)

echo build: dist\GTA6Presence.exe
echo build: copy it next to Start.cmd, Stop.cmd and presence.cmd.
popd
exit /b 0

:fail
popd
exit /b 1
