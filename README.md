# MSFS 2020 Telemetry Logger

Records live telemetry from Microsoft Flight Simulator 2020 to CSV through SimConnect.
The sampling rate changes with the phase of flight.

## Project layout
```
Aerologger\
  supabase_settings.json                Supabase URL + secret key (not in git)
  requirements.txt
  scripts\
    msfs_telemetry_logger.py            the logger
    process_telemetry.py                raw log -> cleaned telemetry CSV
    parse_events.py                     raw log -> flight events CSV + report
    airport_database.py                 which airport and runway a takeoff / landing used (for the events)
    flight_summary.py                   flight -> summary row, uploaded to Supabase
  database\                             OurAirports airports.csv, runways.csv... (+ airport_index.sqlite, built on first use)
  tools\events_viewer.html              open an events CSV in the browser
  tools\scenario_tests.py               checks the processors on the recorded flights and edited copies
  docs\                                 telemetry list, event rules and schema, Supabase summary spec
  StreamDeckPlugin\                     Stream Deck start/stop + status keys (how the logger is run)
  dummy_data\                           earlier test flights (old layout) and their outputs - not in git
  control\                              runtime lock/stop files (not in git)
```

## One-time setup
1. Install **64-bit** Python 3.8 or newer (tick "Add Python to PATH").
2. `pip install -r requirements.txt` (this installs the `SimConnect` package for its bundled `SimConnect.dll`).
3. In `scripts\msfs_telemetry_logger.py`, check `LOG_DIRECTORY` (where flights are saved, currently
   `Documents\Aerologger`) and `SIMBRIEF_USER_ID` (your SimBrief pilot ID).

## Use
- **Start:** the Stream Deck key (see `StreamDeckPlugin/`), **with MSFS running**. The logger runs in
  the background with `pythonw.exe` - no window opens, so there is nothing to close by mistake.
  (By hand: `python scripts\msfs_telemetry_logger.py`.)
  If MSFS isn't running the logger quits straight away (nothing recorded or processed) and the
  Stream Deck shows **NO MSFS**. If MSFS is still in the main menu it waits for a flight to start
  (Stream Deck: **WAITING for a flight**) and records only while a flight is running.
- **Stop:** the Stream Deck key (press twice) - or Ctrl+C when it was started by hand.

When a flight is running the logger:
1. fetches your latest **SimBrief** plan in the background for the flight number (e.g. `BAW9738`) -
   the first rows wait in memory meanwhile, so nothing is lost;
2. checks the aircraft is within `PLAN_MAX_DISTANCE_NM` (10 nm) of the plan's departure airport -
   if it isn't (an old plan), or SimBrief can't be reached, the flight is recorded as **`NAV0000`**
   and no plan is downloaded (the reason is in the snapshot);
3. creates the flight's folders and starts recording;
4. downloads the full SimBrief XML flight plan into `analysis` in the background.

Every row carries the flight number (`flight_id`), so stopping is an instant rename, then the
**telemetry processor, event parser and flight summary (uploaded to Supabase) run automatically**
(`PROCESS_AFTER_STOP`) - whichever way it was stopped (Stream Deck or Ctrl+C). If the logger was
killed or the PC crashed, the next start finishes and processes the leftover recording. If MSFS
closes or crashes during a flight, the flight is saved and processed straight away.

Numbers are written at sensible precision (e.g. latitude/longitude 7 decimals ≈ 1 cm, angles 3,
speeds 2, on/off as 0/1), which halves the log size with no loss for any analysis.

A switch or lever change (gear, flaps, autopilot, brakes, engines, lights, on-ground...) triggers an
extra sample straight away, so those moments are recorded to the frame, not at the next scheduled row.

## Session log
`Documents\Aerologger\logger_sessions.log` - one line per milestone of every logger session:
```
2026-10-28 17:20:03Z  STARTED    logger started
2026-10-28 17:21:10Z  RECORDING  BAW9738 EIDW -> EGAC -> 28-10-2026\BAW9738_281020261721z
2026-10-28 18:30:00Z  ENDED      BAW9738: stopped by user - 14,096 rows, 69 min recorded
2026-10-28 18:30:12Z  PROCESSED  BAW9738: telemetry processed (14096 rows); events parsed (62 events, complete)
2026-10-28 18:30:12Z  STOPPED    logger stopped
2026-10-29 09:02:41Z  QUIT       MSFS is not running - nothing recorded, nothing processed
```
`telemetry_logger.log` (same folder) keeps the full technical detail.

## Flight summary on Supabase
After the events, the logger runs `scripts\flight_summary.py`: it builds one row per flight (96 values
- times, weights, fuel, cruise, takeoff, approach, landing, alerts, planned and actual runways; see
`docs/flight_summary_supabase.md`), saves it as `analysis\<key>_analysis.csv` and upserts it to the
`flight_summary` table of the Supabase project **Aerologger**. Put the project's secret key in
`supabase_settings.json` (project folder, never committed). Without a key or internet the
flight is marked pending and uploaded on the next run (`python scripts\flight_summary.py --retry`).

