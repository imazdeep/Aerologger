# Event rules

**Rule version 3.7** — implemented by `scripts/parse_events.py` (`RULE_VERSION`). The parser reads the raw flight log (`flight_log_<start>.csv`) and its `flight_log_<start>.snapshot.json`, not the processed CSV, because the rules need values the processed CSV leaves out.

## Rule version 3.7 — aircraft profiles; no GPWS WARNING

The cockpit state comes from the loaded aircraft's **profile** (`profiles/*.json`, read by `scripts/aircraft_profiles.py`): Fenix A319/A320/A321, iniBuilds A350 (MSFS 2020), and generic for every other aircraft (standard SimVars). The variables per aircraft are in `docs/aircraft_variables.md`.

| Item | Rule | Why |
| --- | --- | --- |
| Shared cockpit columns | Every log has the same cockpit columns, whatever the aircraft: `ap1_engaged`, `ap2_engaged`, `athr_engaged`, `fd_on`, `loc_mode`, `loc_captured`, `appr_mode`, `gs_captured`, `apu_master`, `apu_start`, `apu_available`, `apu_bleed`, `eng_master_1..4`, `eng_fire_1..4`, `fire_test`, `parking_brake`, `flap_lever`, `spoilers_armed`, `autobrake_armed`, `master_warning`, `master_caution`, `gpws_warning`. The profile says which variable fills each one; one the aircraft doesn't provide is **blank** (unknown), never 0. The parser has no per-aircraft code: the sources in the report say `column <- variable (profile, verified date / unverified)`. | The parser had a Fenix branch and a generic branch, and the A350's standard SimVars (0 or nonsense) were read as real. A tenth aircraft would have meant a tenth branch. |
| Older logs | Read through the profile's `legacy` names (`ap1_indicator`, `fenix_parking_brake`, `flap_lever_detent`, `autopilot_master`, `brake_parking_position`...). A cockpit column the profile doesn't provide, and a standard SimVar it marks `not_driven`, is read as unknown even where an older log has a value. | The same flight gives the same events whether it was recorded before or after the profiles (tested on the three test flights: identical events, record IDs, processed telemetry and summary). |
| Which profile | The one the logger recorded in the snapshot (`aircraft_profile`), else matched from the `aircraft.cfg` path and title, else generic. Report: `aircraft.profile`, `profile_name`, `profile_version`, `profile_chosen`. | |
| `GPWS_WARNING` | Only from a profile's own GPWS warning variable (none known yet). The standard `GPWS WARNING` is no longer read: the SDK defines it as "GPWS installed", not a warning. | The A350 read 2 on a normal approach; on other aircraft it could switch on at power-up. |
| `not_driven` SimVars | A profile can mark standard SimVars its aircraft doesn't drive (`engine_fuel_flow`, `apu_pct_rpm`): the logger doesn't read them, the processed telemetry leaves them blank, the parser treats them as unknown. The 3.6 checks stay for aircraft without a profile. | The A350's processed telemetry showed engine fuel flow 0 kg/h. |
| Fire test | Where the profile has a fire-test variable (A350), engine fire lights are ignored while the test runs. | The test lights every fire light. |
| Engine stop details | `fuel_control_signal` names the shared column (`eng_master_1`, was `fenix_eng_master_1`). | Same name on every aircraft. |

## Rule version 3.6 — after the three test flights (Nov-Dec 2026)

Checked against three test flights (Drive: Aerologger/Testflights): an iniBuilds A350 KIAH → KDFW (30 Nov), a Fenix A321 recorded from the climb (9 Dec), a Fenix A320 rejected takeoff at LFPG (18 Dec).

