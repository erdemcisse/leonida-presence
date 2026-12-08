@echo off
setlocal EnableExtensions
pushd "%~dp0"

set "HERE=%~dp0"
set "PRESENCE_DIR=%~dp0"
set "EXE=%HERE%GTA6Presence.exe"
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\GTA VI Presence.lnk"

rem Prefer the packaged exe; fall back to the source tree (python bridge.py).
if exist "%EXE%" (
    set "CLI=%EXE%"
    set "CLI_ARGS="
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo presence: neither GTA6Presence.exe nor Python was found in this folder.
        echo presence: download the release exe, or install Python 3.11 or newer and retry.
        goto :fail
    )
    set "CLI=python"
    set "CLI_ARGS=%HERE%bridge.py"
)

if /i "%~1"=="start" goto :start
if /i "%~1"=="stop" goto :stop
if /i "%~1"=="status" goto :status
if /i "%~1"=="probe" goto :probe
if /i "%~1"=="pretend" goto :pretend
if /i "%~1"=="autostart" goto :autostart
goto :usage

:start
"%CLI%" %CLI_ARGS% --status | findstr /c:"bridge: running" >nul
if not errorlevel 1 (
    echo presence: already running.
    goto :ok
)
if not exist "logs" mkdir "logs"
if exist "logs\stop.flag" del /q "logs\stop.flag"
start "" wscript.exe //B "%~dp0run-hidden.vbs"
ping -n 4 127.0.0.1 >nul
"%CLI%" %CLI_ARGS% --status | findstr /c:"bridge: running" >nul
if errorlevel 1 (
    echo presence: start failed - no bridge process came up.
    echo presence: run "%CLI%" %CLI_ARGS% --probe to see the error, then "presence.cmd status".
    goto :fail
)
echo presence: started in the background ^(no console window^).
echo presence: log is logs\bridge.log; run "presence.cmd status" for the pipe and the last acknowledgement.
goto :ok

:stop
"%CLI%" %CLI_ARGS% --stop
if errorlevel 1 goto :fail
goto :ok

:status
"%CLI%" %CLI_ARGS% --status
if errorlevel 1 goto :fail
goto :ok

:probe
"%CLI%" %CLI_ARGS% --probe
if errorlevel 1 goto :fail
goto :ok

:pretend
echo presence: showing the GTA VI card for 60 s. Ctrl+C stops it early.
"%CLI%" %CLI_ARGS% --pretend-running
if errorlevel 1 goto :fail
goto :ok

:autostart
if /i "%~2"=="on" goto :autostart_on
if /i "%~2"=="off" goto :autostart_off
echo usage: presence.cmd autostart on^|off
goto :fail

:autostart_on
powershell -NoProfile -ExecutionPolicy Bypass -Command "$here=$env:PRESENCE_DIR; $exe=Join-Path $here 'GTA6Presence.exe'; if(Test-Path $exe){$target=$exe; $args=''}else{$py=(Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source; if(-not $py){$py=Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\pythonw.exe'}; $target=$py; $args=[char]34+$here+'bridge.py'+[char]34}; $w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut((Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\GTA VI Presence.lnk')); $s.TargetPath=$target; $s.Arguments=$args; $s.WorkingDirectory=$here; $s.WindowStyle=7; $s.Description='GTA VI Discord presence'; $s.Save(); Write-Output ('presence: autostart enabled -> ' + $s.FullName + ' (' + $target + ')')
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
echo.
echo Double-click Start.cmd or Stop.cmd instead of typing these.
goto :fail

:fail
popd
exit /b 1

:ok
popd
exit /b 0
