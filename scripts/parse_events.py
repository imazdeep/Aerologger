"""
Flight Event Parser
===================

Reads a raw flight log written by `msfs_telemetry_logger.py` (plus its
`.snapshot.json`, when there is one) and writes the flight's events as a CSV
ready for upload to Supabase, following:

  * docs/eventslist.md         - which events exist
  * docs/event_rules.md        - how each one is detected (rule version below)
  * docs/eventscsv_schema.md   - the CSV columns, JSON details and validation

Outputs - in the flight's processed folder (<key>_events.csv, <key>_events_report.json)
for flights recorded in Documents/Aerologger, or in dummy_data/processed/ for older logs:
  * events CSV       - one row per event occurrence, every column filled
  * events report    - processing report: rule version, data sources,
                       incomplete events, unsupported events, methods

The raw log is only read, never changed. Events are detected from the raw log
rather than the processed CSV because the rules need values the processed CSV
leaves out (beacon, engine combustion, reversers...).

How to use it
-------------
    python scripts/parse_events.py                     # every finished log (old and new folders)
    python scripts/parse_events.py flight_log_X.csv    # one or more specific logs

Only the Python standard library is used.
"""

import argparse
import csv
import hashlib
import itertools
import json
import math
import operator
import statistics
import sys
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airport_database import AirportDatabase, runway_key  # noqa: E402  (airports and runways, database/)


# =============================================================================
# SETTINGS
# =============================================================================

PROJECT_DIR = Path(__file__).resolve().parent.parent
LOG_DIRECTORY = PROJECT_DIR / "dummy_data"      # older logs (flight_log_*.csv) live here...
OUTPUT_DIRECTORY = LOG_DIRECTORY / "processed"  # ...and their events go here
# Flights recorded by the logger now (LOG_DIRECTORY in msfs_telemetry_logger.py):
# <flight>\logs\<key>_flightlog.csv + <key>_snapshot.json -> <flight>\processed\<key>_events.csv
FLIGHTS_DIRECTORY = Path.home() / "Documents" / "Aerologger"
# OurAirports airports.csv / runways.csv: which airport and runway a takeoff or landing used.
AIRPORT_DATABASE_DIRECTORY = PROJECT_DIR / "database"
FLIGHT_LOG_SUFFIX = "_flightlog.csv"

RULE_VERSION = "3.6"                 # docs/event_rules.md "Rule version"
SCHEMA_VERSION = "events-csv-1.0"    # docs/eventscsv_schema.md "Proposed CSV header"

RAW_LOG_PATTERN = "flight_log_*.csv"
IN_PROGRESS_SUFFIX = ".inprogress.csv"
SNAPSHOT_SUFFIX = ".snapshot.json"

# Event record IDs are UUIDv5 values in this namespace, so re-processing the
# same flight with the same rules gives the same IDs (no duplicate uploads).
EVENT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://aerologger.local/events")

CSV_HEADER = ["event_record_id", "flight_id", "event_sequence", "event_id", "event_name",
              "sim_timestamp_utc", "recorded_at_utc", "flight_phase", "latitude", "longitude",
              "altitude_msl_ft", "ias_kt", "ground_speed_kt", "vertical_speed_fpm",
              "heading_true_deg", "details"]

FT_S_TO_KT = 0.592483801            # feet per second -> knots
EARTH_RADIUS_NM = 3440.065
NM_TO_M = 1852.0
STANDARD_GRAVITY = 9.80665          # m/s^2


# =============================================================================
# EVENT CATALOGUE - ids, labels, and the fixed order used to break ties
# =============================================================================

EVENTS = [
    ("SESSION_STARTED", "Session Started"),
    ("AIRCRAFT_LOADED", "Aircraft Loaded"),
    ("SIM_CONNECTION_RESTORED", "Sim Connection Restored"),
    ("SIM_RESUMED", "Sim Resumed"),
    ("SLEW_MODE_ENDED", "Slew Mode Ended"),
    ("SIM_RATE_CHANGED", "Sim Rate Changed"),
    ("APU_START", "APU Start"),
    ("APU_BLEED_ON", "APU Bleed On"),
    ("REFUELING", "Refueling"),
    ("DEFUELING", "Defueling"),
    ("AIRCRAFT_READY", "Aircraft Ready"),
    ("PARKING_BRAKE_RELEASED", "Parking Brake Released"),
    ("PUSHBACK_STARTED", "Pushback Started"),
    ("PUSHBACK_ENDED", "Pushback Ended"),
    *[(f"ENGINE_{i}_START", f"Engine {i} Start") for i in range(1, 5)],
    ("APU_BLEED_OFF", "APU Bleed Off"),
    ("APU_SHUTDOWN", "APU Shutdown"),
    ("FLAPS_0", "Flaps 0"), ("FLAPS_1", "Flaps 1"), ("FLAPS_2", "Flaps 2"),
    ("FLAPS_3", "Flaps 3"), ("FLAPS_FULL", "Flaps Full"),
    ("SPOILERS_ARMED", "Spoilers Armed"),
    ("TAXI_OUT_STARTED", "Taxi Out Started"),
    ("TAXI_OUT_ENDED", "Taxi Out Ended"),
    ("TAKEOFF_ROLL_STARTED", "Takeoff Roll Started"),
    ("TAKEOFF_FUEL_BELOW_MINIMUM", "Takeoff Fuel Below Minimum"),
    ("AUTOTHRUST_ENGAGED", "Autothrust Engaged"),
    ("REJECTED_TAKEOFF", "Rejected Takeoff"),
    ("LIFTOFF", "Liftoff"),
    ("OVERWEIGHT_TAKEOFF", "Overweight Takeoff"),
    ("GEAR_UP", "Gear Up"),
    ("INITIAL_CLIMB", "Initial Climb"),
    ("AP1_ENGAGED", "AP1 Engaged"), ("AP2_ENGAGED", "AP2 Engaged"),
    ("TOC", "Top of Climb"),
    ("CRUISE", "Cruise"),
    ("TOD", "Top of Descent"),
    ("DESCENT", "Descent"),
    ("APPROACH_MODE_ACTIVE", "Approach Mode Active"),
    ("LOC_CAPTURED", "Localizer Captured"),
    ("GLIDESLOPE_CAPTURED", "Glideslope Captured"),
    ("GEAR_DOWN", "Gear Down"),
    ("FINAL_APPROACH", "Final Approach"),
    ("UNSTABLE_APPROACH", "Unstable Approach"),
    ("GO_AROUND", "Go Around"),
    ("AP1_DISENGAGED", "AP1 Disengaged"), ("AP2_DISENGAGED", "AP2 Disengaged"),
    ("TOUCHDOWN", "Touchdown"),
    ("HARD_LANDING", "Hard Landing"),
    ("OVERWEIGHT_LANDING", "Overweight Landing"),
    ("LANDING_BELOW_FINAL_RESERVE", "Landing Below Final Reserve Fuel"),
    ("DIVERSION", "Diversion"),
    ("SPOILERS_DEPLOYED", "Spoilers Deployed"),
    ("REVERSERS_DEPLOYED", "Reversers Deployed"),
    ("REVERSERS_STOWED", "Reversers Stowed"),
    ("SPOILERS_RETRACTED", "Spoilers Retracted"),
    ("SPOILERS_DISARMED", "Spoilers Disarmed"),
    ("AUTOTHRUST_DISENGAGED", "Autothrust Disengaged"),
    ("TAXI_IN_STARTED", "Taxi In Started"),
    ("TAXI_IN_ENDED", "Taxi In Ended"),
    ("PARKING_BRAKE_SET", "Parking Brake Set"),
    *[(f"ENGINE_{i}_SHUTDOWN", f"Engine {i} Shutdown") for i in range(1, 5)],
    ("PARKED_AT_GATE", "Parked At Gate"),
    ("FLIGHT_COMPLETED", "Flight Completed"),
    ("OVERSPEED_STARTED", "Overspeed Started"), ("OVERSPEED_ENDED", "Overspeed Ended"),
    ("STALL_WARNING_STARTED", "Stall Warning Started"),
    ("STALL_WARNING_ENDED", "Stall Warning Ended"),
    ("EXCESSIVE_BANK_STARTED", "Excessive Bank Started"),
    ("EXCESSIVE_BANK_ENDED", "Excessive Bank Ended"),
    *[(f"ENGINE_{i}_FAILURE", f"Engine {i} Failure") for i in range(1, 5)],
    *[(f"ENGINE_{i}_SHUTDOWN_IN_FLIGHT", f"Engine {i} Shutdown In Flight") for i in range(1, 5)],
    *[(f"ENGINE_{i}_RELIGHT", f"Engine {i} Relight") for i in range(1, 5)],
    ("GPWS_WARNING", "GPWS Warning"),
    ("TCAS_TA", "TCAS Traffic Advisory"), ("TCAS_RA", "TCAS Resolution Advisory"),
    ("LANDING_GEAR_DAMAGED", "Landing Gear Damaged"),
    ("SLEW_MODE_STARTED", "Slew Mode Started"),
    ("SIM_PAUSED", "Sim Paused"),
    ("SIM_CONNECTION_LOST", "Sim Connection Lost"),
    ("SESSION_ENDED", "Session Ended"),
]
EVENT_NAMES = dict(EVENTS)
EVENT_ORDER = {event_id: n for n, (event_id, _) in enumerate(EVENTS)}

# Flight phase "immediately after" each flight-sequence event (system events keep the phase).
PHASE_AFTER = {
    "AIRCRAFT_READY": "preflight", "PUSHBACK_STARTED": "pushback", "PUSHBACK_ENDED": "preflight",
    "TAXI_OUT_STARTED": "taxi_out", "TAXI_OUT_ENDED": "takeoff_roll",
    "TAKEOFF_ROLL_STARTED": "takeoff_roll", "REJECTED_TAKEOFF": "takeoff_roll",
    "LIFTOFF": "initial_climb", "INITIAL_CLIMB": "initial_climb", "TOC": "cruise",
    "CRUISE": "cruise", "TOD": "descent", "DESCENT": "descent",
    "FINAL_APPROACH": "final_approach", "GO_AROUND": "go_around", "TOUCHDOWN": "landing_roll",
    "HARD_LANDING": "landing_roll", "TAXI_IN_STARTED": "taxi_in", "TAXI_IN_ENDED": "taxi_in",
    "PARKED_AT_GATE": "parked", "FLIGHT_COMPLETED": "completed",
}
# TOD/DESCENT can be re-detected inside an approach or a go-around; they don't pull the phase back.
DESCENT_PHASE_FROM = {"unknown", "initial_climb", "climb", "cruise", "descent"}

# Events no SimConnect variable can detect (MSFS 2020 exposes no TCAS state).
ALWAYS_UNSUPPORTED = {"TCAS_TA": "MSFS 2020 exposes no TCAS advisory state through SimConnect.",
                      "TCAS_RA": "MSFS 2020 exposes no TCAS advisory state through SimConnect."}


# =============================================================================
# RULE THRESHOLDS (docs/event_rules.md, rule version 3.0)
# =============================================================================
# Heights called *_HEIGHT_FT are above the runway (departure runway after
# takeoff, landing runway on the approach), as flight-data monitoring measures
# them - not radio altitude, which jumps with the terrain underneath.

READY_HOLD_S = 1.0
PUSHBACK_GS_MIN_KT, PUSHBACK_GS_MAX_KT = 1.0, 10.0
PUSHBACK_BACKWARD_KT = -0.5          # longitudinal speed below this = moving backwards
PUSHBACK_HOLD_S = 3.0
PUSHBACK_END_HOLD_S = 3.0            # backward motion has stopped for this long
TAXI_OUT_GS_KT, TAXI_OUT_HOLD_S = 3.0, 3.0
TAKEOFF_N1_PCT, TAKEOFF_GS_KT, TAKEOFF_HOLD_S = 70.0, 50.0, 2.0
TAKEOFF_ROLL_SLOW_KT = 3.0           # roll onset is no earlier than the last time below this
LIFTOFF_GS_KT, LIFTOFF_VS_FPM, LIFTOFF_HOLD_S = 60.0, 100.0, 0.5
ROTATION_PITCH_DEG = 1.0             # nose up this much above the roll attitude = rotation started
ROTATION_BASELINE_IAS_KT = 80.0      # roll attitude is taken below this speed (nosewheel on the ground)
# INITIAL_CLIMB: climbing through 1,500 ft above the runway - gear up and past the
# usual thrust-reduction altitude. The initial_climb phase runs from liftoff to here.
INITIAL_CLIMB_HEIGHT_FT, INITIAL_CLIMB_VS_FPM, INITIAL_CLIMB_HOLD_S = 1500.0, 300.0, 5.0
INITIAL_CLIMB_END_HEIGHT_FT = 1500.0
CLIMB_VS_FPM, CLIMB_HOLD_S = 300.0, 30.0
TOC_MIN_ALT_FT, LEVEL_VS_FPM, TOC_LEVEL_HOLD_S = 3000.0, 150.0, 60.0
# A level-off that lasts this long before climbing on is the cruise (the later
# climb is a step climb); a shorter one was an intermediate level-off in the climb.
CRUISE_LEVEL_MIN_S = 300.0
CRUISE_MIN_RA_FT, CRUISE_ALT_BAND_FT, CRUISE_HOLD_S = 3000.0, 100.0, 120.0
TOD_VS_FPM, TOD_HOLD_S = -300.0, 10.0
DESCENT_VS_FPM, DESCENT_HOLD_S = -400.0, 10.0
# TOD/DESCENT must also lose this much altitude: a cruise wobble isn't a descent
# (+-300 ft is the altitude-deviation band).
DESCENT_CONFIRM_LOSS_FT = 500.0
DESCENT_REARM_VS_FPM, DESCENT_REARM_HOLD_S = -150.0, 60.0
FINAL_HEIGHT_FT, FINAL_VS_FPM, FINAL_IAS_KT, FINAL_HOLD_S = 2000.0, -100.0, 200.0, 5.0
FINAL_GEAR_UP_HEIGHT_FT = 1000.0     # below this, final approach is detected even with gear up
LOW_APPROACH_HEIGHT_FT, LOW_APPROACH_VS_FPM, LOW_APPROACH_HOLD_S = 2500.0, -300.0, 10.0
GO_AROUND_HEIGHT_FT, GO_AROUND_VS_FPM, GO_AROUND_HOLD_S = 2500.0, 500.0, 5.0
GO_AROUND_N1_PCT, GO_AROUND_N1_HOLD_S = 85.0, 2.0     # thrust to TOGA on an approach
APPROACH_HEIGHT_FT, APPROACH_HOLD_S = 5000.0, 5.0     # approach set up: configured (or APPR) below this
GO_AROUND_GEAR_UP_HOLD_S = 2.0                  # gear raised during an approach
GO_AROUND_APPR_OFF_HOLD_S = 10.0                # approach mode off while not descending (below -300 ft/min)
GO_AROUND_REARM_VS_FPM, GO_AROUND_REARM_HOLD_S = -300.0, 10.0
# Stabilised approach (Flight Safety Foundation ALAR / airline SOPs): by 1,000 ft
# (IMC) and 500 ft (VMC) above the runway - landing configuration, sink rate no
# more than 1,000 ft/min, speed within -5/+15 kt of the threshold speed (the
# speed crossing 50 ft, standing in for VAPP).
STABLE_GATES_FT = (1000.0, 500.0)
STABLE_MAX_SINK_FPM, STABLE_SINK_AVERAGE_S = 1000.0, 5.0
STABLE_SPEED_HIGH_KT, STABLE_SPEED_LOW_KT = 15.0, 5.0
THRESHOLD_HEIGHT_FT = 50.0
LANDING_FLAPS = {"FLAPS_3", "FLAPS_FULL"}
TOUCHDOWN_MIN_AIRBORNE_S, TOUCHDOWN_HOLD_S = 5.0, 0.5
TOUCHDOWN_REARM_RA_FT, TOUCHDOWN_REARM_HOLD_S = 50.0, 5.0
TOUCHDOWN_MATCH_WINDOW_S, TOUCHDOWN_VS_FRESH_S = 0.5, 0.2
# Touchdown rate (rule version 3.4): the sim's touchdown normal velocity - the speed the
# aircraft met the runway at, perpendicular to its surface, so a sloping runway counts - is
# preferred; else the radio altimeter's closure rate over this long before contact (the
# Airbus LOAD<15> report's measure); else the vertical speed.
TOUCHDOWN_RA_RATE_S = 0.5
TOUCHDOWN_G_WINDOW_S = 1.0           # peak load factor: from first contact to this long after the last
BOUNCE_WINDOW_S = 10.0               # back in the air this soon after touchdown = a bounce
TOUCHDOWN_WIND_S = 5.0               # wind averaged over this long before contact
LANDING_HEADING_S = 10.0             # runway heading taken over this much of the landing roll
RUNWAY_SLOPE_WINDOW_S = 1.0          # runway slope at the touchdown zone: radio altitude vs altitude, last second
RUNWAY_SLOPE_MIN_GS_KT = 20.0        # ...needs this much ground speed to be measured
# Airbus LOAD<15> (hard landing) report, which requires an inspection (AAIB Bulletin 1/2018,
# A319 G-EZAW): normal acceleration above 2.6 g, or radio-altimeter descent rate above
# 9 ft/s (540 ft/min) at touchdown; above the maximum landing weight 1.7 g or 6 ft/s.
HARD_LANDING_FPM, HARD_LANDING_G = 540.0, 2.6
OVERWEIGHT_HARD_LANDING_FPM, OVERWEIGHT_HARD_LANDING_G = 360.0, 1.7
# SimBrief plan checks (only when the logger saved the plan for this flight).
DIVERSION_DISTANCE_NM = 5.0         # landed further than this from the planned destination
AIRPORT_MATCH_NM = 5.0              # ...and within this of the alternate/origin = landed there
RUNWAY_HEADING_MATCH_DEG = 20.0     # heading on the roll within this of the planned runway course
# Airport and runway actually used (rule version 3.5): the runway in database/runways.csv whose
# centreline the roll was on - the last RUNWAY_ROLL_S of the takeoff roll, the first of the
# landing roll. If none can be told, the planned runway (when at the planned airport).
RUNWAY_ROLL_S = 10.0
SAME_AIRPORT_NM = 2.0               # two reference points this close are the same airport
TAXI_IN_GS_MIN_KT, TAXI_IN_GS_MAX_KT, TAXI_IN_HOLD_S = 3.0, 30.0, 3.0
# ICAO: the landing roll ends when the aircraft leaves the runway. Short gaps in
# the runway flag at intersections don't count.
RUNWAY_VACATED_GS_KT, RUNWAY_VACATED_HOLD_S = 40.0, 10.0
RUNWAY_FLAG_WAIT_S = 15.0            # runway flag never true this long after touchdown: use taxi speed
STOPPED_GS_KT = 0.5
TAXI_IN_END_HOLD_S, PARKED_HOLD_S, COMPLETED_HOLD_S = 10.0, 10.0, 10.0
MOVING_AGAIN_GS_KT, MOVING_AGAIN_HOLD_S = 3.0, 3.0
REJECT_GS_KT, REJECT_N1_PCT, REJECT_HOLD_S = 30.0, 50.0, 3.0
# The decision to reject: going back from N1 below TAKEOFF_N1_PCT to where the spool-down
# began (every engine's N1 falling at least this fast), at most REJECT_LOOKBACK_S earlier.
REJECT_SPOOL_DOWN_PCT_S, REJECT_LOOKBACK_S = 0.5, 10.0
RTO_STOPPED_KT, RTO_ANALYSIS_MAX_S = 1.0, 180.0   # stopped below this; look this far ahead
RTO_BRAKES_PCT, RTO_IDLE_N1_PCT = 50.0, 40.0
EXCESSIVE_BANK_DEG, EXCESSIVE_BANK_CLEAR_DEG, EXCESSIVE_BANK_HOLD_S = 33.0, 30.0, 2.0
# Refuelling / defuelling (instant EFB refuel or progressive, on any aircraft).
# Engines only take fuel out, and fuel on board never wobbles up by more than
# ~1.2 kg on its own, so a rise above its low point is fuel being added. A drop
# faster than the engines (fuel flow x margin, which reads ~20 % low on the
# Fenix) plus the APU could burn is fuel being removed.
REFUEL_RISE_KG = 10.0
DEFUEL_DROP_KG, DEFUEL_WINDOW_S = 40.0, 60.0
BURN_MARGIN, APU_BURN_KG_S = 1.5, 0.05
TRANSFER_END_S = 30.0                # no further change for this long = finished
INSTANT_TRANSFER_S = 2.0             # the whole change within this = instant
RUNWAY_ELEVATION_WINDOW_S = 5.0      # runway elevation: ground samples this close to liftoff/touchdown
APU_RUNNING_PCT, APU_OFF_PCT = 95.0, 1.0
# An engine that stops in the air (rule version 3.3): a fire or the sim's failure flag in
# this window before it stopped makes it a failure; so does fuel on board below the limit.
ENGINE_FIRE_LOOKBACK_S = 120.0
ENGINE_FAILED_LOOKBACK_S = 5.0
FUEL_EXHAUSTION_KG = 50.0
# On the ground (rule version 3.4) a stopping engine is almost always a normal shutdown, so it
# takes hard evidence to call it a failure: a fire, the sim's failure flag, empty tanks, or
# the engine's own shutdown control (the Fenix master switch) still ON. Faster than this on
# the ground - a takeoff or landing roll - it is judged as in the air.
ENGINE_STOP_ROLL_GS_KT = 40.0
DEFINITIVE_FUEL_CONTROLS = {"fenix_eng_master_{i}"}
ENGINE_FAILURE_CAUSES = {"fire", "simulated_failure", "fuel_exhaustion", "flameout"}
# Flap lever: on the ground a sweep through the detents (FULL -> 0 after landing) is one
# selection, so each setting must hold this long there; in the air every detent counts.
FLAPS_HOLD_S, FLAPS_GROUND_HOLD_S = 0.5, 5.0
# A lever or switch moved and put straight back (rule version 3.5) is not an event: back within
# CONTROL_FLICK_S anywhere; back within CONTROL_SLIP_S where the selection makes no sense - gear
# down in the air with the flaps up or more than 5,000 ft above the landing runway, flaps
# from 0 above the maximum flap altitude, the parking brake in the air.
CONTROL_FLICK_S, CONTROL_SLIP_S = 5.0, 60.0
GEAR_SLIP_HEIGHT_FT = 5000.0         # = APPROACH_HEIGHT_FT: below it, with flaps out, gear down is an approach
FLAPS_MAX_ALTITUDE_FT = 20000.0      # no flap extension above this on the A320 and most jets
REVERSER_DEPLOYED_PCT, REVERSER_STOWED_PCT = 2.0, 0.1
SPOILER_DEPLOYED_PCT, SPOILER_RETRACTED_PCT = 2.0, 0.1

