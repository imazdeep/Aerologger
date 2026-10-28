@echo off
rem ---------------------------------------------------------------------------
rem  Asks the running MSFS telemetry logger to stop.
rem  It drops a small "STOP" file that the logger watches for; the logger then
rem  finishes writing, adds the flight_id column, and deletes the file again.
rem ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
if not exist "control" mkdir "control"
echo stop> "control\STOP"
echo Stop requested - waiting for the logger to save the flight log...

rem Wait up to 60 seconds for the logger to confirm by removing the STOP file.
for /l %%i in (1,1,60) do (
    if not exist "control\STOP" goto :stopped
    timeout /t 1 /nobreak >nul
)

rem Nobody picked it up, so the logger probably wasn't running. Tidy up.
del /q "control\STOP" >nul 2>nul
echo The logger doesn't seem to be running - nothing to stop.
timeout /t 5 >nul
exit /b 1

:stopped
echo The logger has stopped and the flight log has been saved.
timeout /t 3 >nul
exit /b 0
