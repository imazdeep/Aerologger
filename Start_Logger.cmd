@echo off
rem ---------------------------------------------------------------------------
rem  Starts the MSFS telemetry logger in this window.
rem  Leave this window open while you fly. To stop, run Stop_Logger.cmd
rem  (or press Ctrl+C here) - the log is saved and finalised automatically.
rem ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
title MSFS Telemetry Logger

rem Prefer the Windows "py" launcher; fall back to plain "python".
set "PYTHON=python"
where py >nul 2>nul && set "PYTHON=py -3"

%PYTHON% "%~dp0scripts\msfs_telemetry_logger.py"

echo.
echo The logger has stopped. Press any key to close this window.
pause >nul