| Item | Rule | Why |
| --- | --- | --- |
| Signals the aircraft doesn't drive | Checked once per flight before detection (`check_signals`); a signal that fails is **unknown** - no events from it, the reason in the report's `data_sources` and `unsupported_events`. **Engine fuel flow**: engines running but it never reads above 1 kg/h → not reported: fuel used comes from the fuel on board only, and no defuel is looked for while an engine runs. **APU RPM** (non-Fenix): the same non-zero value for a whole flight → not driven: no APU start/shutdown and no APU bleed. **APU bleed** (non-Fenix): counts only while the APU runs. **GPWS WARNING**: any reading other than 0 or 1 → the aircraft uses it for something else: no `GPWS_WARNING`. | The A350 reads engine fuel flow 0 and APU RPM 100 % all flight (APU never started) and GPWS WARNING 2 on a normal approach. That gave a 5,818 kg `DEFUELING` on the runway (the whole flight's burn), trip and block fuel 0, `APU_BLEED_ON` in the climb and two `GPWS_WARNING`s at 445 and 365 ft. |
| `REJECTED_TAKEOFF` timing | At the **decision**: from N1 below 70 % back to where the spool-down began (every engine's N1 falling ≥ 0.5 %/s, at most 10 s earlier). | N1 takes ~3 s to spool down to 70 %: the event came after the ground spoilers and the A/THR disconnect it caused. |
| `REJECTED_TAKEOFF` analysis | Details add, from decision to stop: `abort_ias_kt`, `abort_ground_speed_kt`, `peak_ias_kt`, `time_from_roll_start_s`, `distance_from_roll_start_m`, `time_to_idle_s` (N1 < 40 %), `ground_spoilers_deployed` / `time_to_spoilers_s`, `brakes_applied` / `time_to_brakes_s` (≥ 50 %), `max_brake_pct`, `rto_autobrake_signal` (true if REJECTED TAKEOFF BRAKES ACTIVE was seen, else null - the Fenix doesn't drive it), `reversers_used`, `reverse_duration_s`, `max_deceleration_kt_s`, `average_deceleration_kt_s`, `max_deceleration_g`, `came_to_stop`, `stopping_time_s`, `stopping_distance_m`, `total_distance_m`, `engine_failure_or_fire_at_abort`, `flaps`, the runway (`takeoff_airport_icao`, `takeoff_runway`, `takeoff_runway_source`) and, with a SimBrief plan, `planned_takeoff_runway`, `planned_runway_length_m`, `planned_v1_kt`, `abort_ias_vs_v1_kt`, `abort_below_v1`. The same list is in the report under `rejected_takeoffs`. | Asked for after the 18 Dec test. |
| Phase after a rejected takeoff | Stays `takeoff_roll` until below 30 kt, then `taxi_out` (was `taxi_out` at once). | Reversers deployed at 108 kt were in the taxi-out. |
| Recording started in the air | Above 1,500 ft over the departure runway at the first sample → no `INITIAL_CLIMB` (it wasn't observed). | Started at 10,800 ft in the climb, the event came at the first sample. |
| Logger: SimBrief plan when started in the air | The 10 nm-from-departure check is for a start on the ground. Started in the air, the plan counts if the aircraft is within **50 nm** of the direct route (distance from departure + to destination ≤ direct distance + 50 nm). | Started 17 nm out of KSFO in the climb, the KSFO → KSMF plan was rejected and the flight became `NAV0000`. |

Tested with `python tools/scenario_tests.py` (new: the three test flights, 11 checks). Earlier flights are unchanged by these rules unless they have a rejected takeoff, a recording started in the air or a non-standard signal.

## Rule version 3.5 — airports and runways from the database, accidental lever movements

The project now has the OurAirports data in `database/` (`airports.csv`, `runways.csv`). `scripts/airport_database.py` reads the two files once into a small SQLite index beside them (`airport_index.sqlite`, rebuilt only when a CSV changes) and answers each question with an indexed query that returns a few dozen rows - a flight costs four to six lookups, about 2 ms in all. Nothing is opened until a takeoff or landing asks.

| Item | Rule | Why |
| --- | --- | --- |
| Runway used | The runway whose centreline the roll was on: two points of the roll - 10 s before liftoff and liftoff; first contact and 10 s after - both within **80 m** of the centreline, within the runway's length (400 m margin at each end) and the track between them within **20°** of its direction, which also gives the end in use (08L, not 26R). An open runway wins over a closed one, the plan's airports over others listing the same strip. Its airport is the airport. | The heading alone could not tell 26L from 26R, and the airport was only known from the plan. |
| Fallback to the plan | If no runway fits - no database, the airport's runway ends have no positions in it, or two runways fit within 15 m of each other - the **planned runway is taken as the one used**, provided the aircraft is within 5 nm of the planned airport and the heading held on the roll is within 20° of that runway's course. If the heading rules the planned runway out, the runway stays unknown rather than guessed. A lookup that fails switches the database off for the rest of the flight and is noted in the report (`airport_database_error`). | A wrong runway is worse than the planned one; a runway known to be wrong is worse than none. |
| `LIFTOFF` / `TOUCHDOWN` details | Add `takeoff_airport_icao`, `takeoff_runway`, `takeoff_runway_source` and `landing_airport_icao`, `landing_runway`, `landing_runway_source` (`runway_database` or `planned`; `null` = unknown), also without a SimBrief plan. `planned_takeoff_runway_used` / `planned_landing_runway_used` now compare the runway found with the planned one (same airport and identifier); without a runway from the database, the heading as before. | Planned against actual runway. |
| `DIVERSION` | Now names where the aircraft went: `landed_at_icao`, `landed_at_name`, `landed_at_runway`, `identified_by` (`runway_database`: the runway landed on; `airport_database`: no runway fitted, nearest airport within 5 nm; `flight_plan`: the plan's alternate / origin coordinates), next to `planned_destination`, `planned_landing_runway`, `landed_at` and `distance_from_destination_nm`. Not a diversion: landing on a runway of the planned destination, however far from its reference point. A diversion: more than 5 nm from the destination, or on a runway of another airport whose reference point is more than 2 nm from the destination's. | The event said only that the landing was somewhere else - an ICAO code only for the plan's alternate or origin. |
| Accidental lever / switch movements | A control that leaves a position and is back in it within **5 s** was knocked, not selected - gear lever, flap lever, parking brake, spoiler arming, APU bleed. Where the selection makes no operational sense the allowance is **60 s**: gear lever down in the air with the flaps up or 5,000 ft or more above the landing runway; flaps from 0 above 20,000 ft; parking brake set in the air. The excursion is removed from the data before detection, so there is no `GEAR_DOWN` / `GEAR_UP` pair and no approach, go-around or phase built on it. Each one is listed in the report under `ignored_control_movements` (control, position, time, duration, allowance). Autopilot, autothrust, speedbrake and reversers are **not** filtered: a 3 s autopilot disconnect is an event. | Pushing the gear lever down by mistake in the cruise logged `GEAR_DOWN` and `GEAR_UP`. Gear down for 25 s on an approach with flaps out is still an event (and its retraction a go-around); gear down for 90 s in the cruise is one too. |
| Takeoff weight and fuel | `LIFTOFF.takeoff_weight_kg`, `zero_fuel_weight_kg`, `takeoff_fuel_kg` and the `OVERWEIGHT_TAKEOFF` check are taken at **brake release** (takeoff-roll onset), at liftoff only if the roll wasn't recorded. | Takeoff weight is defined at brake release - on the loadsheet, in SimBrief and in the flight summary. The event read it at liftoff, 40-65 kg lighter. |
| `UNSTABLE_APPROACH` gates | The **last** descent through 1,000 ft and 500 ft before the landing (or go-around) is the one judged, not the first. | A circuit flown at 1,000 ft, or a wobble at a level-off, crossed the gate with the gear up long before the final descent did. |

Tested with `python tools/scenario_tests.py` (45 checks, on temporary copies): the three recorded flights give the same events as 3.4 apart from the new details and the takeoff weight (KDCA 04 → KIAD 19C, KLAS 26R → KVGT 12L, EDDM 08L → LOWW 34); gear lever down 3 s / 30 s in the cruise → no event; 90 s → events; up 3 s on final → nothing; up 8 s on final → `GEAR_UP`, `GEAR_DOWN`, `GO_AROUND` (gear_raised); flap lever and parking brake slips in the cruise → no event; plan destination changed to LOWL → `DIVERSION` to LOWW runway 34 (other airport / alternate / departure airport); planned runway changed to 16 → actual 34, not used; no database → planned runways (source `planned`), diversion from the plan's coordinates; the refuelling scenarios of 3.2.

## Rule version 3.4 — after the first live flight (29 Oct 2026, EDDM → LOWW)

Checked against the first live flight (Fenix A320, EDDM → LOWW) and compared with vAMSYS Pegasus.

| Item | Rule | Why |
| --- | --- | --- |
| `TAXI_IN_ENDED` (on-blocks) | A stop on the parking brake with an engine running is only a **candidate**. It becomes on-blocks when the engines are shut down there (`PARKED_AT_GATE`) or the recording ends, and is dropped if the aircraft moves on (counted in `intermediate_stops`). Shut down within 10 s of stopping, or no brake signal: on-blocks is when the brake was set in that final stop, else its start. Details add `intermediate_stops` and `confirmed_by` (`engine_shutdown` / `end_of_recording`). | On 29 Oct a 15 s brake-set stop after vacating the runway became `TAXI_IN_ENDED`. Block time ended there (3,714 s instead of 4,066 s), block fuel missed the taxi to the stand (2,060 instead of 2,142 kg) and the summary's fuel check failed (`data_complete` false). |
| `PARKED_AT_GATE` / `FLIGHT_COMPLETED` | The parking brake may already be released at a confirmed on-blocks stop (chocks in); `FLIGHT_COMPLETED` no longer needs the brake once parked. | Releasing the brake before switching the beacon off left the flight never completed. |
| Engine stop on the ground | Classified as in the air (`cause` and the other details). `ENGINE_n_FAILURE` on the ground needs hard evidence: a fire, the sim's failure flag, fuel below 50 kg, or the Fenix engine master still **ON** (flameout). Faster than **40 kt** (takeoff or landing roll) a stop is judged as in the air. Otherwise `ENGINE_n_SHUTDOWN`, cause `crew_shutdown` (master / valve off) or `undetermined`. At taxi speed a generic `GENERAL ENG FUEL VALVE` still open is no proof of a flameout: pistons and older jets are shut down with the mixture / cut-off lever, which leaves it open. | An engine failure on the takeoff roll (a V1 cut) was recorded as a normal `ENGINE_n_SHUTDOWN`. |
| Cause order | Fire → sim failure flag → crew cut-off → fuel below 50 kg → flameout → undetermined (crew cut-off now before fuel exhaustion). | Switching an engine off with little fuel left is still a crew shutdown. |
| Fenix engine master | `L:S_ENG_MASTER_1/2` **confirmed** on the 29 Oct flight: it reads 1/0 with the switch, about 1.1 s before combustion stops at shutdown. The Fenix's `GENERAL ENG FUEL VALVE` just follows the engine (it closes as the engine stops), so on the Fenix only the master shows what the crew did. `L:I_ENG_FIRE_n` is still unconfirmed (no fire yet). | Open item from 3.3. |
| Flap events | On the ground each setting must hold **5 s** (0.5 s in the air), so a lever sweep is one event: FULL → 0 after landing is `FLAPS_0`, not FLAPS_3, 2, 1 and 0. | Each detent passed in the after-landing retraction was an event. |
| `DESCENT` | Details add `descent_segment` (1 = the one with `TOD`) and, for later segments, `level_off_altitude_ft` and `level_off_duration_s`. | One `DESCENT` per segment after a level-off looked like duplicates. |
| Touchdown descent rate | Source unchanged, now explained: `PLANE TOUCHDOWN NORMAL VELOCITY` is, per the SDK, "the player's plane speed according to ground normal from the last touchdown" — how fast the aircraft met the runway, perpendicular to its surface, so the runway's slope counts. The fallback is now the **radio altimeter's closure rate** over the last 0.5 s (was the vertical speed), then the vertical speed. Details add `touchdown_rate_source`, `touchdown_vertical_speed_fpm` (vertical speed of the last airborne sample — what most landing-rate tools, such as vAMSYS Pegasus, show) and `runway_slope_pct` (touchdown zone, uphill positive: how much faster the radio altitude closed than the aircraft descended in the last second). | On all three recorded flights the sim value matches the radio altimeter's closure rate (321/306, 463/439, 503/496 ft/min) and differs from the vertical speed (260, 585, 394) by the runway's slope: KIAD +0.3 %, KVGT −1.0 %, LOWW +0.6 %. On 29 Oct Pegasus showed −395 ft/min — our vertical speed, −394 — while the aircraft met LOWW 34, rising at the touchdown zone, at 503. |
| `HARD_LANDING` | Descent rate above **540 ft/min (9 ft/s)** or peak above **2.6 g** (was 600 ft/min / 2.6 g); overweight unchanged (360 ft/min / 1.7 g). The peak g now covers every contact until the aircraft settles plus 1 s, so a bounce's second contact counts. | The Airbus LOAD<15> report that requires an inspection triggers on a radio-altimeter descent rate above 9 ft/s or normal acceleration above 2.6 g at touchdown, 6 ft/s / 1.7 g above the maximum landing weight, and above 2.6 g during a bounced landing (AAIB Bulletin 1/2018, A319 G-EZAW). |
| Flight summary | Takeoff values come from the roll that led to the liftoff; a rejected takeoff's roll comes before it. | The first roll of the flight was used. |

Tested on the three recorded flights and on edited copies of the 29 Oct log: V1 cut with the master on → `ENGINE_2_FAILURE` (flameout) on the takeoff roll; taxi flameout → `FAILURE`, then `START`; single-engine taxi-in → `SHUTDOWN` (crew); a generic fuel valve left open → `SHUTDOWN` (undetermined) at the gate, `FAILURE` (flameout) on the roll and in cruise; brake released after chocks → `PARKED_AT_GATE` and `FLIGHT_COMPLETED`; quick shutdown → on-blocks when the brake was set; recording ending at the stand (on-blocks kept), while taxiing (none) or at a taxiway stop; no sim touchdown value → radio altimeter (494 ft/min), nor radio altitude → vertical speed (394); a bounce with 3.0 g at the second contact → `HARD_LANDING` (vertical_g). The in-flight scenarios of 3.3 give the same events.

## Rule version 3.3 — engine shutdown or engine failure in flight

An engine that stops in the air is no longer recorded like a normal shutdown at the stand.

| Item | Rule |
| --- | --- |
| On the ground | Unchanged: `ENGINE_n_SHUTDOWN` (stand, single-engine taxi, after landing). |
| In the air | The combustion flag goes off for 2 s with SIM ON GROUND false. Then, in this order: a fire on that engine in the **120 s** before → `ENGINE_n_FAILURE` cause `fire`; the sim's `ENG FAILED` flag (5 s before) → `FAILURE`, `simulated_failure`; fuel on board below **50 kg** → `FAILURE`, `fuel_exhaustion`; engine master switch / fuel valve **off** when it stopped → `ENGINE_n_SHUTDOWN_IN_FLIGHT`, `crew_shutdown`; still **on** → `FAILURE`, `flameout`; no trusted switch signal → `SHUTDOWN_IN_FLIGHT`, `undetermined`. |
| Fuel control signal | Fenix: engine master switch `L:S_ENG_MASTER_n` (confirmed on the 29 Oct 2026 flight); other aircraft and fallback: `GENERAL ENG FUEL VALVE:n`. A signal is only **trusted for an engine once it has read ON while that engine was running** - an L-var the aircraft doesn't have reads 0 all the time and would otherwise turn every flameout into a crew shutdown. |
| Fire signal | `ENG ON FIRE:n`; Fenix also `L:I_ENG_FIRE_n` (the FIRE light on the engine master panel; not yet confirmed). |
| Relight | An engine that starts while airborne is `ENGINE_n_RELIGHT` (not `ENGINE_n_START`), with the time since it stopped. |
| Alerts | `ENGINE_n_FAILURE` and `ENGINE_n_SHUTDOWN_IN_FLIGHT` are in the flight summary's `alerts`. |
| Older logs | No master / fire columns: an in-flight stop is `SHUTDOWN_IN_FLIGHT`, cause `undetermined`, unless the fuel on board explains it. The report says so. |

Tested on copies of the 27 Oct log with the engine columns edited in cruise: master off + relight → `SHUTDOWN_IN_FLIGHT` (`crew_shutdown`) + `RELIGHT`; master still on → `FAILURE` (`flameout`); fire then master off → `FAILURE` (`fire`); master L-var always 0 → not trusted → `undetermined`. The real 26 and 27 Oct logs give exactly the same events as with 3.2.

## Rule version 3.2 — refuelling and defuelling

Fuel can be loaded instantly (EFB "instant" refuel, often used in the sim) or progressively, and occasionally removed. Neither may break fuel figures or events.

| Item | Rule |
| --- | --- |
| `REFUELING` (new) | Fuel on board rises more than **10 kg** above its low point (engines only remove fuel; on its own it never wobbles up by more than ~1.2 kg). Ends when it hasn't risen for 30 s. `method` is `instant` if the whole change took ≤ 2 s, else `progressive`; `airborne` flags an in-flight refuel. Recorded: instant +1,517 kg (26 Oct) and +2,003 kg (27 Oct) at the stand. |
| `DEFUELING` (new) | Fuel on board falls more than **40 kg** within 60 s beyond what the running engines (fuel flow × 1.5) and the APU (0.05 kg/s) could burn. |
| Fuel used | The drop in fuel on board **corrected by the fuel loaded or removed** in the interval (plus the engines' burn during a transfer), so trip, block and segment fuel stay right across any refuel - also in flight. Tested on copies of the 27 Oct log: progressive refuel at the gate, instant refuel in cruise, instant defuel, slow refuel while taxiing - trip/cruise fuel within 0.2 kg, block fuel within 5 kg. Each transfer is listed under `fuel_transfers` in the report. |
| Engine fuel flow | Only engines that are running count. The Fenix reports ~256 kg/h per engine with the engines **off**; that is no longer integrated as burn (it affected only the fuel-flow fallback). |

## Rule version 3.1 — checks against the SimBrief flight plan

When the logger saved the flight's SimBrief plan (`<flight>/analysis/<key>_flightplan.xml` - only for a plan whose departure airport matched the aircraft, i.e. not NAV0000), the parser compares the flight with it. Without a plan these checks are skipped and the report says so.

| Event / detail | Rule | Source in the plan |
| --- | --- | --- |
| `OVERWEIGHT_TAKEOFF` (new) | At the first liftoff: takeoff weight above the maximum takeoff weight, or zero-fuel weight (gross weight − fuel on board) above the maximum zero-fuel weight. The maximum takeoff weight is the structural MTOW, or the planned runway's performance limit when that runway was used (roll heading within 20° of its course) and it is lower. | `weights/max_tow_struct`, `tlr/takeoff/runway/max_weight`, `weights/max_zfw` |
| `TAKEOFF_FUEL_BELOW_MINIMUM` (new) | Fuel on board at brake release (takeoff-roll onset) below the plan's minimum takeoff fuel (trip + contingency + alternate + final reserve). | `fuel/min_takeoff` |
| `OVERWEIGHT_LANDING` (new) | Landing weight above the maximum landing weight. The `HARD_LANDING` limits then drop to Airbus's overweight-landing inspection criteria: **360 ft/min or 1.7 g**. | `weights/max_ldw` |
| `LANDING_BELOW_FINAL_RESERVE` (new) | Fuel on board at touchdown below the final reserve fuel. | `fuel/reserve` |
| `DIVERSION` (new) | The first landing more than 5 nm from the planned destination; `landed_at` is `alternate` or `departure_airport` when within 5 nm of it, else `other_airport`. | `destination`, `alternate`, `origin` coordinates |
| `LIFTOFF` details | Planned runway (and whether its heading was used), flaps, V1/VR/V2, rotation speed against VR, zero-fuel weight and takeoff fuel. | `tlr/takeoff` |
| `TOUCHDOWN` details | Planned runway, flaps and landing fuel; landing fuel; **VREF corrected to the actual landing weight** (VREF × √(weight / plan weight)) against the speed crossing 50 ft. | `tlr/landing`, `fuel/plan_landing` |
| `TOC` / `FLIGHT_COMPLETED` details | Planned cruise altitude; planned trip fuel against actual. | `general/initial_altitude`, `fuel/enroute_burn` |
| Runway elevation | The plan's runway elevation is used where the log has no ground run at that airport (recording started airborne or ended before landing) - previously radio altitude. Where the log has one, the aircraft's own altitude on the runway stays the reference: in MSFS it differs from published elevations by +7 to −92 ft (KDCA +7, KIAD −32, KVGT −34, KLAS −92; the field elevation is the airport's highest point), so subtracting a published value would bias every height. Both are in the report. | `tlr/.../runway/elevation`, else `origin`/`destination` `elevation` |

Not added on purpose: schedule events (late departure/arrival) - not operational for this logger.

## Rule version 3.0 — measured the way flight-data monitoring measures it

Reviewed against airline flight-data monitoring (FDM/FOQA) practice, ICAO phase definitions and Airbus criteria, and checked on both recorded Fenix A320 flights (KDCA → KIAD, KLAS → KVGT). Where older wording below differs, this section wins.

| Area | Change | Why |
| --- | --- | --- |
| Heights | Approach, final-approach, go-around and initial-climb gates use **height above the runway**: MSL altitude minus the runway elevation taken from the log (median altitude on the ground within 5 s of liftoff/touchdown). Radio altitude is used only where no runway is in the log. | Radio altitude follows the terrain: on the KVGT approach it swung 2,500 → 3,300 ft in level flight. KLAS runway 26 also rises 76 ft along the takeoff roll. |
| `INITIAL_CLIMB` / phases | Climbing (≥ 300 ft/min for 5 s) through **1,500 ft above the runway**; the `initial_climb` phase runs from liftoff to that point (was 100 ft RA / 1,500 ft RA). | At 35 ft the event fired before the gear was even up. 1,500 ft is past gear retraction and the usual thrust-reduction altitude - ICAO's other end point for the initial climb. |
| `TOC` / `CRUISE` | A level-off after the climb is only the TOC once it proves to be the cruise level: the descent follows it, or it lasts **5 min** before the next climb (that climb is then a step climb, with no new TOC). A shorter level-off is an intermediate (ATC) level-off and stays part of the climb. TOC and CRUISE are emitted once per leg. | A 10,000 ft level-off in the climb used to produce a TOC and CRUISE there and again at the real cruise level. |
| `TOD` / `DESCENT` | Also need **500 ft** of altitude lost. | A cruise wobble of −300 ft/min for 10 s (~50 ft) isn't a descent, and would lock out cruise for the rest of the flight. ±300 ft is the altitude-deviation band. |
| `GO_AROUND` | New first trigger: **thrust to TOGA** (all engines ≥ 85 % N1 for 2 s) on an approach attempt below 2,500 ft above the runway. Details add `height_above_runway_ft`; `trigger` can be `toga_thrust`. | TOGA thrust is the first action of a go-around, before the climb. |
| `UNSTABLE_APPROACH` (new) | Stabilised-approach gates at **1,000 and 500 ft** above the runway (FSF ALAR: 1,000 ft IMC / 500 ft VMC). Unstable if not in landing configuration (gear down, flaps 3 or FULL), sink rate above 1,000 ft/min (5 s average), or speed outside −5/+15 kt of the threshold speed (IAS crossing 50 ft, standing in for VAPP). One event per failed gate, timed at the gate; judged when the aircraft crosses 50 ft (at a go-around, without the speed criterion). | The most important FDM approach event. Both recorded landings were stable. |
| `TOUCHDOWN` | Timed at the **first** contact; a skip back into the air before settling, or within 10 s, is a bounce (`bounce_count`). Details add `touchdown_peak_g` (peak 1 + vertical acceleration/g in the first second), `landing_weight_kg`, `landing_flaps`, `headwind_kt`/`crosswind_kt` along the runway held on the roll, and `stable_at_1000ft`/`stable_at_500ft`. | A first contact under 0.5 s followed by a bounce used to lose the touchdown entirely. Peak g, weight and wind are the core landing metrics. |
| `HARD_LANDING` | **≥ 600 ft/min or ≥ 2.6 g** (Airbus hard-landing inspection criteria: 10 ft/s or 2.6 g). Details add `touchdown_peak_g` and `criterion`. | Descent rate alone misses a hard contact at a moderate rate. |
| `TAXI_IN_STARTED` | The landing roll ends when the aircraft **leaves the runway** (`ON ANY RUNWAY` false for 10 s at ≤ 40 kt, after being on the runway), per ICAO. Gaps shorter than 10 s at intersections don't count. If the log has no runway flag (or it never showed the runway within 15 s of touchdown), at taxi speed as before. Details add `time_to_taxi_speed_s`, `distance_to_taxi_speed_m` and `landing_roll_end`. | On the KVGT flight the aircraft slowed to taxi speed in 15 s but rolled on the runway for 3 more minutes. |
| `REJECTED_TAKEOFF` | Any rejection after the roll is confirmed (≥ 50 kt), timed at the **thrust reduction** (N1 back below 70 %) - the decision to stop - not when slowed below 30 kt. | Aborts between 50 and 80 kt were missed, and the event position was at the end of the deceleration. |
| `LIFTOFF` | Details add `rotation_ias_kt` (nose 1° above the nosewheel attitude), `rotation_rate_deg_s`, `takeoff_weight_kg`, `takeoff_flaps`, `headwind_kt`/`crosswind_kt`. | Rotation speed/rate, weight and tailwind are the core takeoff metrics (the KLAS departure had a 9 kt tailwind). |
| Fuel | Fuel used is the **drop in fuel on board**, as airlines measure trip and block fuel, unless fuel was added or removed in the interval (a step of more than 20 kg beyond possible burn); then integrated engine fuel flow. | The Fenix's engine fuel-flow SimVar reads about 20 % low in flight (cruise 2,242 kg/h integrated vs 2,720 kg/h from fuel on board; an A320 at 13,000 ft and 330 kt burns ~2,700 kg/h). On the ground they agree. |
| `FLIGHT_COMPLETED` | Details add `block_time_s` (off-blocks → on-blocks), `block_fuel_kg` and `trip_fuel_kg` (takeoff roll → last touchdown). | Standard airline flight-summary figures. |
| `SPOILERS_DEPLOYED` / `AUTOTHRUST_ENGAGED` | `type`: `speedbrake` (airborne) or `ground_spoilers`; A/THR on the ground is `status: armed` (thrust levers in FLX/TOGA). | Airbus terminology. |

## Rule version 2.2 — phases follow the order of a real flight

Checked against the same KLAS → KVGT flight, where ATC broke off the first approach and held the aircraft at about 3,000 ft above the field before a second approach.

| Event / phase | Change | Why |
| --- | --- | --- |
| `TOC`, `CRUISE` | Not detected once the descent has begun (`TOD` or `DESCENT` this leg) until the next liftoff. Diversions are not handled. | A hold or a level-off in the descent, or a go-around climb and level-off, is not a new top of climb or cruise. |
| Approach set up | After the descent has begun, configured (gear or flaps) or with APPR armed, below 5,000 ft RA, for 5 s. It stays set up through level-offs and changing terrain. | The radio altitude went above 3,000 ft on the approach because the terrain fell away. |
| `GO_AROUND` | Also triggers when an approach that was set up is abandoned without climbing: gear raised for 2 s after it was down, or APPR off for 10 s (vertical speed above −300 ft/min) after it was on. A climb (+500 ft/min for 5 s) counts from up to 5,000 ft RA when the approach was set up with the gear down. Details include `trigger` (`climb`, `gear_raised`, `approach_mode_off`). | ATC cancelled the approach at the platform altitude: no climb, just APPR off and the gear raised. |
| `go_around` phase | Lasts until a new approach: gear down and descending (below 5,000 ft RA), or `FINAL_APPROACH`. `TOD` / `DESCENT` during it don't change it, and it no longer turns into `climb` above 3,000 ft. | The hold after the go-around was being shown as climb or cruise. |

The logger's live `flight_phase` uses the same order: after the descent begins it shows only Descent / Lower descent until an approach; an established approach lasts until the landing or a go-around; a go-around shows "Go-around" (20 Hz) and, once level for 30 s, "Go-around / holding" (5 Hz) until a new approach (gear down with APPR, or descending with the gear down).

## Rule version 2.1 — after the first flight with the Fenix variables

Checked against a Fenix A320 flight KLAS → KVGT (27 Oct 2026).

| Event | Change | Why |
| --- | --- | --- |
| `CRUISE` | Re-arms only after a sustained **climb** (> +300 ft/min for 30 s), no longer after a descent. `TOD` is therefore not re-armed by a level-off during the descent either. | A 2-minute level-off at 10,000 ft during the descent was reported as a second cruise and a second top of descent. |
| `APU_START` / `APU_SHUTDOWN` | Fenix source is the AVAIL light `L:I_OH_ELEC_APU_START_U` (`fenix_apu_avail_light`). In logs recorded before 28 Oct 2026 the same light is in `fenix_apu_start_on`. | `_U` stayed on while the APU ran and went out ~96 s after the master switch was turned off; `_L` never came on. |
| `AIRCRAFT_LOADED` | The initial snapshot is placed on the first sample. | Earlier loggers rewrote the snapshot's `captured_at_utc` when the log was saved, which put the event at the end of the flight. |

The Fenix parking brake, APU master, APU bleed, A/THR and APPR variables were all seen changing as expected on this flight and are now marked verified.

## Rule version 2.0 — what changed and why

Version 2.0 was checked against a recorded Fenix A320 flight (KDCA → KIAD, 26 Oct 2026). The changes keep the rules close to how a real flight is flown and how the simulator actually reports it. The tables below have been updated to match; where any older wording remains, this section wins.

### Rule changes

| Event | Change | Why |
| --- | --- | --- |
| `CRUSING` → `CRUISE` | Renamed (stable ID `CRUISE`). Confirmation reduced from 5 minutes to **2 minutes** of altitude within ±100 ft, vertical speed within ±150 ft/min. | Spelling. Short sectors (like the test flight, ~3 min level) never reached 5 minutes, which also blocked TOD. |
| `TOD` | Armed by a confirmed `TOC` **or** `CRUISE`, not `CRUISE` only. Cruise summary starts at the cruise window start (or the TOC level-off when cruise wasn't confirmed). | A real top of descent exists on every flight that levelled off, however briefly. |
| `TAKEOFF_ROLL_STARTED` | Onset is when takeoff thrust was set and the aircraft began rolling (the later of: thrust ≥ 70 % N1 on all engines, last moment below 3 kt), confirmed at ≥ 50 kt for 2 s. | Timestamping at 50 kt made the takeoff-roll time and distance ~10 s / 300 m too short. |
| `DESCENT` | Re-arms after 60 s (was 10 s) of vertical speed above −150 ft/min, or after a sustained climb. | 10 s re-armed on every brief level-off in a stepped descent, producing noise. |
| `FINAL_APPROACH` | Radio altitude < 2,000 ft (was indicated altitude < 4,000 ft MSL), IAS < 200 kt (was 220), descending > 100 ft/min, **gear selected down** (or below 1,000 ft RA). | Height above the runway works at high-elevation airports; gear-down is the real-world marker of final approach and avoids triggering on low-level departure manoeuvres. |
| `PUSHBACK_STARTED` | Beacon is supporting evidence only, not required. | Backward movement on the ground before departure is a pushback even if the beacon was forgotten. |
| `PUSHBACK_ENDED` | Ends when backward motion has stopped for 3 s (standstill **or** rolling forward); parking brake not required. | Many pushbacks end with the aircraft moving off without setting the brake; the old rule could leave the pushback open and block `TAXI_OUT_STARTED`. |
| `PARKED_AT_GATE` | Stopped, parking brake set, all engines off for 10 s — beacon **not** required. `FLIGHT_COMPLETED` additionally requires beacon off. | The two events had identical conditions. On-blocks/shutdown comes first; beacon off ("safe to approach") completes the flight. |
| `TAXI_IN_ENDED` | If the parking brake can't be read, it is placed at the start of the final stop before engine shutdown. | Without a brake signal every short stop would qualify. |
| `SPOILERS_DEPLOYED` / `SPOILERS_RETRACTED` | Use the **symmetric** extension, min(left, right): deployed > 2 %, retracted ≤ 0.1 %. | One-sided roll spoilers in a turn are not a speedbrake/ground-spoiler deployment. |
| `EXCESSIVE_BANK_STARTED` / `_ENDED` | Start above **33°** (was 30°) for 2 s; end below 30° for 2 s. | 33° is the Airbus normal-law bank limit where spiral stability starts; airline turns up to 30° are normal. |
| `GO_AROUND` | Also requires an observed approach attempt (final approach, or below 2,500 ft RA descending > 300 ft/min for 10 s after liftoff). | Prevents the initial climb after takeoff from looking like a go-around. |
| `SESSION_STARTED` | Placed on the first logged sample (the first complete event-time context). | Matches the schema's "wait for a complete initial snapshot". |
| All rules | A state the aircraft doesn't report (see sources below) is **unknown**, never "off". Conditions on an unknown parking brake are skipped; events whose only source is unknown are not emitted and are listed in the processing report. | The Fenix doesn't drive several standard SimVars. |

### Data sources by aircraft

The Fenix A320 does not drive these standard SimVars (they stayed at a fixed value for the whole test flight): `BRAKE PARKING POSITION`, `APU PCT RPM`, `BLEED AIR APU`, `AUTOTHROTTLE ACTIVE`, `AUTOPILOT GLIDESLOPE ACTIVE`, `SPOILERS ARMED`. The logger also records the Fenix cockpit variables below. Everything marked verified changed as expected on the 27 Oct 2026 flight.

| Signal | Fenix A320 source | Other aircraft |
| --- | --- | --- |
| Parking brake | `L:S_MIP_PARKING_BRAKE` → `fenix_parking_brake` — verified | `BRAKE PARKING POSITION` |
| APU running | `L:I_OH_ELEC_APU_START_U` (AVAIL light) → `fenix_apu_avail_light` — verified (logs before 28 Oct 2026: `fenix_apu_start_on`) | `APU PCT RPM` (≥ 95 % running, ≤ 1 % off) |
| APU bleed | `L:S_OH_PNEUMATIC_APU_BLEED` → `fenix_apu_bleed` — verified | `BLEED AIR APU` |
| AP1 / AP2 | `L:I_FCU_AP1` / `L:I_FCU_AP2` (FCU lights) — verified working | `AUTOPILOT MASTER` / unsupported |
| Autothrust | `L:I_FCU_ATHR` (A/THR light: on = engaged, off = disengaged) — verified | `AUTOTHROTTLE ACTIVE` — engagement only, because "off" can't be told from "armed" |
| Approach mode | `L:I_FCU_APPR` (APPR light) — verified | `AUTOPILOT APPROACH ACTIVE` |
| Localizer captured | unsupported (no recorded capture state) | `AUTOPILOT APPROACH CAPTURED` |
| Glideslope captured | unsupported | `AUTOPILOT GLIDESLOPE ACTIVE` |
| Spoilers armed | unsupported | `SPOILERS ARMED` |
| Flap detent | `L:S_FC_FLAPS` 0/1/2/3/4 → FLAPS_0/1/2/3/FULL — verified working | `FLAPS HANDLE INDEX` with `FLAPS NUM HANDLE POSITIONS` (5 positions: 0, 1, 1+F→FLAPS_1, 2, 3, FULL) |
| Gear position | `GEAR POSITION:n` is 0..1 (1 = down), not an enum | same |
| TCAS TA / RA | unsupported — MSFS 2020 exposes no TCAS state | unsupported |

### Timing conventions used by the parser

* "Hold for N seconds" uses simulator elapsed time (`ABSOLUTE TIME`) with pauses removed, so a pause never completes or breaks a hold. Pause, slew, outage and recording durations use the PC clock.
* Lifecycle records (session end, connection lost/restored) take their main columns from the logged sample nearest the record, on the correct side, and only if it is within one sampling interval + 2 s; otherwise the event is reported as incomplete.
* Pitch and bank in `details` use the aviation convention: nose-up and right-wing-down positive (MSFS reports both the other way round).

## Essential events — Flight sequence

### `SESSION_STARTED` — Session Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Record the successful start of the recording once. | `session_start` | Recorder state / UTC clock | Recorder data | Application | Required |
| Save the unique session ID and actual start time in UTC. | `flight_id / timestamp_utc` | Recorder state / UTC clock | Recorder data | Application | Required |
| **Event trigger** | — | Trigger after the session-start record is saved successfully; a button click alone is insufficient. | Event rule | Application | Required |

### `AIRCRAFT_LOADED` — Aircraft Loaded

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Record one initial snapshot when the aircraft identity and its first readings are available; repeat after an actual aircraft reload. | `aircraft_load_generation` | Recorder state / UTC clock | Recorder data | Application | Required |
| Record the aircraft identity. | `aircraft_title` | `TITLE`; string ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Save the UTC time of this snapshot. | `timestamp_utc` | Recorder state / UTC clock | Recorder data | Application | Required |
| Record APU state: Running at RPM ≥95%; Off at RPM ≤1%; otherwise Starting/stopping. If unavailable or unverified, record Unknown. | `apu_rpm_fraction` | `APU PCT RPM`; Percent Over 100; 0..1 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Electrics_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Record navigation-light switch state: On, Off or Unknown. | `nav_lights_on` | `LIGHT NAV`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Record parking brake: Set, Released or Unknown. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Record beacon switch: On, Off or Unknown. | `beacon_on` | `LIGHT BEACON`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Record each installed engine: Running, Off or Unknown. | `engine_running[i]` | `ENG COMBUSTION:index`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Include only installed engines. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| Use these values as initial states, not as changes. An already-running APU must not produce APU_START. | `initial_states` | Recorded observations / event history | Calculated | Application | Required |
| Example only: APU Running; NAV lights On; parking brake Set. Record the actual values, not these example values. | `snapshot_details` | Recorded observations / event history | Calculated | Application | Display example |
| Record pre-existing gear overspeed damage as Present, Absent or Unknown. | `gear_damage_by_speed` | `GEAR DAMAGE BY SPEED`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Snapshot field |
| **Event trigger** | — | Emit once per aircraft-load generation in the session, including an aircraft already loaded before recording starts. After identity is available, allow up to 5 seconds for state readings, then emit with missing fields marked Unknown. Preserve each field’s observation time. Reconnection alone does not imply a new aircraft load; if load continuity cannot be established, label a new snapshot as a resynchronization. Neither APU-on nor lights-on is a prerequisite. | Event rule | Application | Required |

### `AIRCRAFT_READY` — Aircraft Ready

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Beacon switch is on. | `beacon_on` | `LIGHT BEACON`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Both conditions required for 1 second after a known beacon-off baseline. Once per departure cycle. A new flight/departure cycle re-arms. | Event rule | Application | Required |

### `PUSHBACK_STARTED` — Pushback Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is released. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Beacon switch is on. | `beacon_on` | `LIGHT BEACON`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence (v2.0: no longer required) |
| Ground speed is between 1 and 10 knots inclusive. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Aircraft moves backward faster than 0.5 knots. | `longitudinal_speed_kt` | `VELOCITY BODY Z`; knots (requested); validate positive-forward convention ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| No liftoff in this departure cycle; no active pushback episode. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| A correctly associated tug reports attachment; supporting evidence only. | `pushback_attached` | `PUSHBACK ATTACHED`; Bool; associated service vehicle, not assumed user aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Services_Variables.htm)) | Standard SimVar | SimConnect | Optional |
| **Event trigger** | — | All required rows must hold for 3 seconds; longitudinal speed must be below -0.5 knots after axis validation. Emit once per episode. Re-arm after PUSHBACK_ENDED and a new qualifying backward movement. | Event rule | Application | Required |

### `PUSHBACK_ENDED` — Pushback Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| PUSHBACK_STARTED is active. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Backward motion has stopped: longitudinal speed is no longer below −0.3 knots (standstill or moving forward). | `longitudinal_speed_kt` | `VELOCITY BODY Z`; feet per second, converted to knots; positive forward | Standard SimVar | SimConnect | Required |
| Parking brake is set. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence (v2.0: no longer required) |
| **Event trigger** | — | Backward motion stopped for 3 seconds; timestamp the moment it stopped. Emit once and close the pushback episode; a new PUSHBACK_STARTED re-arms. | Event rule | Application | Required |

### `TAXI_OUT_STARTED` — Taxi Out Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is above 3 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Longitudinal speed is forward and above 0.5 knots. | `longitudinal_speed_kt` | `VELOCITY BODY Z`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is released. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| At least one installed engine is running. | `engine_running[i]` | `ENG COMBUSTION:index`; Bool; each installed engine ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Departure cycle has not lifted off; no active pushback episode. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Taxi light is on; context only. | `taxi_light` | `LIGHT TAXI`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Optional |
| **Event trigger** | — | All required rows hold for 3 seconds. Once per taxi-out segment; temporary stops do not re-arm. A rejected takeoff permits a new segment after roll-abort confirmation. | Event rule | Application | Required |

### `TAXI_OUT_ENDED` — Taxi Out Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A taxi-out segment is active and TAKEOFF_ROLL_STARTED is confirmed. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Record runway status for later evaluation; it does not determine taxi completion yet. | `on_runway` | `ON ANY RUNWAY`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| **Event trigger** | — | End the active taxi-out segment at confirmed TAKEOFF_ROLL_STARTED. Do not backdate taxi completion to the last off-runway sample. Runway-lineup detection remains outside this event list. | Event rule | Application | Required |

### `TAKEOFF_ROLL_STARTED` — Takeoff Roll Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is at least 50 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is released. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Each installed engine has N1 at least 70 percent. | `engine_n1_pct[i]` | `TURB ENG N1:index`; percent ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Departure is pending, or a rejected roll has reset the departure attempt. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on a runway; corroboration only. | `on_runway` | `ON ANY RUNWAY`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Optional [Not Reliable] |
| **Event trigger** | — | All required rows hold for 2 seconds to confirm. Timestamp the roll onset: the later of (a) the start of the continuous period with every installed engine at ≥ 70 % N1 and reversers stowed, and (b) the last observation below 3 knots. Once per takeoff attempt; re-arm after a confirmed rejected takeoff. Default profile is a twin turbine airliner; other engine types require a different power rule. | Event rule | Application | Required |

### `LIFTOFF` — Liftoff

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Ground state changes from grounded to airborne. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is above 60 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed is above +100 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| All applicable gear contact flags are false; use validated gear indices. | `gear_on_ground[i]` | `GEAR IS ON GROUND:index`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| Departure is in progress; do not classify a touchdown bounce as a new departure. | `event_history` | Recorded observations / event history | Calculated | Application | Required |
| **Event trigger** | — | Confirm the required conditions for 0.5 seconds. Timestamp the first qualifying airborne observation; emit once per departure attempt. The speed threshold is an airliner policy and may exclude slower aircraft. | Event rule | Application | Required |

### `INITIAL_CLIMB` — Initial Climb

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| LIFTOFF occurred in this departure attempt. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft remains airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Radio altitude is at least 100 feet. | `radio_altitude_ft` | `RADIO HEIGHT`; feet above underlying surface ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_RadioNavigation_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed is at least +300 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | All rows hold for 5 seconds; once per departure attempt. Re-arm for a new departure leg, not a temporary level-off. | Event rule | Application | Required |

### `TOC` — Toc

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Indicated altitude is above 3,000 feet. | `indicated_altitude_ft` | `INDICATED ALTITUDE`; feet ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed stays between -150 and +150 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| A preceding climb of at least +300 ft/min lasted 30 seconds. | `event_history` | Recorded observations / event history | Calculated | Application | Required |
| **Event trigger** | — | Hold the level-flight conditions for 60 seconds; timestamp the beginning of that window. Re-arm after another sustained climb. This is a candidate top of climb; an ATC level-off can qualify. | Event rule | Application | Required |

### `CRUISE` — Cruise

Formerly `CRUSING` (renamed in rule version 2.0).

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Radio altitude is above 3,000 feet. | `radio_altitude_ft` | `RADIO HEIGHT`; feet above underlying surface ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_RadioNavigation_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed stays between -150 and +150 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Over the last 2 minutes, altitude remains within ±100 feet of its value at the start of the window. | `indicated_altitude_ft` | `INDICATED ALTITUDE`; feet ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | All required conditions hold for 2 minutes. Emit at confirmation. Re-arm after a sustained climb above +300 ft/min for 30 seconds (a level-off during the descent is not a new cruise). This is a cruise estimate. | Event rule | Application | Required |

### `TOD` — Tod

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A TOC or CRUISE has been confirmed since the last descent. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed is at most -300 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold 10 seconds; timestamp descent onset. Once per level segment; a new TOC or CRUISE re-arms. TOD and DESCENT may share an onset time. | Event rule | Application | Required |

### `DESCENT` — Descent

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed is below −400 ft/min: descending faster than 400 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute; positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold 10 seconds; timestamp onset. Re-arm after vertical speed exceeds -150 ft/min for 60 seconds (a real level-off, not a brief one). Prior cruise is not required; recording may start in descent after a baseline. Details: `descent_segment`; after a level-off also `level_off_altitude_ft` and `level_off_duration_s`. | Event rule | Application | Required |

### `FINAL_APPROACH` — Final Approach

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Radio altitude is below 2,000 feet. | `radio_altitude_ft` | `RADIO HEIGHT`; feet above underlying surface | Standard SimVar | SimConnect | Required |
| Aircraft is descending at more than 100 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute; value < −100 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Indicated airspeed is below 200 knots. | `ias_kt` | `AIRSPEED INDICATED`; knots ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Landing gear is selected down, or radio altitude is below 1,000 feet. | `gear_handle` | `GEAR HANDLE POSITION`; Bool | Standard SimVar | SimConnect | Required |
| Glideslope-active flag supports an ILS approach; validate its Fenix behaviour. | `glideslope_active` | `AUTOPILOT GLIDESLOPE ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_AutopilotAssistant_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| A descent or a new approach following a go-around is in progress. | `event_history` | Recorded observations / event history | Calculated | Application | Required |
| **Event trigger** | — | All required conditions hold for 5 seconds. Emit once per approach attempt; re-arm after a go-around. Gear down is required above 1,000 ft RA; flap position is not. Glideslope is optional so visual and non-ILS approaches remain possible. This detects a low, slow, configured descent, not verified runway alignment. Radio altitude makes it work at high-elevation airports. | Event rule | Application | Required |

### `GO_AROUND` — Go Around

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| FINAL_APPROACH was active, or descent below 2,500 feet radio altitude was observed, or an approach was set up (after the descent: configured or APPR armed below 5,000 ft RA); no touchdown in this attempt. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft stays airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Climb trigger: starts at or below 2,500 feet radio altitude (5,000 ft when the approach was set up with the gear down). Abandon triggers: gear raised for 2 s after being down on this approach, or APPR off for 10 s with vertical speed above -300 ft/min after being on. | `radio_altitude_ft` | `RADIO HEIGHT`; feet above underlying surface ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_RadioNavigation_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Vertical speed is at least +500 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold airborne climb for 5 seconds (or an abandon trigger); low-altitude limit applies at onset, not every later sample. Details record `trigger`. Once per approach attempt. Re-arm after descent of -300 ft/min or lower for 10 seconds. After ground contact, classify renewed sustained flight as a touch-and-go/new leg, not this event. | Event rule | Application | Required |

### `TOUCHDOWN` — Touchdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Ground state changes from airborne to grounded. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Aircraft was airborne continuously for at least 5 seconds. | `event_history` | Recorded observations / event history | Calculated | Application | Required |
| Either left OR right main gear contacts the ground; do not wait for both. | `main_gear_contact` | `GEAR IS ON GROUND:1 / GEAR IS ON GROUND:2`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| Left or right wheel RPM rises from its airborne value. | `main_wheel_rpm` | `LEFT WHEEL RPM / RIGHT WHEEL RPM`; rpm ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| Record actual gear extension at contact; full extension is not required to detect a landing. | `gear_extension[i]` | `GEAR POSITION:index`; Percent Over 100; 0..1 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| For a new landing episode, radio altitude exceeds 50 feet while airborne. | `radio_altitude_ft` | `RADIO HEIGHT`; feet ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_RadioNavigation_Variables.htm)) | Standard SimVar | SimConnect | Required for re-arming |
| **Event trigger** | — | Confirm ground contact for 0.5 seconds and timestamp first contact. Keep shorter contacts as bounce evidence. Emit once per landing episode. Re-arm after 5 seconds airborne above 50 feet radio altitude. Wheel spin alone is not ground contact; missing gear data must not suppress a belly landing. Descent rate (rule 3.4): `PLANE TOUCHDOWN NORMAL VELOCITY` fresh at this contact (speed into the runway surface), else the radio altimeter's closure rate over the last 0.5 s, else the vertical speed; details also give the vertical speed at contact and the touchdown-zone runway slope. | Event rule | Application | Required |

### `HARD_LANDING` — Hard Landing

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A new TOUCHDOWN contact has been confirmed. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Matched touchdown normal-speed magnitude is above 9 ft/s (540 ft/min), or the peak load factor from first contact to 1 s after the last is above 2.6 g; above the maximum landing weight 6 ft/s / 1.7 g (Airbus LOAD<15>, AAIB Bulletin 1/2018). | `touchdown_normal_velocity_fps` | `PLANE TOUCHDOWN NORMAL VELOCITY`; feet per second; ground-normal speed ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Preferred measurement |
| If touchdown measurement cannot be associated: the radio altimeter's closure rate over the last 0.5 s before contact, else the last valid airborne vertical speed within 0.2 s of first contact, above 540 ft/min. | `vertical_speed_fpm` | `VERTICAL SPEED`; feet per minute (requested); positive up ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Alternative measurement when preferred source cannot be matched |
| Associate the preferred measurement with this contact, not the previous landing. | `touchdown_measurement_match` | No simulator variable; compare pre-contact and immediate post-contact observations | Derived | Application | Required only for preferred measurement |
| **Event trigger** | — | At confirmation, prefer a provably updated, contact-matched touchdown value: require a fresh pre-contact baseline and a changed last-touchdown reading in the first 0.5 seconds after contact, with no intervening contact. A fresh poll of an unchanged stored value alone is insufficient; equal consecutive touchdown values remain unproven by this method. Otherwise use the radio altimeter's closure rate, then the fresh pre-contact vertical-speed estimate, and label the source (`touchdown_rate_source`). The VS row is an alternative, not an additional mandatory threshold. If neither measurement is valid, classification is unknown. Emit once per landing episode; re-arm with TOUCHDOWN. Preserve bounce/contact evidence separately. | Event rule | Application | Required |

### `REVERSERS_DEPLOYED` — Reversers Deployed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Reverser extension exceeds 2% on at least one installed engine. | `reverser_extension_pct[i]` | `TURB ENG REVERSE NOZZLE PERCENT:index`; percent; 0..100 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold 0.5 seconds after the opposite confirmed state. Deployment uses any engine; stow requires all installed reversers. Record which engines qualify. Re-arm after the opposite event. Engines without reversers are excluded by the aircraft capability profile. | Event rule | Application | Required |

### `REVERSERS_STOWED` — Reversers Stowed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Reverser extension is at most 0.1% on all installed engines. | `reverser_extension_pct[i]` | `TURB ENG REVERSE NOZZLE PERCENT:index`; percent; 0..100 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold 0.5 seconds after the opposite confirmed state. Deployment uses any engine; stow requires all installed reversers. Record which engines qualify. Re-arm after the opposite event. Engines without reversers are excluded by the aircraft capability profile. | Event rule | Application | Required |

### `TAXI_IN_STARTED` — Taxi In Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A TOUCHDOWN episode has been confirmed; no renewed departure attempt. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is above 3 and at most 30 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is released. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | All rows hold 3 seconds. Once per arrival taxi segment. Stops do not re-arm. This may begin during slow runway rollout; it does not prove runway vacation. | Event rule | Application | Required |

### `TAXI_IN_ENDED` — Taxi In Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| An arrival taxi segment is active. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is below 0.5 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is set. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Beacon switch remains on. | `beacon_on` | `LIGHT BEACON`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| At least one installed engine remains running. | `engine_running[i]` | `ENG COMBUSTION:index`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Evaluate only installed engines. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Hold all conditions for 10 seconds: an on-blocks candidate, timestamped at its onset. It is confirmed when the engines are shut down at that stop (PARKED_AT_GATE) or the recording ends, and dropped if the aircraft moves on (more than 3 kt for 3 s) - a brake-set stop on the taxiway isn't on-blocks; dropped stops are counted in `intermediate_stops` (rule 3.4). If the engines are shut down within 10 seconds of stopping, place it when the brake was set in that stop. If engines/beacon are already off, this event may be absent; do not fabricate it. If the parking brake can't be read, place this event at the start of the final standstill that ends in PARKED_AT_GATE, provided an engine was still running then. | Event rule | Application | Required |

### `PARKED_AT_GATE` — Parked At Gate

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A landing episode has occurred in this leg. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is below 0.5 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is set - or was set at this stop with an engine running (an on-blocks candidate); it may be released once the chocks are in. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| All installed engines report not running. | `engine_running[i]` | `ENG COMBUSTION:index`; Bool; each installed engine ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | All required conditions hold for 10 seconds after landing (engine shutdown on blocks). Emit once per parking episode; actual gate location is unconfirmed. The beacon is not required here; FLIGHT_COMPLETED follows once the beacon is also off. | Event rule | Application | Required |

### `FLIGHT_COMPLETED` — Flight Completed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A landing episode has occurred in this leg. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed is below 0.5 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Parking brake is set, or the aircraft is already parked (PARKED_AT_GATE): releasing it after the chocks are in doesn't matter. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| All installed engines report not running. | `engine_running[i]` | `ENG COMBUSTION:index`; Bool; each installed engine ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Beacon switch is off. | `beacon_on` | `LIGHT BEACON`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | All rows hold 10 seconds. Emit once per flight leg, even if PARKED_AT_GATE confirms at the same time. Completing the flight starts a new departure cycle (AIRCRAFT_READY, pushback and taxi-out re-arm); SESSION_ENDED remains independent. | Event rule | Application | Required |

### `SESSION_ENDED` — Session Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The stop request is accepted and the session is finalized. | `session_end` | No simulator variable; recorder lifecycle record | Recorder metadata | Application lifecycle | Required |
| **Event trigger** | — | Emit once on successful finalization. A crash or missing end record is an incomplete recording, not a fabricated session end. A new session re-arms. | Event rule | Application | Required |

## Essential events — Aircraft systems used throughout the flight

### `APU_START` — Apu Start

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| APU speed is at least 95%. | `apu_rpm_fraction` | `APU PCT RPM`; Percent Over 100; threshold 0.95 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Electrics_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use aircraft APU running/available state if the standard RPM is not faithful. | `apu_running` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative; requires its own verified state semantics |
| **Event trigger** | — | Require a previously observed speed below 90%, followed by at least 95% for 3 seconds. If the first observed state is already running, record it in AIRCRAFT_LOADED only. A verified aircraft running flag is an alternative to RPM, not an additional requirement. | Event rule | Application | Required |

### `APU_SHUTDOWN` — Apu Shutdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| APU speed is at most 1%. | `apu_rpm_fraction` | `APU PCT RPM`; Percent Over 100; threshold 0.01 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Electrics_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use aircraft APU running/available state if the standard RPM is not faithful. | `apu_running` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative; requires its own verified state semantics |
| **Event trigger** | — | After a confirmed running state, including Running recorded in AIRCRAFT_LOADED, require RPM at or below 1% for 3 seconds. No earlier APU_START event is required. Re-arm after running is observed again. A verified aircraft flag may replace RPM. | Event rule | Application | Required |

### `APU_BLEED_ON` — Apu Bleed On

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| APU bleed-enabled flag becomes true. | `apu_bleed_enabled` | `BLEED AIR APU`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Electrics_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for 1 second. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `APU_BLEED_OFF` — Apu Bleed Off

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| APU bleed-enabled flag becomes false. | `apu_bleed_enabled` | `BLEED AIR APU`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Electrics_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for 1 second. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `ENGINE_1_START` — Engine 1 Start

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 1 combustion flag becomes true. | `engine_1_running` | `ENG COMBUSTION:1`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `ENGINE_1_SHUTDOWN` — Engine 1 Shutdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 1 combustion flag becomes false **on the ground** and the stop isn't a failure (rule 3.4: a fire, the sim's failure flag, fuel below 50 kg or the Fenix master still ON make it `ENGINE_1_FAILURE`; faster than 40 kt it is judged as in the air). In the air: `ENGINE_1_FAILURE` or `ENGINE_1_SHUTDOWN_IN_FLIGHT`. | `engine_1_running` | `ENG COMBUSTION:1`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `ENGINE_2_START` — Engine 2 Start

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 2 combustion flag becomes true. | `engine_2_running` | `ENG COMBUSTION:2`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `ENGINE_2_SHUTDOWN` — Engine 2 Shutdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 2 combustion flag becomes false **on the ground** and the stop isn't a failure (rule 3.4: a fire, the sim's failure flag, fuel below 50 kg or the Fenix master still ON make it `ENGINE_2_FAILURE`; faster than 40 kt it is judged as in the air). In the air: `ENGINE_2_FAILURE` or `ENGINE_2_SHUTDOWN_IN_FLIGHT`. | `engine_2_running` | `ENG COMBUSTION:2`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `ENGINE_3_START` — Engine 3 Start

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 3 combustion flag becomes true. | `engine_3_running` | `ENG COMBUSTION:3`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. Do not subscribe or emit when engine_count < 3. Not applicable to the two-engine Fenix A320. | Event rule | Application | Required |

### `ENGINE_3_SHUTDOWN` — Engine 3 Shutdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 3 combustion flag becomes false **on the ground** and the stop isn't a failure (rule 3.4: a fire, the sim's failure flag, fuel below 50 kg or the Fenix master still ON make it `ENGINE_3_FAILURE`; faster than 40 kt it is judged as in the air). In the air: `ENGINE_3_FAILURE` or `ENGINE_3_SHUTDOWN_IN_FLIGHT`. | `engine_3_running` | `ENG COMBUSTION:3`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. Do not subscribe or emit when engine_count < 3. Not applicable to the two-engine Fenix A320. | Event rule | Application | Required |

### `ENGINE_4_START` — Engine 4 Start

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 4 combustion flag becomes true. | `engine_4_running` | `ENG COMBUSTION:4`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. Do not subscribe or emit when engine_count < 4. Not applicable to the two-engine Fenix A320. | Event rule | Application | Required |

### `ENGINE_4_SHUTDOWN` — Engine 4 Shutdown

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine 4 combustion flag becomes false **on the ground** and the stop isn't a failure (rule 3.4: a fire, the sim's failure flag, fuel below 50 kg or the Fenix master still ON make it `ENGINE_4_FAILURE`; faster than 40 kt it is judged as in the air). In the air: `ENGINE_4_FAILURE` or `ENGINE_4_SHUTDOWN_IN_FLIGHT`. | `engine_4_running` | `ENG COMBUSTION:4`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested combustion state is observed for 2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. Do not subscribe or emit when engine_count < 4. Not applicable to the two-engine Fenix A320. | Event rule | Application | Required |

### `PARKING_BRAKE_RELEASED` — Parking Brake Released

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Parking brake is released. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested brake state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `PARKING_BRAKE_SET` — Parking Brake Set

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Parking brake is set. | `parking_brake_set` | `BRAKE PARKING POSITION`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested brake state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `GEAR_UP` — Gear Up

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Gear handle reaches 0 (up). | `gear_handle` | `GEAR HANDLE POSITION`; Percent Over 100; 0..1 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested endpoint is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `GEAR_DOWN` — Gear Down

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Gear handle reaches 1 (down). | `gear_handle` | `GEAR HANDLE POSITION`; Percent Over 100; 0..1 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested endpoint is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `FLAPS_0` — Flaps 0

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The handle index changes to the validated index for detent 0. | `flap_handle_index` | `FLAPS HANDLE INDEX:index`; number; validate binding/index for installed aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Translate the handle index using a verified aircraft detent map. | `flap_detent_map` | Recorded observations / event history | Derived | Application | Required |
| **Event trigger** | — | Use standard handle + verified map, OR a verified aircraft lever source; never require both. Confirm a change from a different known detent for 0.5 seconds in the air, 5 seconds on the ground (a lever sweep is one selection). Re-arm when another detent is confirmed. | Event rule | Application | Required |

### `FLAPS_1` — Flaps 1

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The handle index changes to the validated index for detent 1. | `flap_handle_index` | `FLAPS HANDLE INDEX:index`; number; validate binding/index for installed aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Translate the handle index using a verified aircraft detent map. | `flap_detent_map` | Recorded observations / event history | Derived | Application | Required |
| Use a verified lever-position source only if the standard handle cannot represent this detent. | `flap_lever_detent` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative required only if standard handle is unsuitable |
| **Event trigger** | — | Use standard handle + verified map, OR a verified aircraft lever source; never require both. Confirm a change from a different known detent for 0.5 seconds in the air, 5 seconds on the ground (a lever sweep is one selection). Re-arm when another detent is confirmed. | Event rule | Application | Required |

### `FLAPS_2` — Flaps 2

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The handle index changes to the validated index for detent 2. | `flap_handle_index` | `FLAPS HANDLE INDEX:index`; number; validate binding/index for installed aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Translate the handle index using a verified aircraft detent map. | `flap_detent_map` | Recorded observations / event history | Derived | Application | Required |
| Use a verified lever-position source only if the standard handle cannot represent this detent. | `flap_lever_detent` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative required only if standard handle is unsuitable |
| **Event trigger** | — | Use standard handle + verified map, OR a verified aircraft lever source; never require both. Confirm a change from a different known detent for 0.5 seconds in the air, 5 seconds on the ground (a lever sweep is one selection). Re-arm when another detent is confirmed. | Event rule | Application | Required |

### `FLAPS_3` — Flaps 3

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The handle index changes to the validated index for detent 3. | `flap_handle_index` | `FLAPS HANDLE INDEX:index`; number; validate binding/index for installed aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Translate the handle index using a verified aircraft detent map. | `flap_detent_map` | Recorded observations / event history | Derived | Application | Required |
| Use a verified lever-position source only if the standard handle cannot represent this detent. | `flap_lever_detent` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative required only if standard handle is unsuitable |
| **Event trigger** | — | Use standard handle + verified map, OR a verified aircraft lever source; never require both. Confirm a change from a different known detent for 0.5 seconds in the air, 5 seconds on the ground (a lever sweep is one selection). Re-arm when another detent is confirmed. | Event rule | Application | Required |

### `FLAPS_FULL` — Flaps Full

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The handle index changes to the validated index for detent FULL. | `flap_handle_index` | `FLAPS HANDLE INDEX:index`; number; validate binding/index for installed aircraft ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Translate the handle index using a verified aircraft detent map. | `flap_detent_map` | Recorded observations / event history | Derived | Application | Required |
| Use a verified lever-position source only if the standard handle cannot represent this detent. | `flap_lever_detent` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Alternative required only if standard handle is unsuitable |
| **Event trigger** | — | Use standard handle + verified map, OR a verified aircraft lever source; never require both. Confirm a change from a different known detent for 0.5 seconds in the air, 5 seconds on the ground (a lever sweep is one selection). Re-arm when another detent is confirmed. | Event rule | Application | Required |

### `SPOILERS_ARMED` — Spoilers Armed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Armed flag becomes true. | `spoilers_armed` | `SPOILERS ARMED`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `SPOILERS_DISARMED` — Spoilers Disarmed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Armed flag becomes false. | `spoilers_armed` | `SPOILERS ARMED`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `SPOILERS_DEPLOYED` — Spoilers Deployed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Left spoiler is above 2% extension. | `spoiler_left_fraction` | `SPOILERS LEFT POSITION`; Percent Over 100; thresholds 0.02 / 0.001 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Right spoiler is above 2% extension. | `spoiler_right_fraction` | `SPOILERS RIGHT POSITION`; Percent Over 100; thresholds 0.02 / 0.001 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | The symmetric extension, min(left, right), above 2% for 0.5 seconds triggers deployment, from the opposite confirmed state; a one-sided roll-spoiler deflection doesn't count. Re-arm after the opposite event. Values between thresholds retain the prior state. The logger records spoiler position in percent (0–100), so the thresholds are 2 and 0.1. | Event rule | Application | Required |

### `SPOILERS_RETRACTED` — Spoilers Retracted

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Left spoiler is at or below 0.1% extension. | `spoiler_left_fraction` | `SPOILERS LEFT POSITION`; Percent Over 100; thresholds 0.02 / 0.001 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Right spoiler is at or below 0.1% extension. | `spoiler_right_fraction` | `SPOILERS RIGHT POSITION`; Percent Over 100; thresholds 0.02 / 0.001 ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | The symmetric extension, min(left, right), at or below 0.1% for 0.5 seconds is required for retraction, from the opposite confirmed state. Re-arm after the opposite event. Values between thresholds retain the prior state. | Event rule | Application | Required |

### `AP1_ENGAGED` — Ap1 Engaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Actual AP1 engagement state becomes true. | `ap1_engaged` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Required |
| **Event trigger** | — | Require a known opposite state, then the verified target state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `AP1_DISENGAGED` — Ap1 Disengaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Actual AP1 engagement state becomes false. | `ap1_engaged` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Required |
| **Event trigger** | — | Require a known opposite state, then the verified target state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `AP2_ENGAGED` — Ap2 Engaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Actual AP2 engagement state becomes true. | `ap2_engaged` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Required |
| **Event trigger** | — | Require a known opposite state, then the verified target state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `AP2_DISENGAGED` — Ap2 Disengaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Actual AP2 engagement state becomes false. | `ap2_engaged` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Required |
| **Event trigger** | — | Require a known opposite state, then the verified target state is observed for 0.5 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `AUTOTHRUST_ENGAGED` — Autothrust Engaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Generic autothrottle active flag becomes true. | `autothrottle_active` | `AUTOTHROTTLE ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Standard candidate; use only after semantic validation |
| **Event trigger** | — | After a known inactive state, require AUTOTHROTTLE ACTIVE = true for 0.5 seconds. Use for Fenix only after confirming it represents active thrust control. Initial active state is recorded as a snapshot, not engagement. | Event rule | Application | Required |

### `AUTOTHRUST_DISENGAGED` — Autothrust Disengaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Generic autothrottle active flag becomes false; insufficient alone to prove fully disengaged. | `autothrottle_active` | `AUTOTHROTTLE ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Standard candidate; use only after semantic validation |
| Confirm the autothrust system is OFF, not merely armed. | `autothrust_state` | Mapping required; exact source not verified | Aircraft-specific if standard data cannot distinguish OFF | Verified aircraft interface | Required for full disengagement |
| **Event trigger** | — | A true-to-false active flag alone cannot distinguish armed from fully off. Emit full disengagement only with a verified OFF state; otherwise leave this event unresolved rather than infer it from false. | Event rule | Application | Required |

## Essential events — Simulator and connection

### `SIM_PAUSED` — Sim Paused

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Pause flags change from zero to nonzero. | `pause_flags` | `Pause_EX1`; bitmask | Standard system event | SimConnect system-event subscription | Required |
| **Event trigger** | — | Emit immediately on a known transition; first notification is baseline. Bits 1, 2, 4 and 8 all count as paused, including active pause. A change between two nonzero masks is context only. Re-arm on the opposite transition. If Pause_EX1 is unavailable, use Pause boolean and record reduced detail. | Event rule | Application | Required |

### `SIM_RESUMED` — Sim Resumed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Pause flags change from nonzero to zero. | `pause_flags` | `Pause_EX1`; bitmask | Standard system event | SimConnect system-event subscription | Required |
| **Event trigger** | — | Emit immediately on a known transition; first notification is baseline. Bits 1, 2, 4 and 8 all count as paused, including active pause. A change between two nonzero masks is context only. Re-arm on the opposite transition. If Pause_EX1 is unavailable, use Pause boolean and record reduced detail. | Event rule | Application | Required |

### `SIM_CONNECTION_LOST` — Sim Connection Lost

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Provider reports QUIT or a terminal transport/dispatch failure after an established connection. | `simconnect_connection_state` | No simulator variable; recorder lifecycle record | Recorder metadata | Application lifecycle | Required |
| **Event trigger** | — | Emit immediately once per connection transition. Restore requires a prior loss, not the first connection. Re-baseline all simulator inputs after restoration. Silence alone raises data-quality warnings, not this event; SimStop or pause is not a disconnect. | Event rule | Application | Required |

### `SIM_CONNECTION_RESTORED` — Sim Connection Restored

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Provider reports a new successful OPEN handshake after a recorded loss. | `simconnect_connection_state` | No simulator variable; recorder lifecycle record | Recorder metadata | Application lifecycle | Required |
| **Event trigger** | — | Emit immediately once per connection transition. Restore requires a prior loss, not the first connection. Re-baseline all simulator inputs after restoration. Silence alone raises data-quality warnings, not this event; SimStop or pause is not a disconnect. | Event rule | Application | Required |

## Non-essential events — Departure, approach and landing

### `REJECTED_TAKEOFF` — Rejected Takeoff

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| TAKEOFF_ROLL_STARTED is active and LIFTOFF has not occurred. | `event_history` | Recorded observations / event history | Derived | Application | Required |
| Aircraft is on the ground. | `on_ground` | `SIM ON GROUND`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Ground speed falls below 30 knots after previously reaching at least 80 knots. | `ground_speed_kt` | `GROUND VELOCITY`; knots (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Every installed engine has N1 below 50%. | `engine_n1_pct[i]` | `TURB ENG N1:index`; percent ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Use only installed engines; Fenix A320 has engines 1 and 2. | `engine_count` | `NUMBER OF ENGINES`; number ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Record wheel RPM decreasing during the rejected roll. | `main_wheel_rpm` | `LEFT WHEEL RPM / RIGHT WHEEL RPM`; rpm ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence |
| Record whether automatic rejected-takeoff braking is active during deceleration. | `rto_brakes_active` | `REJECTED TAKEOFF BRAKES ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Supporting evidence; validate aircraft response |
| **Event trigger** | — | After a recorded roll that reached at least 80 knots, confirm ground speed below 30 knots and all installed engines below 50% N1 for 3 seconds, without liftoff. Emit once per rejected attempt. Brake activation corroborates but is not mandatory: manual braking can reject a takeoff, and automatic braking may have ended by confirmation. Low-speed rejected rolls below 80 knots do not qualify under this selected policy. | Event rule | Application | Required |

### `GLIDESLOPE_CAPTURED` — Glideslope Captured

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| The actual guidance state changes into the named capture/active state. | `glideslope_captured` | Mapping required; exact name and value meaning unverified | Aircraft-specific | Verified aircraft interface; SimConnect for exposed LVARs | Required for exact Fenix annunciation |
| Generic guidance flag can corroborate; it must not replace exact aircraft mode without validation. | `glideslope_captured_generic` | `AUTOPILOT GLIDESLOPE ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_AutopilotAssistant_Variables.htm)) | Standard SimVar | SimConnect | Optional candidate |
| **Event trigger** | — | Require known inactive/other mode, then target mode for 0.5 seconds. Emit once; re-arm when mode is left. An armed mode or tuned ILS signal alone is insufficient. | Event rule | Application | Required |

### `LANDING_GEAR_DAMAGED` — Landing Gear Damaged

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Gear overspeed-damage flag changes from false to true. | `gear_damage_by_speed` | `GEAR DAMAGE BY SPEED`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm)) | Standard SimVar | SimConnect | Required |
| If touchdown has occurred, attach its time as context only; touchdown is not a trigger or a proven cause. | `last_touchdown` | Recorded observations / event history | Calculated | Application | Optional context |
| **Event trigger** | — | Emit once on a newly observed damage flag. If already true at startup, record existing damage in AIRCRAFT_LOADED instead. This identifies speed-related damage only; it cannot detect every gear failure or establish hard-landing damage. | Event rule | Application | Required |

## Non-essential events — Warnings and simulator controls

### `OVERSPEED_STARTED` — Overspeed Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Warning flag becomes true. | `overspeed_warning` | `OVERSPEED WARNING`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the target warning state is observed for 0.2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `STALL_WARNING_STARTED` — Stall Warning Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Warning flag becomes true. | `stall_warning` | `STALL WARNING`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the target warning state is observed for 0.2 seconds. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `EXCESSIVE_BANK_STARTED` — Excessive Bank Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Absolute bank angle is above 33 degrees. | `bank_deg` | `PLANE BANK DEGREES`; degrees (requested) ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| Aircraft is airborne. | `on_ground` | `SIM ON GROUND`; Bool = false ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Miscellaneous_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Both rows hold 2 seconds. START requires a known non-excessive state; END (`EXCESSIVE_BANK_ENDED`) requires an active episode and bank below 30 degrees for 2 seconds. The 30–33 degree band retains the prior state. Re-arm after the opposite event; landing closes the episode without fabricating an airborne clearance. | Event rule | Application | Required |

### `SLEW_MODE_STARTED` — Slew Mode Started

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Slew-active flag becomes true. | `slew_active` | `IS SLEW ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for one fresh observation. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

### `SLEW_MODE_ENDED` — Slew Mode Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Slew-active flag becomes false. | `slew_active` | `IS SLEW ACTIVE`; Bool ([SDK](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Misc_Variables.htm)) | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Require a known opposite state, then the requested flag state is observed for one fresh observation. Emit once; re-arm after the opposite state is confirmed. Initial readings are a baseline. | Event rule | Application | Required |

## Events added in rule version 2.0

These events were in `eventslist.md` without a rule. Each follows the same baseline/confirmation conventions as the rules above.

### `LOC_CAPTURED` — Localizer Captured

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Lateral approach guidance is captured (within ~5° of the tuned localizer with approach mode engaged). | `approach_captured` | `AUTOPILOT APPROACH CAPTURED`; Bool | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | After a known not-captured state, captured for 0.5 seconds. Emit once per capture; re-arm when capture is lost. **Unsupported on the Fenix A320**: it doesn't drive this SimVar and no verified capture variable is recorded. | Event rule | Application | Required |

### `APPROACH_MODE_ACTIVE` — Approach Mode Active

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Approach mode is selected (Fenix: APPR pushbutton light on). | `approach_mode` | Fenix: `L:I_FCU_APPR`; other aircraft: `AUTOPILOT APPROACH ACTIVE`; Bool | Aircraft-specific / Standard SimVar | SimConnect | Required |
| **Event trigger** | — | After a known off state, on for 0.5 seconds. Emit once per activation; re-arm when the mode is deselected. On Airbus this means APPR is armed or engaged, not that the localizer/glideslope are captured. | Event rule | Application | Required |

### `OVERSPEED_ENDED` — Overspeed Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Overspeed warning flag becomes false after OVERSPEED_STARTED. | `overspeed_warning` | `OVERSPEED WARNING`; Bool | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Off for 0.2 seconds after a confirmed overspeed. Details: `overspeed_duration_s`. | Event rule | Application | Required |

### `STALL_WARNING_ENDED` — Stall Warning Ended

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Stall warning flag becomes false after STALL_WARNING_STARTED. | `stall_warning` | `STALL WARNING`; Bool | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | Off for 0.2 seconds after a confirmed stall warning. Details: `stall_warning_duration_s`. | Event rule | Application | Required |

### `ENGINE_1_FAILURE` … `ENGINE_4_FAILURE` — Engine Failure

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine n combustion flag becomes false while airborne — or on the ground with hard evidence (rule 3.4: fire, sim failure flag, fuel below 50 kg, Fenix master still ON; faster than 40 kt also a generic fuel valve still open). | `eng_combustion_n`, `on_ground_state`, `ground_speed_kt` | `ENG COMBUSTION:n`, `SIM ON GROUND`; Bool | Standard SimVar | SimConnect | Required |
| Fire on that engine within 120 s before. | `eng_on_fire_n`; Fenix `fenix_eng_fire_light_n` | `ENG ON FIRE:n`; `L:I_ENG_FIRE_n` | Standard SimVar / Fenix L-var | SimConnect | Optional |
| Sim failure flag within 5 s before. | `eng_failed_n` | `ENG FAILED:n`; Bool | Standard SimVar | SimConnect | Optional |
| Fuel control still ON (flameout). | Fenix `fenix_eng_master_n`, else `eng_fuel_valve_n` | `L:S_ENG_MASTER_n`; `GENERAL ENG FUEL VALVE:n` | Fenix L-var / Standard SimVar | SimConnect | Optional (trusted once seen ON while the engine ran) |
| **Event trigger** | — | Off for 2 s in the air and explained by fire, sim failure, fuel on board < 50 kg, or the fuel control still on. Details: `cause` (`fire`, `simulated_failure`, `fuel_exhaustion`, `flameout`), `fuel_control`, `fuel_control_signal`, `fire_signal`, `fuel_on_board_kg`, `other_engines_running`, `engine_observed_running_duration_s`. | Event rule | Application | Required |

### `ENGINE_1_SHUTDOWN_IN_FLIGHT` … `ENGINE_4_SHUTDOWN_IN_FLIGHT` — Engine Shutdown In Flight

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine n combustion flag becomes false while airborne, with its fuel control OFF - or with no trusted fuel-control signal. | as for `ENGINE_n_FAILURE` | | | | |
| **Event trigger** | — | Off for 2 s in the air, no fire / sim failure / fuel exhaustion. Details as for `ENGINE_n_FAILURE`; `cause` is `crew_shutdown` or `undetermined`. | Event rule | Application | Required |

### `ENGINE_1_RELIGHT` … `ENGINE_4_RELIGHT` — Engine Relight

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Engine n combustion flag becomes true while airborne. | `eng_combustion_n`, `on_ground_state` | `ENG COMBUSTION:n`, `SIM ON GROUND`; Bool | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | On for 2 s in the air (replaces `ENGINE_n_START`). Details: `seconds_since_engine_stopped` (null if the stop wasn't recorded). | Event rule | Application | Required |

### `GPWS_WARNING` — GPWS Warning

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| GPWS warning flag becomes true. | `gpws_warning` | `GPWS WARNING`; Bool | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | After a known off state, on for 0.2 seconds. Emit once per warning; re-arm when it clears. Not yet validated on the Fenix A320 (its EGPWS may not drive the SimVar). | Event rule | Application | Required |

### `TCAS_TA` / `TCAS_RA` — TCAS Traffic / Resolution Advisory

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| A traffic or resolution advisory is issued. | — | MSFS 2020 exposes no TCAS advisory state through SimConnect | — | — | Unsupported |
| **Event trigger** | — | Not emitted. The parser lists both as unsupported in the processing report. | Event rule | Application | Unsupported |

### `SIM_RATE_CHANGED` — Sim Rate Changed

| Rule | Variable | Simulator source and unit | Source type | Access | Requirement |
| --- | --- | --- | --- | --- | --- |
| Simulation rate differs from the previous known rate. | `sim_rate` | `SIMULATION RATE`; number | Standard SimVar | SimConnect | Required |
| **Event trigger** | — | First reading is the baseline; emit on the first fresh observation of a different rate. Details: `sim_rate`, `previous_sim_rate`. | Event rule | Application | Required |

### `SESSION_ENDED` and connection events — recorder lifecycle

The logger saves a `session` record in `flight_log_<start>.snapshot.json`: `flight_uuid`, `recorder_started_at_utc`, `ended_at_utc`, `end_reason` (`stopped`, `sim_closed`, `connection_lost`), `finalized`, and `connection_events` (`lost_at_utc`, `reason`, `restored_at_utc`).

* `SIM_CONNECTION_LOST`: the sim sent QUIT (`reason: sim_closed`; the recording then ends), or SimConnect refused 3 requests in a row (`reason: transport_failure`; the logger keeps the recording open and waits up to `RECONNECT_GRACE_MINUTES` for the sim to return).
* `SIM_CONNECTION_RESTORED`: a new connection opened after a recorded loss; logging continues in the same file. Details: `connection_outage_duration_s`.
* `SESSION_ENDED`: only when `finalized` is true. A crash or closed window leaves `finalized: false`, and the parser reports the recording as incomplete instead of inventing an end.
