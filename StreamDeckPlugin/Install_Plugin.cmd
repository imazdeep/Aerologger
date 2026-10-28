@echo off
rem ---------------------------------------------------------------------------
rem  Installs the Aerologger Stream Deck plugin.
rem  The plugin folder is linked (not copied) into Stream Deck's plugin folder,
rem  so it keeps finding the logger in this project. Stream Deck is restarted.
rem ---------------------------------------------------------------------------
setlocal
set "SRC=%~dp0com.aerologger.logger.sdPlugin"
set "DST=%APPDATA%\Elgato\StreamDeck\Plugins\com.aerologger.logger.sdPlugin"
set "SD_EXE=%ProgramFiles%\Elgato\StreamDeck\StreamDeck.exe"

if not exist "%SRC%\manifest.json" (
    echo Can't find the plugin folder next to this file: %SRC%
    pause
    exit /b 1
)

echo Closing Stream Deck...
taskkill /IM StreamDeck.exe /F >nul 2>nul
timeout /t 2 /nobreak >nul

if exist "%DST%" (
    rem Only ever remove our own link - never a real folder.
    fsutil reparsepoint query "%DST%" >nul 2>nul
    if errorlevel 1 (
        echo "%DST%" already exists and is not a link made by this installer.
        echo Remove it yourself, then run this again.
        pause
        exit /b 1
    )
    rmdir "%DST%"
)

mklink /J "%DST%" "%SRC%" >nul
if errorlevel 1 (
    echo Couldn't create the plugin link.
    pause
    exit /b 1
)
echo Plugin installed: %DST%

echo Starting Stream Deck...
start "" "%SD_EXE%"
echo.
echo Done. In Stream Deck, find the "Aerologger" category and drag
echo "Start / Stop Logger" and "Logger Status" onto your keys.
timeout /t 8 >nul
