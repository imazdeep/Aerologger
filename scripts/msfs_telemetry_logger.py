"""
MSFS 2020 Live Telemetry Logger
===============================

Connects to Microsoft Flight Simulator 2020 through SimConnect, reads the
telemetry listed in `docs/modified_logger_telemetry_list.md`, and writes it to
a CSV file on this PC. How often a row is written depends on what the aircraft
is doing (parked, taxiing, taking off, cruising, landing...), so the critical
parts of a flight get lots of detail and the boring parts don't fill the disk.

Values that don't change during a flight (aircraft title, loaded files, sim
version, the starting configuration...) are not written on every row. They are
captured once, when the flight is initialised, into a snapshot file saved next
to the log:  <flight>_snapshot.json

It only runs alongside the sim: if MSFS isn't running it quits straight away;
in the main menu it waits, and records only while a flight is running. Each
session is summarised in logger_sessions.log.

Keeping the CPU load low
------------------------
  * The sim is asked for one sample each time a row is due (0.2-20 times a
    second, depending on the phase of flight) instead of streaming every sim
    frame (30-60+ a second) and throwing most of them away.
  * Text values are only sent by the sim when they change; constant values
    are read once into the snapshot.
  * Engine SimVars are only read for the engines the aircraft has (the
    snapshot tells us how many), e.g. engines 1-2 on the Fenix A320.
  * Switches and levers are watched by the sim and only sent when they change;
    a change triggers an extra sample, so those moments are timed to the frame.
  * Numbers are written at sensible precision - half the file size.
  * The logger runs at below-normal priority, so the sim always comes first.
  * Details go to telemetry_logger.log; a console (if any) only shows the key moments.

How to use it
-------------
  * The Stream Deck plugin (StreamDeckPlugin/) starts it in the background with
    pythonw.exe - no window - and stops it by creating control/STOP.
  * By hand: `python scripts/msfs_telemetry_logger.py`; Ctrl+C stops it.
    Either way the log is closed cleanly and finalised.

Requirements
------------
  * Windows, 64-bit Python 3.8+
  * SimConnect.dll - easiest way to get it is `pip install SimConnect`
    (that package ships the DLL). The MSFS SDK copy works too.
"""

import csv
import ctypes
import json
import logging
import math
import operator
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import statistics
import uuid
from collections import deque, namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aircraft_profiles


# =============================================================================
# SETTINGS - the only things you should normally need to touch
# =============================================================================

# Folder where the flights are saved. Each flight gets its own folder:
#   <LOG_DIRECTORY>\<DD-MM-YYYY>\<FLIGHT>_<DDMMYYYYHHMM>z\logs | processed | analysis
# Environment variables such as %USERPROFILE% are expanded automatically.
LOG_DIRECTORY = r"C:\Users\mazde\Documents\Aerologger"

# SimBrief: the flight number and flight plan come from your latest SimBrief
# plan. If it can't be fetched, or the aircraft isn't within
# PLAN_MAX_DISTANCE_NM of the plan's departure airport (an old plan), the
# flight is recorded as DEFAULT_FLIGHT_NUMBER and no plan is downloaded.
# Recording started in the air: the plan counts if the aircraft is within
# PLAN_ROUTE_CORRIDOR_NM of the direct route (departure + destination distance
# at most the direct distance plus this).
SIMBRIEF_USER_ID = "1149288"
SIMBRIEF_TIMEOUT_SECONDS = 10
PLAN_MAX_DISTANCE_NM = 10
PLAN_ROUTE_CORRIDOR_NM = 50
DEFAULT_FLIGHT_NUMBER = "NAV0000"

# When the recording stops, run the telemetry processor and the event parser
# on it automatically (results go to the flight's "processed" folder).
PROCESS_AFTER_STOP = True

# Optional: full path to SimConnect.dll. Leave empty and the script will look
# in the usual places (the pip "SimConnect" package, the MSFS SDK, this folder).
SIMCONNECT_DLL_PATH = r""

# Which tanks to read for "FUELSYSTEM TANK WEIGHT:index". The telemetry list
# leaves the index open, so we read each tank number listed here and write one
# column per tank. Tanks the aircraft doesn't have simply read as 0.
FUELSYSTEM_TANK_INDICES = [1, 2, 3, 4, 5]

# How long to wait between attempts to connect when the sim isn't running yet.
RECONNECT_DELAY_SECONDS = 5

# Run the logger at below-normal Windows priority so it never competes with
# the sim for CPU time.
LOWER_PROCESS_PRIORITY = True

# After a flight or aircraft is loaded, wait this long before taking the
# snapshot, so the sim has finished setting up fuel, weights, lights etc.
SNAPSHOT_DELAY_AFTER_LOAD_SECONDS = 5

# If the connection to the sim breaks unexpectedly while MSFS is still running,
# keep the recording open and wait this long for it to come back before saving.
# If MSFS itself has gone (closed or crashed), the flight is saved straight away.
RECONNECT_GRACE_MINUTES = 10

# The logger only runs alongside the sim: if none of these processes is running
# when it starts, it quits straight away (nothing recorded, nothing processed).
MSFS_PROCESS_NAMES = ("FlightSimulator.exe", "FlightSimulator2024.exe")


# =============================================================================
# Files used to control the logger (in the project's control folder, not in the logs)
# =============================================================================

SCRIPT_DIR = Path(__file__).resolve().parent          # <project>/scripts
PROJECT_DIR = SCRIPT_DIR.parent
CONTROL_DIR = PROJECT_DIR / "control"
STOP_FILE = CONTROL_DIR / "STOP"          # the Stream Deck plugin creates this file to stop the logger
LOCK_FILE = CONTROL_DIR / "logger.lock"   # stops two loggers running at once

IN_PROGRESS_SUFFIX = ".inprogress.csv"    # name used while a flight is recording
FLIGHT_LOG_SUFFIX = "_flightlog"          # <flight key>_flightlog.csv in the logs folder
SNAPSHOT_SUFFIX = "_snapshot.json"        # <flight key>_snapshot.json next to it
LOGS_FOLDER, PROCESSED_FOLDER, ANALYSIS_FOLDER = "logs", "processed", "analysis"
SIMBRIEF_URL = "https://www.simbrief.com/api/xml.fetcher.php?userid={user}&json=1"
PROCESSORS = [SCRIPT_DIR / "process_telemetry.py", SCRIPT_DIR / "parse_events.py",
              SCRIPT_DIR / "flight_summary.py"]     # in this order: the summary needs the events

SESSION_LOG_NAME = "logger_sessions.log"   # one readable line per milestone, in LOG_DIRECTORY

log = logging.getLogger("msfs_logger")
_session_log_path = None


def say(message, *args):
    """Write a line to telemetry_logger.log and also show it in the console, if there is one."""
    log.info(message, *args, extra={"console": True})


def session_note(kind, message):
    """Append one line to logger_sessions.log: what each logger session did, at a glance."""
    if _session_log_path is None:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    try:
        with open(_session_log_path, "a", encoding="utf-8") as f:
            f.write(f"{stamp}  {kind:<10} {message}\n")
    except OSError:
        log.exception("Couldn't write to %s", _session_log_path)


def _running_process_names():
    """Names of every running process (lower case), asked from Windows directly.

    A snapshot of the process list takes about a millisecond; starting tasklist.exe
    for the same answer took a few hundred - every 5 s while MSFS was still loading.
    """
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):          # PROCESSENTRY32W
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for function in (kernel32.Process32FirstW, kernel32.Process32NextW):
        function.restype = wintypes.BOOL
        function.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    TH32CS_SNAPPROCESS, INVALID_HANDLE = 0x2, wintypes.HANDLE(-1).value
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "couldn't list the running processes")
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        names = set()
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            names.add(entry.szExeFile.lower())
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return names
    finally:
        kernel32.CloseHandle(snapshot)


def msfs_running():
    """Is Microsoft Flight Simulator running on this PC? (None if it can't be told.)"""
    try:
        names = _running_process_names()
        if names:
            return any(name.lower() in names for name in MSFS_PROCESS_NAMES)
    except (OSError, AttributeError):
        pass        # not Windows, or the process list couldn't be read: ask tasklist instead
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        listing = subprocess.run(["tasklist", "/NH", "/FO", "CSV"], capture_output=True, text=True,
                                 timeout=15, creationflags=flags).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return None
    return any(f'"{name.lower()}"' in listing for name in MSFS_PROCESS_NAMES)


# =============================================================================
# TELEMETRY LIST
# =============================================================================
# Every SimVar we read, with the column name (Raw Field ID) it is saved under.
# The unit is what we ask SimConnect for, so SimConnect itself hands us the
# value in the unit the column name promises.
#
# `scale` is only used for the fuel-flow SimVars: SimConnect has no
# "kilograms per hour" unit, so we read them in pounds per hour and convert
# with the exact lb->kg factor so the numbers match the *_kg_h column names.
# Nothing else is touched - every other value is written exactly as received.

Field = namedtuple("Field", "simvar column unit datatype scale")

FLOAT64 = "float64"     # one plain number
XYZ = "xyz"             # a 3-number structure (x, y, z)
STRING256 = "string256" # text, e.g. the aircraft title
LOGGER = "logger"       # not a SimVar - filled in by the logger itself

LB_TO_KG = 0.45359237


def num(simvar, column, unit):
    """A normal numeric SimVar."""
    return Field(simvar, column, unit, FLOAT64, None)


def text(simvar, column):
    """A text SimVar."""
    return Field(simvar, column, None, STRING256, None)


def fuel_flow(simvar, column):
    """Engine fuel flow: read in lb/h, saved in kg/h (see note above)."""
    return Field(simvar, column, "pounds per hour", FLOAT64, LB_TO_KG)


def logged(column):
    """A column the logger fills in itself (time, phase, SimConnect events)."""
    return Field(None, column, None, LOGGER, None)


def engine(i):
    """Everything recorded for engine number i, kept together."""
    return [
        num(f"TURB ENG N1:{i}", f"engine_{i}_n1_pct", "percent"),
        num(f"TURB ENG N2:{i}", f"engine_{i}_n2_pct", "percent"),
        fuel_flow(f"ENG FUEL FLOW PPH:{i}", f"engine_{i}_fuel_flow_kg_h"),
        num(f"ENG EXHAUST GAS TEMPERATURE:{i}", f"engine_{i}_egt_c", "celsius"),
        num(f"ENG OIL PRESSURE:{i}", f"engine_{i}_oil_pressure_psi", "psi"),
        num(f"ENG OIL TEMPERATURE:{i}", f"engine_{i}_oil_temp_c", "celsius"),
        num(f"ENG COMBUSTION:{i}", f"eng_combustion_{i}", "bool"),
        num(f"TURB ENG REVERSE NOZZLE PERCENT:{i}", f"turb_eng_reverse_nozzle_percent_{i}", "percent"),
        # Tell an engine shutdown from a failure: fuel cut off by the crew, fire, sim failure.
        num(f"GENERAL ENG FUEL VALVE:{i}", f"eng_fuel_valve_{i}", "bool"),
        num(f"ENG ON FIRE:{i}", f"eng_on_fire_{i}", "bool"),
        num(f"ENG FAILED:{i}", f"eng_failed_{i}", "bool"),
    ]