# A sample counts as "event-time context" for a lifecycle record when it was
# captured within one sampling interval plus this margin of the record.
LIFECYCLE_CONTEXT_MARGIN_S = 2.0
# Successive samples further apart than this (and not explained by a pause)
# are a data gap: interval totals crossing it are reported as unavailable.
GAP_MIN_S, GAP_INTERVALS = 2.0, 3.0
TELEPORT_KT = 1500.0                 # implied speed above this = slew/teleport, not flight


# =============================================================================
# SMALL HELPERS
# =============================================================================

def to_float(text):
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def half_up(value, places=0):
    """Round half away from zero; returns int for places=0, None for None."""
    if value is None or not math.isfinite(value):
        return None
    quantum = Decimal(1).scaleb(-places)
    rounded = Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)          # never write "-0.0"
    return int(rounded) if places == 0 else float(rounded)


def flag(value):
    return None if value is None else value > 0.5


def fitted_slope(points):
    """Least-squares slope of [(x, y), ...]; None for fewer than two distinct x."""
    if len(points) < 2:
        return None
    mx = sum(x for x, _ in points) / len(points)
    my = sum(y for _, y in points) / len(points)
    sxx = sum((x - mx) ** 2 for x, _ in points)
    return None if sxx == 0 else sum((x - mx) * (y - my) for x, y in points) / sxx


def parse_utc(text):
    """ISO time ('...Z' or '+00:00') -> aware datetime, or None."""
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def iso_z(epoch_seconds):
    moment = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# =============================================================================
# LOADING THE RAW LOG
# =============================================================================

NUMERIC_COLUMNS = (
    "latitude_deg", "longitude_deg", "plane_altitude", "indicated_altitude_ft",
    "radio_altitude_ft", "ias_kt", "ground_speed_kt", "vertical_speed_fpm", "heading_true_deg",
    "pitch_deg", "bank_deg", "velocity_body_z", "on_ground_state", "number_of_engines",
    *[f"eng_combustion_{i}" for i in range(1, 5)],
    *[f"engine_{i}_n1_pct" for i in range(1, 5)],
    *[f"engine_{i}_fuel_flow_kg_h" for i in range(1, 5)],
    *[f"turb_eng_reverse_nozzle_percent_{i}" for i in range(1, 5)],
    *[f"eng_fuel_valve_{i}" for i in range(1, 5)],
    *[f"eng_on_fire_{i}" for i in range(1, 5)],
    *[f"eng_failed_{i}" for i in range(1, 5)],
    "fenix_eng_master_1", "fenix_eng_master_2", "fenix_eng_fire_light_1", "fenix_eng_fire_light_2",
    "light_beacon", "light_nav", "brake_parking_position", "fenix_parking_brake",
    "gear_handle_position", "flaps_handle_index_index", "flap_lever_detent",
    "flaps_num_handle_positions", "spoilers_armed", "spoilers_left_position",
    "spoilers_right_position", "ap1_indicator", "ap2_indicator", "athr_indicator",
    "appr_indicator", "autopilot_master", "autothrottle_active", "autopilot_approach_active",
    "autopilot_approach_captured", "autopilot_glideslope_active", "apu_pct_rpm",
    "fenix_apu_avail_light", "fenix_apu_start_on", "bleed_air_apu", "fenix_apu_bleed", "plane_touchdown_normal_velocity",
    "gear_damage_by_speed", "overspeed_warning", "stall_warning", "gpws_warning",
    "left_brake_position", "right_brake_position", "rejected_takeoff_brakes_active",
    "slew_active", "sim_rate", "pause_ex1", "absolute_time", "zulu_year", "zulu_month_of_year",
    "zulu_day_of_month", "zulu_time", "sampling_rate_hz", "acceleration_vertical_mps2",
    "aircraft_gross_weight_kg", "fuel_total_kg", "on_any_runway", "wind_direction_true_deg",
    "wind_speed_kt",
)


class Sample:
    """One row of the raw log, with the values the rules need.

    h_dep / h_arr: height above the departure / next landing runway (ft), set by
    assign_heights(); None when that runway isn't in the log.
    """
    __slots__ = ("i", "pc", "sim", "title", "paused", "on_ground", "engines",
                 "h_dep", "h_arr") + NUMERIC_COLUMNS


def sim_epoch(s):
    """The sim's Zulu date/time of a sample (epoch seconds, fractional), or None."""
    if None in (s.zulu_year, s.zulu_month_of_year, s.zulu_day_of_month, s.zulu_time):
        return None
    try:
        midnight = datetime(int(s.zulu_year), int(s.zulu_month_of_year), int(s.zulu_day_of_month),
                            tzinfo=timezone.utc)
    except ValueError:
        return None
    return (midnight + timedelta(seconds=s.zulu_time)).timestamp()


LOAD_CHUNK_ROWS = 4096               # rows converted at a time while loading (keeps memory flat)


def _numbers(cells):
    """A column of CSV text as floats; None where blank, not a number or not finite."""
    try:
        values = list(map(float, cells))         # every cell a number - the usual case, done in C
    except ValueError:
        if not any(cells):                       # an empty column (an engine the aircraft doesn't have)
            return [None] * len(cells)
        return [to_float(cell) for cell in cells]
    if math.isfinite(sum(values)):               # a NaN or infinity anywhere would show in the sum
        return values
    return [value if math.isfinite(value) else None for value in values]


def load_samples(path, default_engines, extra=None):
    """The log's rows as Samples, plus the set of column names it has.

    `extra` ({column: []}) is filled with further columns as floats, one per
    sample, for callers that need more than the rules do.

    The log is read a block of rows at a time and converted a column at a time:
    parsing 1.5 million cells one by one was most of the parser's running time.
    """
    extra = {} if extra is None else extra
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        fieldnames = next(reader, None) or []
        header = set(fieldnames)
        width = len(fieldnames)
        where = {name: k for k, name in enumerate(fieldnames)}      # a repeated name: the last one
        wanted = [c for c in dict.fromkeys((*NUMERIC_COLUMNS, *extra, "captured_at_utc", "title"))
                  if c in where]
        places = [where[c] for c in wanted]
        if len(places) > 1:
            pick = operator.itemgetter(*places)
        else:
            pick = lambda row: tuple(row[k] for k in places)
        samples = []
        engines = default_engines
        while True:
            lines = list(itertools.islice(reader, LOAD_CHUNK_ROWS))
            if not lines:
                break
            # Blank lines are skipped; a short row reads as blank cells.
            block = [row if len(row) >= width else row + [""] * (width - len(row))
                     for row in lines if row]
            if not block:
                continue
            cells = dict(zip(wanted, zip(*map(pick, block))))
            nothing = [None] * len(block)
            numbers = {c: _numbers(cells[c]) if c in cells else nothing
                       for c in dict.fromkeys((*NUMERIC_COLUMNS, *extra))}
            for column, values in extra.items():
                values.extend(numbers[column])
            rows = zip(zip(*[numbers[c] for c in NUMERIC_COLUMNS]),
                       cells.get("captured_at_utc", nothing), cells.get("title", nothing))
            for values, captured, title in rows:
                s = Sample()
                s.i = len(samples)
                for column, value in zip(NUMERIC_COLUMNS, values):
                    setattr(s, column, value)
                moment = parse_utc(captured)
                s.pc = moment.timestamp() if moment else None
                s.sim = sim_epoch(s)
                s.title = (title or "").strip() or None
                s.paused = bool(s.pause_ex1) if s.pause_ex1 is not None else False
                s.on_ground = flag(s.on_ground_state)
                if s.number_of_engines is not None:
                    engines = int(min(max(s.number_of_engines, 0), 4))
                s.engines = engines
                samples.append(s)
    return samples, header


def assign_heights(samples, plan=None):
    """Set each sample's height above the departure and the next landing runway.

    Flight-data monitoring measures departure and approach gates above the
    runway, not above the terrain: radio altitude jumps with every hill and
    valley under the approach. The runway elevations come from the log itself -
    the aircraft's altitude on the ground just before liftoff and just after
    touchdown - so heights read 0 on the runway. That is the same reference as
    the aircraft's altitude; published elevations differ from it by up to ~90 ft
    in MSFS (field elevation is the airport's highest point). The SimBrief
    runway elevations are used only where the log has no ground run - recording
    started airborne, or ended before the landing.
    """
    runs, start = [], None            # (first, last) index of each on-ground run
    for s in samples:
        s.h_dep = s.h_arr = None
        if s.on_ground:
            if start is None:
                start = s.i
            last = s.i
        elif s.on_ground is False and start is not None:
            runs.append((start, last))
            start = None
    if start is not None:
        runs.append((start, last))

    def elevation(first, last, anchor):
        moment = samples[anchor].pc
        values = [samples[k].plane_altitude for k in range(first, last + 1)
                  if samples[k].plane_altitude is not None and samples[k].pc is not None
                  and moment is not None and abs(samples[k].pc - moment) <= RUNWAY_ELEVATION_WINDOW_S]
        return statistics.median(values) if values else None

    # (first, last, elevation where it took off, elevation where it landed)
    bounds = [(first, last, elevation(first, last, last), elevation(first, last, first))
              for first, last in runs]
    planned_departure, planned_arrival = plan_runway_elevations(plan)
    j, departure = 0, planned_departure
    for s in samples:
        while j < len(bounds) and bounds[j][1] < s.i:
            departure = bounds[j][2]
            j += 1
        if s.plane_altitude is None:
            continue
        if j < len(bounds) and bounds[j][0] <= s.i:          # on the ground
            dep, arr = bounds[j][2], bounds[j][3]
        else:                                                # in the air between runs
            dep, arr = departure, (bounds[j][3] if j < len(bounds) else planned_arrival)
        s.h_dep = None if dep is None else s.plane_altitude - dep
        s.h_arr = None if arr is None else s.plane_altitude - arr
    return [(round(b[2]) if b[2] is not None else None, round(b[3]) if b[3] is not None else None)
            for b in bounds]


def runway_matches(heading, course):
    """Was the roll heading that of the planned runway? None if either is unknown."""
    if heading is None or course is None:
        return None
    return abs((heading - course + 180) % 360 - 180) <= RUNWAY_HEADING_MATCH_DEG


def plan_runway_elevations(plan):
    """(departure, arrival) elevation from the SimBrief plan: the planned runway's
    elevation, else the airport's; (None, None) without a plan."""
    if not plan:
        return None, None
    first = lambda *values: next((v for v in values if v is not None), None)
    return (first(plan["takeoff"].get("elevation"), plan["origin"].get("elevation_ft")),
            first(plan["landing"].get("elevation"), plan["destination"].get("elevation_ft")))


def height_above_departure(s):
    """Height above the departure runway (ft); radio altitude if it isn't known."""
    value = s.h_dep if s.h_dep is not None else s.radio_altitude_ft
    return value if value is not None else 0.0


def height_above_landing(s):
    """Height above the landing runway (ft); radio altitude if it isn't known."""
    value = s.h_arr if s.h_arr is not None else s.radio_altitude_ft
    return value if value is not None else 0.0


def flight_key(log_path):
    """<key> for a <key>_flightlog.csv in a flight's logs folder; None for an older log."""
    if log_path.name.endswith(FLIGHT_LOG_SUFFIX) and log_path.parent.name == "logs":
        return log_path.name[:-len(FLIGHT_LOG_SUFFIX)]
    return None


def load_flight_plan(log_path):
    """The SimBrief plan saved by the logger (<flight>/analysis/<key>_flightplan.xml),
    reduced to what the rules use, with weights and fuel in kg; None if there isn't one.
    The logger only saves a plan whose departure airport matched the aircraft."""
    key = flight_key(log_path)
    path = log_path.parent.parent / "analysis" / f"{key}_flightplan.xml" if key else None
    if path is None or not path.is_file():
        return None
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    text = lambda p: (root.findtext(p) or "").strip()
    number = lambda p: to_float(root.findtext(p))
    kg = 0.45359237 if text("params/units").lower().startswith("lb") else 1.0
    weight = lambda p: None if number(p) is None else number(p) * kg

    def runway(section, identifier):
        for r in root.findall(f"tlr/{section}/runway"):
            if (r.findtext("identifier") or "").strip() == identifier:
                values = {k: to_float(r.findtext(k)) for k in (
                    "elevation", "true_course", "speeds_v1", "speeds_vr", "speeds_v2", "max_weight",
                    "length")}
                values.update(identifier=identifier,
                              flap_setting=(r.findtext("flap_setting") or "").strip() or None)
                return values
        return {"identifier": identifier or None}

    def airport(tag):
        return {"icao": text(f"{tag}/icao_code") or None, "latitude_deg": number(f"{tag}/pos_lat"),
                "longitude_deg": number(f"{tag}/pos_long"), "elevation_ft": number(f"{tag}/elevation")}

    takeoff = runway("takeoff", text("tlr/takeoff/conditions/planned_runway") or text("origin/plan_rwy"))
    landing = runway("landing", text("tlr/landing/conditions/planned_runway") or text("destination/plan_rwy"))
    landing["flap_setting"] = text("tlr/landing/conditions/flap_setting") or None
    landing["vref_kt"] = number("tlr/landing/distance_dry/speeds_vref")
    landing["vref_weight_kg"] = weight("tlr/landing/distance_dry/weight")
    if landing.get("max_weight") is None:
        landing["max_weight"] = number("tlr/landing/runway/max_weight_dry")
    return {
        "file": path.name,
        "origin": airport("origin"), "destination": airport("destination"), "alternate": airport("alternate"),
        "takeoff": takeoff, "landing": landing,
        "max_tow_struct_kg": weight("weights/max_tow_struct"),
        "takeoff_runway_limit_kg": None if takeoff.get("max_weight") is None else takeoff["max_weight"] * kg,
        "max_ldw_kg": weight("weights/max_ldw"), "max_zfw_kg": weight("weights/max_zfw"),
        "min_takeoff_fuel_kg": weight("fuel/min_takeoff"), "final_reserve_kg": weight("fuel/reserve"),
        "plan_landing_fuel_kg": weight("fuel/plan_landing"), "trip_fuel_kg": weight("fuel/enroute_burn"),
        "initial_altitude_ft": number("general/initial_altitude"),
    }


def load_snapshot(log_path):
    key = flight_key(log_path)
    path = (log_path.with_name(f"{key}_snapshot.json") if key
            else log_path.with_name(log_path.name[:-len(".csv")] + SNAPSHOT_SUFFIX))
    if not path.is_file():
        return None, path
    with open(path, encoding="utf-8") as f:
        return json.load(f), path


# =============================================================================
# PER-SAMPLE SIGNALS
# =============================================================================

def installed(s):
    return range(1, s.engines + 1)


def engines_running(s):
    """[True/False/None] for each installed engine."""
    return [flag(getattr(s, f"eng_combustion_{i}")) for i in installed(s)]


def any_engine_running(s):
    states = engines_running(s)
    if any(state is True for state in states):
        return True
    return False if states and all(state is False for state in states) else None


def all_engines_off(s):
    states = engines_running(s)
    return bool(states) and all(state is False for state in states)


def all_n1(s, test):
    values = [getattr(s, f"engine_{i}_n1_pct") for i in installed(s)]
    return bool(values) and all(v is not None and test(v) for v in values)


def total_fuel_flow(s):
    """Fuel flow of the engines that are running (kg/h). An engine that isn't
    running burns nothing - the Fenix reports ~250 kg/h per engine even then."""
    total = 0.0
    for i in installed(s):
        flow = getattr(s, f"engine_{i}_fuel_flow_kg_h")
        if flow is None or flow < 0:
            return None
        if flag(getattr(s, f"eng_combustion_{i}")) is not False:
            total += flow
    return total if installed(s) else None


def reversers_state(s):
    values = [getattr(s, f"turb_eng_reverse_nozzle_percent_{i}") for i in installed(s)]
    if not values or any(v is None for v in values):
        return None
    if any(v > REVERSER_DEPLOYED_PCT for v in values):
        return True
    if all(v <= REVERSER_STOWED_PCT for v in values):
        return False
    return None


def longitudinal_kt(s):
    return None if s.velocity_body_z is None else s.velocity_body_z * FT_S_TO_KT


def standard_pitch(s):
    """Nose-up positive (MSFS reports nose-up as negative)."""
    return None if s.pitch_deg is None else -s.pitch_deg


def standard_bank(s):
    """Right bank positive (MSFS reports right bank as negative)."""
    return None if s.bank_deg is None else -s.bank_deg


def load_factor(s):
    """Vertical load factor (g): 1 + world vertical acceleration / g."""
    a = s.acceleration_vertical_mps2
    return None if a is None else 1.0 + a / STANDARD_GRAVITY


def circular_mean_deg(values):
    """Average of headings, handling the 359 -> 0 wrap; None if there are none."""
    values = [v for v in values if v is not None]
    if not values:
        return None
    x = sum(math.cos(math.radians(v)) for v in values)
    y = sum(math.sin(math.radians(v)) for v in values)
    return math.degrees(math.atan2(y, x)) % 360


def mean_wind(samples):
    """Vector-average wind (direction from, deg true; speed kt), or (None, None)."""
    x = y = 0.0
    n = 0
    for s in samples:
        if s.wind_direction_true_deg is None or s.wind_speed_kt is None:
            continue
        x += s.wind_speed_kt * math.cos(math.radians(s.wind_direction_true_deg))
        y += s.wind_speed_kt * math.sin(math.radians(s.wind_direction_true_deg))
        n += 1
    if not n:
        return None, None
    return math.degrees(math.atan2(y, x)) % 360, math.hypot(x, y) / n


def wind_components(wind_from_deg, wind_kt, runway_heading_deg):
    """(headwind kt, crosswind kt): headwind negative = tailwind; crosswind positive = from the right."""
    if None in (wind_from_deg, wind_kt, runway_heading_deg):
        return None, None
    angle = math.radians(wind_from_deg - runway_heading_deg)
    return wind_kt * math.cos(angle), wind_kt * math.sin(angle)


# =============================================================================
# DATA SOURCES - which recorded value answers each question for this aircraft
# =============================================================================
# The Fenix A320 doesn't drive several standard SimVars (parking brake, APU,
# autothrust, glideslope, spoiler arming). For it we use its own cockpit
# variables when the log has them, and otherwise treat the state as unknown -
# never as "off".

def column_flag(column):
    return lambda s: flag(getattr(s, column))


def apu_from_rpm(s):
    rpm = s.apu_pct_rpm
    if rpm is None:
        return None
    if rpm >= APU_RUNNING_PCT:
        return True
    return False if rpm <= APU_OFF_PCT else None


def spoilers_deployed(s):
    """Symmetric (speedbrake / ground spoiler) extension; one-sided roll spoilers don't count."""
    if s.spoilers_left_position is None or s.spoilers_right_position is None:
        return None
    both = min(s.spoilers_left_position, s.spoilers_right_position)
    if both > SPOILER_DEPLOYED_PCT:
        return True
    return False if both <= SPOILER_RETRACTED_PCT else None


FENIX_FLAP_DETENTS = {0: "FLAPS_0", 1: "FLAPS_1", 2: "FLAPS_2", 3: "FLAPS_3", 4: "FLAPS_FULL"}
# Standard handle with 5 positions (Airbus-style: 0, 1, 1+F, 2, 3, FULL).
STANDARD_FLAP_DETENTS = {5: {0: "FLAPS_0", 1: "FLAPS_1", 2: "FLAPS_1", 3: "FLAPS_2", 4: "FLAPS_3",
                             5: "FLAPS_FULL"},
                         4: {0: "FLAPS_0", 1: "FLAPS_1", 2: "FLAPS_2", 3: "FLAPS_3", 4: "FLAPS_FULL"}}


def fenix_flaps(s):
    return None if s.flap_lever_detent is None else FENIX_FLAP_DETENTS.get(int(round(s.flap_lever_detent)))


