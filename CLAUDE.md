# Aerologger - context for Claude

MSFS 2020 telemetry logger (Fenix A320 mostly) with post-flight processing and a Stream Deck plugin.
Moved on 2026-10-29 from `C:\Users\mazde\Desktop\Aerologger_Python` to `C:\AviationProjects\Aerologger`
(the old Desktop folder is obsolete). See `README.md` for layout and usage; `docs/` for specs.

## Pipeline
`scripts/msfs_telemetry_logger.py` (SimConnect via ctypes) records while a flight is running, then runs
`PROCESSORS` in order: `process_telemetry.py` -> `parse_events.py` -> `flight_summary.py`.
- Flights: `Documents\Aerologger\DD-MM-YYYY\<FLIGHT>_DDMMYYYYHHMMz\{logs,processed,analysis}`;
  milestones in `Documents\Aerologger\logger_sessions.log`, detail in `telemetry_logger.log`.
- Old-layout test flights (`flight_log_*.csv`) live in `dummy_data/` (not in git); the scripts still
  handle them and write to `dummy_data/processed` and `dummy_data/analysis`.
- Stream Deck plugin is installed as a junction to `StreamDeckPlugin/com.aerologger.logger.sdPlugin`
  and finds the project by looking for `scripts/msfs_telemetry_logger.py`. Restart Stream Deck after
  changing plugin code.

## Supabase
Project **Aerologger** (`fhbcyfbmryuwklivolhl`, eu-central-1, free plan). Table `public.flight_summary`
(92 columns + `uploaded_at`, spec in `docs/flight_summary_supabase.md`), RLS on with no policies; only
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
- Events viewer: one self-contained HTML file (`tools/events_viewer.html`), Esri map tiles.
- Future idea: local FastAPI backend for a tablet on the LAN.

## Open items (as of 2026-10-29)
- Delete the old 27 Oct test row from Supabase (user doesn't want it online):
  `delete from public.flight_summary where flight_key = 'flight_log_20261027_194850Z';`
- Push to a private GitHub repo (`gh repo create Aerologger --private --source=. --remote=origin --push`)
  - needs the user's approval.
- "Problem 5" - aircraft profiles to blank fake zero values - deferred by the user.
- Confirm the Fenix L-vars added for rule 3.3 (`L:S_ENG_MASTER_1/2`, `L:I_ENG_FIRE_1/2`) in the sim
  with the Fenix loaded - e.g. a probe reading them while toggling a master switch. Until then the
  parser only trusts a master switch it has seen ON while the engine ran (else falls back to
  `GENERAL ENG FUEL VALVE`, else cause `undetermined`).
