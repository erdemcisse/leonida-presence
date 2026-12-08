@echo off
rem Double-click this to stop the presence bridge and clear the card.
setlocal EnableExtensions
pushd "%~dp0"
call "%~dp0presence.cmd" stop
if errorlevel 1 (
    echo.
    echo presence: stop failed - the message above says why.
    pause
    popd
    exit /b 1
)
ping -n 4 127.0.0.1 >nul
popd
exit /b 0
