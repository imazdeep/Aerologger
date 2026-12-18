"""
Flight Summary
==============

Builds the one-row-per-flight summary described in docs/flight_summary_supabase.md
from a finished flight, writes it to the flight's analysis folder, and posts it
to Supabase (table public.flight_summary).

Inputs (all local): the raw flight log, its snapshot, and the events written by
parse_events.py (parsed here first if they don't exist yet).

Outputs:
  * <flight>\\analysis\\<key>_analysis.csv   - the row (same columns as the table)
  * a row in Supabase, upserted on flight_uuid (re-running replaces it)

If the upload can't be done (no key yet, no internet...), the flight is marked
pending (<key>_upload_pending.txt next to the CSV) and uploaded the next time
this script runs.

How to use it
-------------
    python scripts/flight_summary.py <flightlog.csv>          # build + upload one flight
    python scripts/flight_summary.py --no-upload <log.csv>    # build only
    python scripts/flight_summary.py --retry                  # upload every pending flight

Supabase access: supabase_settings.json in the project folder (not in git) holds
the project URL and its secret key. The logger runs this automatically after
each flight. Only the Python standard library is used.
"""

import argparse
import csv
import json
import math
import re
import statistics
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent          # <project>/scripts
PROJECT_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import parse_events as pe  # noqa: E402  (shares the event parser's loaders and measurements)

SETTINGS_FILE = PROJECT_DIR / "supabase_settings.json"
DEFAULT_SETTINGS = {"url": "https://fhbcyfbmryuwklivolhl.supabase.co", "secret_key": "",
                    "table": "flight_summary"}
FLIGHTS_DIRECTORY = Path.home() / "Documents" / "Aerologger"   # LOG_DIRECTORY in the logger
OLD_ANALYSIS_DIRECTORY = PROJECT_DIR / "dummy_data" / "analysis"  # for the older logs kept as dummy data
DEFAULT_FLIGHT_NUMBER = "NAV0000"
PENDING_SUFFIX = "_upload_pending.txt"
CONSISTENCY_TOLERANCE_KG = 5.0
FT_TO_NM = 1 / 6076.12

ALERT_EVENTS = ["GO_AROUND", "REJECTED_TAKEOFF", "UNSTABLE_APPROACH", "HARD_LANDING", "OVERWEIGHT_TAKEOFF",
                "OVERWEIGHT_LANDING", "TAKEOFF_FUEL_BELOW_MINIMUM", "LANDING_BELOW_FINAL_RESERVE", "DIVERSION",
                "OVERSPEED_STARTED", "STALL_WARNING_STARTED", "EXCESSIVE_BANK_STARTED", "GPWS_WARNING",
                "LANDING_GEAR_DAMAGED",
                *[f"ENGINE_{i}_{kind}" for kind in ("FAILURE", "SHUTDOWN_IN_FLIGHT") for i in range(1, 5)]]

