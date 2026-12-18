# Aerologger Stream Deck plugin

Two Stream Deck keys for the MSFS telemetry logger - the way it is started and stopped.

| Key | Shows | Press |
|---|---|---|
| **Start / Stop Logger** | Off · Starting · Waiting for MSFS · **Waiting for a flight** (MSFS in the main menu) · REC mm:ss (blinking) + flight phase · Paused · Sim lost · Saving · **NO MSFS / logger quit** (shown for 2 min when the logger was started without MSFS running) | Off → starts the logger. Running → shows **PRESS AGAIN**; a second press within 3 s stops it and saves the log (a ✓ flashes when saved). |
| **Logger Status** | Flight phase (TAXI, CLIMB, CRUISE…), sample rate, recording time | Opens the log folder. |

## Install
1. Double-click `Install_Plugin.cmd`. It links this plugin into Stream Deck's plugin folder and restarts Stream Deck.
2. In Stream Deck, find the **Aerologger** category and drag the two actions onto keys.

`Uninstall_Plugin.cmd` removes the link again. Nothing needs installing: the plugin uses the Node.js 24
runtime that ships with Stream Deck 7, and has no packages.

## How it works
- **Is the logger running?** The logger keeps `control/logger.lock` locked while it runs, so reading it fails.
  This works however the logger was started — from the key or by hand.
- **What is it doing?** The plugin reads the latest lines of `telemetry_logger.log` (waiting for the sim,
  logging, flight phase, paused, saving). It re-reads only when the file changes.
- **Start** runs `scripts/msfs_telemetry_logger.py` with `pythonw.exe` (the windowless Python found next to
  `py -3` / `python`), so no console window opens and there is none to close by mistake. The logger keeps
  running if Stream Deck is closed.
- **Stop** creates `control/STOP`; the logger sees it, saves the flight log properly and exits.

Status is checked once a second, and only while a key is on screen.

## Settings — `com.aerologger.logger.sdPlugin/config.json`
| Setting | Default | Meaning |
|---|---|---|
| `projectDir` | `""` (auto) | Project folder (with `scripts/msfs_telemetry_logger.py`). Auto = the folder above `StreamDeckPlugin`. |
| `python` | `""` (auto) | Which Python, e.g. `"py -3"` or a full path to `python.exe`. Auto = `py -3` if installed, else `python`. Its `pythonw.exe` is what runs. |
| `confirmStop` | `true` | `false` stops on the first press. |

Restart Stream Deck after changing a setting.

## Files
- `com.aerologger.logger.sdPlugin/` — the plugin: `manifest.json`; `bin/plugin.js` (entry point —
  Stream Deck runs it as an ES module), `bin/main.cjs` (Stream Deck connection and keys),
  `bin/monitor.cjs` (start/stop/status), `bin/render.cjs` (key images), `bin/config.cjs`; `images/`.
- `tools/make_icons.py` — regenerates the static PNG icons.

## Troubleshooting
- Startup and connection errors: `com.aerologger.logger.sdPlugin/logs/plugin.log`.
- Plugin messages: `%APPDATA%\Elgato\StreamDeck\logs\com.aerologger.logger0.log` (the first lines name the
  `pythonw.exe` it will use; the key shows an error if none was found).
- If Stream Deck shows the plugin as disabled ("unstable"), check `plugin.log`, then restart Stream Deck.
