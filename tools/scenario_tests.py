"""
Scenario tests for the event parser and flight summary
======================================================

Runs the processors on the recorded flights and on edited copies of them (a gear lever
knocked down in the cruise, a diversion, no runway database, refuelling...), and checks
the events that come out. Nothing recorded is changed: every copy goes to a temporary
folder that is removed afterwards, and nothing is uploaded.

    python tools/scenario_tests.py

Needs the test flights, which are not in git:
  * Documents\\Aerologger\\29-10-2026\\BAW9704_291020261806z   (EDDM -> LOWW, with SimBrief plan)
  * dummy_data\\flight_log_20261026_190156Z.csv              (KDCA -> KIAD)
  * dummy_data\\flight_log_20261027_194850Z.csv              (KLAS -> KVGT, go-around)
  * the three test flights (Drive: Aerologger/Testflights), in Documents\\Aerologger\\<date>\\
    or in the folder named by the AEROLOGGER_TEST_FLIGHTS environment variable:
      BAW0085_301120261714z   iniBuilds A350 KIAH -> KDFW (fuel flow, APU and GPWS SimVars not driven)
      NAV0000_091220262046z   Fenix A321, recording started in the climb
      BAW3455_181220262113z   Fenix A320 LFPG, rejected takeoff
A scenario whose flight is missing is skipped. Exit code 1 if any check fails.
"""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "scripts"))
import flight_summary as fs  # noqa: E402
import msfs_telemetry_logger as logger  # noqa: E402
import parse_events as pe  # noqa: E402

LIVE = Path.home() / "Documents" / "Aerologger" / "29-10-2026" / "BAW9704_291020261806z"
LIVE_KEY = "BAW9704_291020261806z"
OLD_26 = PROJECT / "dummy_data" / "flight_log_20261026_190156Z.csv"
OLD_27 = PROJECT / "dummy_data" / "flight_log_20261027_194850Z.csv"

TEST_FLIGHTS = [Path(os.environ["AEROLOGGER_TEST_FLIGHTS"])] if os.environ.get("AEROLOGGER_TEST_FLIGHTS") \
    else [Path.home() / "Documents" / "Aerologger"]

results = []          # (ok, scenario, check)


def check(scenario, what, ok, got=None):
    results.append((bool(ok), scenario, what))
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + ("" if ok else f"   -> got {got!r}"))


# ---- building edited copies ----------------------------------------------------

def read_log(path):
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        return header, [row for row in reader if row]