# The CSV columns, grouped by category, most important groups first.
TELEMETRY_GROUPS = [
    ("Time & logging", [
        logged("captured_at_utc"),      # real (PC clock) UTC time the row was captured
        num("ZULU YEAR", "zulu_year", "number"),
        num("ZULU MONTH OF YEAR", "zulu_month_of_year", "number"),
        num("ZULU DAY OF MONTH", "zulu_day_of_month", "number"),
        num("ZULU TIME", "zulu_time", "seconds"),
        num("ABSOLUTE TIME", "absolute_time", "seconds"),
        logged("flight_phase"),         # phase of flight worked out live (see below)
        logged("sampling_rate_hz"),     # how often rows are being written in that phase
    ]),
    ("Position & altitude", [
        num("PLANE LATITUDE", "latitude_deg", "degrees"),
        num("PLANE LONGITUDE", "longitude_deg", "degrees"),
        num("INDICATED ALTITUDE", "indicated_altitude_ft", "feet"),
        num("PRESSURE ALTITUDE", "pressure_altitude_ft", "feet"),
        num("PLANE ALTITUDE", "plane_altitude", "feet"),
        num("RADIO HEIGHT", "radio_altitude_ft", "feet"),
        num("PLANE HEADING DEGREES MAGNETIC", "heading_magnetic_deg", "degrees"),
        num("PLANE HEADING DEGREES TRUE", "heading_true_deg", "degrees"),
    ]),
    ("Speeds", [
        num("AIRSPEED INDICATED", "ias_kt", "knots"),
        num("AIRSPEED TRUE", "tas_kt", "knots"),
        num("GROUND VELOCITY", "ground_speed_kt", "knots"),
        num("AIRSPEED MACH", "mach", "mach"),
        num("VERTICAL SPEED", "vertical_speed_fpm", "feet per minute"),
        num("VELOCITY BODY Z", "velocity_body_z", "feet per second"),
    ]),
    ("Attitude & flight dynamics", [
        num("PLANE PITCH DEGREES", "pitch_deg", "degrees"),
        num("PLANE BANK DEGREES", "bank_deg", "degrees"),
        num("INCIDENCE ALPHA", "aoa_deg", "degrees"),
        # A 3-number structure; written as three columns ending in _x, _y and _z.
        # SimConnect wants no unit for structures and returns radians per second.
        Field("STRUCT BODY ROTATION VELOCITY", "body_rotation_velocity_rad_s", None, XYZ, None),
        num("ACCELERATION WORLD Y", "acceleration_vertical_mps2", "meters per second squared"),
    ]),
    ("Flight controls", [
        num("ELEVATOR TRIM POSITION", "elevator_trim_deg", "degrees"),
        # The flap lever itself is a cockpit column (flap_lever, from the aircraft profile).
        num("FLAPS NUM HANDLE POSITIONS", "flaps_num_handle_positions", "number"),
        num("TRAILING EDGE FLAPS LEFT PERCENT", "trailing_edge_flaps_left_percent", "percent"),
        num("TRAILING EDGE FLAPS RIGHT PERCENT", "trailing_edge_flaps_right_percent", "percent"),
        num("SPOILERS LEFT POSITION", "spoilers_left_position", "percent"),
        num("SPOILERS RIGHT POSITION", "spoilers_right_position", "percent"),
    ]),
    ("Autopilot & approach", [
        # Autopilot, autothrust and approach modes are cockpit columns (aircraft profile).
        num("GPS APPROACH MODE", "gps_approach_mode", "enum"),
        num("GPS APPROACH APPROACH TYPE", "gps_approach_approach_type", "enum"),
        # Text - the sim only sends it when it changes (checked once a second).
        text("GPS APPROACH APPROACH ID", "gps_approach_approach_id"),
    ]),
    ("Engines & APU", [
        # The engine count doesn't change: it's read once, into the snapshot.
        *engine(1), *engine(2), *engine(3), *engine(4),
        num("APU PCT RPM", "apu_pct_rpm", "percent"),
        # APU master/AVAIL/bleed, engine master switches and fire lights are cockpit
        # columns (aircraft profile): add-ons like the Fenix keep them in their own variables.
    ]),
    ("Fuel & weight", [
        num("TOTAL WEIGHT", "aircraft_gross_weight_kg", "kilograms"),
        num("FUEL TOTAL QUANTITY WEIGHT", "fuel_total_kg", "kilograms"),
        num("FUEL TANK CENTER QUANTITY", "fuel_tank_center_quantity", "gallons"),
        num("FUEL LEFT QUANTITY", "fuel_left_quantity", "gallons"),
        num("FUEL RIGHT QUANTITY", "fuel_right_quantity", "gallons"),
        num("FUEL WEIGHT PER GALLON", "fuel_weight_per_gallon", "pounds"),
        num("NEW FUEL SYSTEM", "new_fuel_system", "bool"),
        # "FUELSYSTEM TANK WEIGHT:index" - one column per tank in FUELSYSTEM_TANK_INDICES.
        *[num(f"FUELSYSTEM TANK WEIGHT:{i}", f"fuelsystem_tank_weight_index_{i}", "pounds")
          for i in FUELSYSTEM_TANK_INDICES],
    ]),
    ("Landing gear & ground", [
        num("SIM ON GROUND", "on_ground_state", "bool"),
        num("ON ANY RUNWAY", "on_any_runway", "bool"),
        num("GEAR HANDLE POSITION", "gear_handle_position", "bool"),
        # Gear extension: 0 = fully up, 1 = fully down (recorded flights confirm this).
        num("GEAR POSITION:0", "gear_position_0", "percent over 100"),
        num("GEAR POSITION:1", "gear_position_1", "percent over 100"),
        num("GEAR POSITION:2", "gear_position_2", "percent over 100"),
        num("GEAR IS ON GROUND:0", "gear_is_on_ground_0", "bool"),
        num("GEAR IS ON GROUND:1", "gear_is_on_ground_1", "bool"),
        num("GEAR IS ON GROUND:2", "gear_is_on_ground_2", "bool"),
        num("CENTER WHEEL RPM", "center_wheel_rpm", "rpm"),
        num("LEFT WHEEL RPM", "left_wheel_rpm", "rpm"),
        num("RIGHT WHEEL RPM", "right_wheel_rpm", "rpm"),
        num("BRAKE LEFT POSITION", "left_brake_position", "percent"),
        num("BRAKE RIGHT POSITION", "right_brake_position", "percent"),
        # The parking brake is a cockpit column (aircraft profile).
        num("REJECTED TAKEOFF BRAKES ACTIVE", "rejected_takeoff_brakes_active", "bool"),
        num("PUSHBACK ATTACHED", "pushback_attached", "bool"),
    ]),
    ("Touchdown", [
        num("PLANE TOUCHDOWN NORMAL VELOCITY", "plane_touchdown_normal_velocity", "feet per second"),
        num("PLANE TOUCHDOWN PITCH DEGREES", "plane_touchdown_pitch_degrees", "degrees"),
        num("PLANE TOUCHDOWN BANK DEGREES", "plane_touchdown_bank_degrees", "degrees"),
        num("PLANE TOUCHDOWN LATITUDE", "plane_touchdown_latitude", "degrees"),
        num("PLANE TOUCHDOWN LONGITUDE", "plane_touchdown_longitude", "degrees"),
    ]),
    ("Lights", [
        num("LIGHT NAV", "light_nav", "bool"),
        num("LIGHT BEACON", "light_beacon", "bool"),
        num("LIGHT TAXI", "light_taxi", "bool"),
    ]),
    ("Environment", [
        num("AMBIENT PRESSURE", "ambient_pressure_hpa", "millibars"),
        num("KOHLSMAN SETTING MB:1", "pressure_setting_hpa", "millibars"),
        num("AMBIENT TEMPERATURE", "static_air_temp_c", "celsius"),
        num("TOTAL AIR TEMPERATURE", "total_air_temp_c", "celsius"),
        num("AMBIENT WIND DIRECTION", "wind_direction_true_deg", "degrees"),
        num("AMBIENT WIND VELOCITY", "wind_speed_kt", "knots"),
    ]),
    ("Warnings & damage", [
        num("STALL WARNING", "stall_warning", "bool"),
        num("OVERSPEED WARNING", "overspeed_warning", "bool"),
        num("GEAR DAMAGE BY SPEED", "gear_damage_by_speed", "bool"),
        num("FLAP DAMAGE BY SPEED", "flap_damage_by_speed", "bool"),
        # No GPWS WARNING: the SDK defines it as "GPWS installed", not a warning. A real GPWS
        # warning, where an aircraft has one, is the gpws_warning cockpit column.
    ]),
    ("Simulation state", [
        num("SIMULATION RATE", "sim_rate", "number"),
        num("IS SLEW ACTIVE", "slew_active", "bool"),
        logged("pause_ex1"),       # Pause_EX1 flags (0 = running, anything else = some kind of pause)
        logged("recv_quit"),       # becomes 1 on the final row if the sim shut down
        logged("recv_exception"),  # most recent SimConnect error, e.g. "NAME_UNRECOGNIZED (L:I_FCU_AP1)"
    ]),
]

TELEMETRY_FIELDS = [field for _, fields in TELEMETRY_GROUPS for field in fields]

# Cockpit state (autopilot, A/THR, APU, engine masters, parking brake, flap lever...):
# the same columns for every aircraft, filled from the loaded aircraft's profile
# (profiles/*.json, see aircraft_profiles.py). A column the aircraft doesn't provide
# stays blank. They come after the TELEMETRY_GROUPS columns in the CSV.
COCKPIT_COLUMNS = aircraft_profiles.COCKPIT_COLUMNS

# Read once when the flight is initialised and saved to the snapshot file
# instead of being repeated on every row.
LIGHTS = [
    ("light_nav", "LIGHT NAV", "navigation"),
    ("light_beacon", "LIGHT BEACON", "beacon"),
    ("light_strobe", "LIGHT STROBE", "strobe"),
    ("light_landing", "LIGHT LANDING", "landing"),
    ("light_taxi", "LIGHT TAXI", "taxi"),
    ("light_logo", "LIGHT LOGO", "logo"),
    ("light_wing", "LIGHT WING", "wing"),
    ("light_recognition", "LIGHT RECOGNITION", "recognition"),
    ("light_cabin", "LIGHT CABIN", "cabin"),
    ("light_panel", "LIGHT PANEL", "panel"),
]

SNAPSHOT_FIELDS = [
    text("TITLE", "title"),
    text("ATC ID", "atc_id"),
    text("ATC AIRLINE", "atc_airline"),
    text("ATC FLIGHT NUMBER", "atc_flight_number"),
    text("ATC MODEL", "atc_model"),
    text("ATC TYPE", "atc_type"),
    text("CATEGORY", "category"),
    num("ENGINE TYPE", "engine_type", "enum"),
    num("NUMBER OF ENGINES", "number_of_engines", "number"),
    *[num(f"ENG COMBUSTION:{i}", f"eng_combustion_{i}", "bool") for i in range(1, 5)],
    num("BRAKE PARKING POSITION", "brake_parking_position", "bool"),
    num("APU SWITCH", "apu_switch", "bool"),
    num("APU PCT RPM", "apu_pct_rpm", "percent"),
    # Aircraft that keep the parking brake / APU in their own variables (profile): the
    # snapshot takes those from the first sample's cockpit columns instead.
    num("GEAR HANDLE POSITION", "gear_handle_position", "bool"),
    num("FLAPS HANDLE INDEX", "flaps_handle_index", "number"),
    num("PUSHBACK ATTACHED", "pushback_attached", "bool"),
    num("TOTAL WEIGHT", "aircraft_gross_weight_kg", "kilograms"),
    num("EMPTY WEIGHT", "empty_weight_kg", "kilograms"),
    num("FUEL TOTAL QUANTITY WEIGHT", "fuel_total_kg", "kilograms"),
    num("FUEL TANK CENTER QUANTITY", "fuel_tank_center_quantity", "gallons"),
    num("FUEL LEFT QUANTITY", "fuel_left_quantity", "gallons"),
    num("FUEL RIGHT QUANTITY", "fuel_right_quantity", "gallons"),
    num("FUEL WEIGHT PER GALLON", "fuel_weight_per_gallon", "pounds"),
    *[num(simvar, column, "bool") for column, simvar, _ in LIGHTS],
    num("PLANE LATITUDE", "latitude_deg", "degrees"),
    num("PLANE LONGITUDE", "longitude_deg", "degrees"),
    num("PLANE ALTITUDE", "plane_altitude_ft", "feet"),
    num("PLANE HEADING DEGREES TRUE", "heading_true_deg", "degrees"),
    num("SIM ON GROUND", "on_ground_state", "bool"),
    num("ON ANY RUNWAY", "on_any_runway", "bool"),
    num("AMBIENT TEMPERATURE", "static_air_temp_c", "celsius"),
    num("AMBIENT PRESSURE", "ambient_pressure_hpa", "millibars"),
    num("SEA LEVEL PRESSURE", "sea_level_pressure_hpa", "millibars"),
    num("KOHLSMAN SETTING MB:1", "pressure_setting_hpa", "millibars"),
    num("AMBIENT WIND DIRECTION", "wind_direction_true_deg", "degrees"),
    num("AMBIENT WIND VELOCITY", "wind_speed_kt", "knots"),
    num("ZULU YEAR", "zulu_year", "number"),
    num("ZULU MONTH OF YEAR", "zulu_month_of_year", "number"),
    num("ZULU DAY OF MONTH", "zulu_day_of_month", "number"),
    num("ZULU TIME", "zulu_time", "seconds"),
]


def field_columns(field):
    """The CSV column name(s) a field produces (structures produce three)."""
    if field.datatype == XYZ:
        return [f"{field.column}_x", f"{field.column}_y", f"{field.column}_z"]
    return [field.column]


def build_header():
    """CSV columns, grouped by category in the order of TELEMETRY_GROUPS, then the cockpit
    columns and flight_id. The same for every aircraft."""
    header = []
    for field in TELEMETRY_FIELDS:
        header.extend(field_columns(field))
    return header + COCKPIT_COLUMNS + ["flight_id"]


# Decimals written per unit. SimConnect hands over 17-digit doubles; nothing
# after these decimals is meaningful, and writing it doubled the file size.
# "int" = a whole number (on/off states, enums); "auto" = whole number when it
# is one (Fenix cockpit variables, counts), else 3 decimals.
DECIMALS_BY_UNIT = {
    "feet": 1, "knots": 2, "mach": 4, "feet per minute": 1, "feet per second": 3,
    "meters per second squared": 3, "percent": 2, "percent over 100": 3, "rpm": 1, "psi": 2,
    "celsius": 2, "millibars": 2, "pounds per hour": 1, "kilograms": 1, "gallons": 3,
    "pounds": 3, "seconds": 3, "degrees": 3, "bool": "int", "enum": "int", "number": "auto",
}
DECIMALS_BY_COLUMN = {
    "latitude_deg": 7, "longitude_deg": 7,                       # ~1 cm
    "plane_touchdown_latitude": 7, "plane_touchdown_longitude": 7,
    "radio_altitude_ft": 2,
}
XYZ_DECIMALS = 5                                                  # body rotation rates, rad/s


def _rounder(decimals):
    if decimals == "int":
        def fmt(v):
            return int(v) if isinstance(v, float) and math.isfinite(v) else v
    elif decimals == "auto":
        def fmt(v):
            if isinstance(v, float) and math.isfinite(v):
                return int(v) if v.is_integer() else round(v, 3)
            return v
    else:
        def fmt(v):
            return round(v, decimals) if isinstance(v, float) and math.isfinite(v) else v
    return fmt


def column_decimals():
    """{column: decimals} for every numeric CSV column (a number, "int" or "auto")."""
    decimals = {}
    for field in TELEMETRY_FIELDS:
        if field.datatype == XYZ:
            for column in field_columns(field):
                decimals[column] = XYZ_DECIMALS
        elif field.datatype == FLOAT64:
            decimals[field.column] = DECIMALS_BY_COLUMN.get(field.column,
                                                            DECIMALS_BY_UNIT.get(field.unit, 3))
    for column in COCKPIT_COLUMNS:
        decimals[column] = "auto"     # switch positions, lights, detents
    return decimals


def column_formatters(header):
    """One formatter per CSV column, in header order (non-numbers pass through)."""
    by_column = {column: _rounder(decimals) for column, decimals in column_decimals().items()}
    keep = lambda v: v
    return [by_column.get(column, keep) for column in header]


JUST_FLOATS = frozenset([float])


def _values_of(columns):
    """A function giving a row's values for `columns` as a tuple, fetched in one C-level call."""
    if len(columns) >= 2:
        return operator.itemgetter(*columns)
    return lambda row: tuple(row[column] for column in columns)   # itemgetter needs 2+ for a tuple


# Message header SimConnect puts in front of every block of SimVar values.
SIMOBJECT_DATA_OFFSET = 40


