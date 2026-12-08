@echo off
rem Double-click this to start the presence bridge (no console window stays open).
setlocal EnableExtensions
pushd "%~dp0"
call "%~dp0presence.cmd" start
if errorlevel 1 (
    echo.
    echo presence: start failed - the message above says why.
    pause
    popd
    exit /b 1
)
ping -n 4 127.0.0.1 >nul
popd
exit /b 0
