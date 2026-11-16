Evenets.csv Schema  


1. flight_id
2. event_id
3. event_name
4. timestamp_utc [Simulator time]
5. flight_phase
6. latitude
7. longitude
8. altitude_ft
9. ias_kt
10. ground_speed_kt
11. vertical_speed_fpm
12. heading_deg
13. Extra info -> [ Will Contain Extra Relevant information in json format such as for TouchDown Event it will include TouchDown Speed, Takeoff will Cotntain Liftoff Pitch and Speed Etc ( Make Sure this is Comptaible with SQL Table as it will be uploaded on the Superbase ) ] 

---

## Expanded CSV specification

The original list above is preserved. The specification below defines the proposed export columns and database types. It does not change existing CSV exports, parser code or database tables.

One row represents one event occurrence. For example, three parking-brake applications produce three rows with the same `event_id` and different `event_record_id` values.

### Column definitions

Every column below is mandatory in every exported event row and must be populated with a valid value. Latitude and longitude are required for plotting each event on the map. The database columns must be `NOT NULL`; CSV exports must not contain empty required fields. The `details` column must contain a JSON object, with `{}` permitted when no event-specific details apply. This requirement concerns all top-level columns; individual JSON properties depend on the event.

| Column | Supabase / PostgreSQL type | Required | Meaning and format |
| --- | --- | --- | --- |
| `event_record_id` | `uuid` | Yes | Unique identity of this particular occurrence. Primary key. Preserve it when exporting or uploading the same occurrence again. |
| `flight_id` | `uuid` | Yes | Existing recording/flight identifier shared with telemetry. Reference the parent flight record. Do not substitute a callsign. |
| `event_sequence` | `bigint` | Yes | Positive event number within the flight. Establish a consistent event order even when simulator time repeats or moves backwards. |
| `event_id` | `text` | Yes | Stable event type, such as `TOUCHDOWN`, `LIFTOFF` or `AIRCRAFT_LOADED`. Repeated types are allowed. |
| `event_name` | `text` | Yes | Human-readable label, such as `Touchdown`. Labels may change without changing the event type. |
| `sim_timestamp_utc` | `timestamptz` | Yes | Simulator UTC date and time at the event onset. Export as ISO 8601 with `Z`, including fractional seconds when available. Replaces the ambiguous simulator-time label `timestamp_utc` in the proposed header. |
| `recorded_at_utc` | `timestamptz` | Yes | Actual UTC capture time of the observation identifying the event onset. For a delayed confirmation, retain the onset capture time and put confirmation time in `details`. This is not CSV generation or upload time. |
| `flight_phase` | `text` | Yes | Inferred phase immediately after the event. Use a controlled set: `preflight`, `pushback`, `taxi_out`, `takeoff_roll`, `initial_climb`, `climb`, `cruise`, `descent`, `approach`, `final_approach`, `go_around`, `landing_roll`, `taxi_in`, `parked`, `completed`, `unknown`. A system event alone need not change phase. |
| `latitude` | `double precision` | Yes | Latitude in decimal degrees, from −90 to +90. Export up to six decimal places. |
| `longitude` | `double precision` | Yes | Longitude in decimal degrees, from −180 to +180. Export up to six decimal places. |
| `altitude_msl_ft` | `integer` | Yes | Aircraft altitude above mean sea level, rounded to whole feet. Replaces ambiguous `altitude_ft`. Negative values are valid. Include indicated/radio altitude separately in `details` when needed. |
| `ias_kt` | `integer` | Yes | Indicated airspeed in whole knots. |
| `ground_speed_kt` | `integer` | Yes | Ground-speed magnitude in whole knots; backward motion is separate context, not a negative magnitude. |
| `vertical_speed_fpm` | `integer` | Yes | Vertical speed in whole feet per minute; positive means climbing and negative means descending. |
| `heading_true_deg` | `integer` | Yes | True heading rounded to whole degrees and normalized to 0–359 after rounding. Replaces ambiguous `heading_deg`. Magnetic heading can be included separately in `details`. |
| `details` | `jsonb` | Yes | JSON object containing event-specific measurements and detection context. Use `{}` when there are no additional details. Replaces the informal label “Extra info”. |