class DataLayout:
    """The byte layout of one SimConnect data definition, for fast decoding.

    The struct format, column names and fuel-flow scaling are worked out once,
    so turning a block of values into a {column: value} dict is a single C-level
    unpack plus a zip, however many SimVars there are.

    If the sim rejects a SimVar (e.g. a name it doesn't know), SimConnect leaves
    it out of the block. `reject()` drops it here too so the values that follow
    still land in the right columns; its column is simply left blank.
    """

    def __init__(self, fields):
        self.all_fields = list(fields)
        self.rejected = set()
        self._full = self._compile(self.all_fields)
        self._active = self._full

    @staticmethod
    def _compile(fields):
        fmt, columns, scaled, texts = ["<"], [], [], []
        for field in fields:
            if field.datatype == XYZ:
                fmt.append("3d")
                columns.extend(field_columns(field))
                continue
            if field.datatype == STRING256:
                fmt.append("256s")
                texts.append(len(columns))
            else:
                fmt.append("d")
                if field.scale:
                    scaled.append((len(columns), field.scale))
            columns.append(field.column)
        return struct.Struct("".join(fmt)), tuple(columns), tuple(scaled), tuple(texts)

    def reject(self, field):
        if field in self.all_fields and field not in self.rejected:
            self.rejected.add(field)
            self._active = self._compile([f for f in self.all_fields if f not in self.rejected])

    def parse(self, raw):
        """{column: value} from a SIMOBJECT_DATA message, or None if it doesn't fit."""
        size = len(raw) - SIMOBJECT_DATA_OFFSET
        for layout in (self._full, self._active):
            unpacker, columns, scaled, texts = layout
            if size >= unpacker.size:
                break
        else:
            return None
        values = list(unpacker.unpack_from(raw, SIMOBJECT_DATA_OFFSET))
        for i, factor in scaled:
            values[i] *= factor
        for i in texts:
            values[i] = values[i].split(b"\0", 1)[0].decode("utf-8", errors="replace")
        return dict(zip(columns, values))


# Which engine each per-engine field belongs to (fields that aren't per-engine: 0).
ENGINE_NUMBER = {field: i for i in range(1, 5) for field in engine(i)}


def profile_fields(profile):
    """The loaded aircraft's cockpit variables, each read into its cockpit column."""
    return [num(var, column, unit) for var, unit, column in profile.cockpit_vars()]


def telemetry_layout(engine_count, profile=None):
    """The numeric block read each sample: the standard SimVars, leaving out engines the
    aircraft doesn't have and SimVars its profile says it doesn't drive, plus the
    profile's cockpit variables.

    Every column stays in the CSV (so every log has the same columns); what isn't read is blank.
    """
    profile = profile or aircraft_profiles.generic()
    skip = profile.not_driven_columns()
    return DataLayout([f for f in TELEMETRY_FIELDS
                       if f.datatype in (FLOAT64, XYZ) and ENGINE_NUMBER.get(f, 0) <= engine_count
                       and f.column not in skip] + profile_fields(profile))


# Numbers come in one block per sample (built once the snapshot says which aircraft
# and how many engines, see TelemetryLogger.use_layout); the approach ID (text) only
# when it changes.
TEXT_LAYOUT = DataLayout(f for f in TELEMETRY_FIELDS if f.datatype == STRING256)
SNAPSHOT_LAYOUT = DataLayout(SNAPSHOT_FIELDS)

# Switches and levers. The sim checks them every frame but only sends them when
# one changes, so this costs nothing while nothing changes; a change triggers a
# full sample straight away, so gear, flaps, autopilot, touchdown... are timed
# to the frame instead of to the next scheduled row (up to 1 s later in cruise).
# Only on/off and detent values: anything continuous would send every frame.
# The standard ones are here; the aircraft's cockpit variables (autopilot, parking brake,
# flap lever, APU, engine masters...) are watched the same way, in a second block built
# from its profile (see TelemetryLogger.use_layout).
SWITCH_LAYOUT = DataLayout([
    num("SIM ON GROUND", "on_ground_state", "bool"),
    num("GEAR HANDLE POSITION", "gear_handle_position", "bool"),
    num("PUSHBACK ATTACHED", "pushback_attached", "bool"),
    *[num(f"ENG COMBUSTION:{i}", f"eng_combustion_{i}", "bool") for i in range(1, 5)],
    *[num(f"GENERAL ENG FUEL VALVE:{i}", f"eng_fuel_valve_{i}", "bool") for i in range(1, 5)],
    *[num(f"ENG ON FIRE:{i}", f"eng_on_fire_{i}", "bool") for i in range(1, 5)],
    num("LIGHT BEACON", "light_beacon", "bool"),
    num("LIGHT NAV", "light_nav", "bool"),
    num("LIGHT TAXI", "light_taxi", "bool"),
    num("STALL WARNING", "stall_warning", "bool"),
    num("OVERSPEED WARNING", "overspeed_warning", "bool"),
    num("SIMULATION RATE", "sim_rate", "number"),
    num("IS SLEW ACTIVE", "slew_active", "bool"),
])


def profile_switch_layout(profile):
    """The aircraft's cockpit variables, watched for changes like SWITCH_LAYOUT."""
    return DataLayout(profile_fields(profile))


# =============================================================================
# DYNAMIC SAMPLING - decides what phase of flight we're in and how often to log
# =============================================================================
# Based on the attached sampling logic, with a few additions where the original
# rules left gaps (marked "added" below):
#   * Initial climb / low-altitude flight: airborne between 1,000 and 3,000 ft
#     radio altitude but not on an approach (e.g. just after takeoff). None of
#     the original rules covered this band.
#   * Landing rollout: same 20 Hz as near-ground flight, just labelled
#     separately so the rollout is easy to find in the data.
#   * Airborne (unclassified): fallback above 3,000 ft when nothing else fits
#     yet (e.g. gear still down at 3,000 ft).
#   * Paused / Slew: the aircraft isn't really flying, so we slow right down.
#   * Phases follow the order of a real flight (added): once the descent has
#     begun there's no climb or cruise until the next takeoff; an established
#     approach lasts until the landing or a go-around (even through level-offs
#     and changing terrain); a go-around lasts until a new approach is
#     established, with "Go-around / holding" once level.
#   * Takeoff also triggers above 50 kt on the ground even without the N1
#     check, and stays active while still fast on the ground, so a rejected
#     takeoff keeps full detail while the aircraft decelerates.

Mode = namedtuple("Mode", "name hz")

STATIONARY = Mode("Stationary preparation", 2)
GROUND_MOVEMENT = Mode("Ground movement", 5)
TAKEOFF = Mode("Possible takeoff", 10)
LOW_ALTITUDE = Mode("Initial climb / low-altitude flight", 10)   # added
CLIMB = Mode("Climb", 2)
CRUISE = Mode("Cruise / sustained level flight", 1)
DESCENT = Mode("Descent", 2)
LOWER_DESCENT = Mode("Lower descent", 5)
APPROACH = Mode("Approach candidate", 10)
NEAR_GROUND = Mode("Near-ground flight / landing", 20)
LANDING_ROLLOUT = Mode("Landing rollout", 20)                   # added
ARRIVAL_TAXI = Mode("Slow arrival taxi", 2)
GO_AROUND = Mode("Go-around", 20)
GO_AROUND_HOLD = Mode("Go-around / holding", 5)                 # added
AIRBORNE_OTHER = Mode("Airborne (unclassified)", 2)             # added
PAUSED = Mode("Paused", 0.2)                                    # added
SLEW = Mode("Slew", 1)                                          # added

GROUND_MODES = {STATIONARY, GROUND_MOVEMENT, TAKEOFF, LANDING_ROLLOUT, ARRIVAL_TAXI}
HIGH_AIRBORNE_MODES = {CLIMB, CRUISE, DESCENT, LOWER_DESCENT, AIRBORNE_OTHER}


# Column names the phase logic reads per engine / gear leg, built once (not per sample).
N1_COLUMNS = tuple(f"engine_{i}_n1_pct" for i in range(1, 5))
REVERSER_COLUMNS = tuple(f"turb_eng_reverse_nozzle_percent_{i}" for i in range(1, 5))
GEAR_POSITION_COLUMNS = tuple(f"gear_position_{i}" for i in range(3))


class HeldTimer:
    """Answers "has this condition been true, without a break, for N seconds?".

    Each named condition remembers when it first became true; the moment it is
    false, its clock resets.
    """

    def __init__(self):
        self._since = {}

    def held(self, name, condition, seconds, now):
        if not condition:
            self._since.pop(name, None)
            return False
        started = self._since.setdefault(name, now)
        return now - started >= seconds

    def reset(self):
        self._since.clear()


