"""
Aircraft profiles - where each aircraft keeps its cockpit state
===============================================================

Add-on aircraft keep much of their cockpit state in their own variables (the Fenix
A320's `L:I_FCU_AP1`, the iniBuilds A350's `L:INI_ap1_on`) and leave the standard
SimVars at 0 or at nonsense. One profile per aircraft, in `profiles/*.json`, says
where each piece of cockpit state comes from on that aircraft and which standard
SimVars it doesn't drive.

Every log has the same columns whatever the aircraft: the COCKPIT_COLUMNS below.
The logger reads only the loaded aircraft's variables into them; a column the
profile doesn't provide is left blank (= not available), never 0. The event
parser reads the same columns, so it has no per-aircraft code. Logs written
before the profiles had aircraft-specific names (`ap1_indicator`,
`fenix_parking_brake`...); each profile lists them as `legacy`, and the parser
reads an old log through them.

Used by the logger, the telemetry processor and the event parser.
"""

import json
import re
from pathlib import Path

PROFILE_DIRECTORY = Path(__file__).resolve().parent.parent / "profiles"
GENERIC_ID = "generic"

# The shared cockpit columns, in CSV order: (column, meaning).
COCKPIT_SIGNALS = [
    ("ap1_engaged", "autopilot 1 engaged"),
    ("ap2_engaged", "autopilot 2 engaged"),
    ("athr_engaged", "autothrust / autothrottle engaged"),
    ("fd_on", "flight director on"),
    ("loc_mode", "LOC mode selected (FCU LOC light)"),
    ("loc_captured", "localizer captured"),
    ("appr_mode", "approach mode (FCU APPR light / approach active)"),
    ("gs_captured", "glideslope captured"),
    ("apu_master", "APU master switch on"),
    ("apu_start", "APU start in progress (START pushbutton ON light)"),
    ("apu_available", "APU running (AVAIL)"),
    ("apu_bleed", "APU bleed on"),
    *[(f"eng_master_{n}", f"engine {n} master switch / fuel control on") for n in range(1, 5)],
    *[(f"eng_fire_{n}", f"engine {n} fire warning light") for n in range(1, 5)],
    ("fire_test", "fire test in progress (lights every fire light)"),
    ("parking_brake", "parking brake set"),
    ("flap_lever", "flap lever detent (labels in the profile's flap_detents)"),
    ("spoilers_armed", "ground spoilers armed"),
    ("autobrake_armed", "autobrake armed"),
    ("master_warning", "master warning light"),
    ("master_caution", "master caution light"),
    ("gpws_warning", "GPWS / terrain warning active"),
]
COCKPIT_COLUMNS = [column for column, _ in COCKPIT_SIGNALS]

# Standard columns a profile can mark as not driven: the logger doesn't read them
# (left blank) and the processors ignore them in older logs.
NOT_DRIVEN_GROUPS = {
    "engine_fuel_flow": [f"engine_{n}_fuel_flow_kg_h" for n in range(1, 5)],
    "apu_pct_rpm": ["apu_pct_rpm"],
}

# Airbus-style flap labels for a standard flap handle, by FLAPS NUM HANDLE POSITIONS.
STANDARD_FLAP_DETENTS = {5: {0: "FLAPS_0", 1: "FLAPS_1", 2: "FLAPS_1", 3: "FLAPS_2", 4: "FLAPS_3",
                             5: "FLAPS_FULL"},
                         4: {0: "FLAPS_0", 1: "FLAPS_1", 2: "FLAPS_2", 3: "FLAPS_3", 4: "FLAPS_FULL"}}


class Signal:
    """Where one cockpit column comes from on one aircraft."""

    def __init__(self, column, spec):
        self.column = column
        self.var = spec["var"]
        self.unit = spec.get("unit") or ("number" if self.var.startswith("L:") else "bool")
        self.verified = spec.get("verified")          # date seen working in a flight, or None
        self.source = spec.get("source")              # where the name comes from (unverified ones)
        self.legacy = list(spec.get("legacy") or [])   # its column name(s) in logs before the profiles
        self.off_is_disengaged = spec.get("off_is_disengaged", True)   # 0 means off, not just "not armed"
        self.needs_apu = bool(spec.get("needs_apu"))   # only counts while the APU runs
        self.definitive = bool(spec.get("definitive"))  # an engine fuel control that proves a shutdown

    def describe(self, profile_name):
        state = f"verified {self.verified}" if self.verified else "unverified"
        return f"{self.column} <- {self.var} ({profile_name}, {state})"