# The table's columns, in order (docs/flight_summary_supabase.md; uploaded_at is set by Supabase).
COLUMNS = [
    "flight_uuid", "flight_key", "flight_number", "flight_date_utc", "simbrief_plan_xml_url",
    "simbrief_plan_pdf_url",
    "aircraft_title", "aircraft_type", "aircraft_registration",
    "departure_icao", "arrival_icao", "diverted", "takeoff_latitude", "takeoff_longitude", "landing_latitude",
    "landing_longitude", "airborne_distance_nm", "air_distance_nm", "average_wind_component_kt",
    "off_block_utc", "takeoff_utc", "landing_utc", "on_block_utc", "block_time_s", "airborne_time_s",
    "taxi_out_time_s", "taxi_in_time_s",
    "empty_weight_kg", "payload_kg", "zero_fuel_weight_kg", "ramp_weight_kg", "takeoff_weight_kg",
    "landing_weight_kg",
    "off_block_fuel_kg", "taxi_out_fuel_kg", "takeoff_fuel_kg", "trip_fuel_kg", "landing_fuel_kg",
    "taxi_in_fuel_kg", "on_block_fuel_kg", "block_fuel_kg", "average_fuel_flow_kg_h",
    "fuel_loaded_before_off_block_kg", "fuel_loaded_after_off_block_kg",
    "cruise_pressure_altitude_ft", "max_pressure_altitude_ft", "climb_time_s", "cruise_time_s",
    "cruise_average_tas_kt", "cruise_average_mach", "cruise_average_ground_speed_kt", "cruise_isa_deviation_c",
    "takeoff_heading_true_deg", "takeoff_oat_c", "takeoff_headwind_kt", "takeoff_crosswind_kt", "takeoff_flaps",
    "takeoff_n1_pct", "rotation_ias_kt", "rotation_rate_deg_s", "liftoff_ias_kt", "liftoff_pitch_deg",
    "speed_at_35ft_kt", "takeoff_roll_distance_m",
    "go_around_count", "stable_at_1000ft", "stable_at_500ft", "speed_at_1000ft_kt", "threshold_speed_kt",
    "landing_heading_true_deg", "landing_oat_c", "landing_headwind_kt", "landing_crosswind_kt", "landing_flaps",
    "touchdown_rate_fpm", "touchdown_peak_g", "touchdown_ias_kt", "touchdown_pitch_deg", "touchdown_bank_deg",
    "bounce_count", "hard_landing", "reverse_thrust_s", "landing_distance_m", "distance_to_taxi_speed_m",
    "landing_count",
    "alerts",
    "recording_started_utc", "recording_ended_utc", "recording_end_reason", "flight_completed",
    "data_complete", "rule_version",
    "planned_takeoff_runway", "takeoff_runway", "planned_landing_runway", "landing_runway",
]
TEXT_COLUMNS = {"flight_uuid", "flight_key", "flight_number", "flight_date_utc", "simbrief_plan_xml_url",
                "simbrief_plan_pdf_url", "aircraft_title", "aircraft_type", "aircraft_registration",
                "departure_icao", "arrival_icao", "planned_takeoff_runway", "takeoff_runway",
                "planned_landing_runway", "landing_runway", "off_block_utc", "takeoff_utc", "landing_utc", "on_block_utc",
                "takeoff_flaps", "landing_flaps", "recording_started_utc", "recording_ended_utc",
                "recording_end_reason", "rule_version"}


# =============================================================================
# SMALL HELPERS
# =============================================================================

def whole(value):
    return None if value is None or not math.isfinite(value) else int(pe.half_up(value))


def dec(value, places):
    return None if value is None or not math.isfinite(value) else pe.half_up(value, places)


# =============================================================================
# THE FLIGHT - everything the summary is built from
# =============================================================================