class FlightPhaseDetector:
    """Looks at each telemetry sample and works out the current sampling mode.

    Heights are above the runway rather than above the terrain (radio altitude
    jumps with every hill): above the departure runway - its elevation measured
    on the takeoff roll - and above the destination runway, whose elevation the
    SimBrief plan gives. Radio altitude is only the fallback when there is no
    plan. Configuration, speed and thrust settle the cases height alone can't:
    level flight with flaps out isn't a cruise, a slow configured aircraft near
    the destination is on an approach, and TOGA thrust on an approach is a
    go-around.
    """

    GROUND_ELEVATION_SECONDS = 5.0     # departure elevation: ground altitude over the last 5 s

    def __init__(self):
        self.arrival_elevation = None  # destination runway elevation (ft), from SimBrief
        self.engine_count = 2          # from the snapshot (see TelemetryLogger.use_layout)
        self.reset()

    def reset(self):
        """Forget everything - used at start-up and when a new flight is loaded."""
        self.timers = HeldTimer()
        self.mode = STATIONARY
        self.has_flown = False        # been properly airborne since the last touchdown
        self.landed = False           # touched down at some point (arrival side)
        self.in_rollout = False       # between touchdown and slowing to taxi speed
        self._end_approach()
        self.descended = False        # the descent has begun: no climb or cruise until the next takeoff
        self.go_around_since = None   # when the approach was abandoned; None = not in a go-around
        self.departure_elevation = None
        self._ground_altitudes = deque()   # (time, altitude) on the ground, last few seconds

    def set_arrival_elevation(self, feet):
        """Destination runway elevation (ft MSL) from the SimBrief plan."""
        self.arrival_elevation = feet

    def _start_approach(self):
        self.on_approach = True       # an approach is established
        self.go_around_since = None
        self.approach_gear_seen = False   # gear was down during this approach
        self.approach_mode_seen = False   # APPR / approach mode was on during this approach

    def _end_approach(self):
        self.on_approach = False
        self.approach_gear_seen = self.approach_mode_seen = False

    def update(self, s, paused, now):
        """Return the Mode to use for this sample. `s` is a dict of column -> value."""

        # Paused or slewing: the aircraft isn't really moving, so the usual
        # "for N seconds" rules would be meaningless. Clear the clocks so they
        # start fresh when normal flight resumes.
        if paused:
            self.timers.reset()
            return PAUSED
        if s.get("slew_active", 0) > 0.5:
            self.timers.reset()
            return SLEW

        on_ground = s.get("on_ground_state", 0) > 0.5
        airborne = not on_ground
        gs = s.get("ground_speed_kt", 0.0)
        ias = s.get("ias_kt", 0.0)
        ra = s.get("radio_altitude_ft", 0.0)
        vs = s.get("vertical_speed_fpm", 0.0)
        ind_alt = s.get("indicated_altitude_ft", 0.0)
        altitude = s.get("plane_altitude")

        # Runway elevations: the departure one is the aircraft's own altitude on
        # the ground just before liftoff (same reference as its altitude in the air).
        if on_ground and altitude is not None:
            self._ground_altitudes.append((now, altitude))
            while now - self._ground_altitudes[0][0] > self.GROUND_ELEVATION_SECONDS:
                self._ground_altitudes.popleft()
        elif airborne and self._ground_altitudes:
            self.departure_elevation = statistics.median(a for _, a in self._ground_altitudes)
            self._ground_altitudes.clear()
        h_dep = altitude - self.departure_elevation \
            if altitude is not None and self.departure_elevation is not None else ra
        h_arr = altitude - self.arrival_elevation \
            if altitude is not None and self.arrival_elevation is not None else ra

        # Engines at takeoff power: at least two engines (or all of them, for a
        # single-engine aircraft) above 60% N1. TOGA: every engine at 85% or more.
        engine_count = min(max(self.engine_count, 1), 4)
        n1_values = [s.get(column, 0.0) for column in N1_COLUMNS[:engine_count]]
        engines_at_power = sum(n1 > 60 for n1 in n1_values) >= min(2, engine_count)
        toga = all(n1 >= 85 for n1 in n1_values)

        # Gear: the handle is up and every leg is (nearly) fully retracted (0 = up, 1 = down).
        gear_positions = [s.get(column, 0) for column in GEAR_POSITION_COLUMNS]
        gear_selected_down = s.get("gear_handle_position", 0) > 0.5
        gear_retracted = not gear_selected_down and all(p < 0.05 for p in gear_positions)

        # Flaps: any of the handle, the Fenix lever, or the surfaces themselves.
        flaps_selected = ((s.get("flap_lever") or 0) > 0
                          or (s.get("trailing_edge_flaps_left_percent") or 0) > 1)
        configured = gear_selected_down or flaps_selected
        clean = gear_retracted and not flaps_selected
        # APPR armed/active (cockpit column: the Fenix FCU light, the standard SimVar...).
        approach_mode_on = (s.get("appr_mode") or 0) > 0.5

        # Reverse thrust also pushes N1 above 60%, so it must not look like a takeoff.
        reversers_deployed = any(s.get(column, 0) > 5 for column in REVERSER_COLUMNS[:engine_count])

        # Takeoff roll: fast with forward takeoff thrust. Plain "above 50 kt on
        # the ground" also counts, except during a landing rollout, where only
        # forward takeoff thrust (a touch-and-go) means we're going flying again.
        takeoff_thrust = engines_at_power and not reversers_deployed
        if self.in_rollout or self.has_flown:
            takeoff_now = gs > 10 and takeoff_thrust
        else:
            takeoff_now = (gs > 10 and takeoff_thrust) or gs > 50

        # Evaluate every timed condition on every sample, so each clock stays
        # accurate no matter which branch we end up in below.
        t = self.timers
        stationary = t.held("stationary", on_ground and gs < 0.5, 5, now)
        moving = t.held("moving", on_ground and gs > 1, 1, now)
        takeoff_roll = t.held("takeoff", on_ground and takeoff_now, 1, now)
        slow_arrival = t.held("slow_arrival", on_ground and gs < 20, 5, now)
        properly_airborne = t.held("airborne", airborne, 2, now)
        climbing = t.held("climb", airborne and gear_retracted and vs > 300, 5, now)
        level = t.held("level", airborne and -150 <= vs <= 150, 60, now)
        descending = t.held("descent", airborne and vs < -300, 3, now)
        approach_descent = t.held("approach_descent", airborne and vs < -200, 2, now)
        descent_begun = t.held("descent_begun", airborne and vs < -300, 30, now)
        approach_set_up = t.held("approach_set_up", airborne and gear_selected_down and approach_mode_on,
                                 2, now)
        # Flaps out and below 230 kt: slowed down for the approach.
        slowed_for_approach = t.held("slowed", airborne and flaps_selected and ias < 230, 10, now)
        go_around_climb = t.held("go_around_climb", airborne and vs > 500, 3, now)
        toga_thrust = t.held("toga", airborne and toga, 2, now)
        gear_raised = t.held("gear_raised", airborne and not gear_selected_down, 2, now)
        approach_mode_dropped = t.held("approach_mode_dropped",
                                       airborne and not approach_mode_on and vs > -300, 10, now)
        go_around_level = t.held("go_around_level", airborne and -300 <= vs <= 300, 30, now)
        high_above_ground = t.held("high_above_ground", airborne and h_arr > 5000, 30, now)

        if on_ground:
            new_mode = self._ground_mode(gs, stationary, moving, takeoff_roll, slow_arrival)
        else:
            if properly_airborne:
                self.has_flown = True
            if self.on_approach:
                self.approach_gear_seen |= gear_selected_down
                self.approach_mode_seen |= approach_mode_on
                if ((go_around_climb and h_arr < 5000) or toga_thrust
                        or (self.approach_gear_seen and gear_raised)
                        or (self.approach_mode_seen and approach_mode_dropped)):
                    # TOGA, climbing away, gear raised, or APPR off while not descending.
                    self._end_approach()
                    self.go_around_since = now
            elif self.has_flown and (
                    (h_arr < 3000 and approach_descent
                     and (gear_selected_down if self.go_around_since else configured))
                    or (h_arr < 5000 and approach_set_up)
                    or (h_arr < 1000 and descending)
                    or (self.descended and self.go_around_since is None
                        and h_arr < 5000 and slowed_for_approach)):
                # Descending low and configured (after a go-around: gear down again),
                # gear down with APPR armed, or slowed with flaps out near the destination.
                self._start_approach()
            if descent_begun and self.has_flown:
                self.descended = True
            new_mode = self._airborne_mode(h_dep, h_arr, ind_alt, configured, clean, climbing, level,
                                           descending, go_around_level, high_above_ground, now)

        self.mode = new_mode
        return new_mode

    def _ground_mode(self, gs, stationary, moving, takeoff_roll, slow_arrival):
        # Wheels just came back down after a real flight: that's a touchdown.
        if self.has_flown:
            self.has_flown = False
            self.landed = True
            self.in_rollout = True
            self._end_approach()
            self.descended = False
            self.go_around_since = None

        # Takeoff roll (also catches a touch-and-go). Stay in it while still
        # fast, so a rejected takeoff is recorded in full detail.
        if takeoff_roll or (self.mode == TAKEOFF and gs > 30):
            self.landed = False
            self.in_rollout = False
            return TAKEOFF

        # After touchdown keep 20 Hz until we've slowed to taxi speed for 5 s.
        if self.in_rollout:
            if not slow_arrival:
                return LANDING_ROLLOUT
            self.in_rollout = False
            return ARRIVAL_TAXI

        if stationary:
            return STATIONARY
        if moving:
            return ARRIVAL_TAXI if self.landed else GROUND_MOVEMENT

        # Nothing has been true long enough to switch - keep what we had,
        # unless we've only just come down from an airborne mode.
        if self.mode in GROUND_MODES:
            return self.mode
        return GROUND_MOVEMENT if gs > 1 else STATIONARY

    def _airborne_mode(self, h_dep, h_arr, ind_alt, configured, clean, climbing, level, descending,
                       go_around_level, high_above_ground, now):
        # A little margin once below, so a level-off right at 10,000 ft (or
        # 1,000 ft above the runway on the approach) doesn't flip the label.
        if self.mode == LOWER_DESCENT:
            below_10k = ind_alt < 10500 or h_arr < 5500
        else:
            below_10k = ind_alt < 10000 or h_arr < 5000

        # An established approach stays one through level-offs, until the landing
        # or a go-around. (Well above the destination for 30 s without
        # descending: it wasn't really an approach.)
        if self.on_approach:
            if not (high_above_ground and not descending):
                near_ground = h_arr < (1200 if self.mode == NEAR_GROUND else 1000)
                return NEAR_GROUND if near_ground else APPROACH
            self._end_approach()

        # A go-around lasts until a new approach is established: full detail
        # while climbing out, a lower rate once level (holding / vectors).
        if self.go_around_since is not None:
            if h_arr >= 1000 and go_around_level and now - self.go_around_since >= 30:
                return GO_AROUND_HOLD
            return GO_AROUND

        # Once the descent has begun there's no climb or cruise until the next
        # takeoff (a diversion would be the exception; not handled).
        if self.descended:
            if h_arr < 1000:
                return NEAR_GROUND
            return LOWER_DESCENT if below_10k else DESCENT

        # Departure side: low, or still in the takeoff configuration = initial climb.
        if h_dep < 1000:
            return NEAR_GROUND
        if h_dep < 3000 or (configured and h_dep < 5000):
            return LOW_ALTITUDE

        # Clear of the departure: climb / cruise / descent. Level flight only
        # counts as cruise when clean (flaps and gear up).
        still_descending = self.mode in (DESCENT, LOWER_DESCENT) and not climbing and not level
        if descending or still_descending:
            return LOWER_DESCENT if below_10k else DESCENT
        if level:
            return CRUISE if clean else AIRBORNE_OTHER
        if climbing:
            return CLIMB
        if self.mode in HIGH_AIRBORNE_MODES:
            return self.mode
        return AIRBORNE_OTHER


class SampleClock:
    """Decides when to ask the sim for the next sample.

    Instead of having the sim stream every frame (30-60+ a second) and throwing
    most of them away, we ask for exactly one sample each time a row is due.
    The timeline is kept against ideal due times, so the average rate is right
    even though Windows timers and sim frames don't line up exactly. A switch
    or lever change asks for an extra sample straight away (trigger()).
    """

    REPLY_TIMEOUT = 2.0   # ask again if a requested sample never arrived

    def __init__(self):
        self.next_due = 0.0
        self.awaiting_since = None
        self.triggered = False         # a sample was wanted while one was on its way

    def due(self, now):
        if self.awaiting_since is not None:
            return now - self.awaiting_since >= self.REPLY_TIMEOUT
        return now >= self.next_due

    def requested(self, now):
        self.awaiting_since = now

    def received(self, mode, mode_changed, now):
        self.awaiting_since = None
        interval = 1.0 / mode.hz
        if self.triggered:
            # A change happened after the sample now arriving was asked for.
            self.triggered = False
            self.next_due = now
            return
        if mode_changed:
            self.next_due = now + interval
            return
        self.next_due += interval
        if self.next_due < now:
            # Fell behind (a stutter, or an extra sample): carry on from now, no burst.
            self.next_due = now + interval

    def trigger(self):
        """Take a sample straight away (or right after the one already on its way)."""
        if self.awaiting_since is not None:
            self.triggered = True
        else:
            self.next_due = 0.0

    def sample_now(self, forget_pending=False):
        """Take the next sample straight away, e.g. when the sim is paused or resumed.

        `forget_pending` stops waiting for a sample already asked for (used when
        the telemetry block changes and that reply will be ignored).
        """
        self.next_due = 0.0
        if forget_pending:
            self.awaiting_since = None
            self.triggered = False

    def seconds_until_due(self, now):
        if self.awaiting_since is not None:
            return self.REPLY_TIMEOUT - (now - self.awaiting_since)
        return self.next_due - now


# =============================================================================
# CSV FILES
# =============================================================================

class FlightLogWriter:
    """Creates the flight's folders and writes rows to its in-progress CSV.

    <root>\\<DD-MM-YYYY>\\<FLIGHT>_<DDMMYYYYHHMM>z\\
        logs\\       <key>_flightlog.csv, <key>_snapshot.json
        processed\\  filled in by the processors after the flight
        analysis\\   <key>_flightplan.xml (the SimBrief plan)

    Rows go to disk as the flight happens (flushed about once a second), so a
    crash or power cut loses at most a moment of data.
    """

    def __init__(self, root, header, flight_number, started=None):
        started = started or datetime.now(timezone.utc)
        day_folder = Path(root) / started.strftime("%d-%m-%Y")
        key = f"{flight_number}_{started.strftime('%d%m%Y%H%M')}z"
        folder, n = day_folder / key, 2
        while folder.exists():          # restarted within the same minute
            folder, n = day_folder / f"{key}-{n}", n + 1
        self.key = folder.name
        self.folder = folder
        logs = folder / LOGS_FOLDER
        logs.mkdir(parents=True)
        (folder / PROCESSED_FOLDER).mkdir()
        (folder / ANALYSIS_FOLDER).mkdir()
        self.analysis_dir = folder / ANALYSIS_FOLDER
        self.path = logs / f"{self.key}{FLIGHT_LOG_SUFFIX}{IN_PROGRESS_SUFFIX}"
        self.snapshot_path = logs / f"{self.key}{SNAPSHOT_SUFFIX}"
        self.header = header
        self._formatted = list(zip(header, column_formatters(header)))
        self._shape = None             # the row keys the quick route below was built for
        self.rows_written = 0
        self._file = open(self.path, "w", newline="", encoding="utf-8", buffering=1 << 16)
        self._csv = csv.writer(self._file)
        self._csv.writerow(header)
        self._last_flush = time.monotonic()

    def _plan(self, row):
        """Prepare the quick route for rows with these keys.

        Formatting a row one cell at a time (150 small Python calls) was most of
        the logger's work. Instead the cells are fetched and rounded a group at a
        time - all the 2-decimal ones, all the on/off ones... - and then put in
        header order, each step a single C-level call. Worked out again only when
        the keys change (another engine count, a SimVar the sim rejected).
        """
        decimals = column_decimals()
        groups = {"round": [], "int": [], "auto": [], "keep": []}
        for column in self.header:
            if column in row:
                kind = decimals.get(column, "keep")
                groups[kind if kind in groups else "round"].append(column)
        numeric = groups["round"] + groups["int"] + groups["auto"]
        position = {column: i for i, column in enumerate(numeric + groups["keep"])}
        blank = len(position)          # where write() puts the "" for columns the row doesn't have
        self._digits = [decimals[column] for column in groups["round"]]
        self._whole_from = len(groups["round"])
        self._auto_from = self._whole_from + len(groups["int"])
        self._numbers, self._kept = _values_of(numeric), _values_of(groups["keep"])
        self._in_header_order = operator.itemgetter(*[position.get(column, blank)
                                                      for column in self.header])
        self._shape = tuple(row)

    def write(self, row):
        if tuple(row) != self._shape:
            self._plan(row)
        line = None
        numbers = self._numbers(row)
        if JUST_FLOATS.issuperset(map(type, numbers)):     # always, for values from SimConnect
            try:
                cells = list(map(round, numbers[:self._whole_from], self._digits))
                cells += map(int, numbers[self._whole_from:self._auto_from])
                cells += [int(v) if v.is_integer() else round(v, 3)
                          for v in numbers[self._auto_from:]]
                cells += self._kept(row)
                cells.append("")
                line = self._in_header_order(cells)
            except (ValueError, OverflowError):
                pass                                       # NaN or infinity in an on/off column
        if line is None:
            # Something that isn't a plain number: format cell by cell.
            line = [fmt(row.get(col, "")) for col, fmt in self._formatted]
        self._csv.writerow(line)
        self.rows_written += 1
        now = time.monotonic()
        if now - self._last_flush >= 1.0:
            self._file.flush()
            self._last_flush = now

    def close(self):
        if not self._file.closed:
            self._file.flush()
            self._file.close()


# =============================================================================
# SIMBRIEF - flight number and flight plan
# =============================================================================

def _distance_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(a)))


def _epoch_iso(value):
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return None


def fetch_simbrief_plan():
    """The user's latest SimBrief plan, summarised: {"status": "ok", ...} or
    {"status": "unavailable", "reason": ...}. Never raises."""
    url = SIMBRIEF_URL.format(user=SIMBRIEF_USER_ID)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Aerologger"})
        with urllib.request.urlopen(request, timeout=SIMBRIEF_TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"status": "unavailable", "reason": f"couldn't fetch the SimBrief plan: {exc}"}
    if (data.get("fetch") or {}).get("status") != "Success":
        return {"status": "unavailable",
                "reason": f"SimBrief answered: {(data.get('fetch') or {}).get('status')}"}
    general, atc, params = data.get("general") or {}, data.get("atc") or {}, data.get("params") or {}
    origin, dest = data.get("origin") or {}, data.get("destination") or {}
    files, aircraft = data.get("files") or {}, data.get("aircraft") or {}
    number = f"{general.get('icao_airline') or ''}{general.get('flight_number') or ''}"
    number = re.sub(r"[^A-Za-z0-9]", "", atc.get("callsign") or number).upper()
    if not number:
        return {"status": "unavailable", "reason": "the SimBrief plan has no flight number"}

    def coordinate(airport, key):
        try:
            return float(airport.get(key))
        except (TypeError, ValueError):
            return None

    def runway_elevation(part, airport):
        """Elevation of the plan's runway at that airport (TLR), else the airport's."""
        runways = ((data.get("tlr") or {}).get(part) or {}).get("runway") or []
        for r in runways if isinstance(runways, list) else [runways]:
            if isinstance(r, dict) and r.get("identifier") == airport.get("plan_rwy"):
                value = coordinate(r, "elevation")
                if value is not None:
                    return value
        return coordinate(airport, "elevation")

    pdf = (files.get("pdf") or {}).get("link")
    return {
        "status": "ok",
        "flight_number": number,
        "airline": general.get("icao_airline"),
        "origin": {"icao": origin.get("icao_code"), "name": origin.get("name"),
                   "latitude_deg": coordinate(origin, "pos_lat"), "longitude_deg": coordinate(origin, "pos_long"),
                   "runway": origin.get("plan_rwy"), "runway_elevation_ft": runway_elevation("takeoff", origin)},
        "destination": {"icao": dest.get("icao_code"), "name": dest.get("name"),
                        "latitude_deg": coordinate(dest, "pos_lat"), "longitude_deg": coordinate(dest, "pos_long"),
                        "runway": dest.get("plan_rwy"),
                        "runway_elevation_ft": runway_elevation("landing", dest)},
        "route": general.get("route"),
        "initial_altitude_ft": general.get("initial_altitude"),
        "aircraft": {"icao": aircraft.get("icaocode"), "registration": aircraft.get("reg")},
        "scheduled_out_utc": _epoch_iso((data.get("times") or {}).get("sched_out")),
        "plan_generated_utc": _epoch_iso(params.get("time_generated")),
        "request_id": params.get("request_id"),
        "airac": params.get("airac"),
        "xml_file": params.get("xml_file"),
        "pdf_file": (files.get("directory") or "") + pdf if pdf else None,
    }