def standard_flaps(s):
    if s.flaps_handle_index_index is None or s.flaps_num_handle_positions is None:
        return None
    detents = STANDARD_FLAP_DETENTS.get(int(s.flaps_num_handle_positions))
    return None if detents is None else detents.get(int(round(s.flaps_handle_index_index)))


def engine_stop_sources(header, is_fenix):
    """What tells an in-flight engine stop apart: column templates ("{i}" = engine number).

    engine_fuel_control: the engine master switch (Fenix) or fuel valve, in order of
    preference. A template is only trusted for an engine once it has read ON while that
    engine was running - an L-var the aircraft doesn't have reads 0 all the time, and
    must not turn every flameout into a crew shutdown.
    """
    def present(templates):
        return [t for t in templates if t.format(i=1) in header]

    control = present((["fenix_eng_master_{i}"] if is_fenix else []) + ["eng_fuel_valve_{i}"])
    fire = present(["eng_on_fire_{i}"] + (["fenix_eng_fire_light_{i}"] if is_fenix else []))
    failed = present(["eng_failed_{i}"])
    return {
        "engine_fuel_control": (control or None, ", ".join(control) + " (trusted per engine once seen ON "
                                "while it ran)" if control else "unknown - this log has no engine master "
                                "switch or fuel valve: an in-flight engine stop can't be told apart "
                                "(shutdown vs failure)"),
        "engine_fire": (fire or None, ", ".join(fire) if fire else "unknown - this log has no engine fire state"),
        "engine_failed": (failed or None, ", ".join(failed) if failed
                          else "unknown - this log has no ENG FAILED state"),
    }


def build_sources(header, is_fenix):
    """{signal: (reader or None, description)} for this aircraft and log."""
    def fenix_or_unknown(column, what, note="verified 2026-10-27"):
        if column in header:
            return column_flag(column), f"{column} (Fenix cockpit variable, {note})"
        return None, f"unknown - the Fenix doesn't drive the standard {what} SimVar and this log has no {column}"

    if is_fenix:
        if "fenix_apu_avail_light" in header or "fenix_apu_start_on" not in header:
            apu_running = fenix_or_unknown("fenix_apu_avail_light", "APU")
        else:
            # The 2026-10-27 logger recorded the AVAIL light under this name.
            apu_running = fenix_or_unknown("fenix_apu_start_on", "APU",
                                           "the APU AVAIL light, logged under the old name")
        sources = {
            "parking_brake": fenix_or_unknown("fenix_parking_brake", "parking brake"),
            "apu_running": apu_running,
            "apu_bleed": fenix_or_unknown("fenix_apu_bleed", "APU bleed"),
            "ap1": (column_flag("ap1_indicator"), "ap1_indicator (Fenix FCU AP1 light)"),
            "ap2": (column_flag("ap2_indicator"), "ap2_indicator (Fenix FCU AP2 light)"),
            "autothrust": fenix_or_unknown("athr_indicator", "autothrottle"),
            "approach_mode": fenix_or_unknown("appr_indicator", "approach mode"),
            "loc_captured": (None, "unsupported on the Fenix - no recorded localizer-capture state"),
            "glideslope": (None, "unsupported on the Fenix - AUTOPILOT GLIDESLOPE ACTIVE isn't driven"),
            "spoilers_armed": (None, "unsupported on the Fenix - SPOILERS ARMED isn't driven"),
            "flaps": (fenix_flaps, "flap_lever_detent (Fenix flap lever 0/1/2/3/FULL)"),
        }
    else:
        sources = {
            "parking_brake": (column_flag("brake_parking_position"), "brake_parking_position"),
            "apu_running": (apu_from_rpm, "apu_pct_rpm (>=95% running, <=1% off)"),
            "apu_bleed": (column_flag("bleed_air_apu"), "bleed_air_apu"),
            "ap1": (column_flag("autopilot_master"), "autopilot_master"),
            "ap2": (None, "unsupported - no standard AP2 SimVar"),
            "autothrust": (column_flag("autothrottle_active"),
                           "autothrottle_active (engagement only; 'off' can't be told from 'armed')"),
            "approach_mode": (column_flag("autopilot_approach_active"), "autopilot_approach_active"),
            "loc_captured": (column_flag("autopilot_approach_captured"), "autopilot_approach_captured"),
            "glideslope": (column_flag("autopilot_glideslope_active"), "autopilot_glideslope_active"),
            "spoilers_armed": (column_flag("spoilers_armed"), "spoilers_armed"),
            "flaps": (standard_flaps, "flaps_handle_index_index + flaps_num_handle_positions"),
        }
    sources["gpws"] = (column_flag("gpws_warning"), "gpws_warning (validate on your aircraft)")
    sources.update(engine_stop_sources(header, is_fenix))
    sources["runway"] = ((column_flag("on_any_runway"), "on_any_runway (ON ANY RUNWAY)")
                         if "on_any_runway" in header
                         else (None, "unknown - this log has no on_any_runway; landing roll ends at taxi speed"))
    # A source whose column isn't in this log at all is unknown, not "off".
    columns_used = {"ap1": "ap1_indicator" if is_fenix else "autopilot_master",
                    "loc_captured": "autopilot_approach_captured",
                    "glideslope": "autopilot_glideslope_active", "gpws": "gpws_warning",
                    "approach_mode": None if is_fenix else "autopilot_approach_active"}
    for name, column in columns_used.items():
        if column and column not in header and sources[name][0] is not None:
            sources[name] = (None, f"unknown - this log has no {column}")
    return sources


# =============================================================================
# SIGNAL CHECKS - a SimVar the aircraft doesn't drive must not make events
# =============================================================================

FUEL_FLOW_REPORTED_KG_H = 1.0        # engines running but every reading at or below this: not driven
SIGNAL_CHECK_MIN_SAMPLES = 20


def engine_fuel_flow_reported(samples):
    """False when the engines ran but their fuel flow never read above ~0 (not driven)."""
    running = [s for s in samples if any_engine_running(s) is True]
    flows = [f for f in map(total_fuel_flow, running) if f is not None]
    return not (len(flows) >= SIGNAL_CHECK_MIN_SAMPLES and max(flows) <= FUEL_FLOW_REPORTED_KG_H)


def check_signals(samples, sources, is_fenix):
    """Mark signals this aircraft evidently doesn't drive as unknown, before detection.

    Add-on aircraft leave some standard SimVars at a fixed value or use them for
    something else (iniBuilds A350, 30 Nov 2026: engine fuel flow 0 all flight, APU
    RPM 100% all flight with the APU never started, GPWS WARNING reading 2 on a
    normal approach). Read as real, they make a defuel out of the fuel burn, an APU
    bleed in the climb and GPWS warnings. Returns whether engine fuel flow is
    reported; `sources` is updated in place (the reason goes into the report).
    """
    fuel_flow_reported = engine_fuel_flow_reported(samples)
    sources["engine_fuel_flow"] = (
        (total_fuel_flow, "engine_n_fuel_flow_kg_h (running engines only)") if fuel_flow_reported else
        (None, "not reported - engine fuel flow read 0 all the time the engines ran: fuel used comes from "
               "the fuel on board only, and no defuel is detected while an engine runs"))

    # APU RPM stuck at one non-zero value through a whole flight (an APU that is really
    # off reads 0; one that runs is started or stopped at some point).
    if sources["apu_running"][0] is apu_from_rpm:
        rpms = [s.apu_pct_rpm for s in samples if s.apu_pct_rpm is not None]
        flew = any(s.on_ground is False for s in samples)
        if (flew and len(rpms) >= SIGNAL_CHECK_MIN_SAMPLES and max(rpms) - min(rpms) < 0.5
                and min(rpms) > APU_OFF_PCT):
            sources["apu_running"] = (None, f"unknown - apu_pct_rpm stayed at {rpms[0]:g}% for the whole "
                                            "flight: this aircraft doesn't drive it")

    # APU bleed air needs a running APU (the Fenix bleed switch is verified on its own).
    if not is_fenix and sources["apu_bleed"][0] is not None:
        apu, bleed = sources["apu_running"][0], sources["apu_bleed"][0]
        if apu is None:
            sources["apu_bleed"] = (None, "unknown - bleed_air_apu can't be trusted without a known APU "
                                          "state (see apu_running)")
        else:
            def apu_bleed(s, apu=apu, bleed=bleed):
                on = bleed(s)
                if on is not True:
                    return on
                running = apu(s)
                return True if running is True else (False if running is False else None)
            sources["apu_bleed"] = (apu_bleed, "bleed_air_apu, counted only while the APU runs "
                                               "(apu_pct_rpm)")

    # GPWS WARNING is on/off: any other reading means the aircraft uses it for something else.
    if sources["gpws"][0] is not None:
        odd = sorted({s.gpws_warning for s in samples
                      if s.gpws_warning is not None and s.gpws_warning not in (0, 1)})
        if odd:
            sources["gpws"] = (None, "unknown - gpws_warning read " + ", ".join(f"{v:g}" for v in odd[:3])
                                     + " (not a 0/1 warning state): this aircraft uses the SimVar for "
                                       "something else")
    return fuel_flow_reported


# =============================================================================
# TIMELINE - elapsed time, fuel, distance and averages between any two samples
# =============================================================================

def find_fuel_transfers(samples, burned, op_time, fuel_flow_reported=True):
    """Refuelling and defuelling episodes in the fuel on board.

    `burned` is the cumulative integrated engine fuel flow (kg) and `op_time`
    the operation seconds, per sample. Returns (episodes, moved), where each
    episode is {"kind", "start", "end", "kg"} (kg: + added, - removed, with the
    engine burn during the episode added back) and moved[k] is the fuel moved
    by episodes up to sample k (partial inside a progressive episode).

    Without a fuel flow (`fuel_flow_reported` False) the burn can't be told from
    fuel removed, so no defuel is looked for while an engine runs - nobody
    defuels with the engines running.
    """
    valid = [s.i for s in samples if s.fuel_total_kg is not None and s.pc is not None]
    fob = lambda k: samples[k].fuel_total_kg
    pc = lambda k: samples[k].pc
    episodes = []

    # Fuel added: rising more than REFUEL_RISE_KG above the low point.
    low, ep = None, None
    for k in valid:
        if ep is None:
            if low is None or fob(k) <= fob(low):
                low = k
            elif fob(k) - fob(low) > REFUEL_RISE_KG:
                ep = {"kind": "refuel", "start": low, "end": k}
        elif fob(k) > fob(ep["end"]):
            ep["end"] = k
        elif pc(k) - pc(ep["end"]) >= TRANSFER_END_S:
            episodes.append(ep)
            ep, low = None, k
    if ep:
        episodes.append(ep)

    # Fuel removed: dropping more than DEFUEL_DROP_KG below what burn explains,
    # within DEFUEL_WINDOW_S (a slow fuel-flow misreading never gets there).
    explained = lambda k: fob(k) + BURN_MARGIN * burned[k] + APU_BURN_KG_S * op_time[k]
    window, ep = deque(), None
    for k in valid:
        e = explained(k)
        if not fuel_flow_reported and any_engine_running(samples[k]) is not False:
            if ep is not None:
                episodes.append(ep)
                ep = None
            window.clear()
            continue
        if ep is None:
            while window and pc(k) - pc(window[0]) > DEFUEL_WINDOW_S:
                window.popleft()
            while window and explained(window[-1]) <= e:
                window.pop()
            window.append(k)
            if explained(window[0]) - e > DEFUEL_DROP_KG:
                ep = {"kind": "defuel", "start": window[0], "end": k}
        elif e < explained(ep["end"]):
            ep["end"] = k
        elif pc(k) - pc(ep["end"]) >= TRANSFER_END_S:
            episodes.append(ep)
            ep = None
            window.clear()
    if ep:
        episodes.append(ep)

    # How much moved: the change in fuel on board plus what the engines burned meanwhile.
    filled, last = [], None
    for s in samples:
        last = s.fuel_total_kg if s.fuel_total_kg is not None else last
        filled.append(last)
    moved_by = lambda ep, k: (filled[k] - fob(ep["start"])) + (burned[k] - burned[ep["start"]])
    episodes.sort(key=lambda ep: ep["start"])
    moved = [0.0] * len(samples)
    for ep in episodes:
        ep["kg"] = moved_by(ep, ep["end"])
        for k in range(ep["start"] + 1, len(samples)):
            moved[k] += moved_by(ep, k) if k <= ep["end"] else ep["kg"]
    return episodes, moved


class Timeline:
    """Cumulative totals per sample, so any interval's summary is a subtraction.

    Aircraft-operation time is simulator elapsed time (ABSOLUTE TIME) with
    pauses removed. An interval that crosses a data gap, a sim clock jump or a
    teleport gets None instead of a partial total.

    Fuel used is measured as an airline measures trip and block fuel: the drop
    in fuel on board, corrected for any fuel loaded or removed in between
    (instant or progressive refuelling - see find_fuel_transfers). Only if the
    log has no fuel quantity is the engines' fuel flow integrated instead - the
    Fenix's fuel-flow SimVar reads about 20 % low in flight.
    """

    def __init__(self, samples, fuel_flow_reported=True):
        n = len(samples)
        self.fob = [s.fuel_total_kg for s in samples]
        self.fuel_methods = set()   # which fuel methods were used (for the report)
        self.t = [0.0] * n          # operation seconds
        self.fuel = [0.0] * n       # kg
        self.dist = [0.0] * n       # nm
        self.vs = [0.0] * n         # fpm * s
        self.gs = [0.0] * n         # kt * s
        self.gap = [0] * n          # time-continuity gaps so far
        self.fuel_gap = [0] * n
        self.dist_gap = [0] * n
        self.gap_count = 0
        for k in range(1, n):
            a, b = samples[k - 1], samples[k]
            dt, gap = self._step(a, b)
            ff_a, ff_b = total_fuel_flow(a), total_fuel_flow(b)
            self.t[k] = self.t[k - 1] + dt
            self.gap[k] = self.gap[k - 1] + gap
            fuel_bad = dt > 0 and (not fuel_flow_reported or ff_a is None or ff_b is None)
            self.fuel_gap[k] = self.fuel_gap[k - 1] + (1 if gap or fuel_bad else 0)
            self.fuel[k] = self.fuel[k - 1] + (0.0 if fuel_bad else (ff_a + ff_b) / 2 * dt / 3600)
            self.vs[k] = self.vs[k - 1] + ((a.vertical_speed_fpm or 0) + (b.vertical_speed_fpm or 0)) / 2 * dt
            self.gs[k] = self.gs[k - 1] + ((a.ground_speed_kt or 0) + (b.ground_speed_kt or 0)) / 2 * dt
            d, d_bad = self._distance(a, b, dt)
            self.dist[k] = self.dist[k - 1] + d
            self.dist_gap[k] = self.dist_gap[k - 1] + (1 if gap or d_bad else 0)
            self.gap_count += gap
        # Refuelling/defuelling episodes and the fuel they moved (+ added, - removed).
        self.transfers, self.moved = find_fuel_transfers(samples, self.fuel, self.t, fuel_flow_reported)

    @staticmethod
    def _step(a, b):
        """(operation seconds, 1 if this interval is an unexplained gap else 0)."""
        if a.paused or b.paused:
            return 0.0, 0                      # a pause explains any silence
        if a.pc is None or b.pc is None or a.absolute_time is None or b.absolute_time is None:
            return 0.0, 1
        dt_pc = b.pc - a.pc
        rate = a.sampling_rate_hz or 1.0
        if dt_pc > max(GAP_MIN_S, GAP_INTERVALS / rate):
            return 0.0, 1
        dt_sim = b.absolute_time - a.absolute_time
        sim_rate = max(a.sim_rate or 1.0, b.sim_rate or 1.0, 1.0)
        if dt_sim < 0 or dt_sim > dt_pc * sim_rate * 1.5 + 1.0:
            return 0.0, 1                      # sim clock jumped
        return dt_sim, 0

    @staticmethod
    def _distance(a, b, dt):
        if dt <= 0 or flag(a.slew_active) or flag(b.slew_active):
            return 0.0, dt > 0
        if None in (a.latitude_deg, a.longitude_deg, b.latitude_deg, b.longitude_deg):
            return 0.0, True
        d = haversine_nm(a.latitude_deg, a.longitude_deg, b.latitude_deg, b.longitude_deg)
        if d / (dt / 3600) > TELEPORT_KT:
            return 0.0, True
        return d, False

    def seconds(self, a, b):
        if a is None or b is None or b < a or self.gap[b] != self.gap[a]:
            return None
        return self.t[b] - self.t[a]

    def fuel_kg(self, a, b):
        if a is None or b is None or b < a:
            return None
        if self.fob[a] is not None and self.fob[b] is not None:
            loaded = self.moved[b] - self.moved[a]
            self.fuel_methods.add("fuel_on_board_refuel_corrected" if abs(loaded) > 0.5 else "fuel_on_board")
            return self.fob[a] - self.fob[b] + loaded
        if self.seconds(a, b) is None or self.fuel_gap[b] != self.fuel_gap[a]:
            return None
        self.fuel_methods.add("integrated_fuel_flow")
        return self.fuel[b] - self.fuel[a]

    def distance_nm(self, a, b):
        if self.seconds(a, b) is None or self.dist_gap[b] != self.dist_gap[a]:
            return None
        return self.dist[b] - self.dist[a]

    def average(self, cumulative, a, b):
        duration = self.seconds(a, b)
        if not duration:
            return None
        return (cumulative[b] - cumulative[a]) / duration

    def average_fuel_flow(self, a, b):
        fuel, duration = self.fuel_kg(a, b), self.seconds(a, b)
        return None if fuel is None or not duration else fuel / duration * 3600


# =============================================================================
# ACCIDENTAL CONTROL MOVEMENTS - a lever moved and put straight back is no event
# =============================================================================

def ignore_control_slips(samples, timeline, sources, is_fenix):
    """Take accidental lever / switch movements out of the samples, before detection.

    A control that leaves a position and is back in it within CONTROL_FLICK_S was knocked
    or flicked, not selected: the gear can't even travel in that time. Where the selection
    makes no operational sense the allowance is CONTROL_SLIP_S - the gear lever down in the
    air with the flaps up or far above the airfield, flaps out above the maximum flap
    altitude, the parking brake set in the air.

    The samples of such an excursion are rewritten to the position the control came from and
    returned to, so nothing downstream sees it: no GEAR_DOWN / GEAR_UP pair, and no approach,
    go-around or phase change built on it. Returns what was ignored, for the report.
    """
    flaps = sources["flaps"][0]
    brake = "fenix_parking_brake" if is_fenix else "brake_parking_position"

    def airborne(run):
        return all(s.on_ground is False for s in run)

    def flaps_limit(run, position, came_from):
        high = all(s.indicated_altitude_ft is not None and s.indicated_altitude_ft >= FLAPS_MAX_ALTITUDE_FT
                   for s in run)
        return CONTROL_SLIP_S if came_from == 0 and high and airborne(run) else CONTROL_FLICK_S

    def gear_limit(run, position, came_from):
        if position != 1 or not airborne(run):
            return CONTROL_FLICK_S
        clean = flaps is not None and all(flaps(s) == "FLAPS_0" for s in run)
        high = all(height_above_landing(s) >= GEAR_SLIP_HEIGHT_FT for s in run)
        return CONTROL_SLIP_S if clean or high else CONTROL_FLICK_S

    def brake_limit(run, position, came_from):
        return CONTROL_SLIP_S if position == 1 and airborne(run) else CONTROL_FLICK_S

    flick = lambda run, position, came_from: CONTROL_FLICK_S
    # The flaps come first: the gear rule reads them. (control, column, limit, position names)
    controls = [
        ("flaps", "flap_lever_detent" if is_fenix else "flaps_handle_index_index", flaps_limit, None),
        ("gear", "gear_handle_position", gear_limit, {0: "up", 1: "down"}),
        ("parking_brake", brake, brake_limit, {0: "released", 1: "set"}),
        ("spoilers_armed", "spoilers_armed", flick, {0: "disarmed", 1: "armed"}),
        ("apu_bleed", "fenix_apu_bleed" if is_fenix else "bleed_air_apu", flick, {0: "off", 1: "on"}),
    ]
    ignored = []
    for control, column, limit, names in controls:
        read = operator.attrgetter(column)
        runs = []                              # [position, first sample] of each stretch in one position
        for s in samples:
            value = read(s)
            if value is None:
                continue
            position = int(round(value))
            if not runs or runs[-1][0] != position:
                runs.append([position, s.i])
                # A stretch between two stretches of the same position: was it a slip?
                while len(runs) >= 3 and runs[-3][0] == runs[-1][0]:
                    (came_from, _), (moved_to, first), (_, back) = runs[-3:]
                    run = samples[first:back]
                    seconds = timeline.seconds(first, back)
                    allowed = limit(run, moved_to, came_from)
                    if seconds is None or seconds >= allowed:
                        break
                    for x in run:
                        if read(x) is not None:
                            setattr(x, column, float(came_from))
                    label = lambda v: names[v] if names and v in names else str(v)
                    ignored.append({
                        "control": control, "moved_to": label(moved_to), "returned_to": label(came_from),
                        "at_utc": iso_z(samples[first].pc) if samples[first].pc else None,
                        "duration_s": half_up(seconds, 1), "allowance_s": allowed,
                        "airborne": samples[first].on_ground is False,
                        "altitude_msl_ft": half_up(samples[first].plane_altitude)})
                    del runs[-2:]              # the stretch before simply carries on
    ignored.sort(key=lambda entry: entry["at_utc"] or "")
    return ignored