class Flight:
    """A finished flight's log, snapshot, events and measurements."""

    def __init__(self, log_path):
        self.log_path = Path(log_path).resolve()
        self.key = pe.flight_key(self.log_path) or self.log_path.stem
        new_layout = pe.flight_key(self.log_path) is not None
        self.analysis_dir = self.log_path.parent.parent / "analysis" if new_layout else OLD_ANALYSIS_DIRECTORY
        self.snapshot, _ = pe.load_snapshot(self.log_path)
        self.snapshot = self.snapshot or {}
        self.plan = pe.load_flight_plan(self.log_path)
        self.events, self.report = self._events(new_layout)

        engines = int((self.snapshot.get("aircraft") or {}).get("number_of_engines") or 2)
        self.profile, _, _ = pe.profile_for_log(self.log_path, self.snapshot)
        # Values the event parser doesn't load, read in the same pass over the log.
        self.extra = {c: [] for c in ("tas_kt", "mach", "pressure_altitude_ft", "static_air_temp_c")}
        self.samples, _ = pe.load_samples(self.log_path, engines, extra=self.extra, profile=self.profile)
        pe.assign_heights(self.samples, self.plan)
        self.tl = pe.Timeline(self.samples, pe.engine_fuel_flow_reported(self.samples, self.profile))
        self.by_pc = {pe.iso_z(s.pc): s.i for s in self.samples if s.pc is not None}

    def _events(self, new_layout):
        """Events and report: the saved ones if present, else parsed now."""
        if new_layout:
            base = self.log_path.parent.parent / "processed" / self.key
        else:
            base = pe.OUTPUT_DIRECTORY / self.log_path.stem
        csv_path, report_path = Path(f"{base}_events.csv"), Path(f"{base}_events_report.json")
        if not (csv_path.is_file() and report_path.is_file()):
            csv_path, report_path, _, _ = pe.process(self.log_path)
        with open(csv_path, newline="", encoding="utf-8") as f:
            events = list(csv.DictReader(f))
        for e in events:
            e["details"] = json.loads(e["details"] or "{}")
        with open(report_path, encoding="utf-8") as f:
            return events, json.load(f)

    # ---- finding events and samples ---------------------------------------

    def all(self, event_id):
        return [e for e in self.events if e["event_id"] == event_id]

    def first(self, *event_ids):
        found = [e for e in self.events if e["event_id"] in event_ids]
        return found[0] if found else None

    def last(self, *event_ids):
        found = [e for e in self.events if e["event_id"] in event_ids]
        return found[-1] if found else None

    def index(self, event):
        """Sample index of an event (its onset sample)."""
        return None if event is None else self.by_pc.get(event["recorded_at_utc"])

    def sample(self, event):
        i = self.index(event)
        return None if i is None else self.samples[i]

    @staticmethod
    def detail(event, name):
        return None if event is None else event["details"].get(name)

    # ---- measurements over intervals ---------------------------------------

    def time_average(self, values, a, b, airborne_only=False):
        """Time-weighted average of a per-sample list over samples a..b."""
        total = weight = 0.0
        t = self.tl.t
        for k in range(a, b):
            v0, v1, dt = values[k], values[k + 1], t[k + 1] - t[k]
            if v0 is None or v1 is None or dt <= 0:
                continue
            if airborne_only and (self.samples[k].on_ground or self.samples[k + 1].on_ground):
                continue
            total += (v0 + v1) / 2 * dt
            weight += dt
        return total / weight if weight else None

    def air_distance_nm(self, a, b):
        tas, t = self.extra["tas_kt"], self.tl.t
        nm = 0.0
        for k in range(a, b):
            if tas[k] is None or tas[k + 1] is None or self.samples[k].on_ground or self.samples[k + 1].on_ground:
                continue
            nm += (tas[k] + tas[k + 1]) / 2 * (t[k + 1] - t[k]) / 3600
        return nm

    def heading_held(self, a, b):
        return pe.circular_mean_deg([s.heading_true_deg for s in self.samples[a:b]])


# =============================================================================
# THE SUMMARY ROW
# =============================================================================

