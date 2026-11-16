"""
Airport and Runway Database
===========================

Answers two questions for the event parser from the OurAirports data in
`database/` (airports.csv, runways.csv):

  * which runway - at which airport - did this takeoff or landing roll use?
  * which airport is nearest to this position?

Keeping it cheap
----------------
The two CSV files are 17 MB (86,000 airports, 48,000 runways). They are read
once, into a small SQLite index next to them (`airport_index.sqlite`), and
again only when either file changes (size or modified time). After that a
flight costs a handful of indexed queries that each return a few dozen rows:
nothing is loaded into memory and nothing is scanned.

Nothing is opened until the first question is asked, so a flight with no
takeoff or landing never touches the database.

Only the Python standard library is used.
"""

import csv
import math
import os
import sqlite3
from pathlib import Path

DATABASE_DIRECTORY = Path(__file__).resolve().parent.parent / "database"
AIRPORTS_FILE, RUNWAYS_FILE = "airports.csv", "runways.csv"
INDEX_FILE = "airport_index.sqlite"
INDEX_VERSION = "1"                  # change to force a rebuild after changing the tables

EARTH_RADIUS_NM = 3440.065
NM_TO_M = 1852.0

# A roll is on a runway when both of its points are this close to the centreline (parallel
# runways are 200 m or more apart; scenery and database positions differ by tens of metres)...
RUNWAY_CROSS_TRACK_M = 80.0
# ...within this of its two ends (displaced thresholds, stopways, a position a little off)...
RUNWAY_ALONG_MARGIN_M = 400.0
# ...and the roll's track is within this of the runway's direction.
RUNWAY_TRACK_MATCH_DEG = 20.0
# Two different runways this close in cross-track distance can't be told apart.
RUNWAY_AMBIGUOUS_M = 15.0
RUNWAY_MIN_TRACK_M = 50.0            # the roll's two points must be this far apart to give a track
RUNWAY_SEARCH_DEG = 0.06             # runway midpoints searched this far around the roll (3.6 nm)

# Not places an aeroplane lands at (and "closed" airports only as a last resort).
SKIPPED_AIRPORT_TYPES = ("heliport", "balloonport")
TYPE_RANK = {"large_airport": 0, "medium_airport": 1, "small_airport": 2, "seaplane_base": 3, "closed": 4}


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def haversine_nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def runway_key(identifier):
    """A runway identifier for comparing: '08L', '8L' and ' 8l ' are the same runway."""
    return (identifier or "").strip().upper().lstrip("0")


def runway_label(identifier):
    """A runway identifier as written on charts: two digits, then L/C/R ('8L' -> '08L')."""
    text = (identifier or "").strip().upper()
    digits = text.rstrip("LCR")
    return text.zfill(len(text) + 1) if digits.isdigit() and len(digits) == 1 else text