# =============================================================================
# DETECTION BUILDING BLOCKS
# =============================================================================

class Event:
    __slots__ = ("event_id", "onset", "details", "confirm")

    def __init__(self, event_id, onset, details=None, confirm=None):
        self.event_id, self.onset, self.details, self.confirm = event_id, onset, details or {}, confirm


class Hold:
    """"Has this condition been true, without a break, for N seconds?" -> onset index."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.start = None
        self.start_time = None

    def update(self, condition, i, now):
        if not condition or now is None:
            self.start = None
            return None
        if self.start is None:
            self.start, self.start_time = i, now
        return self.start if now - self.start_time >= self.seconds else None

    def reset(self):
        self.start = None


class StateChange:
    """A state with a known baseline; reports confirmed changes to a different value.

    The first known value is only a baseline (no event). A value of None
    (unknown, or between thresholds) keeps the current state and restarts the
    confirmation clock.
    """

    def __init__(self, seconds):
        self.seconds = seconds
        self.state = None
        self.since = None          # onset index of the current state
        self.pending = None        # (value, onset index, onset time)

    def update(self, value, i, now, seconds=None):
        """Returns (new value, onset index, onset of the previous state) or None.
        `seconds` overrides the confirmation time for this sample."""
        if value is None or now is None:
            self.pending = None
            return None
        if self.state is None:
            self.state, self.since = value, i
            return None
        if value == self.state:
            self.pending = None
            return None
        if self.pending is None or self.pending[0] != value:
            self.pending = (value, i, now)
        if now - self.pending[2] >= (self.seconds if seconds is None else seconds):
            _, onset, _ = self.pending
            previous_since = self.since
            self.state, self.since, self.pending = value, onset, None
            return value, onset, previous_since
        return None


# =============================================================================
# THE DETECTOR
# =============================================================================

class FlightEventDetector:
    def __init__(self, samples, timeline, sources, plan=None, airports=None):
        self.samples = samples
        self.tl = timeline
        self.sources = sources
        self.plan = plan               # SimBrief plan (load_flight_plan) or None
        self.airports = airports       # AirportDatabase, or None (then only the plan is used)
        self.landing_place = None      # where the latest landing was (_place)
        self.takeoff_heading = None
        self.threshold_ias = None      # IAS crossing 50 ft on the current approach
        self.diversion_done = False
        self.events = []
        self.methods = {}          # measurement methods for the processing report
        self.first_engine_start = None   # first ENGINE_n_START of the current flight cycle
        self.fuel_control_trusted = {i: [] for i in range(1, 5)}   # templates seen ON while running
        self.engine_stopped_at = {}      # engine -> onset of its last in-flight stop (for relights)
        self._setup_state_changes()
        self._reset_cycle()
        self._reset_leg_flags()

    # ---- helpers -----------------------------------------------------------

    def emit(self, event_id, onset, details=None, confirm=None):
        event = Event(event_id, onset, details, confirm)
        self.events.append(event)
        return event

    def op_time(self, i):
        return self.tl.t[i]

    def pc_time(self, i):
        return self.samples[i].pc

    def op_seconds(self, a, b, places=1):
        return half_up(self.tl.seconds(a, b), places)

    def pc_seconds(self, a, b, places=1):
        pa, pb = self.pc_time(a), self.pc_time(b)
        return None if pa is None or pb is None else half_up(pb - pa, places)

    # ---- simple on/off state changes --------------------------------------

    def _setup_state_changes(self):
        # (name, reader(sample) -> value, seconds, clock, on event, off event, off details)
        src = self.sources
        specs = [
            ("apu", src["apu_running"][0], 3.0, "op", "APU_START", "APU_SHUTDOWN",
             "apu_observed_running_duration_s"),
            ("apu_bleed", src["apu_bleed"][0], 1.0, "op", "APU_BLEED_ON", "APU_BLEED_OFF", None),
            ("parking_brake", src["parking_brake"][0], 0.5, "op",
             "PARKING_BRAKE_SET", "PARKING_BRAKE_RELEASED", None),
            ("gear", column_flag("gear_handle_position"), 0.5, "op", "GEAR_DOWN", "GEAR_UP", None),
            ("spoilers_armed", src["spoilers_armed"][0], 0.5, "op",
             "SPOILERS_ARMED", "SPOILERS_DISARMED", None),
            ("spoilers_deployed", spoilers_deployed, 0.5, "op",
             "SPOILERS_DEPLOYED", "SPOILERS_RETRACTED", None),
            ("ap1", src["ap1"][0], 0.5, "op", "AP1_ENGAGED", "AP1_DISENGAGED", None),
            ("ap2", src["ap2"][0], 0.5, "op", "AP2_ENGAGED", "AP2_DISENGAGED", None),
            # Generic AUTOTHROTTLE ACTIVE can't tell "off" from "armed": engagement only.
            ("autothrust", src["autothrust"][0], 0.5, "op", "AUTOTHRUST_ENGAGED",
             "AUTOTHRUST_DISENGAGED" if self._is_fenix_source("autothrust") else None, None),
            ("approach_mode", src["approach_mode"][0], 0.5, "op", "APPROACH_MODE_ACTIVE", None, None),
            ("loc", src["loc_captured"][0], 0.5, "op", "LOC_CAPTURED", None, None),
            ("glideslope", src["glideslope"][0], 0.5, "op", "GLIDESLOPE_CAPTURED", None, None),
            ("gpws", src["gpws"][0], 0.2, "op", "GPWS_WARNING", None, None),
            ("reversers", reversers_state, 0.5, "op", "REVERSERS_DEPLOYED", "REVERSERS_STOWED",
             "reverse_duration_s"),
            ("overspeed", column_flag("overspeed_warning"), 0.2, "op",
             "OVERSPEED_STARTED", "OVERSPEED_ENDED", "overspeed_duration_s"),
            ("stall", column_flag("stall_warning"), 0.2, "op",
             "STALL_WARNING_STARTED", "STALL_WARNING_ENDED", "stall_warning_duration_s"),
            ("gear_damage", column_flag("gear_damage_by_speed"), 0.0, "op",
             "LANDING_GEAR_DAMAGED", None, None),
            ("slew", column_flag("slew_active"), 0.0, "pc", "SLEW_MODE_STARTED", "SLEW_MODE_ENDED",
             "slew_duration_s"),
            ("pause", lambda s: s.paused if s.pause_ex1 is not None else None, 0.0, "pc",
             "SIM_PAUSED", "SIM_RESUMED", "pause_duration_s"),
        ]
        for i in range(1, 5):
            specs.append((f"engine_{i}", self._engine_reader(i), 2.0, "op", f"ENGINE_{i}_START",
                          f"ENGINE_{i}_SHUTDOWN", "engine_observed_running_duration_s"))
        self.state_changes = [(spec, StateChange(spec[2])) for spec in specs if spec[1] is not None]
        self.flaps = StateChange(FLAPS_HOLD_S) if src["flaps"][0] else None
        self.sim_rate = StateChange(0.0)

    @staticmethod
    def _on_details(name, s):
        # In the air the spoilers are the speedbrake; on the ground, ground spoilers.
        if name == "spoilers_deployed":
            return {"type": "ground_spoilers" if s.on_ground else "speedbrake"}
        # On the ground A/THR comes on with the thrust levers in FLX/TOGA: armed, not active.
        if name == "autothrust" and s.on_ground:
            return {"status": "armed"}
        return None

    def _is_fenix_source(self, name):
        return "Fenix" in self.sources[name][1]

    @staticmethod
    def _engine_reader(i):
        def read(s):
            return flag(getattr(s, f"eng_combustion_{i}")) if i <= s.engines else None
        return read

    def _update_state_changes(self, i, s):
        self._learn_fuel_controls(s)
        for (name, reader, _, clock, on_event, off_event, off_key), change in self.state_changes:
            now = self.op_time(i) if clock == "op" else self.pc_time(i)
            result = change.update(reader(s), i, now)
            if result is None:
                continue
            value, onset, previous_since = result
            if name.startswith("engine_"):
                self._engine_change(int(name[-1]), value, onset, previous_since, i)
            elif value:
                self.emit(on_event, onset, self._on_details(name, self.samples[onset]))
            elif off_event:
                details = {}
                if off_key:
                    seconds = (self.op_seconds(previous_since, onset) if clock == "op"
                               else self.pc_seconds(previous_since, onset))
                    details[off_key] = seconds
                self.emit(off_event, onset, details)

        if self.flaps is not None:
            result = self.flaps.update(self.sources["flaps"][0](s), i, self.op_time(i),
                                       FLAPS_GROUND_HOLD_S if s.on_ground else None)
            if result:
                self.emit(result[0], result[1])
        result = self.sim_rate.update(s.sim_rate, i, self.pc_time(i))
        if result:
            previous = self.samples[result[1] - 1].sim_rate if result[1] > 0 else None
            self.emit("SIM_RATE_CHANGED", result[1],
                      {"sim_rate": result[0], "previous_sim_rate": previous})

    # ---- engines: start / shutdown, and what an in-flight stop was ----------

    def _learn_fuel_controls(self, s):
        templates = self.sources["engine_fuel_control"][0]
        if not templates:
            return
        for n in installed(s):
            if flag(getattr(s, f"eng_combustion_{n}")):
                for t in templates:
                    if t not in self.fuel_control_trusted[n] and flag(getattr(s, t.format(i=n))):
                        self.fuel_control_trusted[n].append(t)

    def _any_flag(self, templates, n, first, last):
        """The first column (template for engine n) that reads ON in samples first..last."""
        for t in templates or []:
            column = t.format(i=n)
            if any(flag(getattr(self.samples[k], column)) for k in range(first, last + 1)):
                return column
        return None

    def _back_to(self, onset, seconds):
        """The earliest sample index within `seconds` (operational time) before onset."""
        k = onset
        while k > 0 and self.tl.seconds(k - 1, onset) is not None and self.tl.seconds(k - 1, onset) <= seconds:
            k -= 1
        return k

    def _engine_change(self, n, running, onset, previous_since, now_index):
        s = self.samples[onset]
        airborne = s.on_ground is False
        if running:
            stopped = self.engine_stopped_at.pop(n, None)
            if airborne:
                self.emit(f"ENGINE_{n}_RELIGHT", onset, {
                    "seconds_since_engine_stopped": self.op_seconds(stopped, onset) if stopped is not None
                    else None})
            else:
                self.emit(f"ENGINE_{n}_START", onset)
            if self.first_engine_start is None:
                self.first_engine_start = onset
            return
        # Every stop is classified (docs/event_rules.md 3.3, 3.4). In the air: failure or
        # shutdown in flight. On the ground: failure only on hard evidence, unless rolling
        # fast (a takeoff or landing roll), where it is judged as in the air.
        rolling = s.on_ground is True and (s.ground_speed_kt or 0) > ENGINE_STOP_ROLL_GS_KT
        cause, details = self._classify_engine_stop(n, onset, now_index, strict=not (airborne or rolling))
        details = {"engine_observed_running_duration_s": self.op_seconds(previous_since, onset), **details}
        self.engine_stopped_at[n] = onset
        failure = cause in ENGINE_FAILURE_CAUSES
        kind = "FAILURE" if failure else "SHUTDOWN_IN_FLIGHT" if airborne else "SHUTDOWN"
        self.emit(f"ENGINE_{n}_{kind}", onset, details)

    def _classify_engine_stop(self, n, onset, now_index, strict):
        """(cause, details) for engine n stopping. `strict`: on the ground at taxi speed,
        where only a fire, the sim's failure flag, empty tanks or a definitive fuel
        control still ON make it a failure."""
        s, last = self.samples[onset], self.samples[now_index]
        fire = self._any_flag(self.sources["engine_fire"][0], n,
                              self._back_to(onset, ENGINE_FIRE_LOOKBACK_S), now_index)
        failed = self._any_flag(self.sources["engine_failed"][0], n,
                                self._back_to(onset, ENGINE_FAILED_LOOKBACK_S), now_index)
        trusted = self.fuel_control_trusted[n]
        # Only the preferred trusted signal is read: on the Fenix the fuel valve follows the
        # engine (it closes as the engine stops), so only the master switch shows the crew's action.
        if trusted:
            column = trusted[0].format(i=n)
            cut = any(flag(getattr(self.samples[k], column)) is False for k in range(onset, now_index + 1))
            fuel_control, signal = ("cut_off" if cut else "on"), column
            definitive = trusted[0] in DEFINITIVE_FUEL_CONTROLS
        else:
            fuel_control, signal, definitive = "unknown", "none", False
        fob = s.fuel_total_kg
        if fire:
            cause = "fire"
        elif failed:
            cause = "simulated_failure"
        elif fuel_control == "cut_off":
            cause = "crew_shutdown"
        elif fob is not None and fob < FUEL_EXHAUSTION_KG:
            cause = "fuel_exhaustion"
        elif fuel_control == "on" and (definitive or not strict):
            # A generic fuel valve stays open when a piston or older jet is shut down with
            # the mixture / cut-off lever, so on the ground it isn't proof of a flameout.
            cause = "flameout"
        else:
            cause = "undetermined"
        others = sum(1 for k in installed(last) if k != n and flag(getattr(last, f"eng_combustion_{k}")))
        return cause, {"cause": cause, "fuel_control": fuel_control, "fuel_control_signal": signal,
                       "fire_signal": fire or "none", "fuel_on_board_kg": half_up(fob),
                       "other_engines_running": others}

    # ---- the flight sequence ------------------------------------------------

    def _reset_cycle(self):
        """A new departure cycle (start of recording, or after FLIGHT_COMPLETED)."""
        self.beacon_off_seen = False
        self.ready_done = False
        self.push_start = None
        self.taxi_out_start = None
        self.taxi_out_done = False
        self.legs = []                 # [(liftoff index, touchdown index)]
        self.go_around_count = 0
        self.landing_count = 0
        self.completed_done = False
        self.first_engine_start = None
        self.off_block = None          # first movement from the stand (pushback or taxi out)
        self.on_block = None           # stopped at the stand (TAXI_IN_ENDED, else PARKED_AT_GATE)
        self.first_takeoff = None      # takeoff-roll onset of the first leg (trip fuel)
        self.h = {name: Hold(seconds) for name, seconds in (
            ("ready", READY_HOLD_S), ("push", PUSHBACK_HOLD_S), ("push_end", PUSHBACK_END_HOLD_S),
            ("taxi_out", TAXI_OUT_HOLD_S), ("roll", TAKEOFF_HOLD_S), ("reject", REJECT_HOLD_S),
            ("liftoff", LIFTOFF_HOLD_S), ("initial_climb", INITIAL_CLIMB_HOLD_S),
            ("climb", CLIMB_HOLD_S), ("level", TOC_LEVEL_HOLD_S),
            ("tod", TOD_HOLD_S), ("descent", DESCENT_HOLD_S),
            ("descent_rearm", DESCENT_REARM_HOLD_S), ("low_approach", LOW_APPROACH_HOLD_S),
            ("final", FINAL_HOLD_S), ("go_around", GO_AROUND_HOLD_S),
            ("ga_toga", GO_AROUND_N1_HOLD_S),
            ("go_around_rearm", GO_AROUND_REARM_HOLD_S), ("approach", APPROACH_HOLD_S),
            ("ga_gear_up", GO_AROUND_GEAR_UP_HOLD_S), ("ga_appr_off", GO_AROUND_APPR_OFF_HOLD_S),
            ("td_arm", TOUCHDOWN_REARM_HOLD_S),
            ("touchdown", TOUCHDOWN_HOLD_S), ("taxi_in", TAXI_IN_HOLD_S),
            ("vacated", RUNWAY_VACATED_HOLD_S),
            ("taxi_in_end", TAXI_IN_END_HOLD_S), ("moving_again", MOVING_AGAIN_HOLD_S),
            ("parked", PARKED_HOLD_S), ("completed", COMPLETED_HOLD_S),
            ("bank", EXCESSIVE_BANK_HOLD_S), ("bank_clear", EXCESSIVE_BANK_HOLD_S))}

    def _reset_leg_flags(self):
        self.lifted = False            # airborne leg in progress (LIFTOFF .. TOUCHDOWN)
        self.landed = False            # touched down; arrival side of the leg
        self.roll_start = None
        self.peak_gs = 0.0
        self.thrust_start = None
        self.abort_start = None        # thrust taken off during the takeoff roll
        self.last_slow = None
        self.liftoff = None
        self.initial_climb_done = False
        self.climb_armed = False
        self.climb_segment_start = None
        # A level-off after the climb waiting to prove it's the cruise:
        # {"onset", "segment" (climb start), "cruise" (CRUISE confirmation index)}.
        self.level_off = None
        self.cruise_reached = False    # TOC confirmed: later climbs are step climbs
        self.cruise_window = None      # (start index, altitude)
        self.tod_armed = False
        self.level_segment_start = None
        self.descent_armed = True
        self.descent_start = None
        self.descended = False         # TOD/DESCENT seen this leg: no TOC or CRUISE until the next liftoff
        self.descent_segments = 0      # DESCENT events this leg
        self.level_off_at = None       # (index, altitude) where the last descent segment levelled off
        self._clear_approach()
        self.final_done = False
        self.final_active = False
        self.low_approach_seen = False
        self.go_around_armed = True
        self._clear_gates()
        self.gate_results = {}         # gate height -> stable? for the approach that landed
        self.touchdown_armed = False
        self.first_contact = None      # first ground contact of a landing not yet confirmed
        self.bounce_count = 0
        self.touchdown_event = None    # the latest TOUCHDOWN (bounces after it update it)
        self.taxi_in_start = None
        self.taxi_speed_index = None   # slowed to taxi speed after touchdown
        self.rollout_on_runway = False # the runway flag was seen true after touchdown
        self.taxi_in_ended = False
        self.in_candidate = None       # brake-set stop with an engine running: on-blocks if shut down there
        self.taxi_in_stops = 0         # such stops the aircraft moved on from (not on-blocks)
        self.stop_start = None
        self.parked_done = False
        self.ground_run_start = None
        self.airborne_run_start = None
        self.last_airborne_run = None  # (start, end) of the previous airborne run
        self.seen_ground = False
        self.bank_active = None        # (onset, peak |bank|) of an excessive-bank episode

    def _clear_approach(self):
        self.approach_active = False   # approach set up after the descent (configured or APPR, low)
        self.approach_gear_seen = False
        self.approach_mode_seen = False
        for name in ("approach", "ga_gear_up", "ga_appr_off", "ga_toga"):
            self.h[name].reset()

    def _clear_gates(self):
        self.gates = {}                # gate height -> what the aircraft was doing there
        self.prev_height_landing = None

    def run(self):
        if self.samples and self.samples[0].on_ground is False:
            self.lifted = True         # recording began in flight: the liftoff wasn't observed
            # Already above the initial-climb height: that moment wasn't observed either.
            self.initial_climb_done = height_above_departure(self.samples[0]) >= INITIAL_CLIMB_HEIGHT_FT
        for i, s in enumerate(self.samples):
            self._update_state_changes(i, s)
            self._sequence(i, s)
        self._confirm_cruise_level()   # recording ended in the cruise
        if self.landed and self.in_candidate is not None and not self.taxi_in_ended:
            # Recording ended at a brake-set stop with an engine still running: that stop was on-blocks.
            self._emit_taxi_in_ended(self.in_candidate, "end_of_recording")
        for episode in self.tl.transfers:
            self._emit_fuel_transfer(episode)
        return self.events

    def _emit_fuel_transfer(self, episode):
        """REFUELING / DEFUELING - fuel loaded or removed (EFB instant or progressive)."""
        start, end = episode["start"], episode["end"]
        onset = min(start + 1, end)                    # first sample of the change
        a, b = self.samples[start], self.samples[end]
        seconds = b.pc - a.pc if a.pc is not None and b.pc is not None else None
        refuel = episode["kind"] == "refuel"
        self.emit("REFUELING" if refuel else "DEFUELING", onset, {
            "fuel_before_kg": half_up(a.fuel_total_kg),
            "fuel_after_kg": half_up(b.fuel_total_kg),
            ("fuel_added_kg" if refuel else "fuel_removed_kg"): half_up(abs(episode["kg"])),
            "duration_s": half_up(seconds, 1),
            "method": "instant" if seconds is not None and seconds <= INSTANT_TRANSFER_S else "progressive",
            "airborne": a.on_ground is False}, confirm=end)

    def _sequence(self, i, s):
        og = s.on_ground
        if og is None or s.paused:
            return
        t = self.op_time(i)
        gs = s.ground_speed_kt if s.ground_speed_kt is not None else 0.0
        vs = s.vertical_speed_fpm if s.vertical_speed_fpm is not None else 0.0
        ra = s.radio_altitude_ft if s.radio_altitude_ft is not None else 0.0
        ias = s.ias_kt if s.ias_kt is not None else 0.0
        alt = s.indicated_altitude_ft if s.indicated_altitude_ft is not None else 0.0
        lon_kt = longitudinal_kt(s)
        beacon = flag(s.light_beacon)
        brake = self.sources["parking_brake"][0](s) if self.sources["parking_brake"][0] else None
        h = self.h

        # Track continuous ground / airborne runs.
        if og:
            if self.ground_run_start is None:
                if self.airborne_run_start is not None:
                    self.last_airborne_run = (self.airborne_run_start, i - 1)
                self.ground_run_start, self.airborne_run_start = i, None
            self.seen_ground = True
        elif self.airborne_run_start is None:
            self.airborne_run_start, self.ground_run_start = i, None
            self._count_bounce(i)
        elif self.first_contact is not None and \
                (self.tl.seconds(self.airborne_run_start, i) or 0) >= TOUCHDOWN_MIN_AIRBORNE_S:
            # Touched the runway too briefly to land and flew on: a balked landing.
            self.first_contact, self.bounce_count = None, 0

        # AIRCRAFT_READY - beacon on, on the ground, after a known beacon-off baseline.
        if beacon is False:
            self.beacon_off_seen = True
        if not self.ready_done and self.beacon_off_seen:
            onset = h["ready"].update(og and beacon is True, i, t)
            if onset is not None:
                self.emit("AIRCRAFT_READY", onset)
                self.ready_done = True

        if og and not self.lifted and not self.landed and self.roll_start is None:
            self._departure_ground(i, s, t, gs, lon_kt, brake)
        if og and not self.lifted:
            self._takeoff_roll(i, s, t, gs, brake)
        if not og or self.roll_start is not None:
            self._liftoff(i, s, t, og, gs, vs)
        if not og:
            self._airborne(i, s, t, gs, vs, ra, ias, alt)
            h["touchdown"].reset()     # a bounce shorter than the hold isn't a touchdown
        if og:
            self._touchdown(i, s, t)
            self._excessive_bank_close()
        if og and self.landed and self.roll_start is None:
            self._arrival_ground(i, s, t, gs, beacon, brake)

    def _count_bounce(self, i):
        """Back in the air straight after a landing contact: a bounce."""
        if self.first_contact is not None:              # contact not confirmed yet
            self.bounce_count += 1
            return
        td = self.touchdown_event
        if td is not None and self.landed and self.roll_start is None:
            since = self.tl.seconds(td.onset, i)
            if since is not None and since <= BOUNCE_WINDOW_S:
                td.details["bounce_count"] += 1

    # departure ground: pushback and taxi out
    def _departure_ground(self, i, s, t, gs, lon_kt, brake):
        h = self.h
        if self.push_start is None and self.taxi_out_start is None:
            backwards = (lon_kt is not None and lon_kt < PUSHBACK_BACKWARD_KT
                         and PUSHBACK_GS_MIN_KT <= gs <= PUSHBACK_GS_MAX_KT and brake is not True)
            onset = h["push"].update(backwards, i, t)
            if onset is not None:
                self.emit("PUSHBACK_STARTED", onset)
                self.push_start = onset
                if self.off_block is None:
                    self.off_block = onset
                h["push"].reset()
                return
        elif self.push_start is not None:
            # Ends once backward motion has stopped (standstill or rolling forward).
            stopped_backing = lon_kt is None or lon_kt >= PUSHBACK_BACKWARD_KT * 0.6
            onset = h["push_end"].update(stopped_backing, i, t)
            if onset is not None:
                self.emit("PUSHBACK_ENDED", onset,
                          {"pushback_duration_s": self.op_seconds(self.push_start, onset)})
                self.push_start = None
                h["push_end"].reset()
            return

        if self.taxi_out_start is None and not self.taxi_out_done:
            moving = (gs > TAXI_OUT_GS_KT and lon_kt is not None and lon_kt > 0.5
                      and brake is not True and any_engine_running(s) is True)
            onset = h["taxi_out"].update(moving, i, t)
            if onset is not None:
                self.emit("TAXI_OUT_STARTED", onset)
                self.taxi_out_start = onset
                if self.off_block is None:
                    self.off_block = onset
                h["taxi_out"].reset()

    def _takeoff_roll(self, i, s, t, gs, brake):
        h = self.h
        if self.roll_start is None:
            if gs < TAKEOFF_ROLL_SLOW_KT:
                self.last_slow = i
            thrust = all_n1(s, lambda n1: n1 >= TAKEOFF_N1_PCT) and reversers_state(s) is not True
            self.thrust_start = (self.thrust_start if self.thrust_start is not None else i) if thrust else None
            onset = h["roll"].update(thrust and gs >= TAKEOFF_GS_KT and brake is not True, i, t)
            if onset is None:
                return
            # The roll began when thrust was set and the aircraft started moving.
            roll_onset = self.thrust_start
            if self.last_slow is not None and self.last_slow > roll_onset:
                roll_onset = self.last_slow
            if self.push_start is not None:
                self.push_start = None
            self.emit("TAKEOFF_ROLL_STARTED", roll_onset)
            if self.taxi_out_start is not None:
                self.emit("TAXI_OUT_ENDED", roll_onset, {
                    "taxi_out_duration_s": self.op_seconds(self.taxi_out_start, roll_onset),
                    "taxi_out_distance_nm": half_up(self.tl.distance_nm(self.taxi_out_start, roll_onset), 2)})
                self.taxi_out_start = None
            self.taxi_out_done = True
            self.roll_start, self.peak_gs = roll_onset, gs
            self.abort_start = None
            self.landed = False        # a touch-and-go turns the arrival into a new departure
            self.taxi_in_start = None
            h["roll"].reset()
            h["reject"].reset()
            return

        # REJECTED_TAKEOFF - thrust taken off during a confirmed roll and the aircraft
        # slowed right down. Timed at the thrust reduction: the decision to stop.
        self.peak_gs = max(self.peak_gs, gs)
        if all_n1(s, lambda n1: n1 >= TAKEOFF_N1_PCT) and reversers_state(s) is not True:
            self.abort_start = None
        elif self.abort_start is None:
            self.abort_start = i
        rejected = gs < REJECT_GS_KT and all_n1(s, lambda n1: n1 < REJECT_N1_PCT)
        onset = h["reject"].update(rejected, i, t)
        if onset is not None:
            abort = self._reject_decision(self.abort_start if self.abort_start is not None else onset)
            details = {"peak_ground_speed_kt": half_up(self.peak_gs),
                       "rejected_roll_duration_s": self.op_seconds(self.roll_start, i),
                       "rejected_roll_distance_m": half_up(self._metres(self.roll_start, i))}
            details.update(self._rejected_takeoff_analysis(self.roll_start, abort))
            self.emit("REJECTED_TAKEOFF", abort, details, confirm=i)
            self.roll_start = None
            self.thrust_start = self.abort_start = None
            self.taxi_out_done = False   # a new taxi segment may follow
            h["reject"].reset()

    def _reject_decision(self, below):
        """The moment the thrust came back: N1 drops below TAKEOFF_N1_PCT seconds after the
        levers go to idle (spool-down), so go back to where it started falling fast."""
        samples, k = self.samples, below
        start = samples[below].pc
        while k > 0 and start is not None:
            a, b = samples[k - 1], samples[k]
            if a.pc is None or b.pc is None or start - a.pc > REJECT_LOOKBACK_S or a.on_ground is False:
                break
            dt = b.pc - a.pc
            if dt <= 0:
                k -= 1
                continue
            drops = [(getattr(a, f"engine_{e}_n1_pct"), getattr(b, f"engine_{e}_n1_pct")) for e in installed(a)]
            if not drops or any(x is None or y is None or (x - y) / dt < REJECT_SPOOL_DOWN_PCT_S
                                for x, y in drops):
                break
            k -= 1
        return k

    def _rejected_takeoff_analysis(self, roll, abort):
        """What happened in a rejected takeoff, from the decision to the stop."""
        samples, last = self.samples, len(self.samples) - 1
        a = samples[abort]
        first = lambda test, start=abort: next(
            (k for k in range(start, last + 1)
             if (self.tl.seconds(abort, k) or 0) <= RTO_ANALYSIS_MAX_S and test(samples[k])), None)
        stop = first(lambda x: x.ground_speed_kt is not None and x.ground_speed_kt < RTO_STOPPED_KT)
        end = stop if stop is not None else first(lambda x: x.ground_speed_kt is not None
                                                  and x.ground_speed_kt < REJECT_GS_KT)
        span = range(roll, (end if end is not None else abort) + 1)
        after = lambda k: self.op_seconds(abort, k) if k is not None else None
        idle = first(lambda x: all_n1(x, lambda n1: n1 < RTO_IDLE_N1_PCT))
        spoilers = first(lambda x: spoilers_deployed(x) is True)
        brakes = first(lambda x: max(x.left_brake_position or 0, x.right_brake_position or 0) >= RTO_BRAKES_PCT)
        # Reverse thrust: from the first deployment after the decision until stowed again.
        reverse, deployed = [], False
        for k in range(abort, last + 1):
            state = reversers_state(samples[k])
            if state is True:
                reverse.append(k)
                deployed = True
            elif deployed and state is False or (self.tl.seconds(abort, k) or 0) > RTO_ANALYSIS_MAX_S:
                break
        # Deceleration over one-second steps, abort -> stop.
        decel, k0 = [], abort
        for k in range(abort + 1, (end if end is not None else abort) + 1):
            dt = self.tl.seconds(k0, k)
            if dt is not None and dt >= 1.0:
                g0, g1 = samples[k0].ground_speed_kt, samples[k].ground_speed_kt
                if g0 is not None and g1 is not None:
                    decel.append((g0 - g1) / dt)
                k0 = k
        peak_gs = max((samples[k].ground_speed_kt or 0) for k in span)
        peak_ias = max((samples[k].ias_kt or 0) for k in span)
        stopping_s = self.tl.seconds(abort, end) if end is not None else None
        slowed = peak_gs - (samples[end].ground_speed_kt or 0) if end is not None else None
        failed = [e for e in installed(a)
                  if flag(getattr(a, f"eng_failed_{e}")) or flag(getattr(a, f"eng_on_fire_{e}"))
                  or any_engine_running(a) is not None and flag(getattr(a, f"eng_combustion_{e}")) is False]
        out = {
            "abort_ias_kt": half_up(a.ias_kt), "abort_ground_speed_kt": half_up(a.ground_speed_kt),
            "peak_ias_kt": half_up(peak_ias),
            "time_from_roll_start_s": self.op_seconds(roll, abort),
            "distance_from_roll_start_m": half_up(self._metres(roll, abort)),
            "time_to_idle_s": after(idle),
            "ground_spoilers_deployed": spoilers is not None,
            "time_to_spoilers_s": after(spoilers),
            "brakes_applied": brakes is not None,
            "time_to_brakes_s": after(brakes),
            "max_brake_pct": half_up(max((max(samples[k].left_brake_position or 0,
                                               samples[k].right_brake_position or 0) for k in span), default=0)),
            "rto_autobrake_signal": True if any(flag(samples[k].rejected_takeoff_brakes_active) for k in span)
                                    else None,
            "reversers_used": bool(reverse),
            "reverse_duration_s": self.op_seconds(reverse[0], reverse[-1]) if reverse else None,
            "max_deceleration_kt_s": half_up(max(decel), 1) if decel else None,
            "average_deceleration_kt_s": half_up(slowed / stopping_s, 1) if slowed and stopping_s else None,
            "max_deceleration_g": half_up(max(decel) * NM_TO_M / 3600 / STANDARD_GRAVITY, 2) if decel else None,
            "came_to_stop": stop is not None,
            "stopping_time_s": self.op_seconds(abort, end) if end is not None else None,
            "stopping_distance_m": half_up(self._metres(abort, end)) if end is not None else None,
            "total_distance_m": half_up(self._metres(roll, end)) if end is not None else None,
            "engine_failure_or_fire_at_abort": failed or None,
            "flaps": self._flaps_label(a),
        }
        heading = a.heading_true_deg
        plan = self.plan
        place = self._place(roll, abort, heading, plan["origin"] if plan else None,
                            plan["takeoff"] if plan else None)
        out.update({"takeoff_airport_icao": place["icao"], "takeoff_runway": place["runway"],
                    "takeoff_runway_source": place["source"]})
        if plan:
            t = plan["takeoff"]
            v1 = t.get("speeds_v1")
            out.update({
                "planned_takeoff_runway": t.get("identifier"),
                "planned_runway_length_m": half_up(t["length"] * 0.3048) if t.get("length") else None,
                "planned_v1_kt": half_up(v1),
                "abort_ias_vs_v1_kt": half_up(a.ias_kt - v1) if a.ias_kt is not None and v1 else None,
                "abort_below_v1": a.ias_kt < v1 if a.ias_kt is not None and v1 else None,
            })
        return out

    def _metres(self, a, b):
        nm = self.tl.distance_nm(a, b)
        return None if nm is None else nm * NM_TO_M

    def _flaps_label(self, s):
        reader = self.sources["flaps"][0]
        value = reader(s) if reader else None
        return value.replace("FLAPS_", "") if value else None

    def _takeoff_performance(self, roll, liftoff):
        """Rotation, weight, flaps and wind for the takeoff (roll start -> liftoff)."""
        samples = self.samples
        o = samples[liftoff]
        # Takeoff weight and fuel are at brake release (the start of the roll), as on the
        # loadsheet and in the SimBrief plan; at liftoff only if the roll wasn't recorded.
        w = samples[roll] if roll is not None else o
        gw, fob = w.aircraft_gross_weight_kg, w.fuel_total_kg
        out = {"rotation_ias_kt": None, "rotation_rate_deg_s": None,
               "takeoff_weight_kg": half_up(gw),
               "zero_fuel_weight_kg": half_up(gw - fob) if gw is not None and fob is not None else None,
               "takeoff_fuel_kg": half_up(fob),
               "takeoff_flaps": self._flaps_label(samples[liftoff - 1] if liftoff else o),
               "headwind_kt": None, "crosswind_kt": None}
        self.takeoff_heading = None
        if roll is not None and roll < liftoff:
            self._rotation_and_wind(roll, liftoff, out)
        plan = self.plan
        place = self._place(self._roll_back(liftoff, roll), liftoff, self.takeoff_heading,
                            plan["origin"] if plan else None, plan["takeoff"] if plan else None)
        out.update({"takeoff_airport_icao": place["icao"], "takeoff_runway": place["runway"],
                    "takeoff_runway_source": place["source"]})
        if plan:
            t = plan["takeoff"]
            vr = t.get("speeds_vr")
            out.update({
                "planned_takeoff_runway": t.get("identifier"),
                "planned_takeoff_runway_used": self._planned_runway_used(place, plan["origin"], t, self.takeoff_heading),
                "planned_takeoff_flaps": t.get("flap_setting"),
                "planned_v1_kt": half_up(t.get("speeds_v1")), "planned_vr_kt": half_up(vr),
                "planned_v2_kt": half_up(t.get("speeds_v2")),
                "rotation_vs_planned_vr_kt": out["rotation_ias_kt"] - vr
                if out["rotation_ias_kt"] is not None and vr is not None else None,
            })
            if out["rotation_vs_planned_vr_kt"] is not None:
                out["rotation_vs_planned_vr_kt"] = half_up(out["rotation_vs_planned_vr_kt"])
        return out

    def _rotation_and_wind(self, roll, liftoff, out):
        samples = self.samples
        o = samples[liftoff]
        roll_samples = samples[roll:liftoff]
        # Rotation: the nose rising above the attitude it had on the nosewheel.
        baseline = [standard_pitch(s) for s in roll_samples
                    if s.ias_kt is not None and s.ias_kt < ROTATION_BASELINE_IAS_KT
                    and standard_pitch(s) is not None]
        if baseline:
            nosewheel = statistics.median(baseline)
            k = liftoff
            while k > roll and (standard_pitch(samples[k - 1]) or 0) > nosewheel + ROTATION_PITCH_DEG:
                k -= 1
            rotation = min(k, liftoff - 1)
            r = samples[rotation]
            out["rotation_ias_kt"] = half_up(r.ias_kt)
            seconds = self.tl.seconds(rotation, liftoff)
            if seconds and seconds >= 0.5 and standard_pitch(o) is not None and standard_pitch(r) is not None:
                out["rotation_rate_deg_s"] = half_up((standard_pitch(o) - standard_pitch(r)) / seconds, 1)
        # Wind along / across the runway, which is the heading held on the roll.
        runway = circular_mean_deg([s.heading_true_deg for s in roll_samples])
        head, cross = wind_components(*mean_wind(roll_samples), runway)
        out["headwind_kt"], out["crosswind_kt"] = half_up(head), half_up(cross)
        self.takeoff_heading = runway

    def _roll_back(self, liftoff, roll):
        """The sample RUNWAY_ROLL_S before liftoff (not before the roll began): with the
        liftoff it gives two points on the runway, past any turn onto it."""
        k, moment = liftoff, self.samples[liftoff].pc
        first = roll if roll is not None else 0
        while k > first and moment is not None and self.samples[k - 1].pc is not None \
                and moment - self.samples[k - 1].pc <= RUNWAY_ROLL_S and self.samples[k - 1].on_ground:
            k -= 1
        return k

    def _roll_ahead(self, contact):
        """The sample RUNWAY_ROLL_S after first contact (still on the landing roll)."""
        k, moment, last = contact, self.samples[contact].pc, len(self.samples) - 1
        while k < last and moment is not None and self.samples[k + 1].pc is not None \
                and self.samples[k + 1].pc - moment <= RUNWAY_ROLL_S:
            k += 1
        return k

    def _place(self, a, b, heading, planned_airport, planned_runway):
        """The airport and runway of a takeoff or landing roll (samples a -> b, both on the runway).

        From the runway database when a runway's centreline fits the roll; otherwise - no
        database, the airport or its runway positions aren't in it, two runways fit - the
        planned runway is taken as the one used, when the aircraft is at the planned airport
        and the heading held on the roll doesn't rule that runway out.
        Returns {"icao", "name", "runway", "source", "airport"} (None where unknown).
        """
        p, q = self.samples[a], self.samples[b]
        place = {"icao": None, "name": None, "runway": None, "source": None, "airport": None}
        if None in (p.latitude_deg, p.longitude_deg, q.latitude_deg, q.longitude_deg):
            return place
        plan = self.plan or {}
        prefer = [(plan.get(name) or {}).get("icao") for name in ("origin", "destination", "alternate")]
        found = self._ask(lambda db: db.match_runway((p.latitude_deg, p.longitude_deg),
                                                     (q.latitude_deg, q.longitude_deg), prefer))
        if found:
            airport, runway, code = found["airport"], found["runway"], found["airport"]["code"]
            # Written as the plan writes them when they are the planned airport and runway.
            if planned_airport and AirportDatabase.is_airport(airport, planned_airport["icao"]):
                code = planned_airport["icao"]
                if runway_key(runway) == runway_key((planned_runway or {}).get("identifier")):
                    runway = planned_runway["identifier"]
            place.update(icao=code, name=airport["name"], runway=runway,
                         source="runway_database", airport=airport)
            return place
        at_planned = planned_airport and None not in (planned_airport["latitude_deg"],
                                                      planned_airport["longitude_deg"]) and haversine_nm(
            q.latitude_deg, q.longitude_deg, planned_airport["latitude_deg"],
            planned_airport["longitude_deg"]) <= AIRPORT_MATCH_NM
        if at_planned:
            airport = self._ask(lambda db: db.airport(planned_airport["icao"]))
            place.update(icao=planned_airport["icao"], name=airport["name"] if airport else None, airport=airport)
            identifier = (planned_runway or {}).get("identifier")
            if identifier and runway_matches(heading, planned_runway.get("true_course")) is not False:
                place.update(runway=identifier, source="planned")
        else:
            airport = self._ask(lambda db: db.nearest_airport(q.latitude_deg, q.longitude_deg, AIRPORT_MATCH_NM))
            if airport:
                place.update(icao=airport["code"], name=airport["name"], airport=airport)
        return place

    def _ask(self, question):
        """A database lookup; None without a database. One that fails switches the database
        off for the rest of the flight (the plan is used instead) and is noted in the report."""
        if self.airports is None:
            return None
        try:
            return question(self.airports)
        except Exception as exc:          # a damaged index or CSV must never stop the parser
            self.methods["airport_database_error"] = f"{type(exc).__name__}: {exc} - planned runways used instead"
            self.airports = None
            return None

    @staticmethod
    def _planned_runway_used(place, planned_airport, planned_runway, heading):
        """Was the planned runway the one used? None when it can't be told."""
        identifier = planned_runway.get("identifier")
        if not identifier:
            return None
        if place["source"] == "runway_database":
            # The same runway number at another airport (a diversion) isn't the planned runway.
            return (AirportDatabase.is_airport(place["airport"], planned_airport["icao"])
                    and runway_key(place["runway"]) == runway_key(identifier))
        if place["icao"] != planned_airport["icao"]:
            return False if place["icao"] else None
        return runway_matches(heading, planned_runway.get("true_course"))

    def _plan_takeoff_checks(self, roll, liftoff, details):
        """Weight and fuel limits from the SimBrief plan, for the flight's first takeoff."""
        plan, o = self.plan, self.samples[roll if roll is not None else liftoff]
        # Maximum takeoff weight (at brake release): structural, or the planned runway's performance
        # limit when that runway was used and is the lower of the two.
        mtow, limit = plan["max_tow_struct_kg"], "structural"
        runway_limit = plan["takeoff_runway_limit_kg"]
        if runway_limit is not None and details.get("planned_takeoff_runway_used") \
                and (mtow is None or runway_limit < mtow):
            mtow, limit = runway_limit, f"runway {plan['takeoff']['identifier']} performance"
        gw = o.aircraft_gross_weight_kg
        zfw = gw - o.fuel_total_kg if gw is not None and o.fuel_total_kg is not None else None
        exceeded = []
        if gw is not None and mtow is not None and gw > mtow:
            exceeded.append("takeoff_weight")
        if zfw is not None and plan["max_zfw_kg"] is not None and zfw > plan["max_zfw_kg"]:
            exceeded.append("zero_fuel_weight")
        if exceeded:
            self.emit("OVERWEIGHT_TAKEOFF", liftoff, {
                "takeoff_weight_kg": half_up(gw), "max_takeoff_weight_kg": half_up(mtow),
                "takeoff_weight_limit": limit,
                "zero_fuel_weight_kg": half_up(zfw), "max_zero_fuel_weight_kg": half_up(plan["max_zfw_kg"]),
                "exceeded": exceeded})
        # Fuel at brake release against the plan's minimum takeoff fuel.
        r = o
        minimum = plan["min_takeoff_fuel_kg"]
        if r.fuel_total_kg is not None and minimum is not None and r.fuel_total_kg < minimum:
            self.emit("TAKEOFF_FUEL_BELOW_MINIMUM", roll if roll is not None else liftoff, {
                "takeoff_fuel_kg": half_up(r.fuel_total_kg), "minimum_takeoff_fuel_kg": half_up(minimum),
                "shortfall_kg": half_up(minimum - r.fuel_total_kg)})

    def _liftoff(self, i, s, t, og, gs, vs):
        h = self.h
        if self.lifted:
            return
        departing = self.roll_start is not None or (self.seen_ground and not self.landed)
        onset = h["liftoff"].update(not og and departing and gs > LIFTOFF_GS_KT and vs > LIFTOFF_VS_FPM,
                                    i, t)
        if onset is None:
            return
        onset = self.airborne_run_start if self.airborne_run_start is not None else onset
        o = self.samples[onset]
        roll = self.roll_start
        details = {
            "pitch_deg": half_up(standard_pitch(o), 1),
            "bank_deg": half_up(standard_bank(o), 1),
            "takeoff_roll_duration_s": self.op_seconds(roll, onset) if roll is not None else None,
            "takeoff_roll_distance_m": half_up(self._metres(roll, onset)) if roll is not None else None}
        details.update(self._takeoff_performance(roll, onset))
        self.emit("LIFTOFF", onset, details)
        if self.first_takeoff is None:
            if self.plan:
                self._plan_takeoff_checks(roll, onset, details)
            self.first_takeoff = roll
        self.lifted, self.landed, self.liftoff = True, False, onset
        self.roll_start = None
        self.initial_climb_done = False
        self.climb_armed, self.climb_segment_start = False, onset
        self.level_off, self.cruise_reached = None, False
        self.descended = False
        self.descent_segments, self.level_off_at = 0, None
        self._clear_approach()
        self._clear_gates()
        self.gate_results = {}
        self.threshold_ias = None
        self.final_done = self.final_active = self.low_approach_seen = False
        self.touchdown_armed = False
        self.first_contact, self.bounce_count = None, 0
        self.completed_done = False
        h["liftoff"].reset()

    def _airborne(self, i, s, t, gs, vs, ra, ias, alt):
        h = self.h
        hl = height_above_landing(s)
        if not self.touchdown_armed and h["td_arm"].update(ra > TOUCHDOWN_REARM_RA_FT, i, t) is not None:
            self.touchdown_armed = True

        # INITIAL_CLIMB - climbing through 1,500 ft above the runway.
        if self.lifted and not self.initial_climb_done:
            onset = h["initial_climb"].update(height_above_departure(s) >= INITIAL_CLIMB_HEIGHT_FT
                                              and vs >= INITIAL_CLIMB_VS_FPM, i, t)
            if onset is not None:
                self.emit("INITIAL_CLIMB", onset,
                          {"pitch_deg": half_up(standard_pitch(self.samples[onset]), 1)})
                self.initial_climb_done = True

        # Sustained climb: arms TOC; a climb ends any descent segment. Climbing on
        # from a level-off: a short one was an intermediate (ATC) level-off in the
        # climb; one long enough to be the cruise makes this a step climb.
        onset = h["climb"].update(vs >= CLIMB_VS_FPM, i, t)
        if onset is not None:
            if self.level_off is not None:
                held = self.tl.seconds(self.level_off["onset"], onset)
                if held is not None and held < CRUISE_LEVEL_MIN_S:
                    self.climb_segment_start = self.level_off["segment"]
                    self.level_off, self.tod_armed = None, False
                else:
                    self._confirm_cruise_level()
            if not self.climb_armed and not self.cruise_reached and not self.descended:
                self.climb_armed = True
                if self.climb_segment_start is None:
                    self.climb_segment_start = onset
            self.descent_start = None

        # TOC - the level-off at the top of the climb, timestamped at its start. It
        # is only confirmed once it proves to be the cruise level: the descent
        # follows it, or it lasts long enough that the next climb is a step climb.
        onset = h["level"].update(alt > TOC_MIN_ALT_FT and abs(vs) <= LEVEL_VS_FPM, i, t)
        if onset is not None and self.climb_armed and not self.descended:
            seg = self.climb_segment_start if self.climb_segment_start is not None else onset
            self.level_off = {"onset": onset, "segment": seg, "cruise": None}
            self.climb_armed, self.climb_segment_start = False, None
            self.tod_armed, self.level_segment_start = True, onset

        # CRUISE - altitude held within a band for 2 minutes at the cruise level.
        if ra > CRUISE_MIN_RA_FT and abs(vs) <= LEVEL_VS_FPM:
            if self.cruise_window is None or abs(alt - self.cruise_window[1]) > CRUISE_ALT_BAND_FT:
                self.cruise_window = (i, alt)
        else:
            self.cruise_window = None
        if (not self.cruise_reached and not self.descended and self.cruise_window is not None
                and t - self.op_time(self.cruise_window[0]) >= CRUISE_HOLD_S):
            if self.level_off is not None:
                if self.level_off["cruise"] is None:
                    self.level_off["cruise"] = i
            elif not self.climb_armed:
                # No climb was observed (recording began in flight): the level is the cruise.
                self.emit("CRUISE", i)
                self.cruise_reached = True
                self.tod_armed, self.level_segment_start = True, self.cruise_window[0]

        # TOD - the descent from the cruise level: -300 ft/min or more for 10 s and
        # 500 ft lost, so a wobble in the cruise isn't a descent.
        if self.tod_armed:
            onset = h["tod"].update(vs <= TOD_VS_FPM, i, t)
            if onset is not None and self._altitude_lost(onset, alt) >= DESCENT_CONFIRM_LOSS_FT:
                self._confirm_cruise_level()
                seg = self.level_segment_start
                self.emit("TOD", onset, {
                    "cruise_duration_s": self.op_seconds(seg, onset),
                    "cruise_distance_nm": half_up(self.tl.distance_nm(seg, onset), 1),
                    "cruise_average_ground_speed_kt": half_up(self.tl.average(self.tl.gs, seg, onset)),
                    "cruise_average_fuel_flow_kg_h": half_up(self.tl.average_fuel_flow(seg, onset)),
                    "cruise_fuel_used_kg": half_up(self.tl.fuel_kg(seg, onset), 1)})
                self.tod_armed = False
                self.descent_start = onset
                self.descended = True

        # DESCENT - a sustained descent segment (500 ft lost); re-armed by level flight or a
        # climb. Each one after the first resumes the descent from a level-off (or a climb).
        if self.descent_armed:
            onset = h["descent"].update(vs < DESCENT_VS_FPM, i, t)
            if onset is not None and self._altitude_lost(onset, alt) >= DESCENT_CONFIRM_LOSS_FT:
                self.descent_segments += 1
                details = {"descent_segment": self.descent_segments}
                if self.level_off_at is not None:
                    level_index, level_alt = self.level_off_at
                    details.update(level_off_altitude_ft=half_up(level_alt),
                                   level_off_duration_s=self.op_seconds(level_index, onset))
                self.emit("DESCENT", onset, details)
                self.descent_armed = False
                self.descended = True
                if self.descent_start is None:
                    self.descent_start = onset
        else:
            rearm = h["descent_rearm"].update(vs > DESCENT_REARM_VS_FPM, i, t)
            if rearm is not None:
                self.descent_armed = True
                self.level_off_at = (rearm, self.samples[rearm].indicated_altitude_ft)
                h["descent"].reset()

        # An approach attempt is in progress once we're low and descending.
        if self.lifted and h["low_approach"].update(
                hl < LOW_APPROACH_HEIGHT_FT and vs < LOW_APPROACH_VS_FPM, i, t) is not None:
            self.low_approach_seen = True

        # FINAL_APPROACH - low, slow, descending and configured (gear down, or very low).
        gear_down = flag(s.gear_handle_position)
        if not self.final_done:
            onset = h["final"].update(hl < FINAL_HEIGHT_FT and vs < FINAL_VS_FPM and ias < FINAL_IAS_KT
                                      and (gear_down is True or hl < FINAL_GEAR_UP_HEIGHT_FT), i, t)
            if onset is not None:
                seg = self.descent_start
                self.emit("FINAL_APPROACH", onset, {
                    "descent_duration_s": self.op_seconds(seg, onset) if seg is not None else None,
                    "descent_average_vertical_speed_fpm":
                        half_up(self.tl.average(self.tl.vs, seg, onset)) if seg is not None else None,
                    "descent_fuel_used_kg":
                        half_up(self.tl.fuel_kg(seg, onset), 1) if seg is not None else None})
                self.final_done = self.final_active = self.low_approach_seen = True

        # An approach is set up once, after the descent has begun, the aircraft is
        # configured (gear or flaps) or has APPR armed below 5,000 ft above the runway.
        appr_reader = self.sources["approach_mode"][0]
        appr = appr_reader(s) if appr_reader else None
        configured = (gear_down is True or (s.flap_lever_detent or 0) > 0
                      or (s.flaps_handle_index_index or 0) > 0)
        if not self.approach_active:
            if h["approach"].update(self.lifted and self.descended and hl < APPROACH_HEIGHT_FT
                                    and (configured or appr is True), i, t) is not None:
                self.approach_active = True
        if self.approach_active:
            self.approach_gear_seen |= gear_down is True
            self.approach_mode_seen |= appr is True

        # GO_AROUND - the approach is abandoned: thrust to TOGA, a sustained climb
        # that starts low (or anywhere on a set-up approach with the gear down), the
        # gear raised again, or APPR switched off for 10 s while not descending.
        if self.go_around_armed and self.lifted:
            onset, trigger = None, None
            attempt = self.final_active or self.low_approach_seen or self.approach_active
            toga = h["ga_toga"].update(attempt and hl <= GO_AROUND_HEIGHT_FT
                                       and all_n1(s, lambda n1: n1 >= GO_AROUND_N1_PCT), i, t)
            if toga is not None:
                onset, trigger = toga, "toga_thrust"
            if onset is None and (self.final_active or self.low_approach_seen
                                  or (self.approach_active and self.approach_gear_seen)):
                climb = h["go_around"].update(vs >= GO_AROUND_VS_FPM, i, t)
                limit = APPROACH_HEIGHT_FT if self.approach_active else GO_AROUND_HEIGHT_FT
                if climb is not None and height_above_landing(self.samples[climb]) <= limit:
                    onset, trigger = climb, "climb"
            if onset is None and self.approach_active:
                gear_up = h["ga_gear_up"].update(self.approach_gear_seen and gear_down is False, i, t)
                appr_off = h["ga_appr_off"].update(self.approach_mode_seen and appr is False
                                                   and vs > GO_AROUND_REARM_VS_FPM, i, t)
                if gear_up is not None:
                    onset, trigger = gear_up, "gear_raised"
                elif appr_off is not None:
                    onset, trigger = appr_off, "approach_mode_off"
            if onset is not None:
                o = self.samples[onset]
                self._evaluate_gates(None)     # the abandoned approach, judged without a threshold speed
                self.gate_results = {}
                self._clear_gates()
                self.threshold_ias = None
                self.go_around_count += 1
                self.emit("GO_AROUND", onset, {
                    "height_above_runway_ft": half_up(height_above_landing(o)),
                    "radio_altitude_ft": half_up(o.radio_altitude_ft),
                    "pitch_deg": half_up(standard_pitch(o), 1),
                    "trigger": trigger,
                    "go_around_number": self.go_around_count}, confirm=i)
                self.go_around_armed = False
                self.final_active = self.low_approach_seen = False
                self.descent_start = None
                self._clear_approach()
                h["go_around"].reset()
        elif not self.go_around_armed:
            if h["go_around_rearm"].update(vs <= GO_AROUND_REARM_VS_FPM, i, t) is not None:
                # Descending again: a new approach can be set up (and abandoned).
                self.go_around_armed = True
                self.final_done = False
                self._clear_approach()

        # Stabilised-approach gates: the aircraft's state descending through 1,000
        # and 500 ft above the runway, judged once the threshold speed is known.
        if self.lifted and s.h_arr is not None:
            prev = self.prev_height_landing
            if prev is not None and vs < 0:
                for gate in STABLE_GATES_FT:
                    # The last descent through a gate is the one judged: a circuit flown
                    # at 1,000 ft crosses that gate before the final descent does.
                    if prev > gate >= s.h_arr:
                        self.gates[gate] = self._gate_state(i, s)
                if prev > THRESHOLD_HEIGHT_FT >= s.h_arr:
                    self.threshold_ias = s.ias_kt
                    if self.gates:
                        self._evaluate_gates(s.ias_kt)
            self.prev_height_landing = s.h_arr

        self._excessive_bank(i, s, t)

    def _altitude_lost(self, onset, alt):
        start = self.samples[onset].indicated_altitude_ft
        return 0.0 if start is None else start - alt

    def _confirm_cruise_level(self):
        """The pending level-off was the cruise level: emit TOC (and CRUISE if confirmed)."""
        lo = self.level_off
        if lo is None:
            return
        seg, onset = lo["segment"], lo["onset"]
        a, b = self.samples[seg], self.samples[onset]
        gain = (b.plane_altitude - a.plane_altitude
                if a.plane_altitude is not None and b.plane_altitude is not None else None)
        self.emit("TOC", onset, {
            "climb_duration_s": self.op_seconds(seg, onset),
            "climb_altitude_gain_ft": half_up(gain),
            "climb_average_vertical_speed_fpm": half_up(self.tl.average(self.tl.vs, seg, onset)),
            "climb_average_fuel_flow_kg_h": half_up(self.tl.average_fuel_flow(seg, onset)),
            "climb_fuel_used_kg": half_up(self.tl.fuel_kg(seg, onset), 1),
            **({"planned_cruise_altitude_ft": half_up(self.plan["initial_altitude_ft"])} if self.plan else {})})
        if lo["cruise"] is not None:
            self.emit("CRUISE", lo["cruise"])
        self.level_off, self.cruise_reached = None, True

    def _gate_state(self, i, s):
        """What the aircraft was doing at a stabilised-approach gate."""
        k = i
        while k > 0 and i - k < 2000 and self.tl.t[i] - self.tl.t[k] < STABLE_SINK_AVERAGE_S:
            k -= 1
        average = self.tl.average(self.tl.vs, k, i)
        reader = self.sources["flaps"][0]
        return {"index": i, "ias": s.ias_kt,
                "sink_fpm": -average if average is not None else None,
                "gear_down": flag(s.gear_handle_position),
                "flaps": reader(s) if reader else None}

    def _evaluate_gates(self, threshold_ias):
        """Judge the gates passed on this approach; each unstable one is an event."""
        flaps_known = self.sources["flaps"][0] is not None
        for gate in sorted(self.gates, reverse=True):
            g = self.gates[gate]
            reasons = []
            if g["gear_down"] is not True or (flaps_known and g["flaps"] not in LANDING_FLAPS):
                reasons.append("not_in_landing_configuration")
            if g["sink_fpm"] is not None and g["sink_fpm"] > STABLE_MAX_SINK_FPM:
                reasons.append("sink_rate_high")
            delta = None
            if threshold_ias is not None and g["ias"] is not None:
                delta = g["ias"] - threshold_ias
                if delta > STABLE_SPEED_HIGH_KT:
                    reasons.append("speed_high")
                elif delta < -STABLE_SPEED_LOW_KT:
                    reasons.append("speed_low")
            self.gate_results[gate] = not reasons
            if reasons:
                self.emit("UNSTABLE_APPROACH", g["index"], {
                    "gate_height_ft": int(gate),
                    "reasons": reasons,
                    "sink_rate_fpm": half_up(g["sink_fpm"]),
                    "speed_vs_threshold_kt": half_up(delta),
                    "gear_down": g["gear_down"],
                    "flaps": g["flaps"].replace("FLAPS_", "") if g["flaps"] else None})
        self.gates = {}

    def _excessive_bank(self, i, s, t):
        h = self.h
        bank = standard_bank(s)
        if bank is None:
            return
        if self.bank_active is None:
            onset = h["bank"].update(abs(bank) > EXCESSIVE_BANK_DEG, i, t)
            if onset is not None:
                self.emit("EXCESSIVE_BANK_STARTED", onset,
                          {"bank_deg": half_up(standard_bank(self.samples[onset]), 1)})
                self.bank_active = (onset, abs(bank))
                h["bank"].reset()
        else:
            self.bank_active = (self.bank_active[0], max(self.bank_active[1], abs(bank)))
            onset = h["bank_clear"].update(abs(bank) < EXCESSIVE_BANK_CLEAR_DEG, i, t)
            if onset is not None:
                self.emit("EXCESSIVE_BANK_ENDED", onset, {
                    "excessive_bank_duration_s": self.op_seconds(self.bank_active[0], onset),
                    "peak_bank_deg": half_up(self.bank_active[1], 1)})
                self.bank_active = None
                h["bank_clear"].reset()

    def _excessive_bank_close(self):
        # Landing closes an open episode without inventing an airborne recovery.
        self.bank_active = None
        self.h["bank"].reset()
        self.h["bank_clear"].reset()

    def _touchdown(self, i, s, t):
        h = self.h
        if not (self.lifted and self.touchdown_armed):
            return
        # The first contact of a landing: the first ground run after a real airborne
        # leg. A skip back into the air before it settles is a bounce, not a new leg.
        if self.first_contact is None:
            run = self.last_airborne_run
            airborne_long_enough = (run is not None and self.tl.seconds(run[0], run[1]) is not None
                                    and self.tl.seconds(run[0], run[1]) >= TOUCHDOWN_MIN_AIRBORNE_S)
            if not airborne_long_enough:
                return
            self.first_contact, self.bounce_count = self.ground_run_start, 0
        onset = h["touchdown"].update(True, i, t)     # settled on the ground
        if onset is None:
            return
        contact = self.first_contact
        c = self.samples[contact]
        self._confirm_cruise_level()                  # landed without a confirmed TOD
        if self.gates:
            self._evaluate_gates(None)                # 50 ft wasn't seen: no threshold speed
        rate, method, source = self._touchdown_rate(contact)
        peak_g = self._touchdown_g(contact, onset)
        self.methods.setdefault("touchdown_descent_rate", []).append(
            {"touchdown_at_utc": iso_z(c.pc) if c.pc else None, "method": method})
        vs_before = self._vs_before_contact(contact, TOUCHDOWN_MATCH_WINDOW_S)
        slope = self._runway_slope(contact)
        details = {
            "touchdown_descent_rate_fpm": half_up(rate),
            "touchdown_rate_source": source,
            # What most landing-rate tools show: the vertical speed as the wheels touched.
            # It ignores the runway's slope, which the descent rate above includes.
            "touchdown_vertical_speed_fpm": half_up(vs_before) if vs_before is not None else None,
            "runway_slope_pct": half_up(slope, 1),
            "touchdown_peak_g": half_up(peak_g, 2),
            "pitch_deg": half_up(standard_pitch(c), 1),
            "bank_deg": half_up(standard_bank(c), 1),
            "bounce_count": self.bounce_count,
            "landing_weight_kg": half_up(c.aircraft_gross_weight_kg),
            "landing_flaps": self._flaps_label(c),
            "stable_at_1000ft": self.gate_results.get(1000.0),
            "stable_at_500ft": self.gate_results.get(500.0),
        }
        details["headwind_kt"], details["crosswind_kt"], landing_heading = self._landing_wind(contact)
        details["landing_fuel_kg"] = half_up(c.fuel_total_kg)
        lw, max_ldw = c.aircraft_gross_weight_kg, (self.plan or {}).get("max_ldw_kg")
        overweight = lw is not None and max_ldw is not None and lw > max_ldw
        place = self._place(contact, self._roll_ahead(contact), landing_heading,
                            self.plan["destination"] if self.plan else None,
                            self.plan["landing"] if self.plan else None)
        self.landing_place = place
        details.update({"landing_airport_icao": place["icao"], "landing_runway": place["runway"],
                        "landing_runway_source": place["source"]})
        if self.plan:
            details.update(self._plan_landing_details(c, landing_heading, place))
        self.touchdown_event = self.emit("TOUCHDOWN", contact, details, confirm=i)
        # Hard landing - lower limits when landing above the maximum landing weight.
        rate_limit, g_limit = ((OVERWEIGHT_HARD_LANDING_FPM, OVERWEIGHT_HARD_LANDING_G) if overweight
                               else (HARD_LANDING_FPM, HARD_LANDING_G))
        hard_rate = rate is not None and rate > rate_limit
        hard_g = peak_g is not None and peak_g > g_limit
        if hard_rate or hard_g:
            self.emit("HARD_LANDING", contact, {
                "touchdown_descent_rate_fpm": half_up(rate),
                "threshold_exceedance_fpm": half_up(rate - rate_limit) if hard_rate else None,
                "touchdown_peak_g": half_up(peak_g, 2),
                "criterion": "descent_rate_and_g" if hard_rate and hard_g
                             else "descent_rate" if hard_rate else "vertical_g",
                "limits": f"{'overweight landing' if overweight else 'normal'} "
                          f"({rate_limit:.0f} fpm / {g_limit} g)"}, confirm=i)
        if self.plan:
            self._plan_landing_checks(contact, overweight)
        self.legs.append((self.liftoff, contact))
        self.landing_count += 1
        self.lifted, self.landed = False, True
        self.touchdown_armed = False
        self.first_contact, self.bounce_count = None, 0
        self.final_active = self.low_approach_seen = False
        self._clear_approach()
        self._clear_gates()
        self.gate_results = {}
        self.taxi_in_start, self.taxi_in_ended, self.parked_done = None, False, False
        self.in_candidate, self.taxi_in_stops = None, 0
        self.taxi_speed_index, self.rollout_on_runway = None, False
        self.touchdown_index = contact
        self.threshold_ias = None
        self.thrust_start = self.last_slow = None
        h["touchdown"].reset()
        h["vacated"].reset()
        h["taxi_in"].reset()

    def _touchdown_g(self, contact, settled):
        """Peak vertical load factor (g) from first contact to one second after the last
        (the contact it settled on - later than the first after a bounce), or None."""
        end = self.samples[settled].pc
        values = []
        for s in self.samples[contact:]:
            if s.pc is None or end is None or s.pc - end > TOUCHDOWN_G_WINDOW_S:
                break
            g = load_factor(s)
            if g is not None:
                values.append(g)
        return max(values) if values else None

    def _vs_before_contact(self, contact, fresh_s):
        """Vertical speed (fpm, signed) of the last airborne sample, if within fresh_s of contact."""
        if contact < 1:
            return None
        p, c = self.samples[contact - 1], self.samples[contact]
        if p.vertical_speed_fpm is None or p.pc is None or c.pc is None or c.pc - p.pc > fresh_s:
            return None
        return p.vertical_speed_fpm

    def _ra_closure_rate(self, contact):
        """Rate the radio altitude closed on the runway over the last TOUCHDOWN_RA_RATE_S
        before contact (fpm, positive down), fitted by least squares; None if it can't be."""
        start = self.samples[contact].pc
        points = []
        for k in range(contact - 1, -1, -1):
            p = self.samples[k]
            if p.pc is None or start is None or start - p.pc > TOUCHDOWN_RA_RATE_S or p.on_ground or p.paused:
                break
            if p.radio_altitude_ft is not None:
                points.append((p.pc, p.radio_altitude_ft))
        if len(points) < 4 or points[0][0] - points[-1][0] < TOUCHDOWN_RA_RATE_S / 2:
            return None
        slope = fitted_slope(points)                    # ft/s, negative = closing
        return -slope * 60.0 if slope is not None and slope < 0 else None

    def _runway_slope(self, contact):
        """Slope of the runway where the aircraft touched down (%, uphill positive): in the
        last second before contact the radio altitude closed faster than the aircraft
        descended if the ground rose ahead of it (uphill), slower if it fell away. None if
        it can't be fitted. Uphill makes the touchdown descent rate higher than the VS."""
        start, gs = self.samples[contact].pc, self.samples[contact].ground_speed_kt
        if start is None or gs is None or gs < RUNWAY_SLOPE_MIN_GS_KT:
            return None
        altitude, radio = [], []
        for k in range(contact - 1, -1, -1):
            p = self.samples[k]
            if p.pc is None or start - p.pc > RUNWAY_SLOPE_WINDOW_S or p.on_ground or p.paused:
                break
            if p.plane_altitude is not None and p.radio_altitude_ft is not None:
                altitude.append((p.pc, p.plane_altitude))
                radio.append((p.pc, p.radio_altitude_ft))
        if len(altitude) < 4 or altitude[0][0] - altitude[-1][0] < RUNWAY_SLOPE_WINDOW_S / 2:
            return None
        rising = fitted_slope(altitude) - fitted_slope(radio)      # ft/s the ground rose under the aircraft
        return rising / (gs / FT_S_TO_KT) * 100.0

    def _landing_wind(self, contact):
        """(headwind, crosswind, runway heading) at touchdown; the runway heading is the
        heading held on the landing roll."""
        samples = self.samples
        start = samples[contact].pc
        if start is None:
            return None, None, None
        before = [s for s in samples[max(0, contact - 400):contact + 1]
                  if s.pc is not None and start - s.pc <= TOUCHDOWN_WIND_S]
        roll = []
        for s in samples[contact:]:
            if s.pc is None or s.pc - start > LANDING_HEADING_S:
                break
            roll.append(s.heading_true_deg)
        runway = circular_mean_deg(roll)
        head, cross = wind_components(*mean_wind(before), runway)
        return half_up(head), half_up(cross), runway

    def _plan_landing_details(self, c, landing_heading, place):
        """Touchdown compared with the SimBrief plan."""
        plan, land = self.plan, self.plan["landing"]
        lw = c.aircraft_gross_weight_kg
        vref = None
        # VREF scales with the square root of weight (same lift coefficient).
        if land.get("vref_kt") and land.get("vref_weight_kg") and lw:
            vref = land["vref_kt"] * math.sqrt(lw / land["vref_weight_kg"])
        return {
            "planned_landing_runway": land.get("identifier"),
            "planned_landing_runway_used": self._planned_runway_used(place, plan["destination"], land, landing_heading),
            "planned_landing_flaps": land.get("flap_setting"),
            "planned_landing_fuel_kg": half_up(plan["plan_landing_fuel_kg"]),
            "planned_vref_kt": half_up(vref),
            "threshold_speed_kt": half_up(self.threshold_ias),
            "threshold_speed_vs_vref_kt": half_up(self.threshold_ias - vref)
            if self.threshold_ias is not None and vref is not None else None,
        }

    def _plan_landing_checks(self, contact, overweight):
        """Overweight landing, final reserve fuel and diversion, from the SimBrief plan."""
        plan, c = self.plan, self.samples[contact]
        if overweight:
            self.emit("OVERWEIGHT_LANDING", contact, {
                "landing_weight_kg": half_up(c.aircraft_gross_weight_kg),
                "max_landing_weight_kg": half_up(plan["max_ldw_kg"]),
                "excess_kg": half_up(c.aircraft_gross_weight_kg - plan["max_ldw_kg"])})
        reserve = plan["final_reserve_kg"]
        if c.fuel_total_kg is not None and reserve is not None and c.fuel_total_kg < reserve:
            self.emit("LANDING_BELOW_FINAL_RESERVE", contact, {
                "landing_fuel_kg": half_up(c.fuel_total_kg), "final_reserve_fuel_kg": half_up(reserve),
                "shortfall_kg": half_up(reserve - c.fuel_total_kg)})
        self._diversion(contact)

    def _diversion(self, contact):
        """DIVERSION - the (first) landing at another airport than the planned destination,
        with the airport and the runway landed at."""
        plan, c, place = self.plan, self.samples[contact], self.landing_place or {}
        dest = plan["destination"]
        if self.diversion_done or None in (c.latitude_deg, c.longitude_deg):
            return
        here = (c.latitude_deg, c.longitude_deg)
        known = lambda a: None not in (a["latitude_deg"], a["longitude_deg"])
        distance = lambda a: haversine_nm(*here, a["latitude_deg"], a["longitude_deg"]) if known(a) else None
        away = distance(dest)
        airport = place.get("airport") if place.get("source") == "runway_database" else None
        if airport is not None and AirportDatabase.is_airport(airport, dest["icao"]):
            return                                     # on a runway of the planned destination
        if away is None and airport is None:
            return
        if away is not None and away <= DIVERSION_DISTANCE_NM:
            # Close to the destination: a diversion only if the runway landed on belongs to a
            # different airport (not the same one under another code).
            if airport is None or airport["lat"] is None or haversine_nm(
                    airport["lat"], airport["lon"], dest["latitude_deg"], dest["longitude_deg"]) <= SAME_AIRPORT_NM:
                return
        landed_at, icao, name, identified_by = "other_airport", None, None, None
        for key, label in (("alternate", "alternate"), ("origin", "departure_airport")):
            a = plan[key]
            near = distance(a)
            if (airport is not None and AirportDatabase.is_airport(airport, a["icao"])) \
                    or (airport is None and near is not None and near <= AIRPORT_MATCH_NM):
                landed_at, icao, identified_by = label, a["icao"], "flight_plan"
                break
        if airport is not None:
            icao, name, identified_by = icao or airport["code"], airport["name"], "runway_database"
        elif icao is None and place.get("icao"):
            # No runway fitted: the nearest airport in the database (within 5 nm).
            icao, name, identified_by = place["icao"], place.get("name"), "airport_database"
        elif icao is not None:
            found = self._ask(lambda db: db.airport(icao))
            name = found["name"] if found else None
        self.emit("DIVERSION", contact, {
            "planned_destination": dest["icao"],
            "planned_landing_runway": plan["landing"].get("identifier"),
            "landed_at": landed_at, "landed_at_icao": icao, "landed_at_name": name,
            "landed_at_runway": place.get("runway"),
            "identified_by": identified_by,
            "distance_from_destination_nm": half_up(away, 1)})
        self.diversion_done = True

    def _touchdown_rate(self, contact):
        """Descent rate at first contact (fpm, positive down): (rate, method, source)."""
        samples = self.samples
        pre = contact - 1
        if pre < 0:
            return None, "unavailable", None
        before = samples[pre].plane_touchdown_normal_velocity
        start_pc = samples[contact].pc
        # Preferred: the sim's touchdown value - the speed along the ground normal at
        # contact - proven fresh by changing at this contact.
        if before is not None and start_pc is not None:
            k = contact
            while k < len(samples) and samples[k].pc is not None \
                    and samples[k].pc - start_pc <= TOUCHDOWN_MATCH_WINDOW_S:
                value = samples[k].plane_touchdown_normal_velocity
                if value is not None and value != before:
                    return (abs(value) * 60.0, "touchdown_normal_velocity (changed at contact)",
                            "sim_touchdown_velocity")
                k += 1
        # Otherwise: how fast the radio altitude was closing just before contact.
        closure = self._ra_closure_rate(contact)
        if closure is not None:
            return (closure, f"radio altimeter closure rate over the last {TOUCHDOWN_RA_RATE_S} s "
                             "(no fresh touchdown value)", "radio_altimeter")
        # Last resort: vertical speed just before contact, if fresh enough (ignores the runway's slope).
        vs = self._vs_before_contact(contact, TOUCHDOWN_VS_FRESH_S)
        if vs is not None and vs < 0:
            return -vs, "estimated from pre-contact vertical speed", "vertical_speed"
        return None, "unavailable (no fresh touchdown value or pre-contact sample)", None

    def _arrival_ground(self, i, s, t, gs, beacon, brake):
        h = self.h
        if gs < STOPPED_GS_KT:
            if self.stop_start is None:
                self.stop_start = i
        else:
            self.stop_start = None

        # Slowed to taxi speed: the braking milestone of the landing roll.
        if self.taxi_speed_index is None:
            slow = h["taxi_in"].update(TAXI_IN_GS_MIN_KT < gs <= TAXI_IN_GS_MAX_KT and brake is not True,
                                       i, t)
            if slow is not None:
                self.taxi_speed_index = slow

        # TAXI_IN_STARTED - the landing roll ends when the aircraft leaves the runway
        # (ICAO). Without a runway flag (or one that never showed the runway), at taxi speed.
        runway_reader = self.sources["runway"][0]
        on_runway = runway_reader(s) if runway_reader else None
        if on_runway:
            self.rollout_on_runway = True
        if self.taxi_in_start is None:
            td = self.legs[-1][1] if self.legs else None
            since = self.tl.seconds(td, i) if td is not None else None
            if runway_reader is not None and (self.rollout_on_runway
                                              or (since is not None and since < RUNWAY_FLAG_WAIT_S)):
                vacated = h["vacated"].update(self.rollout_on_runway and on_runway is False
                                              and gs <= RUNWAY_VACATED_GS_KT, i, t)
                if vacated is not None:
                    self._emit_taxi_in_started(vacated, "runway_vacated")
            elif self.taxi_speed_index is not None:
                self._emit_taxi_in_started(self.taxi_speed_index, "taxi_speed")

        brake_known = self.sources["parking_brake"][0] is not None
        engines_off = all_engines_off(s)

        # TAXI_IN_ENDED - on-blocks: stopped at the stand. A stop on the parking brake with
        # an engine running is only a candidate. It is confirmed when the engines are shut
        # down there (PARKED_AT_GATE) or the recording ends, and dropped if the aircraft moves
        # on: a brake-set stop on the taxiway (after-landing flows, a hold short) isn't on-blocks.
        if (self.taxi_in_start is not None or self.taxi_speed_index is not None) \
                and not self.taxi_in_ended and brake_known and self.in_candidate is None:
            onset = h["taxi_in_end"].update(gs < STOPPED_GS_KT and brake is True and beacon is True
                                            and any_engine_running(s) is True, i, t)
            if onset is not None:
                self._taxi_in_fallback()
                self.in_candidate = onset
                h["moving_again"].reset()
        if self.in_candidate is not None and not self.taxi_in_ended \
                and h["moving_again"].update(gs > MOVING_AGAIN_GS_KT, i, t) is not None:
            self.in_candidate = None
            self.taxi_in_stops += 1
            h["taxi_in_end"].reset()

        # PARKED_AT_GATE - stopped, brake set (when known), all engines shut down. The brake
        # may already be released again at a confirmed brake-set stop (chocks in).
        parked_brake = brake is not False or self.in_candidate is not None
        if not self.parked_done:
            onset = h["parked"].update(gs < STOPPED_GS_KT and parked_brake and engines_off, i, t)
            if onset is not None:
                self._taxi_in_fallback()
                self._confirm_on_blocks(onset)
                self.emit("PARKED_AT_GATE", onset)
                if self.on_block is None:
                    self.on_block = onset
                self.parked_done = True

        # FLIGHT_COMPLETED - parked, engines off and beacon off; once parked, the brake
        # no longer matters.
        if not self.completed_done:
            onset = h["completed"].update(gs < STOPPED_GS_KT and (parked_brake or self.parked_done)
                                          and engines_off and beacon is False, i, t)
            if onset is not None:
                self._emit_flight_completed(onset)

    def _confirm_on_blocks(self, parked_onset):
        """The engines were shut down at this stop: it was on-blocks (TAXI_IN_ENDED)."""
        if self.taxi_in_ended or self.taxi_in_start is None:
            return
        onset = self.in_candidate
        if onset is None:
            # No 10 s brake-set stop with an engine running (brake unknown, or shut down
            # quickly): on-blocks is when the brake was set in this final standstill, else
            # its start - if an engine was still running then.
            stop = self.stop_start if self.stop_start is not None else parked_onset
            reader = self.sources["parking_brake"][0]
            if reader is not None:
                stop = next((k for k in range(stop, parked_onset + 1) if reader(self.samples[k]) is True), stop)
            if any_engine_running(self.samples[stop]) is True:
                onset = stop
        if onset is not None:
            self._emit_taxi_in_ended(onset, "engine_shutdown")

    def _emit_taxi_in_started(self, onset, roll_end):
        td = self.legs[-1][1] if self.legs else None
        slow = self.taxi_speed_index if self.taxi_speed_index is not None and \
            self.taxi_speed_index <= onset else None
        self.emit("TAXI_IN_STARTED", onset, {
            "landing_roll_duration_s": self.op_seconds(td, onset) if td is not None else None,
            "landing_roll_distance_m": half_up(self._metres(td, onset)) if td is not None else None,
            "time_to_taxi_speed_s": self.op_seconds(td, slow) if td is not None and slow is not None else None,
            "distance_to_taxi_speed_m": half_up(self._metres(td, slow))
                if td is not None and slow is not None else None,
            "landing_roll_end": roll_end})
        self.taxi_in_start = onset

    def _taxi_in_fallback(self):
        """Stopped without having seen the runway exit: taxi-in began at taxi speed."""
        if self.taxi_in_start is None and self.taxi_speed_index is not None:
            self._emit_taxi_in_started(self.taxi_speed_index, "taxi_speed")

    def _emit_taxi_in_ended(self, onset, confirmed_by):
        self.emit("TAXI_IN_ENDED", onset, {
            "taxi_in_duration_s": self.op_seconds(self.taxi_in_start, onset),
            "taxi_in_distance_nm": half_up(self.tl.distance_nm(self.taxi_in_start, onset), 2),
            "intermediate_stops": self.taxi_in_stops,
            "confirmed_by": confirmed_by})
        self.taxi_in_ended = True
        if self.on_block is None:
            self.on_block = onset

    def _emit_flight_completed(self, onset):
        durations = [self.tl.seconds(a, b) for a, b in self.legs]
        distances = [self.tl.distance_nm(a, b) for a, b in self.legs]
        fuel = (self.tl.fuel_kg(self.first_engine_start, onset)
                if self.first_engine_start is not None else None)
        last_touchdown = self.legs[-1][1] if self.legs else None
        trip = self.tl.fuel_kg(self.first_takeoff, last_touchdown)
        planned_trip = (self.plan or {}).get("trip_fuel_kg")
        plan_details = {} if not self.plan else {
            "planned_trip_fuel_kg": half_up(planned_trip),
            "trip_fuel_vs_plan_kg": half_up(trip - planned_trip) if trip is not None and planned_trip else None}
        # Airline measures: block = off-blocks -> on-blocks; trip = takeoff -> landing.
        self.emit("FLIGHT_COMPLETED", onset, {
            "airborne_duration_s": half_up(sum(durations), 1)
                if durations and None not in durations else None,
            "airborne_distance_nm": half_up(sum(distances), 1)
                if distances and None not in distances else None,
            "block_time_s": self.op_seconds(self.off_block, self.on_block),
            "block_fuel_kg": half_up(self.tl.fuel_kg(self.off_block, self.on_block), 1),
            "trip_fuel_kg": half_up(trip, 1),
            **plan_details,
            "flight_fuel_used_kg": half_up(fuel, 1),
            "go_around_count": self.go_around_count,
            "landing_count": self.landing_count})
        if self.first_engine_start is None:
            self.methods["flight_fuel_used"] = ("unavailable: engines were already running when "
                                                "recording started, so the full interval isn't known")
        # A new departure cycle starts after the flight is completed.
        self._reset_cycle()
        self._reset_leg_flags()
        self.completed_done = True
        self.seen_ground = True