def build_summary(flight):
    f, snap, s = flight, flight.snapshot, flight.samples
    simbrief = snap.get("simbrief") or {}
    flight_number = snap.get("flight_id") or DEFAULT_FLIGHT_NUMBER
    plan_used = flight_number != DEFAULT_FLIGHT_NUMBER and simbrief.get("status") == "ok"
    aircraft = snap.get("aircraft") or {}
    weights = snap.get("weight_and_fuel_kg") or {}
    session = snap.get("session") or {}

    out_ev = f.first("PUSHBACK_STARTED", "TAXI_OUT_STARTED")
    lift_ev = f.first("LIFTOFF")
    # The roll that led to the first liftoff - a rejected takeoff's roll comes before it.
    rolls = [e for e in f.all("TAKEOFF_ROLL_STARTED")
             if lift_ev is None or int(e["event_sequence"]) < int(lift_ev["event_sequence"])]
    roll_ev = rolls[-1] if rolls else None
    td_ev = f.last("TOUCHDOWN")
    in_ev = f.last("TAXI_IN_ENDED") or f.last("PARKED_AT_GATE")
    toc_ev, tod_ev = f.first("TOC"), f.first("TOD")
    done_ev = f.last("FLIGHT_COMPLETED")
    taxi_in_ev = f.last("TAXI_IN_STARTED")
    div_ev = f.first("DIVERSION")
    out_i, roll_i, lift_i, td_i, in_i = (f.index(e) for e in (out_ev, roll_ev, lift_ev, td_ev, in_ev))
    toc_i, tod_i = f.index(toc_ev), f.index(tod_ev)
    out_s, roll_s, lift_s, td_s, in_s = (s[i] if i is not None else None for i in (out_i, roll_i, lift_i, td_i, in_i))
    D = lambda event, name: f.detail(event, name)

    r = {c: None for c in COLUMNS}
    # 1. Identity and links
    r["flight_uuid"] = f.report.get("flight_id")
    r["flight_key"] = f.key
    r["flight_number"] = flight_number
    date_source = out_ev or (f.events[0] if f.events else None)
    r["flight_date_utc"] = date_source["sim_timestamp_utc"][:10] if date_source else None
    if plan_used:
        r["simbrief_plan_xml_url"] = simbrief.get("xml_file")
        r["simbrief_plan_pdf_url"] = simbrief.get("pdf_file")
    # 2. Aircraft
    r["aircraft_title"] = aircraft.get("title")
    model = re.search(r"AC_MODEL_([A-Za-z0-9]+)", aircraft.get("model") or "")
    r["aircraft_type"] = model.group(1) if model else aircraft.get("model")
    r["aircraft_registration"] = aircraft.get("registration")
    # 3. Route - the airports and runways actually used (the events take them from the
    # runway database, else from the plan); the planned runways next to them.
    r["departure_icao"] = D(lift_ev, "takeoff_airport_icao")
    r["arrival_icao"] = D(td_ev, "landing_airport_icao")
    if plan_used:
        r["departure_icao"] = (simbrief.get("origin") or {}).get("icao") or r["departure_icao"]
        r["diverted"] = div_ev is not None
        if td_ev is not None and r["arrival_icao"] is None:
            r["arrival_icao"] = (D(div_ev, "landed_at_icao") if div_ev is not None
                                 else (simbrief.get("destination") or {}).get("icao"))
        r["planned_takeoff_runway"] = D(lift_ev, "planned_takeoff_runway")
        r["planned_landing_runway"] = D(td_ev, "planned_landing_runway")
    r["takeoff_runway"] = D(lift_ev, "takeoff_runway")
    r["landing_runway"] = D(td_ev, "landing_runway")
    if lift_ev:
        r["takeoff_latitude"], r["takeoff_longitude"] = float(lift_ev["latitude"]), float(lift_ev["longitude"])
    if td_ev:
        r["landing_latitude"], r["landing_longitude"] = float(td_ev["latitude"]), float(td_ev["longitude"])
    if lift_i is not None and td_i is not None:
        flown = D(done_ev, "airborne_distance_nm")
        r["airborne_distance_nm"] = flown if flown is not None else dec(f.tl.distance_nm(lift_i, td_i), 1)
        r["air_distance_nm"] = dec(f.air_distance_nm(lift_i, td_i), 1)
        gs = [x.ground_speed_kt for x in s]
        wind = [g - t if g is not None and t is not None else None for g, t in zip(gs, f.extra["tas_kt"])]
        r["average_wind_component_kt"] = whole(f.time_average(wind, lift_i, td_i, airborne_only=True))
    # 4. Times
    r["off_block_utc"] = out_ev and out_ev["sim_timestamp_utc"]
    r["takeoff_utc"] = lift_ev and lift_ev["sim_timestamp_utc"]
    r["landing_utc"] = td_ev and td_ev["sim_timestamp_utc"]
    r["on_block_utc"] = in_ev and in_ev["sim_timestamp_utc"]
    r["block_time_s"] = whole(D(done_ev, "block_time_s") or f.tl.seconds(out_i, in_i))
    r["airborne_time_s"] = whole(D(done_ev, "airborne_duration_s") or f.tl.seconds(lift_i, td_i))
    r["taxi_out_time_s"] = whole(f.tl.seconds(out_i, lift_i))
    r["taxi_in_time_s"] = whole(f.tl.seconds(td_i, in_i))
    # 5. Weights
    r["empty_weight_kg"] = whole(weights.get("empty_weight"))
    if roll_s is not None and roll_s.aircraft_gross_weight_kg is not None and roll_s.fuel_total_kg is not None:
        r["zero_fuel_weight_kg"] = whole(roll_s.aircraft_gross_weight_kg - roll_s.fuel_total_kg)
        r["takeoff_weight_kg"] = whole(roll_s.aircraft_gross_weight_kg)
        r["takeoff_fuel_kg"] = whole(roll_s.fuel_total_kg)
    if r["zero_fuel_weight_kg"] is not None and r["empty_weight_kg"] is not None:
        r["payload_kg"] = r["zero_fuel_weight_kg"] - r["empty_weight_kg"]
    r["ramp_weight_kg"] = whole(out_s.aircraft_gross_weight_kg) if out_s else None
    r["landing_weight_kg"] = whole(D(td_ev, "landing_weight_kg") or (td_s and td_s.aircraft_gross_weight_kg))
    # 6. Fuel (fuel used is refuel-corrected, as in the events)
    r["off_block_fuel_kg"] = whole(out_s.fuel_total_kg) if out_s else None
    r["taxi_out_fuel_kg"] = whole(f.tl.fuel_kg(out_i, roll_i))
    trip = D(done_ev, "trip_fuel_kg")
    r["trip_fuel_kg"] = whole(trip if trip is not None else f.tl.fuel_kg(roll_i, td_i))
    r["landing_fuel_kg"] = whole(D(td_ev, "landing_fuel_kg") or (td_s and td_s.fuel_total_kg))
    r["taxi_in_fuel_kg"] = whole(f.tl.fuel_kg(td_i, in_i))
    r["on_block_fuel_kg"] = whole(in_s.fuel_total_kg) if in_s else None
    block = D(done_ev, "block_fuel_kg")
    r["block_fuel_kg"] = whole(block if block is not None else f.tl.fuel_kg(out_i, in_i))
    if r["trip_fuel_kg"] is not None and r["airborne_time_s"]:
        r["average_fuel_flow_kg_h"] = whole(r["trip_fuel_kg"] / r["airborne_time_s"] * 3600)
    if out_i is not None:
        r["fuel_loaded_before_off_block_kg"] = whole(f.tl.moved[out_i])
        if in_i is not None:
            r["fuel_loaded_after_off_block_kg"] = whole(f.tl.moved[in_i] - f.tl.moved[out_i])
    # 7. Climb and cruise
    pressure = f.extra["pressure_altitude_ft"]
    if toc_i is not None:
        r["cruise_pressure_altitude_ft"] = whole(pressure[toc_i])
    airborne_p = [p for p, x in zip(pressure, s) if p is not None and x.on_ground is False]
    r["max_pressure_altitude_ft"] = whole(max(airborne_p)) if airborne_p else None
    r["climb_time_s"] = whole(D(toc_ev, "climb_duration_s"))
    r["cruise_time_s"] = whole(D(tod_ev, "cruise_duration_s"))
    r["cruise_average_ground_speed_kt"] = whole(D(tod_ev, "cruise_average_ground_speed_kt"))
    if toc_i is not None and tod_i is not None and tod_i > toc_i:
        r["cruise_average_tas_kt"] = whole(f.time_average(f.extra["tas_kt"], toc_i, tod_i))
        r["cruise_average_mach"] = dec(f.time_average(f.extra["mach"], toc_i, tod_i), 3)
        isa = [sat - (15 - 1.98 * p / 1000) if sat is not None and p is not None else None
               for sat, p in zip(f.extra["static_air_temp_c"], pressure)]
        r["cruise_isa_deviation_c"] = dec(f.time_average(isa, toc_i, tod_i), 1)
    # 8. Takeoff
    if roll_i is not None and lift_i is not None and lift_i > roll_i:
        r["takeoff_heading_true_deg"] = whole(f.heading_held(roll_i, lift_i))
        n1 = []
        for x in s[roll_i:lift_i]:
            values = [getattr(x, f"engine_{e}_n1_pct") for e in pe.installed(x)]
            if x.ias_kt is not None and x.ias_kt >= 60 and values and None not in values:
                n1.append(sum(values) / len(values))
        r["takeoff_n1_pct"] = dec(statistics.median(n1), 1) if n1 else None
    if lift_s is not None:
        r["takeoff_oat_c"] = dec(f.extra["static_air_temp_c"][lift_i], 1)
        r["liftoff_ias_kt"] = whole(lift_s.ias_kt)
    r["takeoff_headwind_kt"] = D(lift_ev, "headwind_kt")
    r["takeoff_crosswind_kt"] = D(lift_ev, "crosswind_kt")
    r["takeoff_flaps"] = D(lift_ev, "takeoff_flaps")
    r["rotation_ias_kt"] = D(lift_ev, "rotation_ias_kt")
    r["rotation_rate_deg_s"] = D(lift_ev, "rotation_rate_deg_s")
    r["liftoff_pitch_deg"] = D(lift_ev, "pitch_deg")
    r["takeoff_roll_distance_m"] = D(lift_ev, "takeoff_roll_distance_m")
    if lift_i is not None:
        end = td_i if td_i is not None else len(s)
        k = next((k for k in range(lift_i, end) if s[k].h_dep is not None and s[k].h_dep >= 35), None)
        r["speed_at_35ft_kt"] = whole(s[k].ias_kt) if k is not None else None
    # 9. Approach (the final approach to the last landing)
    ga = D(done_ev, "go_around_count")
    r["go_around_count"] = ga if ga is not None else len(f.all("GO_AROUND"))
    r["stable_at_1000ft"] = D(td_ev, "stable_at_1000ft")
    r["stable_at_500ft"] = D(td_ev, "stable_at_500ft")
    if td_i is not None:
        start = lift_i if lift_i is not None else 0
        k1000 = next((k for k in range(td_i - 1, start, -1) if s[k].h_arr is not None and s[k].h_arr >= 1000), None)
        k50 = next((k for k in range(td_i - 1, start, -1) if s[k].h_arr is not None and s[k].h_arr >= 50), None)
        r["speed_at_1000ft_kt"] = whole(s[k1000].ias_kt) if k1000 is not None else None
        threshold = D(td_ev, "threshold_speed_kt")
        r["threshold_speed_kt"] = threshold if threshold is not None else (
            whole(s[k50].ias_kt) if k50 is not None else None)
        # 10. Landing
        r["landing_heading_true_deg"] = whole(pe.circular_mean_deg(
            [x.heading_true_deg for x in s[td_i:] if x.pc is not None and s[td_i].pc is not None
             and x.pc - s[td_i].pc <= pe.LANDING_HEADING_S]))
        r["landing_oat_c"] = dec(f.extra["static_air_temp_c"][td_i], 1)
        r["touchdown_ias_kt"] = whole(td_s.ias_kt)
        k30 = next((k for k in range(td_i, len(s)) if (s[k].ground_speed_kt or 0) <= 30), None)
        if k50 is not None and k30 is not None:
            r["landing_distance_m"] = whole((f.tl.distance_nm(k50, k30) or 0) * pe.NM_TO_M) \
                if f.tl.distance_nm(k50, k30) is not None else None
    r["landing_headwind_kt"] = D(td_ev, "headwind_kt")
    r["landing_crosswind_kt"] = D(td_ev, "crosswind_kt")
    r["landing_flaps"] = D(td_ev, "landing_flaps")
    r["touchdown_rate_fpm"] = D(td_ev, "touchdown_descent_rate_fpm")
    r["touchdown_peak_g"] = D(td_ev, "touchdown_peak_g")
    r["touchdown_pitch_deg"] = D(td_ev, "pitch_deg")
    r["touchdown_bank_deg"] = D(td_ev, "bank_deg")
    r["bounce_count"] = D(td_ev, "bounce_count")
    r["hard_landing"] = bool(f.all("HARD_LANDING")) if td_ev else None
    if td_ev is not None:
        stowed = [e for e in f.all("REVERSERS_STOWED") if e["sim_timestamp_utc"] >= td_ev["sim_timestamp_utc"]]
        deployed = [e for e in f.all("REVERSERS_DEPLOYED") if e["sim_timestamp_utc"] >= td_ev["sim_timestamp_utc"]]
        r["reverse_thrust_s"] = D(stowed[0], "reverse_duration_s") if stowed else (None if deployed else 0)
    r["distance_to_taxi_speed_m"] = D(taxi_in_ev, "distance_to_taxi_speed_m")
    landings = D(done_ev, "landing_count")
    r["landing_count"] = landings if landings is not None else len(f.all("TOUCHDOWN"))
    # 11. Exceptions
    seen = []
    for e in f.events:
        if e["event_id"] in ALERT_EVENTS and e["event_id"] not in seen:
            seen.append(e["event_id"])
    r["alerts"] = seen
    # 12. Recording and data quality
    r["recording_started_utc"] = session.get("recorder_started_at_utc")
    r["recording_ended_utc"] = session.get("ended_at_utc")
    r["recording_end_reason"] = session.get("end_reason")
    r["flight_completed"] = done_ev is not None
    r["rule_version"] = f.report.get("rule_version")
    problems = consistency_problems(r)
    r["data_complete"] = bool(f.report.get("export_complete")) and not problems
    return r, problems