class AirportDatabase:
    """The OurAirports data, opened on first use. Every lookup returns None (or nothing)
    when the database isn't there, so callers fall back to what the flight plan says."""

    def __init__(self, directory=DATABASE_DIRECTORY):
        self.directory = Path(directory)
        self.connection = None
        self.opened = False
        self.status = "not used"       # for the processing report
        self.lookups = 0

    # ---- opening / building the index --------------------------------------

    def _stamp(self):
        parts = [INDEX_VERSION]
        for name in (AIRPORTS_FILE, RUNWAYS_FILE):
            info = (self.directory / name).stat()
            parts.append(f"{name}:{info.st_size}:{info.st_mtime_ns}")
        return "|".join(parts)

    def _open(self):
        """The index connection, or None if the database can't be used."""
        if self.opened:
            return self.connection
        self.opened = True
        try:
            stamp = self._stamp()
        except OSError:
            self.status = f"unavailable - no {AIRPORTS_FILE} / {RUNWAYS_FILE} in {self.directory}"
            return None
        index = self.directory / INDEX_FILE
        try:
            if index.is_file():
                connection = sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True)
                try:
                    row = connection.execute("SELECT value FROM meta WHERE name = 'stamp'").fetchone()
                except sqlite3.Error:
                    row = None
                if row and row[0] == stamp:
                    self.connection, self.status = connection, f"index reused ({INDEX_FILE})"
                    return connection
                connection.close()             # the CSV files changed: rebuild
            temp = index.with_name(f"{INDEX_FILE}.{os.getpid()}.tmp")
            building = None
            try:
                temp.unlink(missing_ok=True)
                building = sqlite3.connect(temp)
                self._build(building, stamp)
                building.close()
                building = None
                os.replace(temp, index)
                self.connection = sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True)
                self.status = f"index built from the CSV files ({INDEX_FILE})"
            except (OSError, sqlite3.OperationalError):
                # The folder can't be written to: keep the index in memory for this run.
                if building is not None:
                    building.close()
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
                self.connection = sqlite3.connect(":memory:")
                self._build(self.connection, stamp)
                self.status = "index built in memory (the database folder can't be written to)"
        except (sqlite3.Error, OSError, csv.Error, UnicodeError) as exc:
            self.connection, self.status = None, f"unavailable - {exc}"
        return self.connection

    def _build(self, connection, stamp):
        connection.executescript("""
            CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE airports (ident TEXT PRIMARY KEY, icao TEXT, gps TEXT, type TEXT, name TEXT,
                                   municipality TEXT, country TEXT, lat REAL, lon REAL, elevation_ft REAL);
            CREATE TABLE runways (airport TEXT, le_ident TEXT, he_ident TEXT, le_lat REAL, le_lon REAL,
                                  he_lat REAL, he_lon REAL, le_elevation_ft REAL, he_elevation_ft REAL,
                                  length_ft REAL, closed INTEGER, mid_lat REAL);
        """)
        with open(self.directory / AIRPORTS_FILE, newline="", encoding="utf-8") as f:
            rows = ((r["ident"].strip().upper(), r["icao_code"].strip().upper(), r["gps_code"].strip().upper(),
                     r["type"], r["name"], r["municipality"], r["iso_country"],
                     _number(r["latitude_deg"]), _number(r["longitude_deg"]), _number(r["elevation_ft"]))
                    for r in csv.DictReader(f)
                    if r["type"] not in SKIPPED_AIRPORT_TYPES and _number(r["latitude_deg"]) is not None
                    and _number(r["longitude_deg"]) is not None)
            connection.executemany("INSERT OR REPLACE INTO airports VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        with open(self.directory / RUNWAYS_FILE, newline="", encoding="utf-8") as f:
            rows = []
            for r in csv.DictReader(f):
                ends = [_number(r[k]) for k in ("le_latitude_deg", "le_longitude_deg",
                                                "he_latitude_deg", "he_longitude_deg")]
                if None in ends or not r["le_ident"].strip() or not r["he_ident"].strip():
                    continue                   # no position for both ends: can't be matched to a roll
                rows.append((r["airport_ident"].strip().upper(), r["le_ident"].strip().upper(),
                             r["he_ident"].strip().upper(), *ends, _number(r["le_elevation_ft"]),
                             _number(r["he_elevation_ft"]), _number(r["length_ft"]),
                             1 if r["closed"].strip() == "1" else 0, (ends[0] + ends[2]) / 2))
            connection.executemany("INSERT INTO runways VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        connection.executescript("""
            CREATE INDEX airports_icao ON airports (icao);
            CREATE INDEX airports_gps ON airports (gps);
            CREATE INDEX airports_lat ON airports (lat);
            CREATE INDEX runways_mid_lat ON runways (mid_lat);
        """)
        connection.execute("INSERT INTO meta VALUES ('stamp', ?)", (stamp,))
        connection.commit()

    def close(self):
        if self.connection is not None:
            self.connection.close()
        self.connection, self.opened = None, False

    # ---- lookups -------------------------------------------------------------

    AIRPORT_COLUMNS = ("ident", "icao", "gps", "type", "name", "municipality", "country", "lat", "lon",
                       "elevation_ft")

    def _airport(self, row):
        airport = dict(zip(self.AIRPORT_COLUMNS, row))
        # The code a pilot knows the airport by: ICAO, else the GPS code, else OurAirports' own.
        airport["code"] = airport["icao"] or airport["gps"] or airport["ident"]
        return airport

    def airport(self, code):
        """The airport with this ICAO / GPS / OurAirports code, or None."""
        code = (code or "").strip().upper()
        connection = self._open()
        if connection is None or not code:
            return None
        self.lookups += 1
        columns = ", ".join(self.AIRPORT_COLUMNS)
        for field in ("ident", "icao", "gps"):
            row = connection.execute(f"SELECT {columns} FROM airports WHERE {field} = ? "
                                     "ORDER BY type = 'closed' LIMIT 1", (code,)).fetchone()
            if row:
                return self._airport(row)
        return None

    @staticmethod
    def is_airport(airport, code):
        """Is this database airport the one the flight plan calls `code`?"""
        code = (code or "").strip().upper()
        return bool(airport and code) and code in (airport["ident"], airport["icao"], airport["gps"])

    def nearest_airport(self, latitude, longitude, within_nm):
        """The nearest airport (not a heliport; a closed one only if nothing else is there)
        whose reference point is within `within_nm`, with its "distance_nm"; or None."""
        connection = self._open()
        if connection is None or latitude is None or longitude is None:
            return None
        self.lookups += 1
        span = within_nm / 60.0
        columns = ", ".join(self.AIRPORT_COLUMNS)
        best = None
        for row in connection.execute(f"SELECT {columns} FROM airports WHERE lat BETWEEN ? AND ?",
                                      (latitude - span, latitude + span)):
            airport = self._airport(row)
            distance = haversine_nm(latitude, longitude, airport["lat"], airport["lon"])
            if distance > within_nm:
                continue
            rank = (airport["type"] == "closed", distance)
            if best is None or rank < best[0]:
                airport["distance_nm"] = distance
                best = (rank, airport)
        return best[1] if best else None

    def match_runway(self, start, end, prefer=()):
        """The runway a ground roll from `start` to `end` ((latitude, longitude) each) was on.

        Returns {"runway", "airport" (as airport()), "cross_track_m", "elevation_ft",
        "heading_true_deg"} or None when no runway fits - or when two fit equally well.
        `prefer`: airport codes from the flight plan, which win when the same strip of
        concrete is listed under more than one airport.
        """
        connection = self._open()
        if connection is None or None in (*start, *end):
            return None
        self.lookups += 1
        lat0, lon0 = start
        scale_x = math.cos(math.radians(lat0)) * 60.0 * NM_TO_M     # metres per degree of longitude
        scale_y = 60.0 * NM_TO_M                                    # metres per degree of latitude

        def xy(lat, lon):
            return ((lon - lon0 + 180.0) % 360.0 - 180.0) * scale_x, (lat - lat0) * scale_y

        (ax, ay), (bx, by) = (0.0, 0.0), xy(*end)
        if math.hypot(bx, by) < RUNWAY_MIN_TRACK_M:
            return None
        track = math.degrees(math.atan2(bx, by)) % 360.0
        prefer = {(code or "").strip().upper() for code in prefer} - {""}
        candidates = []
        for (ident, le_ident, he_ident, le_lat, le_lon, he_lat, he_lon, le_elevation, he_elevation,
             length_ft, closed) in connection.execute(
                "SELECT airport, le_ident, he_ident, le_lat, le_lon, he_lat, he_lon, le_elevation_ft, "
                "he_elevation_ft, length_ft, closed FROM runways WHERE mid_lat BETWEEN ? AND ?",
                (lat0 - RUNWAY_SEARCH_DEG, lat0 + RUNWAY_SEARCH_DEG)):
            lx, ly = xy(le_lat, le_lon)
            hx, hy = xy(he_lat, he_lon)
            dx, dy = hx - lx, hy - ly
            length = math.hypot(dx, dy)
            if length < 1.0 or abs(lx + dx / 2) > RUNWAY_SEARCH_DEG * scale_y:
                continue
            ux, uy = dx / length, dy / length
            worst = 0.0
            for px, py in ((ax, ay), (bx, by)):
                along = (px - lx) * ux + (py - ly) * uy
                if not -RUNWAY_ALONG_MARGIN_M <= along <= length + RUNWAY_ALONG_MARGIN_M:
                    worst = None
                    break
                worst = max(worst, abs((px - lx) * uy - (py - ly) * ux))
            if worst is None or worst > RUNWAY_CROSS_TRACK_M:
                continue
            bearing = math.degrees(math.atan2(dx, dy)) % 360.0      # from the low end to the high end
            off = abs((track - bearing + 180.0) % 360.0 - 180.0)
            if off <= RUNWAY_TRACK_MATCH_DEG:
                runway, heading, elevation = le_ident, bearing, le_elevation
            elif off >= 180.0 - RUNWAY_TRACK_MATCH_DEG:
                runway, heading, elevation = he_ident, (bearing + 180.0) % 360.0, he_elevation
            else:
                continue
            candidates.append({"ident": ident, "runway": runway_label(runway), "cross_track_m": worst,
                               "closed": closed, "heading_true_deg": heading, "elevation_ft": elevation})
        if not candidates:
            return None
        for c in candidates:
            c["airport"] = self.airport(c["ident"])
            known = c["airport"] or {"ident": c["ident"], "icao": "", "gps": "", "type": None}
            preferred = bool(prefer & {known["ident"], known["icao"], known["gps"]})
            # Open runways first, then the flight plan's airports, then the bigger airport.
            c["rank"] = (c["closed"], not preferred, TYPE_RANK.get(known["type"], 5))
        candidates.sort(key=lambda c: (c["rank"], c["cross_track_m"]))
        best = candidates[0]
        for other in candidates[1:]:
            if other["rank"][:2] == best["rank"][:2] and runway_key(other["runway"]) != runway_key(best["runway"]) \
                    and other["cross_track_m"] - best["cross_track_m"] < RUNWAY_AMBIGUOUS_M:
                return None                    # two runways fit: leave it to the caller's fallback
        if best["airport"] is None:
            best["airport"] = {"ident": best["ident"], "icao": "", "gps": "", "type": None, "name": None,
                               "municipality": None, "country": None, "lat": None, "lon": None,
                               "elevation_ft": None, "code": best["ident"]}
        return {k: best[k] for k in ("runway", "airport", "cross_track_m", "elevation_ft", "heading_true_deg")}
