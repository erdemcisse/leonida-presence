@echo off
setlocal EnableExtensions
pushd "%~dp0"

set "HERE=%~dp0"
set "PRESENCE_DIR=%~dp0"
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\GTA VI Presence.lnk"

where python >nul 2>nul
if errorlevel 1 (
    echo presence: Python was not found on PATH. Install Python 3.11 or newer and retry.
    goto :fail
)

if /i "%~1"=="start" goto :start
if /i "%~1"=="stop" goto :stop
if /i "%~1"=="status" goto :status
if /i "%~1"=="probe" goto :probe
if /i "%~1"=="pretend" goto :pretend
if /i "%~1"=="autostart" goto :autostart
goto :usage

:start
python "%~dp0bridge.py" --status | findstr /c:"bridge: running" >nul
if not errorlevel 1 (
    echo presence: already running.
    goto :ok
)
if not exist "logs" mkdir "logs"
if exist "logs\stop.flag" del /q "logs\stop.flag"
start "" wscript.exe //B "%~dp0run-hidden.vbs"
ping -n 4 127.0.0.1 >nul
python "%~dp0bridge.py" --status | findstr /c:"bridge: running" >nul
if errorlevel 1 (
    echo presence: start failed - no bridge process came up.
    echo presence: run "python bridge.py" in this folder to see the error, then "presence.cmd status".
    goto :fail
)
echo presence: started in the background ^(no console window^).
echo presence: log is logs\bridge.log; run "presence.cmd status" for the pipe and the last acknowledgement.
goto :ok

:stop
python "%~dp0bridge.py" --stop
if errorlevel 1 goto :fail
goto :ok

:status
python "%~dp0bridge.py" --status
if errorlevel 1 goto :fail
goto :ok

:probe
python "%~dp0bridge.py" --probe
if errorlevel 1 goto :fail
goto :ok

:pretend
echo presence: showing the GTA VI card for 60 s. Ctrl+C stops it early.
python "%~dp0bridge.py" --pretend-running
if errorlevel 1 goto :fail
goto :ok

:autostart
if /i "%~2"=="on" goto :autostart_on
if /i "%~2"=="off" goto :autostart_off
echo usage: presence.cmd autostart on^|off
goto :fail

:autostart_on
powershell -NoProfile -ExecutionPolicy Bypass -Command "$here=$env:PRESENCE_DIR; $py=(Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source; if(-not $py){$py=Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\pythonw.exe'}; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut((Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\GTA VI Presence.lnk')); $s.TargetPath=$py; $s.Arguments=[char]34+$here+'bridge.py'+[char]34; $s.WorkingDirectory=$here; $s.WindowStyle=7; $s.Description='GTA VI Discord presence'; $s.Save(); Write-Output ('presence: autostart enabled -> ' + $s.FullName)"
if errorlevel 1 goto :fail
goto :ok

:autostart_off
if exist "%LNK%" (
    del /q "%LNK%"
    echo presence: autostart disabled.
) else (
    echo presence: autostart was not enabled.
)
goto :ok

:usage
echo usage: presence.cmd ^<command^>
echo   start              run the watcher hidden in the background
echo   stop               clear the card and stop the watcher
echo   status             pipe index, handshake state, last acknowledgement
echo   probe              list every visible window: class, pid, exe, size, title
echo   pretend            show the card for 60 s without the game
echo   autostart on^|off  manage the Startup shortcut
goto :fail

:fail
popd
exit /b 1

:ok
popd
exit /b 0