def consistency_problems(r):
    """The weight/fuel balance checks; a failure by more than 5 kg is reported."""
    problems = []
    no_refuel_in_flight = (r["fuel_loaded_after_off_block_kg"] or 0) == 0

    def check(name, left, right, applies=True):
        if not applies or left is None or right is None:
            return
        if abs(left - right) > CONSISTENCY_TOLERANCE_KG:
            problems.append(f"{name}: {left} vs {right}")

    v = r
    total = lambda *xs: None if any(x is None for x in xs) else sum(xs)
    check("ZFW + takeoff fuel = TOW", total(v["zero_fuel_weight_kg"], v["takeoff_fuel_kg"]), v["takeoff_weight_kg"])
    check("ramp weight - taxi fuel = TOW",
          total(v["ramp_weight_kg"], -(v["taxi_out_fuel_kg"] or 0)) if v["taxi_out_fuel_kg"] is not None else None,
          v["takeoff_weight_kg"])
    check("TOW - trip fuel = LW",
          total(v["takeoff_weight_kg"], -(v["trip_fuel_kg"] or 0)) if v["trip_fuel_kg"] is not None else None,
          v["landing_weight_kg"], no_refuel_in_flight)
    check("takeoff fuel - trip fuel = landing fuel",
          total(v["takeoff_fuel_kg"], -(v["trip_fuel_kg"] or 0)) if v["trip_fuel_kg"] is not None else None,
          v["landing_fuel_kg"], no_refuel_in_flight)
    check("off-block - on-block fuel + loaded = block fuel",
          total(v["off_block_fuel_kg"], -(v["on_block_fuel_kg"] or 0), v["fuel_loaded_after_off_block_kg"])
          if v["on_block_fuel_kg"] is not None else None, v["block_fuel_kg"])
    return problems