# =============================================================================
# LIFECYCLE EVENTS - session, aircraft snapshots, connection
# =============================================================================

def sample_near(samples, moment, direction):
    """Index of the sample closest to `moment` on one side ("before"/"after"),
    provided it is fresh enough to stand for event-time context; else None."""
    best = None
    for s in (reversed(samples) if direction == "before" else samples):
        if s.pc is None:
            continue
        if direction == "before" and s.pc <= moment + 0.5:
            best = s
            break
        if direction == "after" and s.pc >= moment - 1.0:
            best = s
            break
    if best is None:
        return None
    tolerance = 1.0 / (best.sampling_rate_hz or 1.0) + LIFECYCLE_CONTEXT_MARGIN_S
    return best.i if abs(best.pc - moment) <= tolerance else None


def apu_state_label(reader, s):
    value = reader(s) if reader else None
    if value is True:
        return "running"
    if value is False:
        return "off"
    if reader is apu_from_rpm and s.apu_pct_rpm is not None:
        return "starting_or_stopping"   # RPM between the off and running thresholds
    return "unknown"


def aircraft_loaded_details(s, title, sources, resync):
    brake_reader = sources["parking_brake"][0]
    engine_states = [{True: "running", False: "off", None: "unknown"}[state] for state in engines_running(s)]
    details = {
        "aircraft_title": title,
        "apu_state": apu_state_label(sources["apu_running"][0], s),
        "nav_lights_on": flag(s.light_nav),
        "parking_brake_set": brake_reader(s) if brake_reader else None,
        "engine_states": engine_states,
        "gear_damage_present": flag(s.gear_damage_by_speed),
    }
    if resync:
        details["resynchronization"] = True
    return details