### Implementation

`scripts/parse_events.py` writes this schema (`SCHEMA_VERSION = "events-csv-1.0"`, `RULE_VERSION = "3.5"`) to the flight's `processed/<key>_events.csv` (`dummy_data/processed/<log name>_events.csv` for the older logs), plus `<log name>_events_report.json` — the processing report holding the schema and rule versions, the source-log SHA-256, which variable answered each signal, incomplete events (ID, onset, missing fields), unsupported events, touchdown-rate methods and data-gap counts. `export_complete` is `false` whenever an incomplete event exists.

* `flight_id` is the logger's `flight_uuid` from the snapshot file. Logs recorded before the logger wrote one get a UUIDv5 derived from the log file name; the report says so.
* `event_record_id` is UUIDv5(`flight_id | event_id | onset sample index | discriminator`), so re-processing the same log with the same rules reproduces the same IDs.
* `altitude_msl_ft` is `PLANE ALTITUDE` (true altitude MSL).

### Proposed CSV header

```csv
event_record_id,flight_id,event_sequence,event_id,event_name,sim_timestamp_utc,recorded_at_utc,flight_phase,latitude,longitude,altitude_msl_ft,ias_kt,ground_speed_kt,vertical_speed_fpm,heading_true_deg,details
```

The clearer column names above are a proposed schema change, not an instruction to silently reinterpret existing files. When the parser is updated, explicitly map old columns to the new meanings and retain a schema version in export metadata.

### Timing, ordering and repeated events

| Rule | Required behaviour |
| --- | --- |
| Initial session event | Preserve the actual recorder start time in the raw lifecycle record. A complete map-ready `SESSION_STARTED` row requires valid simulator time and telemetry at that event instant. If those are absent, report the row as incomplete; do not backfill it with a later aircraft position. Starting map-ready event recording should therefore wait for a complete initial snapshot. |
| Confirmation delay | If a condition starts at 12:00:00 and confirms at 12:00:03, keep the onset times in the main timestamp columns. Store actual confirmation UTC in the processing report. Events explicitly defined at confirmation, such as cruise confirmation, use that instant as onset. |
| Two clocks | Both timestamps are mandatory. Never substitute computer time for missing simulator time; flag the event as incomplete until valid event-time evidence can be recovered. |
| Consistent order | For the final offline CSV, order by onset source-record sequence; use a fixed event-ID ordering to break ties. Assign `event_sequence` in that order. Do not sort by simulator time alone. |
| Duplicate upload | Generate occurrence identity deterministically from flight ID, event type, onset source sequence and a discriminator if multiple occurrences share those values; persist/reuse the resulting UUID. Upload using that identity so importing the same export again does not duplicate rows. |
| Reprocessing | Record `rule_version` in export metadata or the processing report. Changed rules may change the event set or sequence; replacing an older analysis must reconcile removed events, not only insert new rows. Live-stream ordering and replacement policy are separate implementation work. |
| Database identity | Use `event_record_id` as the primary key. `event_id` and the pair `(flight_id, event_id)` must not be unique because events can repeat. |

### Event-specific JSON details

`details` contains useful flight insights that are not already in the main columns. It is not a copy of the conditions that triggered an event. Use `{}` when an event has no additional insight. The event-by-event insight specification below replaces the earlier diagnostic payload examples. Detection evidence, source freshness and rule diagnostics belong in the raw log or a separate processing report.

An initial `AIRCRAFT_LOADED` snapshot remains an exception: its purpose is to show the aircraft state when recording began, including an APU already running. This does not create a false APU_START event; a subsequent shutdown can still be detected.