def choose_flight_number(plan, latitude, longitude, airborne=False):
    """(flight number, plan) - the plan's number only if the aircraft is at its
    departure airport (or, recording started in the air, on its way along the
    route); otherwise DEFAULT_FLIGHT_NUMBER and why."""
    if plan.get("status") != "ok":
        return DEFAULT_FLIGHT_NUMBER, plan
    origin, dest = plan["origin"], plan.get("destination") or {}
    if None in (latitude, longitude, origin.get("latitude_deg"), origin.get("longitude_deg")):
        plan.update(plan_matches_aircraft=False, reason="aircraft or departure position unknown")
        return DEFAULT_FLIGHT_NUMBER, plan
    distance = _distance_nm(latitude, longitude, origin["latitude_deg"], origin["longitude_deg"])
    plan["aircraft_distance_from_origin_nm"] = round(distance, 1)
    plan["recording_started_airborne"] = airborne
    plan["plan_matches_aircraft"] = distance <= PLAN_MAX_DISTANCE_NM
    if not plan["plan_matches_aircraft"] and airborne \
            and None not in (dest.get("latitude_deg"), dest.get("longitude_deg")):
        # Started in the air (e.g. after takeoff): on the route between the two airports?
        to_dest = _distance_nm(latitude, longitude, dest["latitude_deg"], dest["longitude_deg"])
        direct = _distance_nm(origin["latitude_deg"], origin["longitude_deg"],
                              dest["latitude_deg"], dest["longitude_deg"])
        off_route = distance + to_dest - direct
        plan["aircraft_off_route_nm"] = round(off_route, 1)
        plan["plan_matches_aircraft"] = off_route <= PLAN_ROUTE_CORRIDOR_NM
        if not plan["plan_matches_aircraft"]:
            plan["reason"] = (f"recording started in the air {off_route:.0f} nm off the direct route "
                              f"{origin.get('icao')}-{dest.get('icao')} - probably an old plan")
            return DEFAULT_FLIGHT_NUMBER, plan
    if not plan["plan_matches_aircraft"]:
        plan["reason"] = (f"the aircraft is {distance:.0f} nm from the plan's departure "
                          f"{origin.get('icao')} - probably an old plan")
        return DEFAULT_FLIGHT_NUMBER, plan
    return plan["flight_number"], plan


def download_flight_plan(url, destination):
    """Save the full SimBrief XML plan; returns a small status dict."""
    temp = destination.with_name(destination.name + ".tmp")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Aerologger"})
        with urllib.request.urlopen(request, timeout=60) as response, open(temp, "wb") as f:
            while True:
                block = response.read(1 << 16)
                if not block:
                    break
                f.write(block)
        os.replace(temp, destination)
        return {"status": "saved", "file": destination.name, "bytes": destination.stat().st_size}
    except (urllib.error.URLError, OSError) as exc:
        temp.unlink(missing_ok=True)
        return {"status": "failed", "reason": str(exc)}


# =============================================================================
# FINISHING A FLIGHT
# =============================================================================

def _trim_partial_last_row(path):
    """A crash can leave half a row at the end of the file: cut it off."""
    with open(path, "rb+") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        if size == 0:
            return
        f.seek(size - 1)
        if f.read(1) == b"\n":
            return
        back = min(size, 1 << 16)
        f.seek(size - back)
        tail = f.read(back)
        cut = tail.rfind(b"\n")
        f.truncate(size - back + cut + 1 if cut >= 0 else 0)


def finalize_flight_log(in_progress_path, flight_number, rows=None):
    """Turn an in-progress log into the finished one.

    Logs written by this version already carry the flight_id column, so this
    is just a rename. Older in-progress logs (no flight_id column) get it added:
    written to a temporary name first and renamed at the very end, so if
    anything goes wrong half-way the original recording is still intact.
    """
    in_progress_path = Path(in_progress_path)
    final_path = in_progress_path.with_name(in_progress_path.name.replace(IN_PROGRESS_SUFFIX, ".csv"))
    temp_path = final_path.with_name(final_path.name + ".tmp")

    _trim_partial_last_row(in_progress_path)
    with open(in_progress_path, newline="", encoding="utf-8") as src:
        header = next(csv.reader(src), None)
        if header and header[-1] == "flight_id":
            if rows is None:
                rows = sum(1 for line in src if line.strip())
            src.close()
            os.replace(in_progress_path, final_path)
            say("Saved %d rows to %s", rows, final_path)
            return final_path

    with open(in_progress_path, newline="", encoding="utf-8") as src:
        reader = csv.reader(src)
        header = next(reader, None)
        if header is None:
            # Empty file - nothing was ever recorded, so just tidy it away.
            src.close()
            in_progress_path.unlink()
            return None
        with open(temp_path, "w", newline="", encoding="utf-8") as dst:
            writer = csv.writer(dst)
            writer.writerow(header + ["flight_id"])
            rows = 0
            for row in reader:
                if not row:
                    continue
                writer.writerow(row + [flight_number])
                rows += 1

    os.replace(temp_path, final_path)
    in_progress_path.unlink()
    say("Saved %d rows to %s", rows, final_path)
    return final_path


def process_flight_log(log_path):
    """Run the telemetry processor, the event parser and the flight summary (Supabase upload)
    on a finished log.

    Each runs as its own Python process (same interpreter), so a problem in one
    can't take the logger down; their output goes to telemetry_logger.log.
    """
    if not PROCESS_AFTER_STOP or log_path is None:
        return
    say("Processing the flight (telemetry, events, summary + Supabase upload)...")
    flight_number = Path(log_path).name.split("_", 1)[0]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    results = []
    for script in PROCESSORS:
        try:
            result = subprocess.run([sys.executable, str(script), str(log_path)], cwd=SCRIPT_DIR,
                                    capture_output=True, text=True, timeout=900, creationflags=flags)
        except (OSError, subprocess.SubprocessError) as exc:
            log.error("Couldn't run %s: %s", script.name, exc)
            results.append(f"{script.stem} could not run")
            continue
        output = result.stdout + result.stderr
        for line in output.splitlines():
            if line.strip():
                log.info("[%s] %s", script.stem, line.rstrip())
        if result.returncode and not (script.stem == "flight_summary" and "PENDING" in output):
            log.error("%s failed (exit code %d) - run it by hand on %s",
                      script.name, result.returncode, log_path)
            results.append(f"{script.stem} FAILED")
        elif script.stem == "process_telemetry":
            rows = re.search(r"Rows\s+(\d+) in", output)
            results.append(f"telemetry processed ({rows.group(1) if rows else '?'} rows)")
        elif script.stem == "parse_events":
            events = re.search(r"Events\s+(\d+) written", output)
            complete = "complete" if re.search(r"Export\s+complete", output) else "incomplete"
            results.append(f"events parsed ({events.group(1) if events else '?'} events, {complete})")
        else:
            upload = re.search(r"Upload\s+(.*)", output)
            results.append("summary " + (upload.group(1).strip() if upload else "built"))
    session_note("PROCESSED", f"{flight_number}: " + "; ".join(results))
    say("Flight saved and processed in %s", Path(log_path).parent.parent)


def recover_unfinished_logs(directory):
    """Finalise (and process) any recordings left over from a crash or a closed window."""
    for leftover in sorted(Path(directory).rglob(f"*{IN_PROGRESS_SUFFIX}")):
        say("Found an unfinished recording from last time: %s - finalising it now.", leftover.name)
        session_note("RECOVERED", f"unfinished recording from a previous session: {leftover.name}")
        flight_number = leftover.name.split("_", 1)[0] or DEFAULT_FLIGHT_NUMBER
        try:
            process_flight_log(finalize_flight_log(leftover, flight_number))
        except Exception:
            log.exception("Couldn't finalise %s; it has been left untouched.", leftover)


# =============================================================================
# FLIGHT SNAPSHOT - the values that don't change, captured once per flight
# =============================================================================

ENGINE_TYPES = {0: "piston", 1: "jet", 2: "no", 3: "helicopter turbine",
                4: "unsupported", 5: "turboprop"}


def _rounded(value, places):
    return None if value is None else round(value, places)


def _on_off(value):
    return None if value is None else value > 0.5


def _sim_time(v):
    """The sim's Zulu date/time as an ISO string, or None if it isn't known."""
    try:
        midnight = datetime(int(v["zulu_year"]), int(v["zulu_month_of_year"]),
                            int(v["zulu_day_of_month"]), tzinfo=timezone.utc)
        return (midnight + timedelta(seconds=int(v["zulu_time"]))).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (KeyError, TypeError, ValueError):
        return None


def _tank_kg(v, column):
    """Tank quantity in gallons -> kg, using the sim's fuel density (lb/gal)."""
    gallons, lb_per_gallon = v.get(column), v.get("fuel_weight_per_gallon")
    if gallons is None or lb_per_gallon is None:
        return None
    return gallons * lb_per_gallon * LB_TO_KG


def _cockpit_or_standard(cockpit, profile, column, standard_values, standard_column):
    """A cockpit value for the snapshot: from the first sample's cockpit columns; before the
    first sample, from the snapshot's own standard SimVar if that is the profile's source."""
    value = cockpit.get(column)
    if value is None:
        signal = profile.signals.get(column)
        if signal is not None and not signal.var.startswith("L:"):
            value = standard_values.get(standard_column)
    return value


def _apu_state(v, profile, cockpit):
    if "apu_available" in profile.signals:
        master = _on_off(cockpit.get("apu_master")) if "apu_master" in profile.signals else None
        avail = _on_off(cockpit.get("apu_available"))
        if avail is None:
            return "unknown"
        if master is None:
            return "running" if avail else "off"
        if avail:
            return "running" if master else "shutting down"
        return "starting" if master else "off"
    rpm = None if "apu_pct_rpm" in profile.not_driven_columns() else v.get("apu_pct_rpm")
    if rpm is None:
        return "unknown"
    if rpm >= 95:
        return f"running ({rpm:.0f}% RPM)"
    if rpm > 1:
        return f"{'starting' if _on_off(v.get('apu_switch')) else 'spooling down'} ({rpm:.0f}% RPM)"
    return "off"


def _kg(value):
    return "unknown" if value is None else f"{value:,.0f}"