def lifecycle_events(samples, snapshot, sources, report):
    events = []
    incomplete = report["incomplete_events"]

    # SESSION_STARTED - the first recorded sample marks the start of map-ready recording.
    if samples:
        events.append(Event("SESSION_STARTED", 0))

    # AIRCRAFT_LOADED - one per snapshot (initial, reloads, reconnections).
    snapshots = []
    if snapshot:
        snapshots = list(snapshot.get("previous_snapshots") or []) + [snapshot]
    if snapshots:
        for snap in snapshots:
            moment = parse_utc(snap.get("captured_at_utc"))
            title = (snap.get("aircraft") or {}).get("title")
            if moment is None:
                continue
            # The initial snapshot is read before the first row. (Loggers before
            # 2026-10-28 restamped captured_at whenever the file was rewritten.)
            index = (0 if snap.get("snapshot_reason") == "initial"
                     else sample_near(samples, moment.timestamp(), "after"))
            if index is None:
                incomplete.append({"event_id": "AIRCRAFT_LOADED", "onset_recorded_at_utc":
                                   snap.get("captured_at_utc"), "missing": ["event-time telemetry"]})
                continue
            resync = snap.get("snapshot_reason") == "reconnected"
            events.append(Event("AIRCRAFT_LOADED", index,
                                aircraft_loaded_details(samples[index], title, sources, resync)))
    elif samples:
        title = next((s.title for s in samples if s.title), None)
        events.append(Event("AIRCRAFT_LOADED", 0, aircraft_loaded_details(samples[0], title, sources, False)))
        report["notes"].append("No snapshot file: AIRCRAFT_LOADED uses the first logged sample.")

    session = (snapshot or {}).get("session")
    if not session:
        report["notes"].append("No session record (log recorded before the logger saved one): "
                               "SESSION_ENDED and connection events can't be determined.")
        incomplete.append({"event_id": "SESSION_ENDED", "onset_recorded_at_utc": None,
                           "missing": ["session end record"]})
        return events

    # SIM_CONNECTION_LOST / RESTORED
    for record in session.get("connection_events") or []:
        lost = parse_utc(record.get("lost_at_utc"))
        restored = parse_utc(record.get("restored_at_utc"))
        if lost is not None:
            index = sample_near(samples, lost.timestamp(), "before")
            if index is None:
                incomplete.append({"event_id": "SIM_CONNECTION_LOST",
                                   "onset_recorded_at_utc": record.get("lost_at_utc"),
                                   "missing": ["event-time telemetry"]})
            else:
                events.append(Event("SIM_CONNECTION_LOST", index))
        if restored is not None:
            index = sample_near(samples, restored.timestamp(), "after")
            outage = half_up(restored.timestamp() - lost.timestamp(), 1) if lost else None
            if index is None:
                incomplete.append({"event_id": "SIM_CONNECTION_RESTORED",
                                   "onset_recorded_at_utc": record.get("restored_at_utc"),
                                   "missing": ["event-time telemetry"]})
            else:
                events.append(Event("SIM_CONNECTION_RESTORED", index,
                                    {"connection_outage_duration_s": outage}))

    # SESSION_ENDED - only for a recording that was finalised successfully.
    ended = parse_utc(session.get("ended_at_utc"))
    started = parse_utc(session.get("recorder_started_at_utc"))
    if session.get("finalized") and ended is not None:
        index = sample_near(samples, ended.timestamp(), "before")
        if index is None:
            incomplete.append({"event_id": "SESSION_ENDED", "onset_recorded_at_utc":
                               session.get("ended_at_utc"), "missing": ["event-time telemetry"]})
        else:
            events.append(Event("SESSION_ENDED", index, {
                "recording_duration_s": half_up(ended.timestamp() - started.timestamp(), 1)
                if started else None}))
    else:
        report["notes"].append("The recording wasn't finalised (crash or closed window): "
                               "no SESSION_ENDED event.")
        incomplete.append({"event_id": "SESSION_ENDED", "onset_recorded_at_utc": None,
                           "missing": ["successful finalisation record"]})
    return events