### Completeness, formatting and import

| Requirement | Rule |
| --- | --- |
| Missing telemetry | An event with any missing required value must not be written as a valid CSV row or uploaded. Retain its raw evidence and report the event ID, onset time and missing fields as an incomplete event. Recover only valid event-time evidence; never invent values, use zero as a placeholder, or silently discard the event. An export with unresolved incomplete events must be reported as incomplete. |
| Unknown initial state | Use JSON `null`, or the explicitly defined state string `unknown` for state enums such as `apu_state`. Never interpret unknown as off. |
| Event context | Take the main telemetry fields from valid observations at event onset. Do not use confirmation-time or future readings to fill onset context. Store age/source information in the processing report. |
| Rounding | Detect events using full-precision inputs. Round exported altitude/speed/vertical-speed values to the nearest whole unit, with halves away from zero. Retain fractional precision for pitch, bank and coordinates. |
| JSON validity | Each `details` value must be a JSON object. No comments, trailing commas, `NaN` or infinity. Null is allowed only for unavailable event-specific JSON properties, not for any mandatory top-level column. |
| CSV escaping | Use a CSV writer. A JSON value such as `{"apu_state":"running"}` must be escaped as `"{""apu_state"":""running""}"` inside a CSV field. |
| Supabase import | Create typed `NOT NULL` columns before import. Reject empty required fields before upload. Parse/validate the JSON field and store it as `jsonb`; do not encode a JSON object a second time as a JSON string. |
| Minimum checks | Require all 16 columns on every row. Validate UUIDs, nonempty labels, finite numerical values, coordinate ranges, heading range, valid UTC timestamps, unique occurrence IDs and JSON objects before uploading. A real coordinate of zero is valid; a fabricated zero coordinate is not. |