# =============================================================================
# OUTPUT - the local CSV and the Supabase upload
# =============================================================================

def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "{" + ",".join(value) + "}"       # Postgres array literal
    return value


def write_csv(row, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerow([csv_value(row[c]) for c in COLUMNS])
    temp.replace(path)


def load_settings():
    """supabase_settings.json; created (without the key) the first time."""
    if not SETTINGS_FILE.is_file():
        SETTINGS_FILE.write_text(json.dumps(DEFAULT_SETTINGS, indent=2) + "\n", encoding="utf-8")
    settings = dict(DEFAULT_SETTINGS)
    settings.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    return settings


def upload(row, settings):
    """Upsert the row (on flight_uuid). Returns None on success, else the reason."""
    key = (settings.get("secret_key") or "").strip()
    if not key:
        return f"no secret key yet - add it to {SETTINGS_FILE.name}"
    url = f"{settings['url'].rstrip('/')}/rest/v1/{settings['table']}?on_conflict=flight_uuid"
    headers = {"apikey": key, "Content-Type": "application/json",
               "Prefer": "resolution=merge-duplicates,return=minimal"}
    if key.startswith("eyJ"):                  # legacy JWT service_role key
        headers["Authorization"] = f"Bearer {key}"
    body = json.dumps([row], allow_nan=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30):
            return None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return f"Supabase answered {exc.code}: {detail}"
    except (urllib.error.URLError, OSError) as exc:
        return f"couldn't reach Supabase: {exc}"


def pending_marker(csv_path):
    return csv_path.with_name(csv_path.name.replace("_analysis.csv", PENDING_SUFFIX))


def upload_csv(csv_path, settings):
    """Upload a saved analysis CSV; keeps or clears its pending marker."""
    with open(csv_path, newline="", encoding="utf-8") as f:
        raw = next(csv.DictReader(f))
    row = {}
    for c in COLUMNS:
        v = raw.get(c, "")
        if v == "":
            row[c] = [] if c == "alerts" else None
        elif c == "alerts":
            row[c] = [a for a in v.strip("{}").split(",") if a]
        elif c in TEXT_COLUMNS:
            row[c] = v
        elif v in ("true", "false"):
            row[c] = v == "true"
        else:
            number = pe.to_float(v)
            row[c] = None if number is None else (int(number) if "." not in v else number)
    error = upload(row, settings)
    marker = pending_marker(csv_path)
    if error:
        marker.write_text(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}  {error}\n",
                          encoding="utf-8")
    else:
        marker.unlink(missing_ok=True)
    return error