def build_snapshot(v, sim_info, flight_id, log_name, profile=None, cockpit=None):
    """Readable flight metadata from one snapshot sample (`v` = {column: value}).

    `profile` is the aircraft's profile and `cockpit` the cockpit columns of the first
    telemetry sample after the snapshot (the parking brake and APU of aircraft that keep
    them in their own variables)."""
    profile = profile or aircraft_profiles.generic()
    cockpit = cockpit or {}
    captured_at = v["captured_at_utc"]
    sim_time = _sim_time(v)
    engine_count = int(v.get("number_of_engines") or 0)
    engine_type = ENGINE_TYPES.get(int(v.get("engine_type", -1) or 0), "unknown")
    brake = _on_off(_cockpit_or_standard(cockpit, profile, "parking_brake", v, "brake_parking_position"))
    parking_brake = "unknown" if brake is None else "set" if brake else "released"
    apu_state = _apu_state(v, profile, cockpit)
    apu_switch_on = (_on_off(cockpit.get("apu_master")) if "apu_master" in profile.signals
                     else _on_off(v.get("apu_switch")))
    flap_lever = _cockpit_or_standard(cockpit, profile, "flap_lever", v, "flaps_handle_index")
    lights = {label: _on_off(v.get(column)) for column, _, label in LIGHTS}
    center_kg = _tank_kg(v, "fuel_tank_center_quantity")
    left_kg = _tank_kg(v, "fuel_left_quantity")
    right_kg = _tank_kg(v, "fuel_right_quantity")
    title = v.get("title") or "unknown aircraft"

    lighting = ", ".join(f"{label} {'ON' if state else 'OFF'}"
                         for label, state in lights.items() if state is not None)
    summary = (
        f"Captured at {captured_at} during simulation time {sim_time or 'unknown'}, "
        f"flight {flight_id} ({title}) - configured with {engine_count} {engine_type} "
        f"engine(s), parking brake {parking_brake}, and APU state {apu_state} - records an "
        f"aircraft gross weight of {_kg(v.get('aircraft_gross_weight_kg'))} kg with "
        f"{_kg(v.get('fuel_total_kg'))} kg of total fuel distributed across the center tank "
        f"({_kg(center_kg)} kg), left wing ({_kg(left_kg)} kg), and right wing "
        f"({_kg(right_kg)} kg), under an active lighting configuration of {lighting or 'unknown'}."
    )

    return {
        "summary": summary,
        "flight_id": flight_id,
        "log_file": log_name,
        "captured_at_utc": captured_at,
        "simulator_time_utc": sim_time,
        "aircraft": {
            "title": v.get("title"),
            "registration": v.get("atc_id"),
            "airline": v.get("atc_airline"),
            "flight_number": v.get("atc_flight_number"),
            "model": v.get("atc_model"),
            "type": v.get("atc_type"),
            "category": v.get("category"),
            "engine_type": engine_type,
            "number_of_engines": engine_count,
            "aircraft_cfg": sim_info.get("aircraftloaded"),
        },
        "aircraft_profile": profile.summary(),
        "simulator": {
            "version": sim_info.get("recv_open"),
            "flight_file": sim_info.get("flightloaded"),
        },
        "configuration": {
            "parking_brake": parking_brake,
            "apu_state": apu_state,
            "apu_switch_on": apu_switch_on,
            "apu_rpm_pct": (None if "apu_pct_rpm" in profile.not_driven_columns()
                            else _rounded(v.get("apu_pct_rpm"), 1)),
            "engines_running": [_on_off(v.get(f"eng_combustion_{i}"))
                                for i in range(1, max(engine_count, 1) + 1)],
            "gear_handle_down": _on_off(v.get("gear_handle_position")),
            "flap_lever": _rounded(flap_lever, 0),
            "pushback_attached": _on_off(v.get("pushback_attached")),
        },
        "weight_and_fuel_kg": {
            "gross_weight": _rounded(v.get("aircraft_gross_weight_kg"), 1),
            "empty_weight": _rounded(v.get("empty_weight_kg"), 1),
            "fuel_total": _rounded(v.get("fuel_total_kg"), 1),
            "center_tank": _rounded(center_kg, 1),
            "left_wing": _rounded(left_kg, 1),
            "right_wing": _rounded(right_kg, 1),
            "fuel_weight_per_gallon_lb": _rounded(v.get("fuel_weight_per_gallon"), 3),
        },
        "lights_on": lights,
        "position": {
            "latitude_deg": v.get("latitude_deg"),
            "longitude_deg": v.get("longitude_deg"),
            "altitude_ft": _rounded(v.get("plane_altitude_ft"), 0),
            "heading_true_deg": _rounded(v.get("heading_true_deg"), 1),
            "on_ground": _on_off(v.get("on_ground_state")),
            "on_runway": _on_off(v.get("on_any_runway")),
        },
        "environment": {
            "outside_air_temp_c": _rounded(v.get("static_air_temp_c"), 1),
            "ambient_pressure_hpa": _rounded(v.get("ambient_pressure_hpa"), 1),
            "sea_level_pressure_hpa": _rounded(v.get("sea_level_pressure_hpa"), 1),
            "altimeter_setting_hpa": _rounded(v.get("pressure_setting_hpa"), 1),
            "wind_direction_true_deg": _rounded(v.get("wind_direction_true_deg"), 0),
            "wind_speed_kt": _rounded(v.get("wind_speed_kt"), 1),
        },
    }


def utc_now_iso():
    """The PC's current UTC time, e.g. 2026-10-26T19:01:56.698Z."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def save_json(path, data):
    """Write JSON to a temporary file first, then swap it in, so it's never half-written."""
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(temp_path, path)


# =============================================================================
# SIMCONNECT - a small direct wrapper around SimConnect.dll
# =============================================================================
# We talk to the DLL directly (via ctypes) so we can fetch all the telemetry in
# one block per sample and receive the system events we need.

SIMCONNECT_OBJECT_ID_USER = 0
SIMCONNECT_UNUSED = 0xFFFFFFFF

DATATYPE_IDS = {FLOAT64: 4, STRING256: 9, XYZ: 16}

PERIOD_NEVER = 0
PERIOD_ONCE = 1
PERIOD_SIM_FRAME = 3
PERIOD_SECOND = 4
DATA_REQUEST_FLAG_CHANGED = 0x1

# Message types SimConnect can send us.
RECV_ID_EXCEPTION = 1
RECV_ID_OPEN = 2
RECV_ID_QUIT = 3
RECV_ID_EVENT = 4
RECV_ID_EVENT_FILENAME = 6
RECV_ID_SIMOBJECT_DATA = 8
RECV_ID_SYSTEM_STATE = 15

# Our own ID numbers for definitions, requests and events.
DEF_TEXT, DEF_SNAPSHOT, DEF_SWITCHES = 2, 3, 4
REQ_TEXT, REQ_SNAPSHOT, REQ_STATE_AIRCRAFT, REQ_STATE_FLIGHT, REQ_SWITCHES, REQ_STATE_SIM = 2, 3, 4, 5, 6, 7
# The telemetry block gets a new definition (and request) ID each time it is
# rebuilt for a different engine count: 11, 12, ... Replies to an older one are ignored.
TELEMETRY_ID_BASE = 10
# The aircraft's cockpit-switch watch (from its profile) likewise: 1001, 1002, ...
PROFILE_SWITCH_ID_BASE = 1000
EVT_PAUSE, EVT_AIRCRAFT_LOADED, EVT_FLIGHT_LOADED, EVT_SIM_START, EVT_SIM_STOP = 1, 2, 3, 4, 5

EXCEPTION_NAMES = {
    1: "ERROR", 2: "SIZE_MISMATCH", 3: "UNRECOGNIZED_ID", 4: "UNOPENED",
    5: "VERSION_MISMATCH", 7: "NAME_UNRECOGNIZED", 12: "TOO_MANY_REQUESTS",
    18: "INVALID_DATA_TYPE", 19: "INVALID_DATA_SIZE", 20: "DATA_ERROR",
    25: "ILLEGAL_OPERATION", 26: "ALREADY_SUBSCRIBED", 27: "INVALID_ENUM",
    28: "DEFINITION_ERROR", 29: "DUPLICATE_ID", 31: "OUT_OF_BOUNDS",
}


def find_simconnect_dll():
    """Look for SimConnect.dll in the usual places and return its path."""
    candidates = []
    if SIMCONNECT_DLL_PATH:
        candidates.append(Path(os.path.expandvars(SIMCONNECT_DLL_PATH)))
    try:
        # The pip "SimConnect" package ships a copy of the DLL.
        import SimConnect as _sc_package
        candidates.append(Path(_sc_package.__file__).parent / "SimConnect.dll")
    except Exception:
        pass
    sdk_root = os.environ.get("MSFS_SDK", r"C:\MSFS SDK")
    candidates.append(Path(sdk_root) / "SimConnect SDK" / "lib" / "SimConnect.dll")
    candidates.append(SCRIPT_DIR / "SimConnect.dll")
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "SimConnect.dll not found. Run `pip install SimConnect`, or set "
        "SIMCONNECT_DLL_PATH at the top of this script.")


def load_simconnect_dll(path):
    """Load the DLL and tell ctypes the shape of each function we use."""
    from ctypes import wintypes
    dll = ctypes.WinDLL(str(path))
    HANDLE, DWORD, LPCSTR = wintypes.HANDLE, wintypes.DWORD, ctypes.c_char_p

    def declare(name, *argtypes):
        func = getattr(dll, name)
        func.argtypes = list(argtypes)
        func.restype = ctypes.c_long  # HRESULT
        return func

    declare("SimConnect_Open", ctypes.POINTER(HANDLE), LPCSTR, wintypes.HWND, DWORD, HANDLE, DWORD)
    declare("SimConnect_Close", HANDLE)
    declare("SimConnect_AddToDataDefinition", HANDLE, DWORD, LPCSTR, LPCSTR, ctypes.c_int,
            ctypes.c_float, DWORD)
    declare("SimConnect_RequestDataOnSimObject", HANDLE, DWORD, DWORD, DWORD, ctypes.c_int,
            DWORD, DWORD, DWORD, DWORD)
    declare("SimConnect_SubscribeToSystemEvent", HANDLE, DWORD, LPCSTR)
    declare("SimConnect_RequestSystemState", HANDLE, DWORD, LPCSTR)
    declare("SimConnect_GetNextDispatch", HANDLE, ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(DWORD))
    declare("SimConnect_GetLastSentPacketID", HANDLE, ctypes.POINTER(DWORD))
    return dll


def _c_string(raw, offset, length):
    """Read a zero-terminated text field out of a SimConnect message."""
    return raw[offset:offset + length].split(b"\0", 1)[0].decode("utf-8", errors="replace")


class SimConnection:
    """One live connection to the simulator."""

    def __init__(self, dll):
        from ctypes import wintypes
        self.dll = dll
        self.handle = wintypes.HANDLE()
        self.kernel32 = ctypes.windll.kernel32
        self.kernel32.CreateEventW.restype = wintypes.HANDLE
        self.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        # Windows event that SimConnect "rings" whenever it has a message for us,
        # so we can sleep until there's something to do instead of spinning.
        self.wake_event = self.kernel32.CreateEventW(None, False, False, None)
        # SimConnect packet ID -> (what we asked for, its layout, its field), so
        # errors can name the SimVar and a rejected one can be dropped.
        self.sent_packets = {}
        # Reused for every message instead of being allocated each time.
        self._data_ptr = ctypes.c_void_p()
        self._size = wintypes.DWORD()
        self._data_ptr_ref = ctypes.byref(self._data_ptr)
        self._size_ref = ctypes.byref(self._size)

    def open(self):
        """Try to connect. Returns False if the sim isn't running yet."""
        result = self.dll.SimConnect_Open(ctypes.byref(self.handle), b"MSFS Telemetry Logger",
                                          None, 0, self.wake_event, 0)
        return result >= 0

    def close(self):
        if self.handle:
            self.dll.SimConnect_Close(self.handle)
            self.handle = type(self.handle)()
        if self.wake_event:
            self.kernel32.CloseHandle(self.wake_event)
            self.wake_event = None

    def _remember(self, description, layout=None, field=None):
        """Note the packet ID of the call we just made, so errors can name it."""
        from ctypes import wintypes
        packet_id = wintypes.DWORD()
        self.dll.SimConnect_GetLastSentPacketID(self.handle, ctypes.byref(packet_id))
        self.sent_packets[packet_id.value] = (description, layout, field)

    def define(self, definition_id, layout):
        for field in layout.all_fields:
            unit = field.unit.encode() if field.unit else None
            self.dll.SimConnect_AddToDataDefinition(self.handle, definition_id, field.simvar.encode(),
                                                    unit, DATATYPE_IDS[field.datatype], 0.0,
                                                    SIMCONNECT_UNUSED)
            self._remember(field.simvar, layout, field)

    def setup(self):
        """Register the snapshot, text telemetry and events we want.

        The numeric telemetry block is registered later, once the snapshot has
        told us how many engines the aircraft has.
        """
        self.define(DEF_TEXT, TEXT_LAYOUT)
        self.define(DEF_SNAPSHOT, SNAPSHOT_LAYOUT)
        self.define(DEF_SWITCHES, SWITCH_LAYOUT)

        # Text telemetry is only sent when it changes (checked once a second).
        self.dll.SimConnect_RequestDataOnSimObject(self.handle, REQ_TEXT, DEF_TEXT,
                                                   SIMCONNECT_OBJECT_ID_USER, PERIOD_SECOND,
                                                   DATA_REQUEST_FLAG_CHANGED, 0, 0, 0)
        self._remember("text telemetry request")
        # Switches: checked every frame by the sim, sent only when one changes.
        self.dll.SimConnect_RequestDataOnSimObject(self.handle, REQ_SWITCHES, DEF_SWITCHES,
                                                   SIMCONNECT_OBJECT_ID_USER, PERIOD_SIM_FRAME,
                                                   DATA_REQUEST_FLAG_CHANGED, 0, 0, 0)
        self._remember("switch-change request")

        # System events we want to hear about. SimStart / SimStop: a flight is
        # running / the sim is back in the menus (or loading).
        for event_id, name in ((EVT_PAUSE, b"Pause_EX1"),
                               (EVT_AIRCRAFT_LOADED, b"AircraftLoaded"),
                               (EVT_FLIGHT_LOADED, b"FlightLoaded"),
                               (EVT_SIM_START, b"SimStart"),
                               (EVT_SIM_STOP, b"SimStop")):
            self.dll.SimConnect_SubscribeToSystemEvent(self.handle, event_id, name)
            self._remember(name.decode())

        # The load events only fire on a *new* load, so ask what's loaded right now,
        # and whether a flight is running at this moment.
        self.dll.SimConnect_RequestSystemState(self.handle, REQ_STATE_AIRCRAFT, b"AircraftLoaded")
        self.dll.SimConnect_RequestSystemState(self.handle, REQ_STATE_FLIGHT, b"FlightLoaded")
        self.dll.SimConnect_RequestSystemState(self.handle, REQ_STATE_SIM, b"Sim")

    def watch(self, definition_id, layout):
        """Define a block and have the sim send it whenever a value in it changes
        (checked every frame), like the standard switches. Request ID = definition ID."""
        self.define(definition_id, layout)
        self.dll.SimConnect_RequestDataOnSimObject(self.handle, definition_id, definition_id,
                                                   SIMCONNECT_OBJECT_ID_USER, PERIOD_SIM_FRAME,
                                                   DATA_REQUEST_FLAG_CHANGED, 0, 0, 0)
        self._remember("cockpit-switch request")

    def stop_watching(self, definition_id):
        """Stop a watch started with watch()."""
        self.dll.SimConnect_RequestDataOnSimObject(self.handle, definition_id, definition_id,
                                                   SIMCONNECT_OBJECT_ID_USER, PERIOD_NEVER, 0, 0, 0, 0)

    def request_once(self, request_id, definition_id):
        """Ask for one block of values. Returns False if SimConnect refused to send it.

        Not remembered for error messages - this is sent many times a minute.
        """
        return self.dll.SimConnect_RequestDataOnSimObject(self.handle, request_id, definition_id,
                                                          SIMCONNECT_OBJECT_ID_USER, PERIOD_ONCE,
                                                          0, 0, 0, 0) >= 0

    def wait_for_messages(self, timeout_ms):
        """Sleep until SimConnect has something for us, or the timeout passes."""
        self.kernel32.WaitForSingleObject(self.wake_event, timeout_ms)

    def messages(self):
        """Yield (message_type, raw_bytes) for every message currently waiting."""
        get_next = self.dll.SimConnect_GetNextDispatch
        while get_next(self.handle, self._data_ptr_ref, self._size_ref) >= 0:
            if not self._data_ptr.value or self._size.value < 12:
                continue
            raw = ctypes.string_at(self._data_ptr.value, self._size.value)
            yield struct.unpack_from("<I", raw, 8)[0], raw