Supabase supports JSON objects in PostgreSQL `jsonb` columns and recommends `jsonb` for most JSON-storage cases: [Supabase JSON documentation](https://supabase.com/docs/guides/database/json).

### Events during missing telemetry

Session termination and connection-loss events also require complete event-time context to enter the map-ready CSV. If valid context is unavailable, preserve the lifecycle evidence and flag the export as incomplete. Do not present a last-known or future position as the event position. This is a stricter export requirement than the earlier nullable proposal; the recorder and parser still need implementation changes to enforce it.

## Pilot-facing insights for each event

Extra information should answer a useful question: **How was the takeoff? How efficiently did I climb? How was the landing?** Repeating beacon state, ground state, engine indices or a previous/current switch value adds no insight when the event already explains that change.

The table below covers all current events. `{}` is an intentional empty JSON object, not missing required data. All 16 main CSV columns remain mandatory. Listed insight keys apply only to their event; if an insight cannot be calculated reliably, use null and explain the limitation in the processing report. Do not add aircraft-specific dependencies solely to populate an extra field.

| Event | Extra information in `details` | What it tells the pilot |
| --- | --- | --- |
| `SESSION_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `AIRCRAFT_LOADED` | `aircraft_title`; `apu_state`; `nav_lights_on`; `parking_brake_set`; `engine_states`; `gear_damage_present`; `resynchronization` (only `true`, only after a reconnection) | Initial configuration snapshot only, as requested. Subsequent events do not repeat these states. Unknown states are `null` / `"unknown"`, never off. |
| `AIRCRAFT_READY` | `{}` | The event name and main columns already provide the useful information. |
| `REFUELING` | `fuel_before_kg`; `fuel_after_kg`; `fuel_added_kg`; `duration_s`; `method`; `airborne` | Fuel loaded: how much, how long, `instant` or `progressive`, and whether in flight. |
| `DEFUELING` | `fuel_before_kg`; `fuel_after_kg`; `fuel_removed_kg`; `duration_s`; `method`; `airborne` | Fuel removed. |
| `PUSHBACK_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `PUSHBACK_ENDED` | `pushback_duration_s` | Elapsed time from the matched pushback start. |
| `TAXI_OUT_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `TAXI_OUT_ENDED` | `taxi_out_duration_s`; `taxi_out_distance_nm` | Time and distance for the matched departure taxi segment. |
| `TAKEOFF_ROLL_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `LIFTOFF` | `pitch_deg`; `bank_deg`; `takeoff_roll_duration_s`; `takeoff_roll_distance_m`; `rotation_ias_kt`; `rotation_rate_deg_s`; `takeoff_weight_kg`; `zero_fuel_weight_kg`; `takeoff_fuel_kg`; `takeoff_flaps`; `headwind_kt`; `crosswind_kt`; `takeoff_airport_icao`; `takeoff_runway`; `takeoff_runway_source`; with a SimBrief plan also `planned_takeoff_runway`; `planned_takeoff_runway_used`; `planned_takeoff_flaps`; `planned_v1_kt`; `planned_vr_kt`; `planned_v2_kt`; `rotation_vs_planned_vr_kt` | Attitude at liftoff, takeoff roll time/distance, rotation speed and rate, weights, fuel, flap lever and wind along/across the runway (headwind negative = tailwind; crosswind positive = from the right), and how they compare with the plan. Weights and fuel are at brake release (rule 3.5). `takeoff_airport_icao` / `takeoff_runway`: the airport and runway used, from `database/runways.csv` (`takeoff_runway_source` `runway_database`), else the planned runway (`planned`), else `null`. |
| `INITIAL_CLIMB` | `pitch_deg` | Pitch climbing through 1,500 ft above the runway. |
| `TOC` | `climb_duration_s`; `climb_altitude_gain_ft`; `climb_average_vertical_speed_fpm`; `climb_average_fuel_flow_kg_h`; `climb_fuel_used_kg`; with a SimBrief plan `planned_cruise_altitude_ft` | Performance of the whole climb to the cruise level, including any intermediate (ATC) level-offs. |
| `CRUISE` | `{}` | The event name and main columns already provide the useful information. (Formerly `CRUSING`.) |
| `TOD` | `cruise_duration_s`; `cruise_distance_nm`; `cruise_average_ground_speed_kt`; `cruise_average_fuel_flow_kg_h`; `cruise_fuel_used_kg` | Summary of the preceding confirmed cruise segment, ending at descent onset. |
| `DESCENT` | `descent_segment`; after a level-off also `level_off_altitude_ft`; `level_off_duration_s` | Which descent segment of the leg (1 starts with `TOD`) and the level-off it resumed from. |
| `FINAL_APPROACH` | `descent_duration_s`; `descent_average_vertical_speed_fpm`; `descent_fuel_used_kg` | Summary from the start of the current descent segment to final-approach onset (below 2,000 ft above the runway). This is not the entire descent-to-touchdown total. |
| `UNSTABLE_APPROACH` | `gate_height_ft`; `reasons`; `sink_rate_fpm`; `speed_vs_threshold_kt`; `gear_down`; `flaps` | Which gate (1,000 or 500 ft above the runway) the approach failed, why (`not_in_landing_configuration`, `sink_rate_high`, `speed_high`, `speed_low`), the 5 s average sink rate, speed against the threshold speed (null after a go-around), and the configuration there. |
| `GO_AROUND` | `height_above_runway_ft`; `radio_altitude_ft`; `pitch_deg`; `trigger`; `go_around_number` | Height and attitude when the go-around began, what showed it (`toga_thrust`, `climb`, `gear_raised`, `approach_mode_off`), and its count within the flight. |
| `TOUCHDOWN` | `touchdown_descent_rate_fpm`; `touchdown_rate_source`; `touchdown_vertical_speed_fpm`; `runway_slope_pct`; `touchdown_peak_g`; `pitch_deg`; `bank_deg`; `bounce_count`; `landing_weight_kg`; `landing_flaps`; `landing_fuel_kg`; `stable_at_1000ft`; `stable_at_500ft`; `headwind_kt`; `crosswind_kt`; `landing_airport_icao`; `landing_runway`; `landing_runway_source`; with a SimBrief plan also `planned_landing_runway`; `planned_landing_runway_used`; `planned_landing_flaps`; `planned_landing_fuel_kg`; `planned_vref_kt` (corrected to the landing weight); `threshold_speed_kt`; `threshold_speed_vs_vref_kt` | How the landing was, and how it compares with the plan. `touchdown_descent_rate_fpm` is the speed into the runway surface (`touchdown_rate_source`: `sim_touchdown_velocity`, else `radio_altimeter`, else `vertical_speed`); `touchdown_vertical_speed_fpm` the signed vertical speed as the wheels touched (what most landing-rate tools show); `runway_slope_pct` the touchdown-zone slope, uphill positive. `landing_airport_icao` / `landing_runway`: the airport and runway landed on, from `database/runways.csv` (`landing_runway_source` `runway_database`), else the planned runway (`planned`), else `null`. |
| `HARD_LANDING` | `touchdown_descent_rate_fpm`; `threshold_exceedance_fpm`; `touchdown_peak_g`; `criterion`; `limits` | Contact rate, how far it exceeded the descent-rate limit (null when only g exceeded), peak g, which criterion, and which limits applied: normal (540 ft/min / 2.6 g) or overweight landing (360 ft/min / 1.7 g). This does not establish structural damage. |
| `OVERWEIGHT_TAKEOFF` | `takeoff_weight_kg`; `max_takeoff_weight_kg`; `takeoff_weight_limit`; `zero_fuel_weight_kg`; `max_zero_fuel_weight_kg`; `exceeded` | Which limit was exceeded and by how much; `takeoff_weight_limit` is `structural` or the planned runway's performance limit. |
| `TAKEOFF_FUEL_BELOW_MINIMUM` | `takeoff_fuel_kg`; `minimum_takeoff_fuel_kg`; `shortfall_kg` | Fuel at brake release against the plan's minimum takeoff fuel. |
| `OVERWEIGHT_LANDING` | `landing_weight_kg`; `max_landing_weight_kg`; `excess_kg` | Landing weight against the maximum landing weight. |
| `LANDING_BELOW_FINAL_RESERVE` | `landing_fuel_kg`; `final_reserve_fuel_kg`; `shortfall_kg` | Fuel at touchdown against the plan's final reserve. |
| `DIVERSION` | `planned_destination`; `planned_landing_runway`; `landed_at`; `landed_at_icao`; `landed_at_name`; `landed_at_runway`; `identified_by`; `distance_from_destination_nm` | Where the aircraft landed instead of the planned destination: the airport (code and name) and runway. `landed_at`: `alternate`, `departure_airport` or `other_airport`. `identified_by`: `runway_database` (the runway landed on), `airport_database` (nearest airport within 5 nm, runway unknown) or `flight_plan` (the plan's alternate / origin coordinates); values that can't be told are `null`. |
| `REVERSERS_DEPLOYED` | `{}` | The event name and main columns already provide the useful information. |
| `REVERSERS_STOWED` | `reverse_duration_s` | Elapsed time from observed reverser deployment until all applicable reversers stow; not a claim about braking effectiveness. |
| `TAXI_IN_STARTED` | `landing_roll_duration_s`; `landing_roll_distance_m`; `time_to_taxi_speed_s`; `distance_to_taxi_speed_m`; `landing_roll_end` | Time and ground-track distance from first touchdown to the end of the landing roll (`runway_vacated`, or `taxi_speed` when the runway exit can't be seen), and from touchdown to taxi speed (30 kt) - the deceleration. |
| `TAXI_IN_ENDED` | `taxi_in_duration_s`; `taxi_in_distance_nm`; `intermediate_stops`; `confirmed_by` | Time and distance for the arrival taxi segment; brake-set stops it moved on from; `engine_shutdown` or `end_of_recording`. |
| `PARKED_AT_GATE` | `{}` | The event name and main columns already provide the useful information. |
| `FLIGHT_COMPLETED` | `airborne_duration_s`; `airborne_distance_nm`; `block_time_s`; `block_fuel_kg`; `trip_fuel_kg`; `flight_fuel_used_kg`; `go_around_count`; `landing_count`; with a SimBrief plan `planned_trip_fuel_kg`; `trip_fuel_vs_plan_kg` | Observed flight summary. Block = off-blocks to on-blocks; trip fuel = takeoff roll to the last touchdown, compared with the plan. |
| `SESSION_ENDED` | `recording_duration_s` | Actual elapsed recording duration; distinct from airborne flight time. |
| `APU_START` | `{}` | The event name and main columns already provide the useful information. |
| `APU_SHUTDOWN` | `apu_observed_running_duration_s` | Duration of the observed running episode. If already running at startup, count from the initial snapshot; do not imply its full operating time is known. |
| `APU_BLEED_ON` | `{}` | The event name and main columns already provide the useful information. |
| `APU_BLEED_OFF` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_1_START` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_1_SHUTDOWN` | `engine_observed_running_duration_s`; `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running` | Observed running episode for this engine (initial-running engines count from their first confirmed snapshot); on the ground `cause` is `crew_shutdown` or `undetermined` (see `ENGINE_n_FAILURE`). |
| `ENGINE_2_START` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_2_SHUTDOWN` | `engine_observed_running_duration_s`; `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running` | Observed running episode for this engine (initial-running engines count from their first confirmed snapshot); on the ground `cause` is `crew_shutdown` or `undetermined` (see `ENGINE_n_FAILURE`). |
| `ENGINE_3_START` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_3_SHUTDOWN` | `engine_observed_running_duration_s`; `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running` | Observed running episode for this engine (initial-running engines count from their first confirmed snapshot); on the ground `cause` is `crew_shutdown` or `undetermined` (see `ENGINE_n_FAILURE`). |
| `ENGINE_4_START` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_4_SHUTDOWN` | `engine_observed_running_duration_s`; `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running` | Observed running episode for this engine (initial-running engines count from their first confirmed snapshot); on the ground `cause` is `crew_shutdown` or `undetermined` (see `ENGINE_n_FAILURE`). |
| `PARKING_BRAKE_RELEASED` | `{}` | The event name and main columns already provide the useful information. |
| `PARKING_BRAKE_SET` | `{}` | The event name and main columns already provide the useful information. |
| `GEAR_UP` | `{}` | The event name and main columns already provide the useful information. |
| `GEAR_DOWN` | `{}` | The event name and main columns already provide the useful information. |
| `FLAPS_0` | `{}` | The event name and main columns already provide the useful information. |
| `FLAPS_1` | `{}` | The event name and main columns already provide the useful information. |
| `FLAPS_2` | `{}` | The event name and main columns already provide the useful information. |
| `FLAPS_3` | `{}` | The event name and main columns already provide the useful information. |
| `FLAPS_FULL` | `{}` | The event name and main columns already provide the useful information. |
| `SPOILERS_ARMED` | `{}` | The event name and main columns already provide the useful information. |
| `SPOILERS_DISARMED` | `{}` | The event name and main columns already provide the useful information. |
| `SPOILERS_DEPLOYED` | `type` | `speedbrake` (airborne) or `ground_spoilers` (on the ground). |
| `SPOILERS_RETRACTED` | `{}` | The event name and main columns already provide the useful information. |
| `AP1_ENGAGED` | `{}` | The event name and main columns already provide the useful information. |
| `AP1_DISENGAGED` | `{}` | The event name and main columns already provide the useful information. |
| `AP2_ENGAGED` | `{}` | The event name and main columns already provide the useful information. |
| `AP2_DISENGAGED` | `{}` | The event name and main columns already provide the useful information. |
| `AUTOTHRUST_ENGAGED` | `status` (on the ground only) | `armed`: thrust levers in FLX/TOGA for takeoff; A/THR becomes active in flight. `{}` when engaged in flight. |
| `AUTOTHRUST_DISENGAGED` | `{}` | The event name and main columns already provide the useful information. |
| `SIM_PAUSED` | `{}` | The event name and main columns already provide the useful information. |
| `SIM_RESUMED` | `pause_duration_s` | Actual elapsed time of the matched pause episode. |
| `SIM_CONNECTION_LOST` | `{}` | The event name and main columns already provide the useful information. |
| `SIM_CONNECTION_RESTORED` | `connection_outage_duration_s` | Actual elapsed time of the matched connection outage. |
| `REJECTED_TAKEOFF` | `peak_ground_speed_kt`; `rejected_roll_duration_s`; `rejected_roll_distance_m` | Timed at the thrust reduction, so the main columns show the speed at the decision. Peak speed and elapsed time/distance from takeoff-roll onset to rejection confirmation (below 30 kt). |
| `GLIDESLOPE_CAPTURED` | `{}` | The event name and main columns already provide the useful information. |
| `LANDING_GEAR_DAMAGED` | `{}` | The event name and main columns already provide the useful information. |
| `OVERSPEED_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `STALL_WARNING_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `EXCESSIVE_BANK_STARTED` | `bank_deg` | Signed bank angle at onset (right wing down positive); not a later peak that has not yet occurred. |
| `EXCESSIVE_BANK_ENDED` | `excessive_bank_duration_s`; `peak_bank_deg` | How long the episode lasted and the largest bank magnitude reached in it. |
| `OVERSPEED_ENDED` | `overspeed_duration_s` | Duration of the matched overspeed episode. |
| `STALL_WARNING_ENDED` | `stall_warning_duration_s` | Duration of the matched stall-warning episode. |
| `LOC_CAPTURED` | `{}` | The event name and main columns already provide the useful information. |
| `APPROACH_MODE_ACTIVE` | `{}` | The event name and main columns already provide the useful information. |
| `ENGINE_n_FAILURE` | `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running`; `engine_observed_running_duration_s` | Stop in the air - or on the ground with hard evidence (rule 3.4) - explained by `fire`, `simulated_failure`, `fuel_exhaustion` or `flameout` (fuel control still on). `fuel_control`: `on` / `cut_off` / `unknown`; `fuel_control_signal` / `fire_signal`: the column that answered, or `none`. |
| `ENGINE_n_SHUTDOWN_IN_FLIGHT` | `cause`; `fuel_control`; `fuel_control_signal`; `fire_signal`; `fuel_on_board_kg`; `other_engines_running`; `engine_observed_running_duration_s` | In-flight stop with the fuel control off (`crew_shutdown`) or no trusted signal (`undetermined`). |
| `ENGINE_n_RELIGHT` | `seconds_since_engine_stopped` | Engine started while airborne; null if its stop wasn't recorded. |
| `GPWS_WARNING` | `{}` | The event name and main columns already provide the useful information. |
| `TCAS_TA` / `TCAS_RA` | — | Not emitted: MSFS 2020 exposes no TCAS state. Listed as unsupported in the processing report. |
| `SIM_RATE_CHANGED` | `sim_rate`; `previous_sim_rate` | The new and previous simulation rate. |
| `SLEW_MODE_STARTED` | `{}` | The event name and main columns already provide the useful information. |
| `SLEW_MODE_ENDED` | `slew_duration_s` | Actual elapsed time of the matched slew episode. |

### Calculation definitions

| Insight | Definition |
| --- | --- |
| Climb segment at TOC | First segment: LIFTOFF to the start of the level-off that is later confirmed as the cruise level (TOD follows it, or it lasts 5 minutes before the next climb). Intermediate level-offs shorter than that are part of the climb. Step climbs after the cruise level don't start a new segment. Exclude the TOC confirmation wait. |
| Average climb vertical speed | Time-weighted signed vertical speed over the defined climb segment. Altitude gain uses MSL altitude at its endpoints. |
| Cruise summary at TOD | Start at the beginning of the stable level window that later confirms CRUISE (or the TOC level-off when no CRUISE was confirmed); end at TOD onset. Thus the cruise confirmation delay does not remove the first two minutes from the summary. Require both boundaries. |
| Descent summary | Start at the current TOD onset, or the sustained descent onset if no preceding cruise was observed; end at FINAL_APPROACH onset. |
| Average fuel flow | Sum validated mass fuel flow from all installed engines, then calculate the time-weighted average. Use kg/h. A simple average of rows is incorrect because sampling changes from 1 Hz to 20 Hz. |
| Fuel used | The drop in fuel on board (`FUEL TOTAL QUANTITY WEIGHT`) over the interval, corrected for fuel loaded or removed inside it (`REFUELING` / `DEFUELING`, instant or progressive) - as airlines measure trip and block fuel. Only if the log has no fuel quantity is the running engines' fuel flow integrated instead. The processing report records the method and lists each transfer. Fuel on board includes any APU burn. |
| Height above runway | MSL altitude minus the runway elevation from the log: the median altitude on the ground within 5 s of liftoff (departure) or touchdown (landing). Approach, final-approach, go-around, stabilised-approach and initial-climb heights use it; radio altitude only where no runway is in the log. |
| Flight fuel used | From the first observed engine start in the flight to FLIGHT_COMPLETED. If engines were already running at recording startup, the full interval is unavailable: return null rather than label partial fuel as complete-flight consumption. |
| Flight durations | Use continuous simulator elapsed time for aircraft operations, excluding pauses; simulator clock jumps invalidate affected totals unless an independent reliable elapsed-time source exists. Pause, outage, slew and recording durations use actual monotonic elapsed time. |
| Distance | Integrate valid successive positions over the named interval. Exclude pause/slew/teleport movement; a gap or unknown boundary makes a complete interval total unavailable. Ground-track distance is not a certified runway-performance measurement. |
| Data completeness | Compute averages and integrals only over a sufficiently sampled, continuous interval under the declared sampling schedule. Do not bridge an unexplained gap, assume missing engine flow is zero, or report a partial interval as a full one. Report gaps and measurement methods separately. |
| Initial-running systems | Observed running duration starts at the initial running snapshot when the actual start was not recorded. Preserve the word observed in the key and display label. |
| Landing rate | Positive downward magnitude at contact, from a verified matched touchdown measurement or a valid close pre-contact estimate. Keep its method in the processing report. Never use post-contact zero vertical speed. |
| Event-time context | Attitude and instantaneous measurements refer to event onset; segment summaries end at the stated boundary. Future peak bank, bounce count or stopping distance cannot be known at first touchdown and are not included there. |

### Example: top of climb

The following illustrative values summarize a 15-minute climb. Total engine fuel flow averaged 2,400 kg/h, giving 600 kg consumed over that simulation-time interval:

```json
{
  "climb_duration_s": 900,
  "climb_altitude_gain_ft": 30000,
  "climb_average_vertical_speed_fpm": 2000,
  "climb_average_fuel_flow_kg_h": 2400,
  "climb_fuel_used_kg": 600
}
```

### Example: liftoff

IAS, ground speed, position and altitude already appear in the main row. The useful extra information is:

```json
{
  "pitch_deg": 8.4,
  "bank_deg": 0.6,
  "takeoff_roll_duration_s": 34.2,
  "takeoff_roll_distance_m": 1250
}
```

### Example: aircraft ready

The event itself communicates the preparation milestone. It needs no additional payload:

```json
{}
```