class Profile:
    def __init__(self, data, path=None):
        self.id = data["id"]
        self.name = data.get("name", self.id)
        self.version = data.get("version", 1)
        self.path = path
        self.match_cfg = [m.lower() for m in data.get("match", {}).get("aircraft_cfg", [])]
        self.match_title = [m.lower() for m in data.get("match", {}).get("title", [])]
        self.signals = {}
        for column, spec in (data.get("cockpit") or {}).items():
            engines = spec.get("engines")
            if "{n}" in column:
                for n in engines or range(1, 5):
                    one = {k: (v.replace("{n}", str(n)) if isinstance(v, str) else
                               [x.replace("{n}", str(n)) for x in v] if isinstance(v, list) and
                               all(isinstance(x, str) for x in v) else v)
                           for k, v in spec.items()}
                    self.signals[column.replace("{n}", str(n))] = Signal(column.replace("{n}", str(n)), one)
            else:
                self.signals[column] = Signal(column, spec)
        unknown = set(self.signals) - set(COCKPIT_COLUMNS)
        if unknown:
            raise ValueError(f"profile {self.id}: unknown cockpit columns {sorted(unknown)}")
        detents = data.get("flap_detents", "standard")
        self.flap_detents = (None if detents == "standard" else
                             {int(k): v for k, v in (detents.items() if isinstance(detents, dict)
                                                      else enumerate(detents))})
        self.not_driven = list(data.get("not_driven") or [])
        unknown = set(self.not_driven) - set(NOT_DRIVEN_GROUPS)
        if unknown:
            raise ValueError(f"profile {self.id}: unknown not_driven entries {sorted(unknown)}")
        self.notes = data.get("notes")

    # ---- what the logger reads --------------------------------------------

    def cockpit_vars(self):
        """[(variable, unit, column)] the logger reads for this aircraft."""
        return [(s.var, s.unit, s.column) for s in self.signals.values()]

    def not_driven_columns(self):
        """Standard columns this aircraft doesn't drive (left blank / ignored)."""
        return {c for group in self.not_driven for c in NOT_DRIVEN_GROUPS[group]}

    def summary(self):
        """What the logger saves in the snapshot: which profile and where each column came from."""
        return {"id": self.id, "name": self.name, "version": self.version,
                "signals": {c: s.var for c, s in self.signals.items()},
                "not_driven": self.not_driven}

    # ---- what the parser reads --------------------------------------------

    def aliases(self):
        """{cockpit column: [legacy column names]} to read a log from before the profiles."""
        return {c: s.legacy for c, s in self.signals.items() if s.legacy}

    def blank_columns(self):
        """Columns to read as unknown in any log: cockpit columns this profile doesn't provide
        (an older log may have them with a meaningless 0) and the standard ones it doesn't drive."""
        return (set(COCKPIT_COLUMNS) - set(self.signals)) | self.not_driven_columns()

    def flap_label(self, lever, num_positions=None):
        """FLAPS_0 ... FLAPS_FULL for a flap lever value, or None."""
        if lever is None:
            return None
        detents = self.flap_detents
        if detents is None:
            if num_positions is None:
                return None
            detents = STANDARD_FLAP_DETENTS.get(int(num_positions))
            if detents is None:
                return None
        return detents.get(int(round(lever)))


def _normalise(text):
    return re.sub(r"\s+", " ", (text or "").lower())


_cache = {}


def load_profiles(directory=PROFILE_DIRECTORY):
    """{id: Profile} from the profile files (read once)."""
    key = str(directory)
    if key not in _cache:
        profiles = {}
        for path in sorted(Path(directory).glob("*.json")):
            with open(path, encoding="utf-8") as f:
                profile = Profile(json.load(f), path)
            profiles[profile.id] = profile
        if GENERIC_ID not in profiles:
            raise FileNotFoundError(f"no {GENERIC_ID}.json in {directory}")
        _cache[key] = profiles
    return _cache[key]


def match_profile(title=None, aircraft_cfg=None, profile_id=None):
    """The profile for an aircraft: by id if given and known (the one recorded in the
    snapshot), else the first whose aircraft.cfg path or title matches, else generic."""
    profiles = load_profiles()
    if profile_id and profile_id in profiles:
        return profiles[profile_id]
    cfg, name = _normalise(aircraft_cfg), _normalise(title)
    for profile in profiles.values():
        if profile.id == GENERIC_ID:
            continue
        if any(m in cfg for m in profile.match_cfg) or any(m in name for m in profile.match_title):
            return profile
    return profiles[GENERIC_ID]


def generic():
    return load_profiles()[GENERIC_ID]