# =============================================================================
# THE LOGGER
# =============================================================================

class TelemetryLogger:
    """Glues it all together: asks for telemetry, picks the rate, writes rows."""

    MAX_WAIT_SECONDS = 0.5             # wake at least this often to check for a stop request
    TELEMETRY_FALLBACK_SECONDS = 5.0   # start without the engine count if no snapshot by then
    FAILED_SENDS_BEFORE_LOST = 3       # this many refused requests in a row = connection lost
    SIM_STATE_FALLBACK_SECONDS = 5.0   # no answer to "is a flight running?" by then: assume it is
    PLAN_WAIT_SECONDS = 15.0           # longest the first rows wait in memory for SimBrief

    def __init__(self, log_directory, stop_requested):
        self.log_directory = log_directory
        self.stop_requested = stop_requested
        self.header = build_header()
        self.detector = FlightPhaseDetector()
        self.clock = SampleClock()
        self.writer = None
        self.flight_number = DEFAULT_FLIGHT_NUMBER
        self.simbrief = None           # SimBrief plan summary, saved in the snapshot
        self.plan_download = None      # thread saving the full XML plan
        # SimBrief is fetched in the background as soon as a flight is running;
        # the first rows wait in memory (not lost) until it has answered.
        self.plan_fetch = None
        self.plan_result = None
        self.pending_rows = []
        self.pending_since = None
        # Is a flight running in MSFS (SimStart/SimStop)? None = not known yet.
        self.in_flight = None
        self.sim_state_asked_at = None
        self.msfs_gone = False         # MSFS was found not running while (re)connecting
        self.latest_sample = None
        self.paused = False
        self.mode = STATIONARY
        # Live values that go on every row but don't come from the telemetry block.
        self.state = {"pause_ex1": "", "recv_quit": 0, "recv_exception": "",
                      "gps_approach_approach_id": ""}
        # Values for the snapshot only.
        self.sim_info = {"recv_open": "", "aircraftloaded": "", "flightloaded": ""}
        self.snapshot_values = None
        self.previous_snapshots = []
        self.snapshot_due = time.monotonic()   # take the first snapshot straight away
        # The numeric telemetry block: (request/definition ID, layout, engine count).
        # None until the snapshot says how many engines there are; if no snapshot
        # arrives in time, all four engines are read instead.
        self.telemetry = None
        self.telemetry_fallback_at = time.monotonic() + self.TELEMETRY_FALLBACK_SECONDS
        # The loaded aircraft's profile (profiles/*.json), chosen from the snapshot; its
        # cockpit-switch watch: (request/definition ID, profile id); and the cockpit columns
        # of the first sample after the snapshot (the snapshot's parking brake / APU state).
        self.profile = None
        self.profile_switch = None
        self.snapshot_cockpit = None
        self.snapshot_reason = "initial"
        self.sim_quit = False
        # Recorder lifecycle, saved in the snapshot file for the event parser.
        # flight_uuid identifies this recording everywhere (events, uploads...).
        self.session = {
            "flight_uuid": str(uuid.uuid4()),
            "recorder_started_at_utc": utc_now_iso(),
            "ended_at_utc": None,
            "end_reason": None,        # "stopped", "sim_closed" or "connection_lost"
            "finalized": False,        # True once the log was saved successfully
            "connection_events": [],   # [{"lost_at_utc", "reason", "restored_at_utc"}]
        }

    # ---- handling each kind of SimConnect message --------------------------

    def handle_message(self, message_type, raw, connection):
        if message_type == RECV_ID_SIMOBJECT_DATA:
            request_id = struct.unpack_from("<I", raw, 12)[0]
            if self.telemetry is not None and request_id == self.telemetry[0]:
                sample = self.telemetry[1].parse(raw)
                if sample is not None:
                    self.on_telemetry(sample)
                else:
                    log.warning("Telemetry block was smaller than expected - sample skipped.")
            elif self.profile_switch is not None and request_id == self.profile_switch[0]:
                if self.in_flight and self.telemetry is not None:
                    self.clock.trigger()   # a cockpit switch or lever changed: sample now
            elif request_id > TELEMETRY_ID_BASE:
                pass  # reply to a block we've since replaced - its layout is out of date
            elif request_id == REQ_TEXT:
                values = TEXT_LAYOUT.parse(raw)
                if values:
                    self.state.update(values)
            elif request_id == REQ_SNAPSHOT:
                self.on_snapshot(SNAPSHOT_LAYOUT.parse(raw), connection)
            elif request_id == REQ_SWITCHES:
                if self.in_flight and self.telemetry is not None:
                    self.clock.trigger()   # a switch or lever changed: sample now

        elif message_type == RECV_ID_EVENT:
            _group, event_id, data = struct.unpack_from("<3I", raw, 12)
            if event_id == EVT_PAUSE:
                self.paused = data != 0
                self.state["pause_ex1"] = data
                self.clock.sample_now()  # record the change in state straight away
                log.info("Sim %s.", "paused" if self.paused else "resumed")
            elif event_id in (EVT_SIM_START, EVT_SIM_STOP):
                self.set_in_flight(event_id == EVT_SIM_START)

        elif message_type == RECV_ID_EVENT_FILENAME:
            _group, event_id, _data = struct.unpack_from("<3I", raw, 12)
            filename = _c_string(raw, 24, 260)
            if event_id == EVT_AIRCRAFT_LOADED:
                self.sim_info["aircraftloaded"] = filename
                log.info("Aircraft loaded: %s", filename)
            elif event_id == EVT_FLIGHT_LOADED:
                self.sim_info["flightloaded"] = filename
                self.detector.reset()  # a new flight - start the phase logic over
                log.info("Flight loaded: %s", filename)
            # Something new was loaded: take a fresh snapshot once it has settled.
            self.snapshot_due = time.monotonic() + SNAPSHOT_DELAY_AFTER_LOAD_SECONDS
            self.snapshot_reason = "aircraft_or_flight_loaded"

        elif message_type == RECV_ID_SYSTEM_STATE:
            request_id, integer = struct.unpack_from("<2I", raw, 12)
            text_value = _c_string(raw, 24, 260)
            if request_id == REQ_STATE_SIM:
                self.set_in_flight(integer != 0)
                return
            if request_id == REQ_STATE_AIRCRAFT:
                self.sim_info["aircraftloaded"] = text_value
            elif request_id == REQ_STATE_FLIGHT:
                self.sim_info["flightloaded"] = text_value
            self.save_snapshot()

        elif message_type == RECV_ID_OPEN:
            app_name = _c_string(raw, 12, 256)
            major, minor, build_major, build_minor = struct.unpack_from("<4I", raw, 268)
            self.sim_info["recv_open"] = f"{app_name} {major}.{minor}.{build_major}.{build_minor}"
            say("Connected to %s", self.sim_info["recv_open"])

        elif message_type == RECV_ID_QUIT:
            # No extra row is written: repeating the last sample with a new time
            # would show stale data as current. The shutdown goes in the session record.
            say("The simulator has closed.")
            self.state["recv_quit"] = 1
            self.sim_quit = True
            self.session["connection_events"].append(
                {"lost_at_utc": utc_now_iso(), "reason": "sim_closed", "restored_at_utc": None})

        elif message_type == RECV_ID_EXCEPTION:
            code, send_id, index = struct.unpack_from("<3I", raw, 12)
            name = EXCEPTION_NAMES.get(code, f"code {code}")
            about, layout, field = connection.sent_packets.get(send_id, (f"packet {send_id}", None, None))
            if layout is not None and field is not None:
                layout.reject(field)
            self.state["recv_exception"] = f"{name} ({about})"
            log.warning("SimConnect reported a problem: %s with %s (parameter %d)", name, about, index)

    def on_telemetry(self, sample):
        """A requested sample arrived: work out the phase and write the row."""
        now = time.monotonic()
        new_mode = self.detector.update(sample, self.paused, now)
        mode_changed = new_mode != self.mode
        if mode_changed:
            log.info("Flight phase: %s (%s Hz)", new_mode.name, new_mode.hz)
            self.mode = new_mode
        self.clock.received(new_mode, mode_changed, now)
        self.latest_sample = sample
        if self.snapshot_cockpit is None and self.snapshot_values is not None:
            # The snapshot's parking brake / APU state, for aircraft that keep them in
            # their own variables: the first sample after the snapshot.
            self.snapshot_cockpit = {column: sample.get(column) for column in COCKPIT_COLUMNS}
            self.save_snapshot()
        self.write_row(sample)         # the row is the sample itself, with the logger's columns added

    def write_row(self, row):
        row.update(self.state)
        row["captured_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        row["flight_phase"] = self.mode.name
        row["sampling_rate_hz"] = self.mode.hz
        if self.writer is None:
            # The flight's folder is named after the flight number: hold the first
            # rows in memory until SimBrief (fetched in the background) has answered.
            if not self.pending_rows:
                self.pending_since = time.monotonic()
            self.pending_rows.append(row)
            self.try_start_flight()
            return
        row["flight_id"] = self.flight_number
        self.writer.write(row)

    def start_plan_fetch(self):
        """Ask SimBrief for the latest plan in the background (once per session)."""
        if self.plan_fetch is not None:
            return

        def fetch():
            self.plan_result = fetch_simbrief_plan()
        self.plan_fetch = threading.Thread(target=fetch, name="simbrief", daemon=True)
        self.plan_fetch.start()

    def try_start_flight(self, force=False):
        """Create the flight's folder and write the waiting rows, once SimBrief has
        answered (or PLAN_WAIT_SECONDS have passed, or `force`)."""
        if self.writer is not None or not self.pending_rows:
            return
        self.start_plan_fetch()
        waited = time.monotonic() - self.pending_since
        if self.plan_fetch.is_alive() and not force and waited < self.PLAN_WAIT_SECONDS:
            return
        plan = self.plan_result or {"status": "unavailable", "reason": "SimBrief didn't answer in time"}
        first = self.pending_rows[0]
        started = datetime.fromisoformat(first["captured_at_utc"])
        self.start_flight(plan, first.get("latitude_deg"), first.get("longitude_deg"), started,
                          airborne=(first.get("on_ground_state") or 0) < 0.5)
        for row in self.pending_rows:
            row["flight_id"] = self.flight_number
            self.writer.write(row)
        self.pending_rows = []

    def set_in_flight(self, running):
        """SimStart / SimStop: record only while a flight is running in MSFS."""
        if running == self.in_flight:
            return
        self.in_flight = running
        if running:
            say("A flight is running in MSFS.")
            self.start_plan_fetch()
            if self.snapshot_values is None or self.snapshot_due is None:
                self.snapshot_due = time.monotonic()
            if self.telemetry is None:
                self.telemetry_fallback_at = time.monotonic() + self.TELEMETRY_FALLBACK_SECONDS
            self.clock.sample_now()
        elif self.writer is not None or self.pending_rows:
            say("MSFS left the flight (main menu or loading) - recording paused until a flight "
                "is running again.")
        else:
            say("Waiting for a flight to start in MSFS (the sim is in the main menu)...")

    def start_flight(self, plan, latitude, longitude, started, airborne=False):
        """Work out the flight number from the SimBrief plan, create the flight's
        folders, and start saving the full flight plan in the background."""
        self.flight_number, self.simbrief = choose_flight_number(plan, latitude, longitude, airborne)
        self.recording_started = started
        route = ""
        if self.flight_number == DEFAULT_FLIGHT_NUMBER:
            log.warning("Flight number %s: %s", DEFAULT_FLIGHT_NUMBER, plan.get("reason"))
            route = f" (no SimBrief plan used: {plan.get('reason')})"
        else:
            route = f" {plan['origin'].get('icao')} -> {plan['destination'].get('icao')}"
            log.info("SimBrief plan %s%s", self.flight_number, route)
            # Approach phases are judged by height above the destination runway.
            self.detector.set_arrival_elevation(plan["destination"].get("runway_elevation_ft"))
        self.writer = FlightLogWriter(self.log_directory, self.header, self.flight_number, started)
        log.info("Recording to %s", self.writer.path)
        session_note("RECORDING", f"{self.flight_number}{route} -> "
                                  f"{self.writer.folder.relative_to(self.log_directory)}")
        if self.flight_number != DEFAULT_FLIGHT_NUMBER and plan.get("xml_file"):
            destination = self.writer.analysis_dir / f"{self.writer.key}_flightplan.xml"
            self.simbrief["flightplan_download"] = {"status": "downloading"}

            def download():
                self.simbrief["flightplan_download"] = download_flight_plan(plan["xml_file"], destination)
            self.plan_download = threading.Thread(target=download, name="flightplan", daemon=True)
            self.plan_download.start()
        say("Logging....!")
        self.save_snapshot()

    def on_snapshot(self, values, connection):
        if values is None:
            log.warning("Snapshot block was smaller than expected - snapshot skipped.")
            return
        if self.snapshot_values is not None and self.writer is not None:
            # A new flight/aircraft was loaded mid-recording: keep the old snapshot too.
            self.previous_snapshots.append(self._compose_snapshot(self.snapshot_values))
        # The time these values were read - the file is rewritten later (e.g. at the end).
        values["captured_at_utc"] = (datetime.now(timezone.utc).isoformat(timespec="seconds")
                                     .replace("+00:00", "Z"))
        # Which aircraft: its profile says where its cockpit state is (profiles/*.json).
        profile = aircraft_profiles.match_profile(values.get("title"), self.sim_info.get("aircraftloaded"))
        if self.profile is None or profile.id != self.profile.id:
            log.info("Aircraft profile: %s (%s)", profile.name, profile.id)
        self.profile = profile
        self.snapshot_values = values
        self.snapshot_cockpit = None   # taken from the next sample
        self.save_snapshot()
        engine_count = values.get("number_of_engines")
        if engine_count is not None:
            # Read once here - not on every sample - since it never changes in a flight.
            self.detector.engine_count = int(min(max(engine_count, 1), 4))
            self.use_layout(connection, int(min(max(engine_count, 0), 4)), profile)

    def use_layout(self, connection, engine_count, profile):
        """Read only what this aircraft has: the engines it has (e.g. 1-2 on the Fenix), the
        standard SimVars it drives, and its own cockpit variables from its profile - and
        watch those cockpit variables for changes.

        SimConnect can't remove SimVars from a definition, so a different engine count or
        aircraft gets a fresh definition under a new ID.
        """
        key = (engine_count, profile.id)
        if self.telemetry is None or self.telemetry[2] != key:
            telemetry_id = (self.telemetry[0] if self.telemetry else TELEMETRY_ID_BASE) + 1
            layout = telemetry_layout(engine_count, profile)
            connection.define(telemetry_id, layout)
            self.telemetry = (telemetry_id, layout, key)
            self.clock.sample_now(forget_pending=True)
            log.info("Reading telemetry for %d engine(s), profile %s: %d values per sample.",
                     engine_count, profile.id, len(layout.all_fields))
        if self.profile_switch is None or self.profile_switch[1] != profile.id:
            if self.profile_switch is not None:
                connection.stop_watching(self.profile_switch[0])
            switch_id = (self.profile_switch[0] if self.profile_switch else PROFILE_SWITCH_ID_BASE) + 1
            switches = profile_switch_layout(profile)
            if switches.all_fields:
                connection.watch(switch_id, switches)
            self.profile_switch = (switch_id, profile.id)

    def _compose_snapshot(self, values):
        final_name = self.writer.path.name.replace(IN_PROGRESS_SUFFIX, ".csv")
        snapshot = build_snapshot(values, self.sim_info, self.flight_number, final_name,
                                  self.profile, self.snapshot_cockpit)
        snapshot["snapshot_reason"] = self.snapshot_reason
        return snapshot

    def save_snapshot(self):
        """(Re)write the snapshot file - only happens a handful of times per flight."""
        if self.writer is None:
            return
        if self.snapshot_values is not None:
            snapshot = self._compose_snapshot(self.snapshot_values)
        else:
            snapshot = {"summary": None, "flight_id": self.flight_number}
        snapshot["flight_key"] = self.writer.key
        snapshot["simbrief"] = self.simbrief
        snapshot["flight_uuid"] = self.session["flight_uuid"]
        snapshot["session"] = self.session
        if self.previous_snapshots:
            snapshot["previous_snapshots"] = self.previous_snapshots
        try:
            save_json(self.writer.snapshot_path, snapshot)
            log.info("Snapshot saved to %s", self.writer.snapshot_path)
        except OSError:
            log.exception("Couldn't save the snapshot to %s", self.writer.snapshot_path)

    # ---- main loop -----------------------------------------------------------

    def run(self):
        dll_path = find_simconnect_dll()
        log.info("Using SimConnect from %s", dll_path)
        dll = load_simconnect_dll(dll_path)

        try:
            connection = self.connect(dll)
            while connection is not None:
                outcome = self.record(connection)
                connection.close()
                if outcome != "connection_lost":
                    self.session["end_reason"] = outcome
                    break
                if msfs_running() is False:
                    # MSFS itself has gone (closed or crashed): save the flight now.
                    say("MSFS is not running any more - saving the flight.")
                    self.session["end_reason"] = "sim_closed"
                    break
                # MSFS is still running but the link dropped: keep this recording
                # open in case it comes back.
                say("Lost the connection to the sim - waiting up to %d min for it to come back "
                    "(stopping the logger saves the log now).", RECONNECT_GRACE_MINUTES)
                connection = self.connect(dll, give_up_after=RECONNECT_GRACE_MINUTES * 60)
                if connection is None:
                    self.session["end_reason"] = ("stopped" if self.stop_requested()
                                                  else "sim_closed" if self.msfs_gone else "connection_lost")
                    break
                self.session["connection_events"][-1]["restored_at_utc"] = utc_now_iso()
                say("Connection to the sim restored - still logging to the same file.")
        finally:
            self.finish()

    def record(self, connection):
        """Log from one connection until it ends. Returns why it ended:
        "stopped" (user), "sim_closed" (the sim shut down) or "connection_lost".
        """
        connection.setup()
        log.info("Logging started. Stop it from the Stream Deck (or Ctrl+C).")
        # A new connection starts from scratch: fresh snapshot, fresh telemetry
        # block and cockpit-switch watch, and nothing is requested until MSFS says a
        # flight is running.
        self.telemetry = None
        self.profile_switch = None
        self.snapshot_due = None
        if self.snapshot_values is not None:
            self.snapshot_reason = "reconnected"
        self.in_flight = None
        self.sim_state_asked_at = time.monotonic()
        self.telemetry_fallback_at = self.sim_state_asked_at + self.TELEMETRY_FALLBACK_SECONDS
        self.sim_quit = False
        failed_sends = 0

        while not self.stop_requested() and not self.sim_quit:
            now = time.monotonic()
            if self.in_flight is None and now - self.sim_state_asked_at >= self.SIM_STATE_FALLBACK_SECONDS:
                log.warning("MSFS didn't say whether a flight is running - assuming it is.")
                self.set_in_flight(True)
            if self.in_flight:
                if self.telemetry is None and now >= self.telemetry_fallback_at:
                    log.warning("No engine count from the sim yet - reading all 4 engines.")
                    self.use_layout(connection, 4, self.profile or aircraft_profiles.generic())
                if self.telemetry is not None and self.clock.due(now):
                    if connection.request_once(self.telemetry[0], self.telemetry[0]):
                        failed_sends = 0
                    else:
                        failed_sends += 1
                    self.clock.requested(now)
            if self.snapshot_due is not None and now >= self.snapshot_due:
                connection.request_once(REQ_SNAPSHOT, DEF_SNAPSHOT)
                self.snapshot_due = None
            self.try_start_flight()

            # SimConnect refusing to send several requests in a row means the
            # link to the sim is broken (a pause or a quiet moment never does this).
            if failed_sends >= self.FAILED_SENDS_BEFORE_LOST:
                self.session["connection_events"].append(
                    {"lost_at_utc": utc_now_iso(), "reason": "transport_failure",
                     "restored_at_utc": None})
                self.save_snapshot()
                return "connection_lost"

            # Sleep until a message arrives or the next request is due.
            if not self.in_flight:
                wait = self.MAX_WAIT_SECONDS
            elif self.telemetry is not None:
                wait = min(self.clock.seconds_until_due(now), self.MAX_WAIT_SECONDS)
            else:
                wait = min(self.telemetry_fallback_at - now, self.MAX_WAIT_SECONDS)
            if self.snapshot_due is not None:
                wait = min(wait, self.snapshot_due - now)
            connection.wait_for_messages(max(1, int(wait * 1000)))

            for message_type, raw in connection.messages():
                self.handle_message(message_type, raw, connection)
                if self.sim_quit:
                    break
        return "sim_closed" if self.sim_quit else "stopped"

    def connect(self, dll, give_up_after=None):
        """Keep trying to connect until the sim answers, the user stops us, or
        `give_up_after` seconds have passed (None = keep trying)."""
        give_up_at = None if give_up_after is None else time.monotonic() + give_up_after
        waiting_logged = False
        while not self.stop_requested():
            if give_up_at is not None and time.monotonic() >= give_up_at:
                return None
            connection = SimConnection(dll)
            if connection.open():
                return connection
            connection.close()
            # MSFS still starting up answers nothing yet; MSFS gone means stop trying.
            if msfs_running() is False:
                self.msfs_gone = True
                say("MSFS is not running - the logger has quit.")
                return None
            if not waiting_logged:
                say("Waiting for Microsoft Flight Simulator... (retrying every %d s)",
                    RECONNECT_DELAY_SECONDS)
                waiting_logged = True
            deadline = time.monotonic() + RECONNECT_DELAY_SECONDS
            while time.monotonic() < deadline and not self.stop_requested():
                time.sleep(0.25)
        return None

    END_REASONS = {"stopped": "stopped by user", "sim_closed": "MSFS closed",
                   "connection_lost": "connection to MSFS lost"}

    def finish(self):
        """Close the recording (an instant rename) and record how the session ended."""
        self.try_start_flight(force=True)      # rows still waiting for SimBrief
        if self.writer is None:
            if self.msfs_gone:
                session_note("QUIT", "MSFS is not running - nothing recorded, nothing processed")
            else:
                session_note("ENDED", "no flight was recorded (stopped before a flight was running)")
            say("No telemetry was recorded this session.")
            return
        self.writer.close()
        say("Saving the flight log (%d rows)...", self.writer.rows_written)
        final_path = None
        try:
            final_path = finalize_flight_log(self.writer.path, self.flight_number, self.writer.rows_written)
            self.session["finalized"] = True
            reason = self.END_REASONS.get(self.session["end_reason"] or "stopped",
                                          self.session["end_reason"])
            minutes = (datetime.now(timezone.utc) - self.recording_started).total_seconds() / 60
            session_note("ENDED", f"{self.flight_number}: {reason} - {self.writer.rows_written:,} rows, "
                                  f"{minutes:.0f} min recorded")
        finally:
            # A crash before this point leaves finalized = False: the event parser
            # then reports the recording as incomplete instead of inventing an end.
            self.session["ended_at_utc"] = utc_now_iso()
            self.session["end_reason"] = self.session["end_reason"] or "stopped"
            if self.plan_download is not None:
                self.plan_download.join(timeout=60)
            self.save_snapshot()
        process_flight_log(final_path)


# =============================================================================
# START / STOP PLUMBING
# =============================================================================

_stop_event = threading.Event()   # set when the user asks us to stop
_done_event = threading.Event()   # set once the log has been safely written
_console_handler_ref = None       # keeps the Windows callback alive


def make_stop_checker():
    """Returns a function that says whether the user has asked us to stop.

    A stop can come from the Stream Deck plugin (it creates the STOP file),
    from Ctrl+C, or from a console window being closed. The file is only checked
    twice a second to keep things light.
    """
    last_check = [0.0]

    def stop_requested():
        if _stop_event.is_set():
            return True
        now = time.monotonic()
        if now - last_check[0] >= 0.5:
            last_check[0] = now
            if STOP_FILE.exists():
                say("Stop requested (control/STOP).")
                _stop_event.set()
        return _stop_event.is_set()

    return stop_requested


def install_stop_handlers():
    """Make Ctrl+C and closing the window stop the logger cleanly (no-op without a console)."""
    global _console_handler_ref
    if os.name != "nt":
        signal.signal(signal.SIGINT, lambda *_: _stop_event.set())
        signal.signal(signal.SIGTERM, lambda *_: _stop_event.set())
        return

    from ctypes import wintypes
    CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 2, 5, 6
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def on_console_event(event_type):
        if not _stop_event.is_set():
            say("Stopping...")
        _stop_event.set()
        if event_type in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT):
            # Windows kills the process ~5 s after the window is closed, so give
            # the main thread as much of that time as possible to save the log.
            # Anything not finished is picked up automatically on the next start.
            _done_event.wait(4.5)
        return True

    _console_handler_ref = handler_type(on_console_event)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_handler_ref, True)


