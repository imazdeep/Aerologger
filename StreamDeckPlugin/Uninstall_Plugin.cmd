@echo off
rem ---------------------------------------------------------------------------
rem  Removes the Aerologger Stream Deck plugin link (this folder is untouched).
rem  A running logger keeps running; stop it from the Stream Deck first if needed.
rem ---------------------------------------------------------------------------
setlocal
set "DST=%APPDATA%\Elgato\StreamDeck\Plugins\com.aerologger.logger.sdPlugin"
set "SD_EXE=%ProgramFiles%\Elgato\StreamDeck\StreamDeck.exe"

if not exist "%DST%" (
    echo The plugin isn't installed.
    timeout /t 5 >nul
    exit /b 0
)
fsutil reparsepoint query "%DST%" >nul 2>nul
if errorlevel 1 (
    echo "%DST%" is not a link made by Install_Plugin.cmd - remove it in Stream Deck instead.
    pause
    exit /b 1
)

echo Closing Stream Deck...
taskkill /IM StreamDeck.exe /F >nul 2>nul
timeout /t 2 /nobreak >nul
rmdir "%DST%"
echo Plugin removed.
start "" "%SD_EXE%"
timeout /t 5 >nul
