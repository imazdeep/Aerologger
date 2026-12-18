# Flight summary — the one row per flight posted to Supabase

**Status:** built - `scripts/flight_summary.py`; table `public.flight_summary` in the Supabase project
**Aerologger** (`fhbcyfbmryuwklivolhl`, EU Central). Uploads need the project's secret key in
`supabase_settings.json` (not in git).

## Principles

- **One row per flight, nothing else online.** Raw logs, processed telemetry, events and the
  flight plan stay on this PC. A summary row is about 2 KB; one upsert per flight keeps Supabase
  free-tier storage, compute and request limits untouched in practice.
- **Actual data only — but an actual for every planned value.** Nothing planned is copied
  (estimated weights, planned fuel, scheduled times, V-speeds…): it already lives in the SimBrief
  plan each row links to. The one exception is the two planned runways (columns 93 and 95), kept
  next to the runways actually used. Instead, every time, weight and fuel figure in the plan has an actual
  counterpart measured the same way, so the two can be compared side by side
  (see [Plan ↔ actual coverage](#plan--actual-coverage)).
- **Times are records, not judgements.** Actual off-block / takeoff / landing / on-block times are
  stored as they happened. There are no "late", "early" or delay fields.
- **Unknown is `null`, never zero.** For example a `NAV0000` flight (no matching SimBrief plan) has
  no plan links and no planned runways; its airports and runways come from the runway database.
- **Same row, two places.** The logger writes the row to
  `<flight>\analysis\<key>_analysis.csv` (same columns, same order as below) and upserts it to
  Supabase. Re-uploading the same flight replaces the row (keyed on `flight_uuid`), so it is
  safe to re-process.

## Definitions

| Term | Meaning (matches SimBrief's OUT / OFF / ON / IN) |
| --- | --- |
| Off-blocks (OUT) | First movement from the stand: `PUSHBACK_STARTED`, or `TAXI_OUT_STARTED` if there was no pushback. |
| Brake release | Takeoff-roll onset (`TAKEOFF_ROLL_STARTED`): takeoff thrust set and rolling. SimBrief's takeoff weight and takeoff fuel are at this point. |
| Takeoff (OFF) | `LIFTOFF` (wheels off) of the flight's first takeoff. |
| Landing (ON) | `TOUCHDOWN` (first contact) of the flight's last landing. |
| On-blocks (IN) | Stopped at the stand: `TAXI_IN_ENDED` (the brake-set stop where the engines were then shut down; a stop the aircraft moved on from doesn't count), else `PARKED_AT_GATE`. |
| Airborne | Liftoff → touchdown, summed over all legs (touch-and-goes). |
| Cruise | Top of climb (`TOC`) → top of descent (`TOD`). |
| Height above runway | MSL altitude minus the runway elevation measured from the log (see the event rules). |
| Sim time | The simulator's Zulu (UTC) time, as in the events' `sim_timestamp_utc`. Flight times use sim time; recording times use the PC clock. |
| Fuel | Fuel on board (`FUEL TOTAL QUANTITY WEIGHT`), kg. Fuel used = drop in fuel on board, corrected for fuel loaded or removed in the interval (instant or progressive refuelling - see the `REFUELING`/`DEFUELING` events); includes APU burn. |
| Averages | Time-weighted over simulator time (never a plain average of rows - the sampling rate varies 1-20 Hz). |
| Sources | `snapshot` = `<key>_snapshot.json`; `events` = `<key>_events.csv` (event and its `details`); `raw` = `<key>_flightlog.csv`, read by the summary builder. |

---

## 1. Identity and links

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 1 | `flight_uuid` | `uuid` | — | `6b1cb968-0630-4cee-a833-2fb9ebea59ab` | snapshot `flight_uuid`. **Primary key.** |
| 2 | `flight_key` | `text` | — | `BAW9738_281020261720z` | Flight folder name. Unique. |
| 3 | `flight_number` | `text` | — | `BAW9738` | snapshot `flight_id` (SimBrief callsign, or `NAV0000`). |
| 4 | `flight_date_utc` | `date` | — | `2026-10-27` | Sim date at off-blocks (recording start date if there was no off-blocks). |
| 5 | `simbrief_plan_xml_url` | `text` | — | `https://www.simbrief.com/ofp/flightplans/xml/KLASKVGT_XML_1793216600.xml` | snapshot `simbrief.xml_file` — this plan's own XML (not the API fetch link, which always returns the latest plan). `null` for `NAV0000`. |
| 6 | `simbrief_plan_pdf_url` | `text` | — | `https://www.simbrief.com/ofp/flightplans/KLASKVGT_PDF_1793216600.pdf` | snapshot `simbrief.pdf_file` — this plan's PDF briefing. `null` for `NAV0000`. |

## 2. Aircraft

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 7 | `aircraft_title` | `text` | — | `Fenix A320 - British Airways 'Oneworld' G-EUYR (2024)` | snapshot `aircraft.title` (MSFS livery title). |
| 8 | `aircraft_type` | `text` | — | `A320` | From snapshot `aircraft.model` (`…AC_MODEL_A320…` → `A320`). |
| 9 | `aircraft_registration` | `text` | — | `G-EUYR` | snapshot `aircraft.registration` (MSFS ATC ID — the livery actually flown, which can differ from the plan's registration). |

## 3. Route (where the aircraft actually went)

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 10 | `departure_icao` | `text` | — | `KLAS` | The plan's origin — the logger only keeps a plan whose departure airport the aircraft was at (≤ 10 nm). Without a plan (`NAV0000`): `LIFTOFF.takeoff_airport_icao`, the airport of the runway used (runway database); `null` if it can't be told. |
| 11 | `arrival_icao` | `text` | — | `KVGT` | Airport actually landed at: `TOUCHDOWN.landing_airport_icao` of the last landing — the airport of the runway landed on (runway database), also after a diversion; else the plan's destination (or the `DIVERSION` event's `landed_at_icao`); `null` = unknown airport. |
| 12 | `diverted` | `boolean` | — | `false` | `true` when a `DIVERSION` event exists; `null` without a plan. |
| 13 | `takeoff_latitude` | `double precision` | deg | `36.076426` | `LIFTOFF` position. |
| 14 | `takeoff_longitude` | `double precision` | deg | `-115.127030` | `LIFTOFF` position. |
| 15 | `landing_latitude` | `double precision` | deg | `36.209081` | `TOUCHDOWN` position. |
| 16 | `landing_longitude` | `double precision` | deg | `-115.192342` | `TOUCHDOWN` position. |
| 17 | `airborne_distance_nm` | `real` | nm | `164.3` | `FLIGHT_COMPLETED.airborne_distance_nm` — ground distance flown, liftoff → touchdown. |
| 18 | `air_distance_nm` | `real` | nm | `167.9` | Distance through the air: TAS integrated over the airborne time (raw). |
| 19 | `average_wind_component_kt` | `integer` | kt | `-5` | Time-weighted (ground speed − TAS) while airborne (raw). Positive = tailwind, negative = headwind. |

## 4. Times (actual, sim UTC)

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 20 | `off_block_utc` | `timestamptz` | — | `2026-10-27T19:53:37Z` | OUT: off-blocks event time. |
| 21 | `takeoff_utc` | `timestamptz` | — | `2026-10-27T19:59:45Z` | OFF: `LIFTOFF` time. |
| 22 | `landing_utc` | `timestamptz` | — | `2026-10-27T20:35:22Z` | ON: `TOUCHDOWN` time. |
| 23 | `on_block_utc` | `timestamptz` | — | `2026-10-27T20:41:48Z` | IN: on-blocks event time. |
| 24 | `block_time_s` | `integer` | s | `2891` | OUT → IN (`FLIGHT_COMPLETED.block_time_s`, pauses excluded). |
| 25 | `airborne_time_s` | `integer` | s | `2138` | OFF → ON, all legs (`FLIGHT_COMPLETED.airborne_duration_s`). |
| 26 | `taxi_out_time_s` | `integer` | s | `368` | OUT → OFF (airline definition: includes pushback and the takeoff roll). |
| 27 | `taxi_in_time_s` | `integer` | s | `386` | ON → IN (includes the landing roll). |

## 5. Weights (actual)

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 28 | `empty_weight_kg` | `integer` | kg | `42700` | snapshot `weight_and_fuel_kg.empty_weight` (MSFS `EMPTY WEIGHT` — the aircraft model's empty weight, which may not include crew/catering the way SimBrief's OEW does). |
| 29 | `payload_kg` | `integer` | kg | `2338` | `zero_fuel_weight_kg − empty_weight_kg`. |
| 30 | `zero_fuel_weight_kg` | `integer` | kg | `45038` | Gross weight − fuel on board at brake release (raw). |
| 31 | `ramp_weight_kg` | `integer` | kg | `50030` | Gross weight at off-blocks (raw). |
| 32 | `takeoff_weight_kg` | `integer` | kg | `49962` | Gross weight at brake release (raw) — SimBrief's TOW point. (`LIFTOFF.takeoff_weight_kg` is at wheels-off, about 50 kg less.) |
| 33 | `landing_weight_kg` | `integer` | kg | `48329` | `TOUCHDOWN.landing_weight_kg`. |

## 6. Fuel (actual)

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 34 | `off_block_fuel_kg` | `integer` | kg | `4992` | Fuel on board at off-blocks (raw) — SimBrief's ramp/block fuel point. |
| 35 | `taxi_out_fuel_kg` | `integer` | kg | `68` | `off_block_fuel_kg − takeoff_fuel_kg` (taxi and pushback, APU included). |
| 36 | `takeoff_fuel_kg` | `integer` | kg | `4924` | Fuel on board at brake release (raw), for the roll that led to the liftoff. |
| 37 | `trip_fuel_kg` | `integer` | kg | `1633` | Brake release → last touchdown (`FLIGHT_COMPLETED.trip_fuel_kg`). |
| 38 | `landing_fuel_kg` | `integer` | kg | `3291` | `TOUCHDOWN.landing_fuel_kg`. |
| 39 | `taxi_in_fuel_kg` | `integer` | kg | `101` | `landing_fuel_kg − on_block_fuel_kg`. |
| 40 | `on_block_fuel_kg` | `integer` | kg | `3190` | Fuel on board at on-blocks (raw). |
| 41 | `block_fuel_kg` | `integer` | kg | `1802` | OUT → IN (`FLIGHT_COMPLETED.block_fuel_kg`). |
| 42 | `average_fuel_flow_kg_h` | `integer` | kg/h | `2750` | `trip_fuel_kg ÷ airborne_time_s × 3600` — SimBrief's average fuel flow. |
| 43 | `fuel_loaded_before_off_block_kg` | `integer` | kg | `2003` | Net fuel loaded (+) or removed (−) at the stand during the recording, before off-blocks — the `REFUELING` / `DEFUELING` events (instant or progressive). `0` if none. |
| 44 | `fuel_loaded_after_off_block_kg` | `integer` | kg | `0` | Net fuel loaded or removed between off-blocks and on-blocks (normally `0`; non-zero = e.g. an instant refuel in flight). |

## 7. Climb and cruise

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 45 | `cruise_pressure_altitude_ft` | `integer` | ft | `12923` | Pressure altitude at `TOC` (raw `pressure_altitude_ft`) — comparable to the plan's cruise level. `null` if no cruise level was reached. |
| 46 | `max_pressure_altitude_ft` | `integer` | ft | `12943` | Highest pressure altitude of the flight (raw) — shows step climbs. |
| 47 | `climb_time_s` | `integer` | s | `206` | `TOC.climb_duration_s` (liftoff → top of climb). |
| 48 | `cruise_time_s` | `integer` | s | `522` | `TOD.cruise_duration_s`. |
| 49 | `cruise_average_tas_kt` | `integer` | kt | `358` | Time-weighted TAS, TOC → TOD (raw). |
| 50 | `cruise_average_mach` | `real` | — | `0.557` | Time-weighted Mach, TOC → TOD (raw). |
| 51 | `cruise_average_ground_speed_kt` | `integer` | kt | `347` | `TOD.cruise_average_ground_speed_kt`. |
| 52 | `cruise_isa_deviation_c` | `real` | °C | `10.9` | Time-weighted (static air temperature − ISA temperature at the pressure altitude), TOC → TOD (raw). |

## 8. Takeoff

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 53 | `takeoff_heading_true_deg` | `integer` | ° true | `270` | Heading held on the takeoff roll (runway direction; raw). |
| 54 | `takeoff_oat_c` | `real` | °C | `22.0` | Outside air temperature at liftoff (raw). |
| 55 | `takeoff_headwind_kt` | `integer` | kt | `-9` | `LIFTOFF.headwind_kt` (negative = tailwind). |
| 56 | `takeoff_crosswind_kt` | `integer` | kt | `-3` | `LIFTOFF.crosswind_kt` (positive = from the right). |
| 57 | `takeoff_flaps` | `text` | — | `1` | `LIFTOFF.takeoff_flaps` (flap lever: `1`, `2`, `3`, `FULL`). |
| 58 | `takeoff_n1_pct` | `real` | % | `80.5` | Median N1 on the takeoff roll, after the thrust has set (raw) — shows FLEX vs TOGA. |
| 59 | `rotation_ias_kt` | `integer` | kt | `137` | `LIFTOFF.rotation_ias_kt` — actual VR. |
| 60 | `rotation_rate_deg_s` | `real` | °/s | `1.9` | `LIFTOFF.rotation_rate_deg_s`. |
| 61 | `liftoff_ias_kt` | `integer` | kt | `143` | `LIFTOFF` IAS. |
| 62 | `liftoff_pitch_deg` | `real` | ° | `8.3` | `LIFTOFF.pitch_deg` (nose up positive). |
| 63 | `speed_at_35ft_kt` | `integer` | kt | `150` | IAS climbing through 35 ft above the runway (raw) — actual V2 point. |
| 64 | `takeoff_roll_distance_m` | `integer` | m | `1551` | `LIFTOFF.takeoff_roll_distance_m` (brake release → liftoff). |

## 9. Approach

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 65 | `go_around_count` | `smallint` | — | `1` | `FLIGHT_COMPLETED.go_around_count`. |
| 66 | `stable_at_1000ft` | `boolean` | — | `true` | `TOUCHDOWN.stable_at_1000ft` (final approach; `null` if the gate wasn't observed). |
| 67 | `stable_at_500ft` | `boolean` | — | `true` | `TOUCHDOWN.stable_at_500ft`. |
| 68 | `speed_at_1000ft_kt` | `integer` | kt | `130` | IAS descending through 1,000 ft above the runway on the final approach (raw) — actual approach speed (VAPP point). |
| 69 | `threshold_speed_kt` | `integer` | kt | `130` | IAS descending through 50 ft above the runway (raw) — the VREF point. |

## 10. Landing

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 70 | `landing_heading_true_deg` | `integer` | ° true | `131` | Heading held on the landing roll (runway direction; raw). |
| 71 | `landing_oat_c` | `real` | °C | `23.0` | Outside air temperature at touchdown (raw). |
| 72 | `landing_headwind_kt` | `integer` | kt | `13` | `TOUCHDOWN.headwind_kt`. |
| 73 | `landing_crosswind_kt` | `integer` | kt | `-2` | `TOUCHDOWN.crosswind_kt`. |
| 74 | `landing_flaps` | `text` | — | `FULL` | `TOUCHDOWN.landing_flaps`. |
| 75 | `touchdown_rate_fpm` | `integer` | ft/min | `463` | `TOUCHDOWN.touchdown_descent_rate_fpm`: the speed the aircraft met the runway at, perpendicular to its surface (sim touchdown velocity), so the runway's slope counts. Landing-rate tools such as vAMSYS Pegasus show the vertical speed instead (`TOUCHDOWN.touchdown_vertical_speed_fpm` in the events). |
| 76 | `touchdown_peak_g` | `real` | g | `2.16` | `TOUCHDOWN.touchdown_peak_g`. |
| 77 | `touchdown_ias_kt` | `integer` | kt | `123` | `TOUCHDOWN` IAS. |
| 78 | `touchdown_pitch_deg` | `real` | ° | `3.2` | `TOUCHDOWN.pitch_deg`. |
| 79 | `touchdown_bank_deg` | `real` | ° | `-1.4` | `TOUCHDOWN.bank_deg` (right wing down positive). |
| 80 | `bounce_count` | `smallint` | — | `0` | `TOUCHDOWN.bounce_count`. |
| 81 | `hard_landing` | `boolean` | — | `false` | `true` when a `HARD_LANDING` event exists. |
| 82 | `reverse_thrust_s` | `real` | s | `24.4` | `REVERSERS_STOWED.reverse_duration_s` on the landing roll; `0` if reversers weren't used. |
| 83 | `landing_distance_m` | `integer` | m | `946` | Ground distance from 50 ft above the runway to 30 kt (raw) — the comparable part of SimBrief's landing distance (which runs to a full stop). |
| 84 | `distance_to_taxi_speed_m` | `integer` | m | `591` | Touchdown → 30 kt (`TAXI_IN_STARTED.distance_to_taxi_speed_m`). |
| 85 | `landing_count` | `smallint` | — | `1` | `FLIGHT_COMPLETED.landing_count` (touch-and-goes count). |

## 11. Exceptions

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 86 | `alerts` | `text[]` | — | `{GO_AROUND}` | Every alert event ID that occurred, once each, in time order: `GO_AROUND`, `REJECTED_TAKEOFF`, `UNSTABLE_APPROACH`, `HARD_LANDING`, `OVERWEIGHT_TAKEOFF`, `OVERWEIGHT_LANDING`, `TAKEOFF_FUEL_BELOW_MINIMUM`, `LANDING_BELOW_FINAL_RESERVE`, `DIVERSION`, `OVERSPEED_STARTED`, `STALL_WARNING_STARTED`, `EXCESSIVE_BANK_STARTED`, `GPWS_WARNING`, `LANDING_GEAR_DAMAGED`, `ENGINE_n_FAILURE`, `ENGINE_n_SHUTDOWN_IN_FLIGHT` (n = 1-4). Empty array = none. |

## 12. Recording and data quality

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 87 | `recording_started_utc` | `timestamptz` | — | `2026-10-27T19:48:50Z` | snapshot `session.recorder_started_at_utc` (PC clock). |
| 88 | `recording_ended_utc` | `timestamptz` | — | `2026-10-27T20:42:21Z` | snapshot `session.ended_at_utc` (PC clock). |
| 89 | `recording_end_reason` | `text` | — | `stopped` | snapshot `session.end_reason`: `stopped`, `sim_closed`, `connection_lost`. |
| 90 | `flight_completed` | `boolean` | — | `true` | A `FLIGHT_COMPLETED` event exists (parked, engines and beacon off). |
| 91 | `data_complete` | `boolean` | — | `true` | Events report `export_complete` and the consistency checks below pass. |
| 92 | `rule_version` | `text` | — | `3.6` | Events report `rule_version` — which detection rules produced the values. |

## 13. Runways (planned and actual)

Added with rule version 3.5, after the columns above (so in the table and the CSV they come last).

| # | Column | Type | Unit | Example | Source / rule |
| --- | --- | --- | --- | --- | --- |
| 93 | `planned_takeoff_runway` | `text` | — | `08L` | `LIFTOFF.planned_takeoff_runway` — the SimBrief plan's takeoff runway. `null` without a plan. |
| 94 | `takeoff_runway` | `text` | — | `08L` | `LIFTOFF.takeoff_runway` — the runway actually used: the one in `database/runways.csv` whose centreline the takeoff roll was on; if that can't be told, the planned runway (unless the roll heading rules it out); else `null`. |
| 95 | `planned_landing_runway` | `text` | — | `34` | `TOUCHDOWN.planned_landing_runway` — the plan's landing runway at the destination. `null` without a plan. |
| 96 | `landing_runway` | `text` | — | `34` | `TOUCHDOWN.landing_runway` of the last landing — the runway actually landed on, found the same way (at whichever airport, also after a diversion). |

| 97 | `uploaded_at` | `timestamptz` | — | `2026-10-28T20:43:10Z` | Set by Supabase on insert/update (`default now()`); not in the local CSV. |

---

## Consistency checks (run before upload)

The weight and fuel columns are measured at the same points, so they must balance. On the
27 Oct flight every one holds to the kilogram (its instant +2,003 kg refuel at the stand happened
before off-blocks, so it doesn't enter any of them). Checks marked "no refuel in flight" are
skipped when `fuel_loaded_after_off_block_kg` isn't 0. A check that fails by more than 5 kg sets
`data_complete = false` (the row is still uploaded).

| Check | 27 Oct flight |
| --- | --- |
| `zero_fuel_weight_kg + takeoff_fuel_kg = takeoff_weight_kg` | 45,038 + 4,924 = 49,962 ✓ |
| `ramp_weight_kg − taxi_out_fuel_kg = takeoff_weight_kg` | 50,030 − 68 = 49,962 ✓ |
| `takeoff_weight_kg − trip_fuel_kg = landing_weight_kg` (no refuel in flight) | 49,962 − 1,633 = 48,329 ✓ |
| `takeoff_fuel_kg − trip_fuel_kg = landing_fuel_kg` (no refuel in flight) | 4,924 − 1,633 = 3,291 ✓ |
| `off_block_fuel_kg − on_block_fuel_kg + fuel_loaded_after_off_block_kg = block_fuel_kg` | 4,992 − 3,190 + 0 = 1,802 ✓ |
| `taxi_out_time_s + airborne_time_s + taxi_in_time_s = block_time_s` (single leg) | 368 + 2,138 + 386 = 2,892 ≈ 2,891 ✓ (rounding) |

---

## Plan ↔ actual coverage

Every time, weight, fuel, route and takeoff/landing field in the SimBrief plan (XML/JSON names),
with the summary column that holds its actual value — or why there is none. The planned values
themselves stay in the plan (columns 5–6).

### Times

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `times/sched_out`, `est_out` | Off-blocks | 20 `off_block_utc` |
| `times/sched_off`, `est_off` | Takeoff | 21 `takeoff_utc` |
| `times/sched_on`, `est_on` | Landing | 22 `landing_utc` |
| `times/sched_in`, `est_in` | On-blocks | 23 `on_block_utc` |
| `times/sched_block`, `est_block` | Block time | 24 `block_time_s` |
| `times/sched_time_enroute`, `est_time_enroute` | Flight time | 25 `airborne_time_s` |
| `times/taxi_out` | Taxi-out time | 26 `taxi_out_time_s` |
| `times/taxi_in` | Taxi-in time | 27 `taxi_in_time_s` |
| `times/endurance`, `reserve_time`, `contfuel_time`, `etopsfuel_time`, `extrafuel_time` | Fuel endurance and reserve times | None — planning quantities (how long the fuel would last), not something flown. |
| `times/orig_timezone`, `dest_timezone` | Airport time zones | None — all times are UTC. |

### Weights

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `weights/oew` | Operating empty weight | 28 `empty_weight_kg` (MSFS model empty weight — see its note) |
| `weights/payload` | Payload | 29 `payload_kg` |
| `weights/est_zfw` | Zero-fuel weight | 30 `zero_fuel_weight_kg` |
| `weights/est_ramp` | Ramp weight | 31 `ramp_weight_kg` |
| `weights/est_tow` | Takeoff weight | 32 `takeoff_weight_kg` |
| `weights/est_ldw` | Landing weight | 33 `landing_weight_kg` |
| `weights/pax_count`, `bag_count`, `pax_weight`, `bag_weight`, `cargo`, `freight_added` | Load breakdown | None — MSFS reports total weight only, not passengers/bags/cargo; the total is in 29 `payload_kg`. |
| `weights/max_zfw`, `max_tow`, `max_tow_struct`, `max_ldw`, `tow_limit_code` | Limits | None — limits, not measurements. Exceedances appear in 86 `alerts` (`OVERWEIGHT_TAKEOFF`, `OVERWEIGHT_LANDING`). |

### Fuel

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `fuel/plan_ramp` | Ramp (block) fuel | 34 `off_block_fuel_kg` |
| `fuel/taxi` | Taxi fuel | 35 `taxi_out_fuel_kg` |
| `fuel/plan_takeoff`, `min_takeoff` | Takeoff fuel (planned / legal minimum) | 36 `takeoff_fuel_kg` (below the minimum → `TAKEOFF_FUEL_BELOW_MINIMUM` in 86 `alerts`) |
| `fuel/enroute_burn`, `general/total_burn` | Trip fuel | 37 `trip_fuel_kg` |
| `fuel/plan_landing` | Landing fuel | 38 `landing_fuel_kg` |
| *(no planned taxi-in fuel)* | — | 39 `taxi_in_fuel_kg`, 40 `on_block_fuel_kg` (recorded anyway) |
| *(block burn = ramp − landing + taxi-in)* | — | 41 `block_fuel_kg` |
| *(fuel loaded at the stand / in flight)* | — | 43 `fuel_loaded_before_off_block_kg`, 44 `fuel_loaded_after_off_block_kg` (recorded anyway) |
| `fuel/avg_fuel_flow` | Average fuel flow | 42 `average_fuel_flow_kg_h` |
| `fuel/reserve` | Final reserve | None — a reserve isn't burned; landing below it → `LANDING_BELOW_FINAL_RESERVE` in 86 `alerts`. |
| `fuel/contingency`, `alternate_burn`, `etops`, `extra`, `extra_required`, `extra_optional`, `fuel_extra` | Reserves and extra fuel | None — planning allowances; what was actually left is 38 `landing_fuel_kg`. |
| `fuel/max_tanks`, `aircraft/fuelfactor` | Tank capacity, performance factor | None — aircraft data, not measurements. |

### Route, cruise and weather en route

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `origin`, `destination` | Airports | 10 `departure_icao`, 11 `arrival_icao`, 12 `diverted` |
| `alternate` | Alternate airport | 11 `arrival_icao` when diverted there |
| `general/route_distance`, `gc_distance` | Ground distance | 17 `airborne_distance_nm` (great-circle distance can be computed from 13–16) |
| `general/air_distance` | Air distance | 18 `air_distance_nm` |
| `general/avg_wind_comp` | Average wind component | 19 `average_wind_component_kt` (same sign: + tailwind) |
| `general/initial_altitude` | Initial cruise level | 45 `cruise_pressure_altitude_ft` |
| `general/stepclimb_string` | Step climbs | 46 `max_pressure_altitude_ft` |
| `general/cruise_tas` | Cruise TAS | 49 `cruise_average_tas_kt` |
| `general/cruise_mach` | Cruise Mach | 50 `cruise_average_mach` |
| `general/avg_temp_dev` | Average ISA deviation | 52 `cruise_isa_deviation_c` |
| `general/avg_wind_dir`, `avg_wind_spd` | Average wind | Covered by 19 (the component is what affects the flight). |
| `general/route`, `sid_ident`, `star_ident` | Route string, SID, STAR | None — the track flown isn't uploaded (stays on this PC). |
| `general/costindex`, `climb_profile`, `descent_profile`, `cruise_profile`, `avg_tropopause` | FMS and planning settings | None — not recorded by the sim (the flown result is in 45–52). |

### Takeoff (`tlr/takeoff`)

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `conditions/planned_runway`, `runway/true_course` | Runway | 94 `takeoff_runway` (planned: 93), 53 `takeoff_heading_true_deg` |
| `conditions/temperature` | Temperature | 54 `takeoff_oat_c` |
| `conditions/wind_direction`, `wind_speed`, `runway/headwind_component`, `crosswind_component` | Wind | 55 `takeoff_headwind_kt`, 56 `takeoff_crosswind_kt` |
| `runway/flap_setting` | Flaps | 57 `takeoff_flaps` |
| `runway/thrust_setting`, `flex_temperature` | FLEX / TOGA | 58 `takeoff_n1_pct` |
| `runway/speeds_vr` | VR | 59 `rotation_ias_kt` |
| `runway/speeds_v2` | V2 | 63 `speed_at_35ft_kt` |
| `runway/speeds_v1` | V1 | None — a decision speed; nothing happens at V1 on a normal takeoff. |
| `runway/distance_continue`, `distance_decide`, `length_tora`, `length_toda` | Takeoff distances | 64 `takeoff_roll_distance_m` (runway remaining can't be measured without the runway's threshold position) |
| `conditions/altimeter`, `surface_condition`, `runway/bleed_setting`, `anti_ice_setting` | QNH, runway state, bleeds, anti-ice | None — not recorded by the logger. |
| `runway/max_weight`, `limit_code`, `distance_reject`, `distance_margin` | Performance limits | None — limits; an overweight takeoff is in 86 `alerts`. |

### Approach and landing (`tlr/landing`)

| SimBrief field | Planned meaning | Actual column |
| --- | --- | --- |
| `conditions/planned_runway`, `runway/true_course` | Runway | 96 `landing_runway` (planned: 95), 70 `landing_heading_true_deg` |
| `conditions/temperature` | Temperature | 71 `landing_oat_c` |
| `conditions/wind_*`, `runway/headwind_component`, `crosswind_component` | Wind | 72 `landing_headwind_kt`, 73 `landing_crosswind_kt` |
| `conditions/flap_setting` | Flaps | 74 `landing_flaps` |
| `distance_dry/speeds_vref` | VREF | 69 `threshold_speed_kt` (and 68 `speed_at_1000ft_kt` for the approach speed) |
| `distance_*/actual_distance` | Landing distance | 83 `landing_distance_m` (50 ft → 30 kt; SimBrief's runs to a full stop) |
| `distance_*/reverser_credit` | Reverse thrust assumed | 82 `reverse_thrust_s` |
| `distance_*/brake_setting` | Autobrake | None — the autobrake setting isn't recorded. |
| `distance_*/factored_distance`, `runway/length_lda`, `max_weight_*` | Required distance, runway length, limits | None — limits; an overweight landing is in 86 `alerts`. |

### Aircraft

| SimBrief field | Actual column |
| --- | --- |
| `aircraft/icaocode` | 8 `aircraft_type` |
| `aircraft/reg` | 9 `aircraft_registration` (as flown in MSFS) |
| `aircraft/name`, `engines`, `equip`, `max_passengers` | None — aircraft description; 7 `aircraft_title` identifies the model flown. |

---

## Not included (on purpose)

| Left out | Why |
| --- | --- |
| Any planned value | Already in the SimBrief plan linked by columns 5–6. |
| Late/early/delay flags | Times are kept as records only. |
| Telemetry, events, map track, flight-plan XML | Stay on this PC; served to the tablet over the local network. |

## Supabase table (draft)

```sql
create table public.flight_summary (
  -- 1. Identity and links
  flight_uuid                    uuid primary key,
  flight_key                     text not null unique,
  flight_number                  text not null,
  flight_date_utc                date not null,
  simbrief_plan_xml_url          text,
  simbrief_plan_pdf_url          text,
  -- 2. Aircraft
  aircraft_title                 text,
  aircraft_type                  text,
  aircraft_registration          text,
  -- 3. Route
  departure_icao                 text,
  arrival_icao                   text,
  diverted                       boolean,
  takeoff_latitude               double precision,
  takeoff_longitude              double precision,
  landing_latitude               double precision,
  landing_longitude              double precision,
  airborne_distance_nm           real,
  air_distance_nm                real,
  average_wind_component_kt      integer,
  -- 4. Times
  off_block_utc                  timestamptz,
  takeoff_utc                    timestamptz,
  landing_utc                    timestamptz,
  on_block_utc                   timestamptz,
  block_time_s                   integer,
  airborne_time_s                integer,
  taxi_out_time_s                integer,
  taxi_in_time_s                 integer,
  -- 5. Weights
  empty_weight_kg                integer,
  payload_kg                     integer,
  zero_fuel_weight_kg            integer,
  ramp_weight_kg                 integer,
  takeoff_weight_kg              integer,
  landing_weight_kg              integer,
  -- 6. Fuel
  off_block_fuel_kg              integer,
  taxi_out_fuel_kg               integer,
  takeoff_fuel_kg                integer,
  trip_fuel_kg                   integer,
  landing_fuel_kg                integer,
  taxi_in_fuel_kg                integer,
  on_block_fuel_kg               integer,
  block_fuel_kg                  integer,
  average_fuel_flow_kg_h         integer,
  fuel_loaded_before_off_block_kg integer,
  fuel_loaded_after_off_block_kg integer,
  -- 7. Climb and cruise
  cruise_pressure_altitude_ft    integer,
  max_pressure_altitude_ft       integer,
  climb_time_s                   integer,
  cruise_time_s                  integer,
  cruise_average_tas_kt          integer,
  cruise_average_mach            real,
  cruise_average_ground_speed_kt integer,
  cruise_isa_deviation_c         real,
  -- 8. Takeoff
  takeoff_heading_true_deg       integer,
  takeoff_oat_c                  real,
  takeoff_headwind_kt            integer,
  takeoff_crosswind_kt           integer,
  takeoff_flaps                  text,
  takeoff_n1_pct                 real,
  rotation_ias_kt                integer,
  rotation_rate_deg_s            real,
  liftoff_ias_kt                 integer,
  liftoff_pitch_deg              real,
  speed_at_35ft_kt               integer,
  takeoff_roll_distance_m        integer,
  -- 9. Approach
  go_around_count                smallint,
  stable_at_1000ft               boolean,
  stable_at_500ft                boolean,
  speed_at_1000ft_kt             integer,
  threshold_speed_kt             integer,
  -- 10. Landing
  landing_heading_true_deg       integer,
  landing_oat_c                  real,
  landing_headwind_kt            integer,
  landing_crosswind_kt           integer,
  landing_flaps                  text,
  touchdown_rate_fpm             integer,
  touchdown_peak_g               real,
  touchdown_ias_kt               integer,
  touchdown_pitch_deg            real,
  touchdown_bank_deg             real,
  bounce_count                   smallint,
  hard_landing                   boolean,
  reverse_thrust_s               real,
  landing_distance_m             integer,
  distance_to_taxi_speed_m       integer,
  landing_count                  smallint,
  -- 11. Exceptions
  alerts                         text[] not null default '{}',
  -- 12. Recording and data quality
  recording_started_utc          timestamptz,
  recording_ended_utc            timestamptz,
  recording_end_reason           text,
  flight_completed               boolean,
  data_complete                  boolean,
  rule_version                   text,
  uploaded_at                    timestamptz not null default now(),
  -- 13. Runways (added with rule version 3.5)
  planned_takeoff_runway         text,
  takeoff_runway                 text,
  planned_landing_runway         text,
  landing_runway                 text
);

-- Only this PC writes (service key kept in a local settings file, never in the code);
-- reads can be opened up later with a policy.
alter table public.flight_summary enable row level security;
```

The four runway columns were added to the code with rule version 3.5. On a table created before that,
run this once (SQL editor) - until then an upload answers "column not found" and the flight stays pending:

```sql
alter table public.flight_summary
  add column if not exists planned_takeoff_runway text,
  add column if not exists takeoff_runway         text,
  add column if not exists planned_landing_runway text,
  add column if not exists landing_runway         text;
```

## How it runs

- **Automatically** after every flight: the logger runs the telemetry processor, the event parser,
  then `flight_summary.py`, and notes the result in `logger_sessions.log`.
- **By hand:** `python scripts/flight_summary.py <flightlog.csv>` (build + upload), `--no-upload` (build
  only), `--retry` (upload every pending flight).
- **Offline or no key:** the CSV is still written and the flight is marked pending
  (`<key>_upload_pending.txt` with the reason); every later run uploads pending flights first.
- Flight times (columns 20–23) use sim time, matching the events; they equal real time when the sim
  runs on live time.
- Security: row-level security is on with no policies - nothing is readable or writable with the
  public (publishable) key; only the secret key (this PC) can write. Add a read policy later for
  any app that should read it.