def write_log(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def clock(row, header):
    """HH:MM:SS (UTC) the row was captured at."""
    return row[header.index("captured_at_utc")][11:19]


def set_between(header, rows, column, start, end, value):
    """Set a column on every row captured from start up to (not including) end ("HH:MM:SS")."""
    k, n = header.index(column), 0
    for row in rows:
        if start <= clock(row, header) < end:
            row[k] = str(value)
            n += 1
    assert n, f"no rows between {start} and {end}"


def add_fuel(header, rows, start, kg, ramp_s=0.0):
    """Add kg of fuel from `start` on (over ramp_s seconds), to the fuel and the gross weight."""
    to_s = lambda text: int(text[:2]) * 3600 + int(text[3:5]) * 60 + int(text[6:8])
    for row in rows:
        elapsed = to_s(clock(row, header)) - to_s(start)
        if elapsed < 0:
            continue
        part = kg if ramp_s <= 0 else kg * min(1.0, elapsed / ramp_s)
        for column in ("fuel_total_kg", "aircraft_gross_weight_kg"):
            k = header.index(column)
            row[k] = repr(float(row[k]) + part)


def live_copy(folder, edit=None, plan_edit=None):
    """A copy of the 29 Oct flight (log, snapshot, plan) in `folder`, optionally edited."""
    header, rows = read_log(LIVE / "logs" / f"{LIVE_KEY}_flightlog.csv")
    if edit:
        edit(header, rows)
    flight = folder / "29-10-2026" / LIVE_KEY
    write_log(flight / "logs" / f"{LIVE_KEY}_flightlog.csv", header, rows)
    shutil.copy(LIVE / "logs" / f"{LIVE_KEY}_snapshot.json", flight / "logs")
    plan = (LIVE / "analysis" / f"{LIVE_KEY}_flightplan.xml").read_text(encoding="utf-8")
    if plan_edit:
        plan = plan_edit(plan)
    (flight / "analysis").mkdir(parents=True, exist_ok=True)
    (flight / "analysis" / f"{LIVE_KEY}_flightplan.xml").write_text(plan, encoding="utf-8")
    return flight / "logs" / f"{LIVE_KEY}_flightlog.csv"


def old_copy(folder, source, edit=None):
    """A copy of an old-layout log in `folder`; its events go to folder/processed."""
    header, rows = read_log(source)
    if edit:
        edit(header, rows)
    write_log(folder / source.name, header, rows)
    snapshot = source.with_name(source.name[:-len(".csv")] + pe.SNAPSHOT_SUFFIX)
    if snapshot.is_file():
        shutil.copy(snapshot, folder)
    return folder / source.name


def find_test_flight(key):
    """The folder of a test flight (<root>/<key> or <root>/<date>/<key>), or None."""
    for root in TEST_FLIGHTS:
        for folder in [root / key, *root.glob(f"*/{key}")]:
            if (folder / "logs" / f"{key}_flightlog.csv").is_file():
                return folder
    return None


def flight_copy(folder, source, key):
    """A copy of a flight's logs and SimBrief plan in `folder` (its outputs go there too)."""
    flight = folder / key
    shutil.copytree(source / "logs", flight / "logs")
    (flight / "analysis").mkdir(parents=True)
    for plan in (source / "analysis").glob("*_flightplan.xml"):
        shutil.copy(plan, flight / "analysis")
    return flight / "logs" / f"{key}_flightlog.csv"


LOGGED_COLUMNS = ("captured_at_utc", "flight_phase", "sampling_rate_hz", "pause_ex1", "recv_quit",
                  "recv_exception", "gps_approach_approach_id", "flight_id")


def new_format_copy(folder, source, key):
    """The flight as the logger writes it now (aircraft profiles): the logger's own header,
    the cockpit columns filled from the profile's variables (read from the older log's own
    names), and every value the logger no longer reads for this aircraft left blank."""
    log = source / "logs" / f"{key}_flightlog.csv"
    with open(source / "logs" / f"{key}_snapshot.json", encoding="utf-8") as f:
        snapshot = json.load(f)
    profile, _, _ = pe.profile_for_log(log, snapshot)
    engines = int((snapshot.get("aircraft") or {}).get("number_of_engines") or 4)
    layout = logger.telemetry_layout(engines, profile)
    read = {c for field in layout.all_fields for c in logger.field_columns(field)} | set(LOGGED_COLUMNS)
    aliases = profile.aliases()
    header_old, rows = read_log(log)
    where = {c: k for k, c in enumerate(header_old)}
    header = logger.build_header()

    def cell(row, column):
        if column in profile.signals:
            for name in [column, *aliases.get(column, [])]:
                if name in where:
                    return row[where[name]]
            return ""
        if column in read and column in where:
            return row[where[column]]
        return ""
    flight = folder / key
    write_log(flight / "logs" / f"{key}_flightlog.csv", header, [[cell(r, c) for c in header] for r in rows])
    snapshot["aircraft_profile"] = profile.summary()
    with open(flight / "logs" / f"{key}_snapshot.json", "w", encoding="utf-8") as f:
        json.dump(snapshot, f)
    (flight / "analysis").mkdir(parents=True, exist_ok=True)
    for plan in (source / "analysis").glob("*_flightplan.xml"):
        shutil.copy(plan, flight / "analysis")
    return flight / "logs" / f"{key}_flightlog.csv"


def plan_block(plan, tag, **values):
    """Replace <name>...</name> values inside the plan's first <tag> block."""
    start = plan.index(f"<{tag}>")
    end = plan.index(f"</{tag}>", start)
    block = plan[start:end]
    for name, value in values.items():
        a = block.index(f"<{name}>") + len(name) + 2
        b = block.index(f"</{name}>", a)
        block = block[:a] + str(value) + block[b:]
    return plan[:start] + block + plan[end:]


class Parsed:
    def __init__(self, log_path):
        _, _, self.rows, self.report = pe.process(log_path)
        for row in self.rows:
            row["d"] = json.loads(row["details"])
        self.ids = [row["event_id"] for row in self.rows]

    def all(self, event_id):
        return [row for row in self.rows if row["event_id"] == event_id]

    def one(self, event_id):
        found = self.all(event_id)
        return found[-1]["d"] if found else {}

    def count(self, event_id):
        return self.ids.count(event_id)


# ---- scenarios -------------------------------------------------------------------

def recorded_flights(tmp):
    print("\nRecorded flights, unchanged")
    for name, source, takeoff, landing in (("26 Oct KDCA-KIAD", OLD_26, ("KDCA", "04"), ("KIAD", "19C")),
                                           ("27 Oct KLAS-KVGT", OLD_27, ("KLAS", "26R"), ("KVGT", "12L"))):
        if not source.is_file():
            print(f"  skipped  {name}: {source.name} not found")
            continue
        p = Parsed(old_copy(tmp / name.split()[0], source))
        lift, td = p.one("LIFTOFF"), p.one("TOUCHDOWN")
        check(name, f"{name}: took off {takeoff[0]} {takeoff[1]}",
              (lift.get("takeoff_airport_icao"), lift.get("takeoff_runway")) == takeoff, lift)
        check(name, f"{name}: landed {landing[0]} {landing[1]}",
              (td.get("landing_airport_icao"), td.get("landing_runway")) == landing, td)
        check(name, f"{name}: no control movement ignored, no validation problem",
              not p.report["ignored_control_movements"] and not p.report["validation_problems"], p.report)
        check(name, f"{name}: one GEAR_UP and one GEAR_DOWN per approach",
              p.count("GEAR_UP") >= 1 and p.count("GEAR_DOWN") >= 1, p.ids)


def live_baseline(tmp):
    print("\n29 Oct EDDM-LOWW, unchanged")
    p = Parsed(live_copy(tmp / "live"))
    lift, td = p.one("LIFTOFF"), p.one("TOUCHDOWN")
    check("live", "took off EDDM 08L (planned 08L, used)",
          (lift.get("takeoff_airport_icao"), lift.get("takeoff_runway"), lift.get("planned_takeoff_runway"),
           lift.get("planned_takeoff_runway_used"), lift.get("takeoff_runway_source"))
          == ("EDDM", "08L", "08L", True, "runway_database"), lift)
    check("live", "landed LOWW 34 (planned 34, used)",
          (td.get("landing_airport_icao"), td.get("landing_runway"), td.get("planned_landing_runway"),
           td.get("planned_landing_runway_used"), td.get("landing_runway_source"))
          == ("LOWW", "34", "34", True, "runway_database"), td)
    check("live", "no DIVERSION, one GEAR_UP, one GEAR_DOWN, no GO_AROUND",
          (p.count("DIVERSION"), p.count("GEAR_UP"), p.count("GEAR_DOWN"), p.count("GO_AROUND")) == (0, 1, 1, 0),
          p.ids)
    check("live", "export complete", p.report["export_complete"], p.report["incomplete_events"])
    return p


def control_slips(tmp, base):
    print("\nAccidental control movements (29 Oct flight, edited)")
    same_as_base = lambda p: p.ids == base.ids

    def case(name, edit):
        return Parsed(live_copy(tmp / name, edit))

    p = case("gear30", lambda h, r: set_between(h, r, "gear_handle_position", "18:42:00", "18:42:30", 1))
    ignored = p.report["ignored_control_movements"]
    check("slips", "gear lever down 30 s in the cruise: no event, listed in the report",
          same_as_base(p) and len(ignored) == 1 and ignored[0]["control"] == "gear"
          and ignored[0]["moved_to"] == "down", (p.ids, ignored))

    p = case("gear3", lambda h, r: set_between(h, r, "gear_handle_position", "18:42:00", "18:42:03", 1))
    check("slips", "gear lever down 3 s in the cruise: no event", same_as_base(p), p.ids)

    p = case("gear90", lambda h, r: set_between(h, r, "gear_handle_position", "18:42:00", "18:43:30", 1))
    check("slips", "gear lever down 90 s in the cruise: GEAR_DOWN and GEAR_UP are events",
          (p.count("GEAR_DOWN"), p.count("GEAR_UP")) == (2, 2) and not p.report["ignored_control_movements"], p.ids)
    check("slips", "...and no approach or go-around comes of it", p.count("GO_AROUND") == 0, p.ids)

    p = case("flick_final", lambda h, r: set_between(h, r, "gear_handle_position", "19:16:00", "19:16:03", 0))
    check("slips", "gear lever up 3 s on final: no event, no go-around", same_as_base(p), p.ids)

    p = case("up8_final", lambda h, r: set_between(h, r, "gear_handle_position", "19:16:00", "19:16:08", 0))
    ga = p.one("GO_AROUND")
    check("slips", "gear raised 8 s on final: GEAR_UP, GEAR_DOWN and a go-around (gear_raised)",
          (p.count("GEAR_UP"), p.count("GEAR_DOWN")) == (2, 2) and ga.get("trigger") == "gear_raised", (p.ids, ga))

    p = case("approach25", lambda h, r: set_between(h, r, "gear_handle_position", "19:13:45", "19:14:10", 1))
    check("slips", "gear down 25 s on the approach with flaps 1 (3,500 ft): kept as events",
          p.count("GEAR_DOWN") == 2 and not p.report["ignored_control_movements"], (p.ids, p.report["ignored_control_movements"]))

    p = case("flaps20", lambda h, r: set_between(h, r, "flap_lever_detent", "18:43:00", "18:43:20", 1))
    check("slips", "flap lever to 1 for 20 s at FL230: no event", same_as_base(p), p.ids)

    p = case("brake10", lambda h, r: set_between(h, r, "fenix_parking_brake", "18:44:00", "18:44:10", 1))
    check("slips", "parking brake set 10 s in the cruise: no event", same_as_base(p), p.ids)

    def both(h, r):
        set_between(h, r, "flap_lever_detent", "18:43:00", "18:43:20", 1)
        set_between(h, r, "gear_handle_position", "18:42:00", "18:42:30", 1)
        set_between(h, r, "gear_handle_position", "18:45:00", "18:45:20", 1)
    p = case("several", both)
    check("slips", "two gear slips and a flap slip in one cruise: no event, three listed",
          same_as_base(p) and len(p.report["ignored_control_movements"]) == 3, p.report["ignored_control_movements"])


def diversions(tmp):
    print("\nDiversion and runways (29 Oct flight, plan edited)")
    to_linz = lambda plan: plan_block(plan, "destination", icao_code="LOWL", pos_lat="48.233219",
                                      pos_long="14.187511", name="LINZ")
    p = Parsed(live_copy(tmp / "div_other", plan_edit=to_linz))
    d = p.one("DIVERSION")
    check("diversion", "planned LOWL, landed LOWW: DIVERSION to LOWW runway 34 (other airport)",
          (d.get("planned_destination"), d.get("landed_at"), d.get("landed_at_icao"), d.get("landed_at_runway"),
           d.get("identified_by")) == ("LOWL", "other_airport", "LOWW", "34", "runway_database"), d)
    check("diversion", "...with the airport's name and the planned runway",
          d.get("landed_at_name") == "Vienna International Airport" and d.get("planned_landing_runway") == "34"
          and 80 < (d.get("distance_from_destination_nm") or 0) < 110, d)
    td = p.one("TOUCHDOWN")
    check("diversion", "TOUCHDOWN: landing at LOWW 34, planned runway not used",
          (td.get("landing_airport_icao"), td.get("landing_runway"), td.get("planned_landing_runway_used"))
          == ("LOWW", "34", False), td)

    alternate = lambda plan: plan_block(to_linz(plan), "alternate", icao_code="LOWW", pos_lat="48.110278",
                                        pos_long="16.569722")
    p = Parsed(live_copy(tmp / "div_alt", plan_edit=alternate))
    d = p.one("DIVERSION")
    check("diversion", "landed at the plan's alternate: landed_at alternate, LOWW, runway 34",
          (d.get("landed_at"), d.get("landed_at_icao"), d.get("landed_at_runway")) == ("alternate", "LOWW", "34"), d)

    origin = lambda plan: plan_block(to_linz(plan), "origin", icao_code="LOWW", pos_lat="48.110278",
                                     pos_long="16.569722")
    p = Parsed(live_copy(tmp / "div_origin", plan_edit=origin))
    d = p.one("DIVERSION")
    check("diversion", "landed back at the plan's origin: landed_at departure_airport",
          (d.get("landed_at"), d.get("landed_at_icao")) == ("departure_airport", "LOWW"), d)

    other_runway = lambda plan: plan_block(plan_block(plan, "destination", plan_rwy="16"),
                                           "landing", planned_runway="16")
    p = Parsed(live_copy(tmp / "rwy16", plan_edit=other_runway))
    td = p.one("TOUCHDOWN")
    check("runway", "planned 16, landed 34: actual 34, planned 16, not used, no diversion",
          (td.get("landing_runway"), td.get("planned_landing_runway"), td.get("planned_landing_runway_used"),
           p.count("DIVERSION")) == ("34", "16", False, 0), td)

    # Without the database: the planned runway stands in, and the plan's coordinates decide.
    saved = pe.AIRPORT_DATABASE_DIRECTORY
    pe.AIRPORT_DATABASE_DIRECTORY = tmp / "no_database_here"
    try:
        p = Parsed(live_copy(tmp / "nodb"))
        lift, td = p.one("LIFTOFF"), p.one("TOUCHDOWN")
        check("no database", "no database: planned runways taken as used (source planned)",
              (lift.get("takeoff_runway"), lift.get("takeoff_runway_source"), td.get("landing_runway"),
               td.get("landing_runway_source"), td.get("landing_airport_icao"))
              == ("08L", "planned", "34", "planned", "LOWW"), (lift, td))
        check("no database", "no database: same events as with it, report says unavailable",
              p.count("DIVERSION") == 0 and "unavailable" in p.report["airport_database"]["status"],
              p.report["airport_database"])
        p = Parsed(live_copy(tmp / "nodb_rwy16", plan_edit=other_runway))
        td = p.one("TOUCHDOWN")
        check("no database", "no database, heading rules the planned runway out: runway unknown, not guessed",
              (td.get("landing_runway"), td.get("planned_landing_runway_used")) == (None, False), td)
        p = Parsed(live_copy(tmp / "nodb_div", plan_edit=alternate))
        d = p.one("DIVERSION")
        check("no database", "no database: diversion to the alternate from the plan's coordinates",
              (d.get("landed_at"), d.get("landed_at_icao"), d.get("landed_at_runway"), d.get("identified_by"))
              == ("alternate", "LOWW", None, "flight_plan"), d)
    finally:
        pe.AIRPORT_DATABASE_DIRECTORY = saved


def refuelling(tmp):
    print("\nRefuelling and defuelling (27 Oct flight, edited)")
    if not OLD_27.is_file():
        print("  skipped: 27 Oct log not found")
        return
    base = Parsed(old_copy(tmp / "fuel_base", OLD_27)).one("FLIGHT_COMPLETED")

    def close(p, block_tolerance=6.0):
        done = p.one("FLIGHT_COMPLETED")
        return (abs(done.get("trip_fuel_kg", 0) - base["trip_fuel_kg"]) <= 0.5
                and abs(done.get("block_fuel_kg", 0) - base["block_fuel_kg"]) <= block_tolerance)

    p = Parsed(old_copy(tmp / "fuel_cruise", OLD_27, lambda h, r: add_fuel(h, r, "20:07:00", 1000)))
    e = p.all("REFUELING")[-1]["d"]
    check("fuel", "instant +1,000 kg in the cruise: REFUELING (instant, airborne), trip and block fuel unchanged",
          abs(e["fuel_added_kg"] - 1000) <= 3 and e["method"] == "instant" and e["airborne"] and close(p),
          (e, p.one("FLIGHT_COMPLETED")))

    p = Parsed(old_copy(tmp / "fuel_defuel", OLD_27, lambda h, r: add_fuel(h, r, "19:52:00", -500)))
    e = p.one("DEFUELING")
    check("fuel", "instant -500 kg at the gate: DEFUELING, trip and block fuel unchanged",
          abs(e.get("fuel_removed_kg", 0) - 500) <= 3 and close(p), (e, p.one("FLIGHT_COMPLETED")))

    p = Parsed(old_copy(tmp / "fuel_taxi", OLD_27, lambda h, r: add_fuel(h, r, "20:37:00", 164, 320)))
    e = p.all("REFUELING")[-1]["d"]
    check("fuel", "slow +164 kg while taxiing in: REFUELING (progressive), fuel figures unchanged",
          abs(e["fuel_added_kg"] - 164) <= 5 and e["method"] == "progressive" and close(p),
          (e, p.one("FLIGHT_COMPLETED")))


def summaries(tmp):
    print("\nFlight summary and telemetry processor")
    log = live_copy(tmp / "summary")
    row, problems = fs.build_summary(fs.Flight(log))
    check("summary", "29 Oct: EDDM 08L -> LOWW 34, planned 08L / 34",
          (row["departure_icao"], row["takeoff_runway"], row["planned_takeoff_runway"], row["arrival_icao"],
           row["landing_runway"], row["planned_landing_runway"], row["diverted"])
          == ("EDDM", "08L", "08L", "LOWW", "34", "34", False), row)
    check("summary", "29 Oct: weight and fuel checks pass, data complete",
          not problems and row["data_complete"] is True and row["rule_version"] == pe.RULE_VERSION, problems)
    check("summary", "every column of the table is in the row", set(row) == set(fs.COLUMNS), set(row) ^ set(fs.COLUMNS))
    fs.write_csv(row, tmp / "summary.csv")
    with open(tmp / "summary.csv", newline="", encoding="utf-8") as f:
        saved = next(csv.DictReader(f))
    check("summary", "the analysis CSV keeps runway 08L as text", saved["takeoff_runway"] == "08L", saved["takeoff_runway"])

    to_linz = lambda plan: plan_block(plan, "destination", icao_code="LOWL", pos_lat="48.233219", pos_long="14.187511")
    row, _ = fs.build_summary(fs.Flight(live_copy(tmp / "summary_div", plan_edit=to_linz)))
    check("summary", "diverted flight: arrival LOWW, diverted, DIVERSION in alerts",
          (row["arrival_icao"], row["diverted"], "DIVERSION" in row["alerts"]) == ("LOWW", True, True), row["alerts"])

    for script in ("process_telemetry.py", "parse_events.py"):
        run = subprocess.run([sys.executable, str(PROJECT / "scripts" / script), str(log)],
                             capture_output=True, text=True)
        check("scripts", f"{script} runs from the command line", run.returncode == 0, run.stdout + run.stderr)
    run = subprocess.run([sys.executable, str(PROJECT / "scripts" / "flight_summary.py"), "--no-upload", str(log)],
                         capture_output=True, text=True)
    check("scripts", "flight_summary.py --no-upload runs from the command line",
          run.returncode == 0 and "Data complete  True" in run.stdout, run.stdout + run.stderr)
    for script in ("msfs_telemetry_logger.py", "airport_database.py"):
        run = subprocess.run([sys.executable, "-m", "py_compile", str(PROJECT / "scripts" / script)],
                             capture_output=True, text=True)
        check("scripts", f"{script} compiles", run.returncode == 0, run.stderr)


def test_flights(tmp):
    print("\nTest flights (Drive: Aerologger/Testflights)")
    key = "BAW0085_301120261714z"
    source = find_test_flight(key)
    if source is None:
        print(f"  skipped  {key}: not found")
    else:
        log = flight_copy(tmp / "a350", source, key)
        p = Parsed(log)
        sources = p.report["data_sources"]
        check("a350", "A350: fuel burn is no DEFUELING, no APU bleed, no GPWS warning",
              not any(p.count(e) for e in ("DEFUELING", "APU_BLEED_ON", "APU_BLEED_OFF", "GPWS_WARNING")), p.ids)
        check("a350", "A350: fuel flow, APU and GPWS marked as not driven / unknown in the report",
              sources["engine_fuel_flow"].startswith("not driven by iniBuilds A350")
              and sources["apu_running"].startswith("unknown") and sources["gpws"].startswith("unknown"), sources)
        check("a350", "A350: inibuilds_a350 profile chosen", p.report["aircraft"]["profile"] == "inibuilds_a350",
              p.report["aircraft"])
        toc = p.one("TOC")
        check("a350", "A350: climb fuel from the fuel on board (not 0)",
              (toc.get("climb_fuel_used_kg") or 0) > 1000, toc)
        row, problems = fs.build_summary(fs.Flight(log))
        check("a350", "A350 summary: trip fuel ~5,500 kg, no alerts, data complete",
              4500 < (row["trip_fuel_kg"] or 0) < 6500 and not row["alerts"] and row["data_complete"] is True,
              (row["trip_fuel_kg"], row["alerts"], problems))

    key = "NAV0000_091220262046z"
    source = find_test_flight(key)
    if source is None:
        print(f"  skipped  {key}: not found")
    else:
        log = flight_copy(tmp / "airborne", source, key)
        p = Parsed(log)
        check("airborne", "started in the climb at 10,800 ft: no INITIAL_CLIMB, TOC and TOUCHDOWN found",
              p.count("INITIAL_CLIMB") == 0 and p.count("TOC") == 1 and p.count("TOUCHDOWN") == 1, p.ids)
        header, rows = read_log(log)
        first = dict(zip(header, rows[0]))
        plan = {"status": "ok", "flight_number": "LAN8555",
                "origin": {"icao": "KSFO", "latitude_deg": 37.618806, "longitude_deg": -122.375417},
                "destination": {"icao": "KSMF", "latitude_deg": 38.695417, "longitude_deg": -121.590778}}
        number, _ = logger.choose_flight_number(dict(plan), float(first["latitude_deg"]),
                                                float(first["longitude_deg"]), airborne=True)
        check("airborne", "SimBrief KSFO-KSMF plan accepted for a recording started 17 nm out, airborne",
              number == "LAN8555", number)
        number, _ = logger.choose_flight_number(dict(plan), 34.0, -118.4, airborne=True)
        check("airborne", "...but not one whose route is 500 nm away", number == logger.DEFAULT_FLIGHT_NUMBER, number)

    key = "BAW3455_181220262113z"
    source = find_test_flight(key)
    if source is None:
        print(f"  skipped  {key}: not found")
    else:
        p = Parsed(flight_copy(tmp / "rto", source, key))
        rto = p.one("REJECTED_TAKEOFF")
        order = [e for e in p.ids if e in ("REJECTED_TAKEOFF", "SPOILERS_DEPLOYED", "AUTOTHRUST_DISENGAGED",
                                            "REVERSERS_DEPLOYED")]
        check("rto", "one REJECTED_TAKEOFF, no LIFTOFF; timed before the spoilers, A/THR off and reversers",
              p.count("REJECTED_TAKEOFF") == 1 and p.count("LIFTOFF") == 0
              and order[:4] == ["REJECTED_TAKEOFF", "SPOILERS_DEPLOYED", "AUTOTHRUST_DISENGAGED",
                                "REVERSERS_DEPLOYED"], order)
        check("rto", "RTO analysis: ~121 kt, below V1 132, stopped, spoilers + brakes + reversers",
              115 <= (rto.get("abort_ias_kt") or 0) <= 125 and rto.get("abort_below_v1") is True
              and rto.get("planned_v1_kt") == 132 and rto.get("came_to_stop") is True
              and rto.get("ground_spoilers_deployed") and rto.get("brakes_applied") and rto.get("reversers_used"),
              rto)
        phases = {row["event_id"]: row["flight_phase"] for row in p.rows}
        check("rto", "deceleration stays in takeoff_roll, taxi_out once stopped",
              (phases.get("REVERSERS_DEPLOYED"), phases.get("REVERSERS_STOWED")) == ("takeoff_roll", "taxi_out"),
              phases)
        check("rto", "report lists the rejected takeoff", len(p.report.get("rejected_takeoffs") or []) == 1,
              p.report.get("rejected_takeoffs"))


def profiles_and_logger():
    print("\nAircraft profiles and what the logger reads")
    import aircraft_profiles as ap
    cases = (("fenix_a320", "Fenix A320 - British Airways", r"SimObjects\Airplanes\FNX_320_IAE_SL\aircraft.CFG"),
             ("inibuilds_a350", "Airbus A350-1000 British Airways (G-XWBB)",
              r"SimObjects\Airplanes\inibuilds-aircraft-a350-1000\aircraft.CFG"),
             ("generic", "Cessna Skyhawk G1000 Asobo", r"SimObjects\Airplanes\Asobo_C172SP_AS1000\aircraft.CFG"))
    for expected, title, cfg in cases:
        profile = ap.match_profile(title, cfg)
        check("profiles", f"{title.split(' -')[0]}: profile {expected}", profile.id == expected, profile.id)
        simvars = {f.simvar for f in logger.telemetry_layout(2, profile).all_fields}
        others = {var for other in ap.load_profiles().values() if other.id != profile.id
                  for var, _, _ in other.cockpit_vars() if var.startswith("L:")} - {
                  var for var, _, _ in profile.cockpit_vars()}
        check("profiles", f"{expected}: reads its own cockpit variables and no other aircraft's",
              {v for v, _, _ in profile.cockpit_vars()} <= simvars and not (simvars & others), simvars & others)
        check("profiles", f"{expected}: GPWS WARNING not read",
              "GPWS WARNING" not in simvars | {f.simvar for f in logger.SWITCH_LAYOUT.all_fields}
              | {f.simvar for f in logger.profile_switch_layout(profile).all_fields})
        skipped = profile.not_driven_columns() & {f.column for f in logger.telemetry_layout(2, profile).all_fields}
        check("profiles", f"{expected}: SimVars it doesn't drive aren't read", not skipped, skipped)
    a350 = ap.load_profiles()["inibuilds_a350"]
    snap = logger.build_snapshot({"captured_at_utc": "2026-12-18T10:00:00Z", "title": "A350", "apu_pct_rpm": 100.0,
                                  "brake_parking_position": 1.0}, {}, "TEST1", "x.csv", a350,
                                 {"apu_available": 0.0, "apu_master": 0.0, "parking_brake": 1.0})
    check("profiles", "snapshot: A350 APU from its own variables (off), not the stuck APU RPM (100 %)",
          snap["configuration"]["apu_state"] == "off" and snap["configuration"]["apu_rpm_pct"] is None
          and snap["configuration"]["parking_brake"] == "set" and snap["aircraft_profile"]["id"] == "inibuilds_a350",
          snap["configuration"])
    header = logger.build_header()
    check("profiles", "one CSV header for every aircraft, with the cockpit columns and no gpws/fenix columns",
          all(c in header for c in ap.COCKPIT_COLUMNS) and not any(c.startswith("fenix_") for c in header)
          and header.count("gpws_warning") == 1, [c for c in header if "fenix" in c])


def new_log_format(tmp):
    print("\nNew log format (aircraft profiles) gives the same results as the older logs")
    import process_telemetry as pt
    for key in ("BAW0085_301120261714z", "NAV0000_091220262046z", "BAW3455_181220262113z"):
        source = find_test_flight(key)
        if source is None:
            print(f"  skipped  {key}: not found")
            continue
        old_log, new_log = flight_copy(tmp / "fmt_old", source, key), new_format_copy(tmp / "fmt_new", source, key)
        old, new = Parsed(old_log), Parsed(new_log)
        strip = lambda rows: [{c: v for c, v in r.items() if c != "d"} for r in rows]
        check("format", f"{key}: same events, details and record IDs", strip(old.rows) == strip(new.rows),
              [(a["event_id"], b["event_id"]) for a, b in zip(old.rows, new.rows) if a != b][:3])
        header_ok = read_log(new_log)[0] == logger.build_header()
        check("format", f"{key}: new log has the logger's header (same columns for every aircraft)", header_ok)
        spec = pt.load_spec(pt.SPEC_FILE)
        outputs = [pt.process_log(log, spec, False)["output"] for log in (old_log, new_log)]
        same = [read_log(Path(o))[1] for o in outputs]
        check("format", f"{key}: same processed telemetry", same[0] == same[1])
        rows = [fs.build_summary(fs.Flight(log))[0] for log in (old_log, new_log)]
        diff = {c: (rows[0][c], rows[1][c]) for c in rows[0] if rows[0][c] != rows[1][c] and c != "generated_at_utc"}
        check("format", f"{key}: same flight summary", not diff, diff)


def main():
    have_live = (LIVE / "logs" / f"{LIVE_KEY}_flightlog.csv").is_file()
    saved_output = pe.OUTPUT_DIRECTORY
    with tempfile.TemporaryDirectory(prefix="aerologger_tests_") as folder:
        tmp = Path(folder)
        pe.OUTPUT_DIRECTORY = tmp / "old_layout_processed"      # old-layout copies write their events here
        try:
            recorded_flights(tmp)
            if have_live:
                base = live_baseline(tmp)
                control_slips(tmp, base)
                diversions(tmp)
            else:
                print(f"\nskipped: the 29 Oct flight isn't in {LIVE}")
            refuelling(tmp)
            test_flights(tmp)
            profiles_and_logger()
            new_log_format(tmp)
            if have_live:
                summaries(tmp)
        finally:
            pe.OUTPUT_DIRECTORY = saved_output
    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (", FAILED:" if failed else "."))
    for _, scenario, what in failed:
        print(f"  [{scenario}] {what}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
