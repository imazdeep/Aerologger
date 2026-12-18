"""
MSFS Telemetry Log Processor
============================

Turns a raw flight log written by `msfs_telemetry_logger.py` into a readable,
analysis-ready CSV containing exactly the fields listed in
`Revised Telemetry@Processed.csv` - same order, same names, nothing else.

That spec file is the single source of truth for the output:
  * every row of it becomes one column, named after its "Normalised Table
    Name", in the order it is listed;
  * no other column is ever written;
  * if the spec lists a Telemetry ID this script doesn't know how to produce,
    it stops and says so, rather than guessing.

The raw log is never changed:
  * it is only ever opened for reading, and its SHA-256 is checked before and
    after processing to prove it was left untouched;
  * every raw row becomes exactly one processed row, in the same order
    (processed row N is raw row N), so nothing is dropped, merged or
    de-duplicated.

What the processing does
------------------------
  * Rounds each value to the spec's format (Integer, Degree, Percentage...).
  * Converts units where the raw value isn't in the unit the spec asks for
    (tank fuel gallons -> kg, body rotation rad/s -> deg/s).
  * Builds the fields the logger doesn't record directly: flight ID,
    timestamps, tank fuel, flap/spoiler extension, total fuel flow, paused.
  * Shows pitch, pitch rate and bank in the usual aviation sign convention
    (nose-up and right bank positive) - MSFS reports them the other way round.
    Set STANDARD_SIGN_CONVENTION = False to keep the MSFS signs.
  * Leaves engine values blank for engines the aircraft doesn't have (MSFS
    reports those as 0 / -273.15 C, which would read like real readings).
  * Leaves a cell blank when the raw log doesn't contain that value (e.g. a
    log recorded before the logger started reading it).

How to use it
-------------
    python scripts/process_telemetry.py                    # every finished log
    python scripts/process_telemetry.py flight_log_X.csv   # one or more specific logs
    python scripts/process_telemetry.py --with-units ...   # write "120 knots" instead of "120"

Output goes to the flight's `processed` folder (`<key>_telemetry.csv`); for the
older logs in dummy_data, to dummy_data/processed (`<raw log name>_processed.csv`). Only the Python standard library is used.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import aircraft_profiles


# =============================================================================
# SETTINGS
# =============================================================================

# Older logs (flight_log_*.csv, kept as dummy data) live in <project>/dummy_data;
# their processed files go to the "processed" folder there.
PROJECT_DIR = Path(__file__).resolve().parent.parent
LOG_DIRECTORY = PROJECT_DIR / "dummy_data"
OUTPUT_DIRECTORY = LOG_DIRECTORY / "processed"

# Flights recorded by the logger now (LOG_DIRECTORY in msfs_telemetry_logger.py):
# <flight>\logs\<key>_flightlog.csv -> <flight>\processed\<key>_telemetry.csv
FLIGHTS_DIRECTORY = Path.home() / "Documents" / "Aerologger"
FLIGHT_LOG_SUFFIX = "_flightlog.csv"

# The list of fields to output - columns, names and order all come from here.
SPEC_FILE = PROJECT_DIR / "docs" / "Revised Telemetry@Processed.csv"

# True: pitch, pitch rate and bank use the usual aviation convention (nose-up
# and right bank positive). False: keep the MSFS signs as recorded.
STANDARD_SIGN_CONVENTION = True

RAW_LOG_PATTERN = "flight_log_*.csv"
IN_PROGRESS_SUFFIX = ".inprogress.csv"   # still being recorded - never touched
PROCESSED_SUFFIX = "_processed.csv"

LB_TO_KG = 0.45359237
RAD_TO_DEG = 180.0 / math.pi


# =============================================================================
# VALUE HELPERS
# =============================================================================

def number(row, column):
    """Raw value as a float, or None when it is missing, blank or not a number."""
    value = row.get(column)
    if not value:                       # missing or blank
        return None
    try:
        result = float(value)           # spaces around it are fine; only spaces is not a number
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def round_to(value, decimals):
    """Round half away from zero (Python's round() rounds 0.5 to even).

    The value is rounded as written in decimal - 2.675 gives 2.68 - which
    Decimal does exactly but slowly. Nearly every cell is an ordinary number,
    and those are done directly: whole numbers by comparing the fraction with
    one half (exact for a float), decimals on the digits of repr(value).
    Anything else - exponents, huge values - still goes through Decimal.
    """
    if decimals == 0:
        if -1e15 < value < 1e15:
            whole = int(value)                          # towards zero
            if abs(value - whole) >= 0.5:
                whole += 1 if value > 0 else -1
            return str(whole)
    else:
        digits = repr(value)
        if "e" not in digits and "n" not in digits:     # no exponent, not inf / nan
            whole, _, fraction = digits.partition(".")
            if len(fraction) <= decimals:
                scaled = int(whole + fraction.ljust(decimals, "0"))
            else:
                scaled = int(whole + fraction[:decimals])
                if fraction[decimals] >= "5":
                    scaled += -1 if digits[0] == "-" else 1
            digits = str(abs(scaled)).rjust(decimals + 1, "0")
            return f"{'-' if scaled < 0 else ''}{digits[:-decimals]}.{digits[-decimals:]}"
    quantum = Decimal(1).scaleb(-decimals)
    rounded = Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)          # never print "-0" / "-0.0"
    return format(rounded, "f")


def negate(value):
    return None if value is None else -value


def mean(*values):
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


# =============================================================================
# OUTPUT FORMATS - one per "Format" in the spec
# =============================================================================
# Each takes the value (already in the right unit) and returns the CSV text.

def integer(value):
    return "" if value is None else round_to(value, 0)


def decimals(places):
    def fmt(value):
        return "" if value is None else round_to(value, places)
    return fmt


def heading(value):
    """Whole degrees in 0-359 (359.6 rounds to 360, which is shown as 0)."""
    return "" if value is None else str(int(round_to(value, 0)) % 360)


def boolean(value):
    return "" if value is None else str(value > 0.5)


def text(value):
    return "" if value is None else value


COORDINATE = decimals(6)   # about 0.1 m, the spec example's 4 places is about 11 m
ANGLE = decimals(1)        # attitude, angle of attack, trim, pitch rate
FLOAT_2 = decimals(2)      # Mach, acceleration


# =============================================================================
# FIELDS THAT NEED MORE THAN A RENAME
# =============================================================================
# Each gets the raw row as a dict (column -> text) plus the per-flight context,
# and returns the value in the unit the spec asks for.

def flight_id(row, ctx):
    return ctx["flight_id"]


def captured_timestamp(row, ctx):
    """PC clock time the row was captured, to the whole second."""
    raw = row.get("captured_at_utc", "").strip()
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def simulator_datetime(row):
    """The sim's own Zulu date and time, or None if it isn't in the row."""
    year = number(row, "zulu_year")
    month = number(row, "zulu_month_of_year")
    day = number(row, "zulu_day_of_month")
    seconds = number(row, "zulu_time")
    if None in (year, month, day, seconds):
        return None
    try:
        midnight = datetime(int(year), int(month), int(day), tzinfo=timezone.utc)
    except ValueError:
        return None
    return midnight + timedelta(seconds=math.floor(seconds))


def simulator_timestamp(row, ctx):
    moment = simulator_datetime(row)
    return None if moment is None else moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def signed(column):
    """A value whose sign MSFS reports opposite to the aviation convention."""
    def read(row, ctx):
        value = number(row, column)
        return negate(value) if STANDARD_SIGN_CONVENTION else value
    return read


def pitch_rate(row, ctx):
    """Body rotation about the lateral (X) axis, rad/s -> deg/s."""
    value = number(row, "body_rotation_velocity_rad_s_x")
    if value is None:
        return None
    value *= RAD_TO_DEG
    return negate(value) if STANDARD_SIGN_CONVENTION else value


def tank_fuel(column):
    """Tank quantity in gallons -> kg, using the sim's fuel density (lb/gal)."""
    def read(row, ctx):
        gallons = number(row, column)
        lb_per_gallon = number(row, "fuel_weight_per_gallon")
        if gallons is None or lb_per_gallon is None:
            return None
        return gallons * lb_per_gallon * LB_TO_KG
    return read


def both_sides(left, right):
    def read(row, ctx):
        return mean(number(row, left), number(row, right))
    return read


def engine_count(row, default):
    """Engines the aircraft has. Older logs carry it on every row; newer ones only
    in the snapshot (`default`), as it never changes during a flight."""
    count = number(row, "number_of_engines")
    if count is None:
        count = default
    return 4 if count is None else int(min(max(count, 0), 4))


def load_snapshot(raw_path):
    """The flight's snapshot (<key>_snapshot.json, or flight_log_<start>.snapshot.json), or {}."""
    if raw_path.name.endswith(FLIGHT_LOG_SUFFIX) and raw_path.parent.name == "logs":
        path = raw_path.with_name(f"{raw_path.name[:-len(FLIGHT_LOG_SUFFIX)]}_snapshot.json")
    else:
        path = raw_path.with_name(raw_path.name[:-len(".csv")] + ".snapshot.json")
    try:
        with open(path, encoding="utf-8") as f:
            snapshot = json.load(f)
    except (OSError, ValueError):
        return {}
    return snapshot if isinstance(snapshot, dict) else {}


def snapshot_engine_count(snapshot):
    """NUMBER OF ENGINES from the flight's snapshot, or None."""
    count = (snapshot.get("aircraft") or {}).get("number_of_engines")
    return count if isinstance(count, (int, float)) and count > 0 else None


def aircraft_profile(snapshot, first_title=""):
    """The aircraft's profile: the one the logger recorded, else matched from the aircraft."""
    aircraft = snapshot.get("aircraft") or {}
    return aircraft_profiles.match_profile(aircraft.get("title") or first_title, aircraft.get("aircraft_cfg"),
                                           (snapshot.get("aircraft_profile") or {}).get("id"))


def engine(column, index):
    """An engine reading, blank when the aircraft has fewer engines than that."""
    def read(row, ctx):
        return number(row, column) if index <= ctx["engines"] else None
    return read


def total_fuel_flow(row, ctx):
    flows = [number(row, f"engine_{i}_fuel_flow_kg_h")
             for i in range(1, ctx["engines"] + 1)]
    flows = [f for f in flows if f is not None]
    return sum(flows) if flows else None


def sim_paused(row, ctx):
    """Pause_EX1 is 0 while the sim runs; any other value is some kind of pause."""
    flags = number(row, "pause_ex1")
    return None if flags is None else float(flags != 0)


def raw(column):
    def read(row, ctx):
        return number(row, column)
    return read


# =============================================================================
# HOW TO PRODUCE EACH FIELD IN THE SPEC
# =============================================================================
# telemetry id -> (how to get the value, format, unit). `how` is a raw column
# name for a plain copy, or one of the readers above. `unit` is only written
# into the cells with --with-units. Which of these are output, under what name
# and in what order is decided by SPEC_FILE, not by this table.

def engine_fields(i):
    return {
        f"engine_{i}_fuel_flow_kg_h": (engine(f"engine_{i}_fuel_flow_kg_h", i), integer, "kg/h"),
        f"engine_{i}_n1_pct": (engine(f"engine_{i}_n1_pct", i), integer, "%"),
        f"engine_{i}_n2_pct": (engine(f"engine_{i}_n2_pct", i), integer, "%"),
        f"engine_{i}_egt_c": (engine(f"engine_{i}_egt_c", i), integer, "°C"),
        f"engine_{i}_oil_pressure_psi": (engine(f"engine_{i}_oil_pressure_psi", i), integer, "psi"),
        f"engine_{i}_oil_temp_c": (engine(f"engine_{i}_oil_temp_c", i), integer, "°C"),
    }


FIELDS = {
    "flight_id": (flight_id, text, ""),
    "live_timestamp_utc": (captured_timestamp, text, ""),
    "simulator_timestamp_utc": (simulator_timestamp, text, ""),
    "latitude_deg": ("latitude_deg", COORDINATE, "°"),
    "longitude_deg": ("longitude_deg", COORDINATE, "°"),
    "ias_kt": ("ias_kt", integer, "knots"),
    "tas_kt": ("tas_kt", integer, "knots"),
    "ground_speed_kt": ("ground_speed_kt", integer, "knots"),
    "indicated_altitude_ft": ("indicated_altitude_ft", integer, "ft"),
    "radio_altitude_ft": ("radio_altitude_ft", integer, "ft"),
    "heading_magnetic_deg": ("heading_magnetic_deg", heading, "°"),
    "vertical_speed_fpm": ("vertical_speed_fpm", integer, "fpm"),
    "aircraft_gross_weight_kg": ("aircraft_gross_weight_kg", integer, "kg"),
    "fuel_total_kg": ("fuel_total_kg", integer, "kg"),
    "fuel_center_kg": (tank_fuel("fuel_tank_center_quantity"), integer, "kg"),
    "fuel_left_wing_kg": (tank_fuel("fuel_left_quantity"), integer, "kg"),
    "fuel_right_wing_kg": (tank_fuel("fuel_right_quantity"), integer, "kg"),
    "aoa_deg": ("aoa_deg", ANGLE, "°"),
    "bank_deg": (signed("bank_deg"), ANGLE, "°"),
    "pitch_deg": (signed("pitch_deg"), ANGLE, "°"),
    "mach": ("mach", FLOAT_2, ""),
    "pressure_altitude_ft": ("pressure_altitude_ft", integer, "ft"),
    "heading_true_deg": ("heading_true_deg", heading, "°"),
    "elevator_trim_deg": ("elevator_trim_deg", ANGLE, "°"),
    "flap_extension_pct": (both_sides("trailing_edge_flaps_left_percent",
                                      "trailing_edge_flaps_right_percent"), integer, "%"),
    "spoiler_extension_pct": (both_sides("spoilers_left_position",
                                         "spoilers_right_position"), integer, "%"),
    "pitch_rate_deg_s": (pitch_rate, ANGLE, "°/s"),
    "acceleration_vertical_mps2": ("acceleration_vertical_mps2", FLOAT_2, "m/s²"),
    **engine_fields(1),
    **engine_fields(2),
    **engine_fields(3),
    **engine_fields(4),
    "engine_total_fuel_flow_kg_h": (total_fuel_flow, integer, "kg/h"),
    "ambient_pressure_hpa": ("ambient_pressure_hpa", integer, "hPa"),
    "pressure_setting_hpa": ("pressure_setting_hpa", integer, "hPa"),
    "static_air_temp_c": ("static_air_temp_c", integer, "°C"),
    "total_air_temp_c": ("total_air_temp_c", integer, "°C"),
    "wind_direction_true_deg": ("wind_direction_true_deg", heading, "°"),
    "wind_speed_kt": ("wind_speed_kt", integer, "knots"),
    # Outside air temperature is the static (ambient) air temperature.
    "outside_air_temp_c": ("static_air_temp_c", integer, "°C"),
    "on_ground_state": ("on_ground_state", boolean, ""),
    "sim_paused": (sim_paused, boolean, ""),
    "sim_rate": ("sim_rate", integer, ""),
    "slew_active": ("slew_active", integer, ""),
    "left_wheel_rpm": ("left_wheel_rpm", integer, "rpm"),
    "right_wheel_rpm": ("right_wheel_rpm", integer, "rpm"),
    "center_wheel_rpm": ("center_wheel_rpm", integer, "rpm"),
    "left_brake_position": ("left_brake_position", integer, "%"),
    "right_brake_position": ("right_brake_position", integer, "%"),
}


def load_spec(path):
    """[(telemetry id, normalised table name)] from the spec file, in its order.

    Cells are trimmed, so stray spaces or tabs in the spec don't end up in
    the column names. Blank lines are skipped.
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise ValueError(f"the spec file {path} is empty")
    header = [cell.strip().lower() for cell in rows[0]]
    try:
        id_col, name_col = header.index("telemetry id"), header.index("normalised table name")
    except ValueError:
        raise ValueError(f"the spec file {path} needs 'Telemetry ID' and "
                         "'Normalised Table Name' columns") from None
    spec = []
    for cells in rows[1:]:
        cells = [cell.strip() for cell in cells]
        if len(cells) <= max(id_col, name_col) or not cells[id_col]:
            continue
        spec.append((cells[id_col], cells[name_col] or cells[id_col]))

    ids = [tid for tid, _ in spec]
    duplicates = sorted({tid for tid in ids if ids.count(tid) > 1})
    unknown = [tid for tid in ids if tid not in FIELDS]
    if duplicates:
        raise ValueError(f"the spec lists these Telemetry IDs more than once: {', '.join(duplicates)}")
    if unknown:
        raise ValueError("the spec lists Telemetry IDs this script doesn't know how to produce: "
                         + ", ".join(unknown) + " - add them to FIELDS in process_telemetry.py")
    return spec


def with_unit(fmt, unit):
    """Wrap a format so non-blank cells read like the spec example, e.g. "120 knots"."""
    if not unit:
        return fmt
    joiner = "" if unit in ("°", "%", "°/s") else " "
    def formatted(value):
        out = fmt(value)
        return f"{out}{joiner}{unit}" if out else out
    return formatted


def build_columns(spec, include_units):
    """[(header, reader, formatter)] - one per spec row, in spec order."""
    columns = []
    for tid, name in spec:
        how, fmt, unit = FIELDS[tid]
        reader = raw(how) if isinstance(how, str) else how
        columns.append((name, reader, with_unit(fmt, unit) if include_units else fmt))
    return columns


# =============================================================================
# PROCESSING
# =============================================================================

def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def flight_context(raw_path):
    """Per-flight values that need the whole log, e.g. the flight ID's start time.

    Flight ID format: [FlightNumber]-[DD-MM-YY]-[HH:MM], using the sim's Zulu
    date/time of the first row (the PC capture time if the sim time is missing).
    """
    number_part, start = "", None
    with open(raw_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            number_part = number_part or row.get("flight_id", "").strip()
            if start is None:
                start = simulator_datetime(row)
                if start is None and row.get("captured_at_utc", "").strip():
                    try:
                        start = datetime.fromisoformat(row["captured_at_utc"].strip()
                                                       .replace("Z", "+00:00"))
                    except ValueError:
                        pass
            if number_part and start is not None:
                break
    parts = [p for p in (number_part, start and start.strftime("%d-%m-%y-%H:%M")) if p]
    return {"flight_id": "-".join(parts)}


def output_path_for(raw_path):
    if raw_path.name.endswith(FLIGHT_LOG_SUFFIX) and raw_path.parent.name == "logs":
        key = raw_path.name[:-len(FLIGHT_LOG_SUFFIX)]
        return raw_path.parent.parent / "processed" / f"{key}_telemetry.csv"
    return OUTPUT_DIRECTORY / (raw_path.stem + PROCESSED_SUFFIX)


def process_log(raw_path, spec, include_units):
    raw_path = Path(raw_path).resolve()
    out_path = output_path_for(raw_path)
    if out_path.resolve() == raw_path:
        raise ValueError(f"refusing to overwrite the raw log {raw_path}")

    hash_before = sha256(raw_path)
    ctx = flight_context(raw_path)
    snapshot = load_snapshot(raw_path)
    default_engines = snapshot_engine_count(snapshot)
    # Standard SimVars the aircraft doesn't drive (e.g. the A350's engine fuel flow, always 0
    # in older logs) are written blank - unknown - like the logger leaves them now.
    with open(raw_path, newline="", encoding="utf-8") as f:
        first_title = next((r.get("title") or "" for r in csv.DictReader(f)), "")
    not_driven = aircraft_profile(snapshot, first_title).not_driven_columns()
    columns = build_columns(spec, include_units)
    expected_header = [name for _, name in spec]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = out_path.with_name(out_path.name + ".tmp")
    rows_in = 0
    problems = []

    # utf-8-sig so Excel shows the ° in the headers correctly.
    with open(raw_path, newline="", encoding="utf-8") as src, \
            open(temp_path, "w", newline="", encoding="utf-8-sig") as dst:
        reader = csv.reader(src)
        raw_header = next(reader, None)
        if raw_header is None:
            raise ValueError("the log is empty")
        missing = [tid for tid, _ in spec
                   if isinstance(FIELDS[tid][0], str) and FIELDS[tid][0] not in raw_header]
        if missing:
            problems.append("not in this raw log, left blank: " + ", ".join(missing))

        writer = csv.writer(dst)
        writer.writerow(expected_header)
        for cells in reader:
            rows_in += 1
            if len(cells) != len(raw_header):
                # Keep the row anyway: map what is there.
                problems.append(f"row {rows_in}: {len(cells)} cells, header has {len(raw_header)}")
            row = dict(zip(raw_header, cells))
            for column in not_driven:
                if column in row:
                    row[column] = ""
            ctx["engines"] = engine_count(row, default_engines)   # for the 25 engine fields
            writer.writerow([fmt(read(row, ctx)) for _, read, fmt in columns])

    # Prove the output has exactly the spec's columns, nothing was lost and the
    # raw log is untouched before publishing.
    with open(temp_path, newline="", encoding="utf-8-sig") as f:
        written = csv.reader(f)
        header_out = next(written)
        rows_out = 0
        for cells in written:
            rows_out += 1
            if len(cells) != len(expected_header):
                rows_out = -1
                break
    failure = None
    if header_out != expected_header:
        failure = "output columns don't match the spec"
    elif rows_out != rows_in:
        failure = f"row count mismatch: {rows_in} raw rows, {rows_out} written"
    elif sha256(raw_path) != hash_before:
        failure = "the raw log changed while it was being processed (is the logger still writing to it?)"
    if failure:
        temp_path.unlink()
        raise RuntimeError(failure)

    os.replace(temp_path, out_path)
    return {
        "output": out_path,
        "rows": rows_in,
        "columns": len(columns),
        "sha256": hash_before,
        "problems": problems,
        "flight_id": ctx["flight_id"],
    }


def find_raw_logs():
    """Finished raw logs: the older ones in dummy_data, and every flight's logs folder."""
    old = [p for p in LOG_DIRECTORY.glob(RAW_LOG_PATTERN)
           if not p.name.endswith(IN_PROGRESS_SUFFIX) and not p.name.endswith(PROCESSED_SUFFIX)]
    new = FLIGHTS_DIRECTORY.glob(f"*/*/logs/*{FLIGHT_LOG_SUFFIX}") if FLIGHTS_DIRECTORY.is_dir() else []
    return sorted(old) + sorted(new)


def main():
    parser = argparse.ArgumentParser(description="Clean and process MSFS telemetry logs.")
    parser.add_argument("logs", nargs="*", type=Path,
                        help="raw flight log CSVs (default: every finished log in LOG_DIRECTORY)")
    parser.add_argument("--with-units", action="store_true",
                        help='write units into the cells, e.g. "120 knots" instead of "120"')
    parser.add_argument("--spec", type=Path, default=SPEC_FILE,
                        help=f"field list to output (default: {SPEC_FILE.name})")
    args = parser.parse_args()

    try:
        spec = load_spec(args.spec)
    except (OSError, ValueError) as exc:
        print(f"Can't use the field list: {exc}")
        return 1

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
            result = process_log(path, spec, args.with_units)
        except Exception as exc:   # report and carry on with the other logs
            failed += 1
            print(f"  FAILED: {exc}")
            continue
        print(f"  Flight ID      {result['flight_id']}")
        print(f"  Rows           {result['rows']} in, {result['rows']} out (none dropped)")
        print(f"  Columns        {result['columns']} - exactly the fields in {args.spec.name}")
        print(f"  Raw log        unchanged (SHA-256 {result['sha256'][:16]}...)")
        for problem in result["problems"]:
            print(f"  Note           {problem}")
        print(f"  Saved to       {result['output']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