def pending_uploads():
    folders = [FLIGHTS_DIRECTORY.glob("*/*/analysis"), [OLD_ANALYSIS_DIRECTORY]]
    found = []
    for group in folders:
        for folder in group:
            found += sorted(Path(folder).glob(f"*{PENDING_SUFFIX}"))
    return [m.with_name(m.name.replace(PENDING_SUFFIX, "_analysis.csv")) for m in found]


def summarise(log_path, do_upload, settings):
    flight = Flight(log_path)
    row, problems = build_summary(flight)
    csv_path = flight.analysis_dir / f"{flight.key}_analysis.csv"
    write_csv(row, csv_path)
    print(f"  Flight         {row['flight_number']}  {row['departure_icao'] or '?'} -> {row['arrival_icao'] or '?'}"
          f"  ({row['flight_date_utc']})")
    print(f"  Summary        {sum(1 for c in COLUMNS if row[c] not in (None, []))} of {len(COLUMNS)} columns "
          f"filled -> {csv_path}")
    for problem in problems:
        print(f"  Check failed   {problem}")
    print(f"  Data complete  {row['data_complete']}")
    if not do_upload:                      # build only - not queued for a later upload either
        print("  Upload         skipped (--no-upload)")
        return True
    error = upload_csv(csv_path, settings)
    print(f"  Upload         {'uploaded to Supabase' if not error else 'PENDING - ' + error}")
    return error is None


def main():
    parser = argparse.ArgumentParser(description="Build the flight summary and post it to Supabase.")
    parser.add_argument("logs", nargs="*", type=Path, help="finished flight log CSVs")
    parser.add_argument("--no-upload", action="store_true", help="build the summary CSV only")
    parser.add_argument("--retry", action="store_true", help="upload every flight still pending")
    args = parser.parse_args()
    if not args.logs and not args.retry:
        parser.error("give a flight log, or --retry")
    settings = load_settings()
    failed = 0
    for path in args.logs:
        print(f"Summarising {path.name} ...")
        try:
            if not summarise(path, not args.no_upload, settings):
                failed += 1
        except Exception as exc:          # report and carry on with the other flights
            failed += 1
            print(f"  FAILED: {exc}")
    if (args.retry or args.logs) and not args.no_upload:
        for csv_path in pending_uploads():
            if any(csv_path.name.startswith(Path(p).stem.replace("_flightlog", "")) for p in args.logs):
                continue                   # just tried
            error = upload_csv(csv_path, settings)
            print(f"Pending upload {csv_path.name}: {'uploaded' if not error else 'still pending - ' + error}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