## Where flights are saved
```
Documents\Aerologger\
  telemetry_logger.log                  logger details (read by the Stream Deck status key)
  28-10-2026\                           one folder per day (UTC)
    BAW9738_281020261720z\              flight number + DDMMYYYYHHMM (UTC, recording start)
      logs\       BAW9738_281020261720z_flightlog.csv     raw telemetry
                  BAW9738_281020261720z_snapshot.json     static data, SimBrief plan, session
      processed\  BAW9738_281020261720z_telemetry.csv     cleaned telemetry
                  BAW9738_281020261720z_events.csv        flight events
                  BAW9738_281020261720z_events_report.json
      analysis\   BAW9738_281020261720z_flightplan.xml    full SimBrief plan
```
Two flights started in the same minute get `-2`, `-3`… on the folder name. Flights recorded before
this layout are kept as test data in `dummy_data\` (`flight_log_*.csv`); the processors still handle
them and write their output to `dummy_data\processed` and `dummy_data\analysis`.

## Sampling modes
| Mode | Rate |
|---|---|
| Stationary preparation | 2 Hz |
| Ground movement | 5 Hz |
| Possible takeoff | 10 Hz |
| Initial climb / low-altitude flight *(added)* | 10 Hz |
| Climb | 2 Hz |
| Cruise / sustained level flight | 1 Hz |
| Descent | 2 Hz |
| Lower descent | 5 Hz |
| Approach candidate | 10 Hz |
| Near-ground flight / landing | 20 Hz |
| Landing rollout *(added label)* | 20 Hz |
| Slow arrival taxi | 2 Hz |
| Go-around | 20 Hz |
| Go-around / holding *(added)* | 5 Hz |
| Airborne (unclassified) *(added fallback)* | 2 Hz |
| Paused *(added)* | 0.2 Hz |
| Slew *(added)* | 1 Hz |

Phases follow the order of a real flight: once the descent has begun there's no climb or cruise
until the next takeoff; an established approach lasts until the landing or a go-around; a go-around
(TOGA thrust, climbing away, gear raised, or APPR switched off) lasts until a new approach is
established. Heights are above the runway - the departure runway's elevation is measured on the
takeoff roll, the destination's comes from the SimBrief plan (radio altitude only without a plan) -
and configuration, speed and thrust are used too: level flight only counts as cruise when clean,
initial climb lasts while low or still in takeoff configuration, and slowing below 230 kt with
flaps out near the destination is an approach.

Each row also records `flight_phase` and `sampling_rate_hz`.

## Aircraft profiles
Add-on aircraft keep much of their cockpit state in their own variables (the Fenix's `L:I_FCU_AP1`, the
iniBuilds A350's `L:INI_ap1_on`). One profile per aircraft in `profiles/` says where it keeps each piece
(autopilot, A/THR, APU, engine masters, parking brake, flap lever...) and which standard SimVars it doesn't
drive. The logger picks the profile from the loaded aircraft and reads only that aircraft's variables into
the same cockpit columns for every aircraft (blank = not provided). Profiles: `fenix_a320`,
`inibuilds_a350`, `generic` (any other aircraft, standard SimVars). To add an aircraft: a new JSON file -
see `docs/aircraft_variables.md`. The logger asks the sim for one
sample each time a row is due, rather than streaming every sim frame, to keep CPU use low.

## Flight snapshot
Values that don't change during a flight (aircraft title, registration, loaded files, sim version,
starting fuel and weight, parking brake, APU, lights, position, weather) are not repeated on every
row. They are captured once when the flight starts and saved next to the log as
`<flight>_snapshot.json`, together with a one-paragraph summary and a `simbrief` block (flight
number, route, departure/destination, the plan's XML and PDF links, whether the plan matched the
aircraft's position, and the flight-plan download result). If a new flight or
aircraft is loaded while recording, a fresh snapshot is taken and the earlier one is kept under
`previous_snapshots`.

The snapshot file also holds the session record (`flight_uuid`, start/end time, how the recording
ended, and any connection losses). If the sim crashes, the logger keeps the recording open for up to
`RECONNECT_GRACE_MINUTES` and continues in the same file when the sim comes back.

## Flight events
The event parser writes `<flight>_events.csv` — one row per event (liftoff, top of climb, touchdown,
engine starts, flaps…) in the Supabase-ready format of `docs/eventscsv_schema.md` — plus
`<flight>_events_report.json` listing data sources, incomplete and unsupported events, into the
flight's `processed` folder. Detection rules are in `docs/event_rules.md`. To re-run by hand:
`python scripts\parse_events.py <flightlog.csv>` and `python scripts\process_telemetry.py <flightlog.csv>`
(no argument = every flight). `tools\events_viewer.html` shows an events CSV visually.

**Airports and runways.** The takeoff and landing events name the airport and runway actually used
(next to the planned runway), and a diversion names the airport and runway diverted to. They come
from the OurAirports files in `database\`: the runway whose centreline the roll was on. The two CSV
files are read once into `database\airport_index.sqlite`; after that a flight costs a few indexed
lookups (milliseconds). The index is rebuilt by itself when a CSV file changes - to update the data,
just replace the CSV files. Without the database the planned runway is used.

**Accidental lever movements.** A lever or switch moved and put back within 5 s (60 s for the gear
lever in the cruise, flaps above 20,000 ft, the parking brake in the air) is not an event; it is
listed in the events report under `ignored_control_movements`.

**Checking a change.** `python tools\scenario_tests.py` runs the processors on the recorded flights
and on edited copies (gear slips, diversions, no database, refuelling) in a temporary folder.

The logger window only shows the key moments (connected, `Logging....!`, saved). Full details,
including every phase change, are in `telemetry_logger.log`.
