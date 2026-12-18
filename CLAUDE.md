# Aerologger - context for Claude

MSFS 2020 telemetry logger (Fenix A320 mostly) with post-flight processing and a Stream Deck plugin.
Moved on 2026-10-29 from `C:\Users\mazde\Desktop\Aerologger_Python` to `C:\AviationProjects\Aerologger`
(the old Desktop folder is obsolete). See `README.md` for layout and usage; `docs/` for specs.

## Pipeline
`scripts/msfs_telemetry_logger.py` (SimConnect via ctypes) records while a flight is running, then runs
`PROCESSORS` in order: `process_telemetry.py` -> `parse_events.py` -> `flight_summary.py`.
- `parse_events.py` uses `scripts/airport_database.py` for the airport and runway of each takeoff and
  landing: OurAirports CSVs in `database/` (not in git yet - 25 MB), indexed once into
  `database/airport_index.sqlite` (gitignored, rebuilt when a CSV changes). No database -> planned runway.
- `python tools/scenario_tests.py` = the regression run (recorded flights + edited copies in a temp
  folder; never touches `Documents\Aerologger`, never uploads). Run it after changing a processor.
- Flights: `Documents\Aerologger\DD-MM-YYYY\<FLIGHT>_DDMMYYYYHHMMz\{logs,processed,analysis}`;
  milestones in `Documents\Aerologger\logger_sessions.log`, detail in `telemetry_logger.log`.
- Old-layout test flights (`flight_log_*.csv`) live in `dummy_data/` (not in git); the scripts still
  handle them and write to `dummy_data/processed` and `dummy_data/analysis`.
- Stream Deck plugin is installed as a junction to `StreamDeckPlugin/com.aerologger.logger.sdPlugin`
  and finds the project by looking for `scripts/msfs_telemetry_logger.py`. Restart Stream Deck after
  changing plugin code. It is the only way the logger is started/stopped (Start/Stop_Logger.cmd removed
  2026-12-18): it runs `pythonw.exe` (no console window - launching via `py` opened one, and closing
  it killed the logger) and stops it by creating `control/STOP`.
- Constant values (e.g. `NUMBER OF ENGINES`) are read once into the snapshot, not on every row; the
  processors fall back to the snapshot when an older log's column is missing.

## Supabase
Project **Aerologger** (`fhbcyfbmryuwklivolhl`, eu-central-1, free plan). Table `public.flight_summary`
(96 columns + `uploaded_at`, spec in `docs/flight_summary_supabase.md`), RLS on with no policies; only
the secret key in `supabase_settings.json` (gitignored - never put keys in code or git) can write.
Upload = PostgREST upsert on `flight_uuid`; failures leave `<key>_upload_pending.txt` for `--retry`.
`--no-upload` builds only and does not queue.

## Decisions the user made
- Only the flight summary goes online (free plan). No planned data in it - it's on SimBrief - but
  include the plan-specific SimBrief XML/PDF links (not the API fetch link). Plan vs actual is kept as
  a record only, no late/early flags. Cover all actual times, weights and fuel.
- SimBrief plan whose departure is > 10 nm from the aircraft (stale) -> flight number `NAV0000`.
- Heights above the runway: measured runway elevation, SimBrief runway elevation as fallback.
- Phases: no climb/cruise once descent has begun; after an approach a climb is a go-around until a
  new approach; holding is not cruise; use flaps, speed and TOGA, not altitude alone.
- Initial-climb event at 1500 ft AAL. Events must be operational and real - no "late departure" style.
- Fenix reports ~256 kg/h engine fuel flow with engines off: count running engines only. Refuel/defuel
  episodes are detected so fuel figures don't break.
- Rule 3.5: planned vs actual runway in events and summary (the one planned value in the summary);
  if the runway can't be told from the database, the planned runway counts as the one used. A
  diversion names the airport and runway. Accidental lever movements (gear lever down in the cruise
  for under a minute, any lever back within 5 s) are not events - listed in the report instead.
- Rule 3.6 (after the 3 Drive test flights, Aerologger/Testflights): signals an aircraft doesn't drive
  are unknown, not events (iniBuilds A350: fuel flow 0, APU RPM stuck 100 %, GPWS WARNING = 2);
  REJECTED_TAKEOFF at the thrust reduction with an RTO analysis in its details and the report;
  no INITIAL_CLIMB when recording starts above it; logger accepts the SimBrief plan when started in
  the air within 50 nm of the direct route. The test flights run in tools/scenario_tests.py
  (Documents\Aerologger\<date>\<key>, or AEROLOGGER_TEST_FLIGHTS).
- Rule 3.7: aircraft profiles (`profiles/*.json`, `scripts/aircraft_profiles.py`): fenix_a320,
  inibuilds_a350, generic. Same cockpit columns in every log (blank = not provided), filled from the
  profile; older logs read through each profile's `legacy` names (tested identical). The standard
  GPWS WARNING is not read ("GPWS installed" per the SDK). A350 `L:INI_` names unverified until an
  A350 flight. Only the user's aircraft (MSFS 2020: Fenix A320, iniBuilds A350, generic/GA) for now;
  `docs/aircraft_variables_research_prompt.md` = prompt to research more.
- Events viewer: one self-contained HTML file (`tools/events_viewer.html`), Esri map tiles.
- Future idea: local FastAPI backend for a tablet on the LAN.

## Measurement notes
- Touchdown rate = `PLANE TOUCHDOWN NORMAL VELOCITY` (speed into the runway surface, slope included;
  matches the radio-altimeter closure on every flight). vAMSYS Pegasus shows the vertical speed
  instead - kept as `touchdown_vertical_speed_fpm` in the TOUCHDOWN details for comparison.
  Hard landing per Airbus LOAD<15>: > 9 ft/s (540 fpm) or > 2.6 g (rule 3.4).

## Open items (as of 2026-11-16)
- Supabase project was **paused** (INACTIVE, free-plan inactivity) on 2026-11-16: restore it in the
  dashboard, then add the four runway columns (`alter table` in `docs/flight_summary_supabase.md`,
  "Supabase table") - until then uploads stay pending.
- First live flight BAW9704 EDDM-LOWW (29 Oct) is in Supabase with the 3.3 values (block time and
  block fuel cut short by a taxiway stop); its local events are still 3.3 too. Reprocess + re-upload
  with 3.5 once the user agrees (after the columns exist).
- `database/` is untracked: decide whether to commit the OurAirports CSVs (25 MB) or keep them local.
- Push to a private GitHub repo (`gh repo create Aerologger --private --source=. --remote=origin --push`)
  - doesnt need the user's approval.
- "Problem 5" - aircraft profiles to blank fake zero values - deferred by the user.
- `L:S_ENG_MASTER_1/2` confirmed on the 29 Oct flight. `L:I_ENG_FIRE_1/2` still unconfirmed (no
  fire yet); the parser only trusts a signal it has seen ON while the engine ran.