def lower_process_priority():
    """Below-normal priority: the sim gets the CPU first whenever both want it."""
    if os.name != "nt" or not LOWER_PROCESS_PRIORITY:
        return
    BELOW_NORMAL_PRIORITY_CLASS = 0x4000
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)


def acquire_single_instance_lock():
    """Make sure only one logger runs at a time. Returns the lock, or None if taken."""
    CONTROL_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_FILE, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def setup_logging(log_directory):
    """Keep full details in a text file; a console only shows the key moments.

    Lines logged with say() and any warnings or errors appear in the console;
    everything else (phase changes, pauses, snapshots...) goes to the file only.
    Started from the Stream Deck (pythonw.exe) there is no console at all.
    """
    if sys.stdout is not None:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))
        console.addFilter(lambda record: record.levelno >= logging.WARNING
                          or getattr(record, "console", False))
        log.addHandler(console)
    if log_directory is not None:
        file_handler = logging.FileHandler(Path(log_directory) / "telemetry_logger.log", encoding="utf-8")
        file_handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s"))
        log.addHandler(file_handler)
    log.setLevel(logging.INFO)


def main():
    # 1. Make sure we know where to save things.
    if "{location}" in LOG_DIRECTORY or not LOG_DIRECTORY.strip():
        setup_logging(None)
        log.error("Please set LOG_DIRECTORY at the top of %s before running the logger.",
                  Path(__file__).name)
        return 2
    log_directory = Path(os.path.expandvars(LOG_DIRECTORY)).expanduser()
    log_directory.mkdir(parents=True, exist_ok=True)
    setup_logging(log_directory)
    global _session_log_path
    _session_log_path = log_directory / SESSION_LOG_NAME

    if os.name == "nt" and struct.calcsize("P") != 8:
        log.error("SimConnect.dll is 64-bit - please run this with 64-bit Python.")
        return 2

    # 2. Only one logger at a time.
    lock = acquire_single_instance_lock()
    if lock is None:
        log.error("The logger is already running.")
        return 1

    try:
        # 3. Clear out any stop request left over from last time.
        STOP_FILE.unlink(missing_ok=True)
        install_stop_handlers()
        lower_process_priority()
        say("Logger started.")
        session_note("STARTED", "logger started")

        # 4. The logger only runs alongside the sim.
        if msfs_running() is False:
            say("MSFS is not running - the logger has quit. Start Microsoft Flight Simulator, "
                "then start the logger again.")
            session_note("QUIT", "MSFS is not running - nothing recorded, nothing processed")
            return 0

        # 5. Finish off anything a previous run didn't get to.
        recover_unfinished_logs(log_directory)

        # 6. Record until told to stop (or until the sim closes).
        TelemetryLogger(log_directory, make_stop_checker()).run()
        say("Logger stopped.")
        session_note("STOPPED", "logger stopped")
        return 0
    except Exception:
        log.exception("The logger hit an unexpected error and had to stop.")
        session_note("ERROR", "the logger hit an unexpected error - see telemetry_logger.log")
        return 1
    finally:
        # Remove the stop request (the plugin sees we're done) and release the lock.
        STOP_FILE.unlink(missing_ok=True)
        _done_event.set()
        lock.close()


if __name__ == "__main__":
    sys.exit(main())