# =============================================================================
# FLIGHT PHASES
# =============================================================================

def initial_phase(s):
    if s.on_ground is None:
        return "unknown"
    if s.on_ground:
        return "preflight"
    vs = s.vertical_speed_fpm or 0
    return "climb" if vs > CLIMB_VS_FPM else "descent" if vs < TOD_VS_FPM else "cruise"


def refine_phase(phase, s):
    """Phase changes that happen between events (e.g. initial climb -> climb)."""
    # The initial climb ends 1,500 ft above the runway (the INITIAL_CLIMB event).
    if phase == "initial_climb" and height_above_departure(s) >= INITIAL_CLIMB_END_HEIGHT_FT:
        return "climb"
    landing_height = height_above_landing(s)
    # A go-around lasts until a new approach: gear down and descending again.
    if phase == "go_around":
        if flag(s.gear_handle_position) and (s.vertical_speed_fpm or 0) < FINAL_VS_FPM \
                and landing_height < APPROACH_HEIGHT_FT:
            return "approach"
        return phase
    if phase == "descent":
        configured = flag(s.gear_handle_position) or (s.flap_lever_detent or 0) > 0 \
            or (s.flaps_handle_index_index or 0) > 0
        if configured and landing_height < APPROACH_HEIGHT_FT:
            return "approach"
    return phase


def assign_phases(events, samples):
    phase = initial_phase(samples[0]) if samples else "unknown"
    phases = []
    rejecting = False      # a rejected takeoff stays in the takeoff roll until slowed to taxi speed
    for event in events:
        s = samples[event.onset]
        phase = refine_phase(phase, s)
        if rejecting and (phase != "takeoff_roll" or (s.ground_speed_kt or 0) < REJECT_GS_KT):
            phase = "taxi_out" if phase == "takeoff_roll" else phase
            rejecting = False
        rejecting = rejecting or event.event_id == "REJECTED_TAKEOFF"
        target = PHASE_AFTER.get(event.event_id)
        if target and not (event.event_id in ("TOD", "DESCENT") and phase not in DESCENT_PHASE_FROM):
            phase = target
        phases.append(phase)
    return phases


# =============================================================================
# OUTPUT
# =============================================================================

def build_rows(events, phases, samples, flight_uuid, report):
    rows = []
    counter = {}
    sequence = 0
    for event, phase in zip(events, phases):
        s = samples[event.onset]
        missing = [name for name, value in (
            ("sim_timestamp_utc", s.sim), ("recorded_at_utc", s.pc), ("latitude", s.latitude_deg),
            ("longitude", s.longitude_deg), ("altitude_msl_ft", s.plane_altitude),
            ("ias_kt", s.ias_kt), ("ground_speed_kt", s.ground_speed_kt),
            ("vertical_speed_fpm", s.vertical_speed_fpm), ("heading_true_deg", s.heading_true_deg))
            if value is None]
        if missing:
            report["incomplete_events"].append({
                "event_id": event.event_id,
                "onset_recorded_at_utc": iso_z(s.pc) if s.pc else None, "missing": missing})
            continue
        key = (event.event_id, event.onset)
        discriminator = counter.get(key, 0)
        counter[key] = discriminator + 1
        sequence += 1
        record_id = uuid.uuid5(EVENT_NAMESPACE,
                               f"{flight_uuid}|{event.event_id}|{event.onset}|{discriminator}")
        rows.append({
            "event_record_id": str(record_id),
            "flight_id": flight_uuid,
            "event_sequence": sequence,
            "event_id": event.event_id,
            "event_name": EVENT_NAMES[event.event_id],
            "sim_timestamp_utc": iso_z(s.sim),
            "recorded_at_utc": iso_z(s.pc),
            "flight_phase": phase,
            "latitude": half_up(s.latitude_deg, 6),
            "longitude": half_up(s.longitude_deg, 6),
            "altitude_msl_ft": half_up(s.plane_altitude),
            "ias_kt": half_up(s.ias_kt),
            "ground_speed_kt": half_up(abs(s.ground_speed_kt)),
            "vertical_speed_fpm": half_up(s.vertical_speed_fpm),
            "heading_true_deg": half_up(s.heading_true_deg) % 360,
            "details": json.dumps(event.details, separators=(",", ":"), allow_nan=False,
                                  ensure_ascii=False),
        })
    return rows


def validate_rows(rows):
    """The schema's minimum checks; returns a list of problems (empty = valid)."""
    problems = []
    seen = set()
    for row in rows:
        where = f"row {row.get('event_sequence')} ({row.get('event_id')})"
        if set(row) != set(CSV_HEADER):
            problems.append(f"{where}: wrong columns")
            continue
        for column in CSV_HEADER:
            if row[column] is None or row[column] == "":
                problems.append(f"{where}: empty {column}")
        try:
            uuid.UUID(row["event_record_id"])
            uuid.UUID(row["flight_id"])
        except (ValueError, TypeError):
            problems.append(f"{where}: invalid UUID")
        if row["event_record_id"] in seen:
            problems.append(f"{where}: duplicate event_record_id")
        seen.add(row["event_record_id"])
        if not -90 <= row["latitude"] <= 90 or not -180 <= row["longitude"] <= 180:
            problems.append(f"{where}: coordinates out of range")
        if not 0 <= row["heading_true_deg"] <= 359:
            problems.append(f"{where}: heading out of range")
        for column in ("sim_timestamp_utc", "recorded_at_utc"):
            if parse_utc(row[column]) is None:
                problems.append(f"{where}: invalid {column}")
        try:
            if not isinstance(json.loads(row["details"]), dict):
                problems.append(f"{where}: details is not a JSON object")
        except ValueError:
            problems.append(f"{where}: details is not valid JSON")
    return problems


def find_raw_logs():
    old = [p for p in LOG_DIRECTORY.glob(RAW_LOG_PATTERN)
           if not p.name.endswith(IN_PROGRESS_SUFFIX) and "_processed" not in p.name]
    new = FLIGHTS_DIRECTORY.glob(f"*/*/logs/*{FLIGHT_LOG_SUFFIX}") if FLIGHTS_DIRECTORY.is_dir() else []
    return sorted(old) + sorted(new)


def process(log_path):
    log_path = Path(log_path).resolve()
    snapshot, snapshot_path = load_snapshot(log_path)
    default_engines = int((snapshot or {}).get("aircraft", {}).get("number_of_engines") or 2)
    samples, header = load_samples(log_path, default_engines)
    if not samples:
        raise ValueError("the log has no rows")
    plan = load_flight_plan(log_path)
    runway_elevations = assign_heights(samples, plan)

    title = ((snapshot or {}).get("aircraft") or {}).get("title") \
        or next((s.title for s in samples if s.title), "") or ""
    aircraft_cfg = ((snapshot or {}).get("aircraft") or {}).get("aircraft_cfg") or ""
    is_fenix = "fenix" in title.lower() or "fnx" in aircraft_cfg.lower()
    sources = build_sources(header, is_fenix)
    fuel_flow_reported = check_signals(samples, sources, is_fenix)

    flight_uuid = (snapshot or {}).get("flight_uuid") or (snapshot or {}).get("session", {}).get("flight_uuid")
    derived_uuid = flight_uuid is None
    if derived_uuid:
        flight_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://aerologger.local/flights/{log_path.stem}"))

    report = {
        "schema_version": SCHEMA_VERSION,
        "rule_version": RULE_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source_log": {"file": log_path.name, "sha256": sha256(log_path), "rows": len(samples)},
        "snapshot_file": snapshot_path.name if snapshot else None,
        "flight_id": flight_uuid,
        "flight_id_source": ("derived from the log file name (no snapshot with a flight_uuid)"
                             if derived_uuid else "snapshot flight_uuid"),
        "aircraft": {"title": title or None, "profile": "fenix_a320" if is_fenix else "generic"},
        "sign_convention": "pitch_deg nose-up positive; bank_deg right-wing-down positive",
        "data_sources": {name: description for name, (_, description) in sources.items()},
        "flight_plan": ({"file": plan["file"], "origin": plan["origin"]["icao"],
                         "destination": plan["destination"]["icao"], "alternate": plan["alternate"]["icao"]}
                        if plan else "none - no SimBrief plan saved for this flight (NAV0000 or older log): "
                                     "weight, fuel and diversion checks skipped"),
        "unsupported_events": dict(ALWAYS_UNSUPPORTED),
        "incomplete_events": [],
        "notes": [],
    }
    for name, events in (("loc_captured", ["LOC_CAPTURED"]), ("glideslope", ["GLIDESLOPE_CAPTURED"]),
                         ("spoilers_armed", ["SPOILERS_ARMED", "SPOILERS_DISARMED"]),
                         ("ap2", ["AP2_ENGAGED", "AP2_DISENGAGED"]),
                         ("apu_running", ["APU_START", "APU_SHUTDOWN"]),
                         ("apu_bleed", ["APU_BLEED_ON", "APU_BLEED_OFF"]),
                         ("autothrust", ["AUTOTHRUST_ENGAGED", "AUTOTHRUST_DISENGAGED"]),
                         ("approach_mode", ["APPROACH_MODE_ACTIVE"]),
                         ("parking_brake", ["PARKING_BRAKE_SET", "PARKING_BRAKE_RELEASED"]),
                         ("gpws", ["GPWS_WARNING"])):
        if sources[name][0] is None:
            for event_id in events:
                report["unsupported_events"][event_id] = sources[name][1]
    if sources["autothrust"][0] is not None and "Fenix" not in sources["autothrust"][1]:
        report["unsupported_events"]["AUTOTHRUST_DISENGAGED"] = (
            "generic AUTOTHROTTLE ACTIVE can't distinguish 'off' from 'armed'")
    if sources["engine_fuel_control"][0] is None:
        report["notes"].append("No engine master switch / fuel valve in this log: an engine that stops in "
                               "flight is recorded as ENGINE_n_SHUTDOWN_IN_FLIGHT with cause "
                               "'undetermined' unless a fire, sim failure or empty tanks explain it.")
    if sources["parking_brake"][0] is None:
        report["notes"].append("Parking brake unknown: pushback/taxi/park rules skip the brake "
                               "condition, and TAXI_IN_ENDED is placed at the start of the final stop.")

    timeline = Timeline(samples, fuel_flow_reported)
    report["ignored_control_movements"] = ignore_control_slips(samples, timeline, sources, is_fenix)
    airports = AirportDatabase(AIRPORT_DATABASE_DIRECTORY)
    detector = FlightEventDetector(samples, timeline, sources, plan, airports)
    events = detector.run() + lifecycle_events(samples, snapshot, sources, report)
    events.sort(key=lambda e: (e.onset, EVENT_ORDER[e.event_id]))
    # Rejected takeoff analysis (also in the event's details), easy to find in the report.
    report["rejected_takeoffs"] = [
        {"sim_timestamp_utc": iso_z(samples[e.onset].sim) if samples[e.onset].sim else None,
         "recorded_at_utc": iso_z(samples[e.onset].pc) if samples[e.onset].pc else None, **(e.details or {})}
        for e in events if e.event_id == "REJECTED_TAKEOFF"]
    phases = assign_phases(events, samples)
    rows = build_rows(events, phases, samples, flight_uuid, report)

    problems = validate_rows(rows)
    methods = detector.methods
    methods["fuel_used"] = {
        "fuel_on_board": "drop in fuel on board (FUEL TOTAL QUANTITY WEIGHT), as trip/block fuel is "
                         "measured; includes any APU burn",
        "fuel_on_board_refuel_corrected": "drop in fuel on board, corrected for fuel loaded or removed "
                                          "in the interval (see fuel_transfers)",
        "integrated_fuel_flow": "integrated engine fuel flow (the log has no fuel quantity)",
    }
    methods["fuel_used"] = {k: v for k, v in methods["fuel_used"].items() if k in timeline.fuel_methods}
    methods["height_above_runway"] = {
        "method": "MSL altitude minus the runway elevation taken from the log (median altitude on the "
                  "ground within 5 s of liftoff/touchdown); the SimBrief runway elevation where the log has "
                  "no ground run; radio altitude where neither is known",
        "simbrief_runway_elevations_ft": dict(zip(("takeoff", "landing"), plan_runway_elevations(plan)))
                                         if plan else None,
        "ground_runs_ft": [{"takeoff_elevation": dep, "landing_elevation": arr}
                           for dep, arr in runway_elevations
                           if dep is not None or arr is not None][:10],
    }
    methods["engine_stop"] = {
        "detection": "the engine's combustion flag goes off for 2 s; every stop is classified (cause)",
        "failure": f"fire (within {ENGINE_FIRE_LOOKBACK_S:.0f} s before), the sim's ENG FAILED flag, the fuel "
                   f"control still ON (flameout), or fuel on board below {FUEL_EXHAUSTION_KG:.0f} kg",
        "shutdown": "the engine master switch / fuel valve was OFF when it stopped (crew shutdown), or no "
                    "trusted fuel-control signal (cause undetermined): ENGINE_n_SHUTDOWN_IN_FLIGHT in the "
                    "air, ENGINE_n_SHUTDOWN on the ground",
        "on_the_ground": f"at taxi speed a generic fuel valve still open is not proof of a flameout (mixture / "
                         f"cut-off shutdowns leave it open); above {ENGINE_STOP_ROLL_GS_KT:.0f} kt (takeoff or "
                         f"landing roll) a stop is judged as in the air",
        "relight": "the engine starts again while airborne",
    }
    methods["touchdown"] = {
        "descent_rate": "PLANE TOUCHDOWN NORMAL VELOCITY (speed along the ground normal at contact, so a "
                        "sloping runway counts); else the radio altimeter's closure rate over the last "
                        f"{TOUCHDOWN_RA_RATE_S} s; else the vertical speed just before contact",
        "vertical_speed": "VERTICAL SPEED of the last airborne sample - what most landing-rate tools show",
        "peak_g": f"1 + ACCELERATION WORLD Y / g, highest from first contact to {TOUCHDOWN_G_WINDOW_S:.0f} s after "
                  "the contact it settled on",
        "hard_landing": f"descent rate above {HARD_LANDING_FPM:.0f} fpm (9 ft/s) or peak above {HARD_LANDING_G} g; "
                        f"above the maximum landing weight {OVERWEIGHT_HARD_LANDING_FPM:.0f} fpm or "
                        f"{OVERWEIGHT_HARD_LANDING_G} g (Airbus LOAD<15> report criteria)",
    }
    methods["runway_used"] = (
        "the runway in database/runways.csv (OurAirports) whose centreline the roll was on - within "
        f"{RUNWAY_ROLL_S:.0f} s of liftoff / touchdown, both points within 80 m of it and the track within 20 deg; "
        "its airport is the airport. If no runway fits (or two do), the planned runway at the planned airport "
        "unless the roll heading rules it out (source 'planned'); otherwise unknown")
    methods["control_slips"] = (
        f"a lever or switch back in its position within {CONTROL_FLICK_S:.0f} s is ignored (gear, flaps, parking "
        f"brake, spoiler arming, APU bleed); within {CONTROL_SLIP_S:.0f} s for gear down in the air with flaps up or "
        f"{GEAR_SLIP_HEIGHT_FT:.0f} ft or more above the landing runway, flaps from 0 above "
        f"{FLAPS_MAX_ALTITUDE_FT:.0f} ft, and the parking brake in the air - see ignored_control_movements")
    methods["on_blocks"] = ("TAXI_IN_ENDED is the brake-set stop where the engines are then shut down (or the "
                            "recording ends); a brake-set stop the aircraft moves on from is counted in "
                            "intermediate_stops, not as on-blocks")
    report["measurement_methods"] = methods
    report["fuel_transfers"] = [
        {"kind": ep["kind"], "started_at_utc": iso_z(samples[ep["start"]].pc) if samples[ep["start"]].pc else None,
         "ended_at_utc": iso_z(samples[ep["end"]].pc) if samples[ep["end"]].pc else None,
         "fuel_kg": half_up(ep["kg"], 1)} for ep in timeline.transfers]
    report["airport_database"] = {"status": airports.status, "lookups": airports.lookups}
    airports.close()
    report["data_gaps"] = timeline.gap_count
    report["event_counts"] = {}
    for row in rows:
        report["event_counts"][row["event_id"]] = report["event_counts"].get(row["event_id"], 0) + 1
    report["validation_problems"] = problems
    report["export_complete"] = not report["incomplete_events"] and not problems

    key = flight_key(log_path)
    if key:
        out_dir, name = log_path.parent.parent / "processed", key
    else:
        out_dir, name = OUTPUT_DIRECTORY, log_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"{name}_events.csv"
    report_path = out_dir / f"{name}_events_report.json"
    if problems:
        raise RuntimeError("validation failed: " + "; ".join(problems[:5]))
    temp = csv_path.with_name(csv_path.name + ".tmp")
    with open(temp, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(csv_path)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return csv_path, report_path, rows, report


def main():
    parser = argparse.ArgumentParser(description="Detect flight events and write events.csv.")
    parser.add_argument("logs", nargs="*", type=Path,
                        help="raw flight log CSVs (default: every finished log next to the logger)")
    args = parser.parse_args()
    logs = args.logs or find_raw_logs()
    if not logs:
        print(f"No finished flight logs found in {LOG_DIRECTORY} or {FLIGHTS_DIRECTORY}")
        return 1
    failed = 0
    for path in logs:
        if path.name.endswith(IN_PROGRESS_SUFFIX):
            print(f"Skipping {path.name}: still being recorded.")
            continue
        print(f"Processing {path.name} ...")
        try:
            csv_path, report_path, rows, report = process(path)
        except Exception as exc:
            failed += 1
            print(f"  FAILED: {exc}")
            continue
        print(f"  Events         {len(rows)} written ({len(report['event_counts'])} types)")
        print(f"  Incomplete     {len(report['incomplete_events'])} (see report)")
        print(f"  Export         {'complete' if report['export_complete'] else 'INCOMPLETE - see report'}")
        print(f"  Saved to       {csv_path}")
        print(f"  Report         {report_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
