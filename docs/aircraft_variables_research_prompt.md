# Prompt: research cockpit-state variables for more aircraft

Paste everything below the line into ChatGPT (with web browsing on). Change the aircraft list as needed.
The results go into `docs/aircraft_variables.md` (same signal IDs and columns).

---

I am building a flight-data logger for **Microsoft Flight Simulator 2020** (MSFS 2020). It reads aircraft
state over **SimConnect** (it can read standard SimVars, L: variables / LVARs, and – for PMDG – the PMDG SDK
client-data broadcast). It only READS; it never writes variables or sends events.

Many add-on aircraft do not drive the standard SimVars (e.g. `AUTOPILOT MASTER` stays 0, `ENG FUEL FLOW PPH`
reads 0, `APU PCT RPM` is stuck at 100 %) and keep their real cockpit state in their own variables. I need,
for each aircraft below, the exact variables that hold the **current state** of each item in the signal list.

## Aircraft (MSFS 2020 versions; note it if a 2024 version uses different names)
1. FlyByWire A32NX (A320neo)
2. FlyByWire A380X
3. iniBuilds A320neo V2
4. iniBuilds A300 / A310 (A310 Airliner)
5. iniBuilds A380 – only if it exists for MSFS 2020; say so if it doesn't
6. Airbus A220 – find which MSFS 2020 add-on is the main one and name its developer
7. PMDG 737 (600/700/800/900) – via the PMDG SDK (`PMDG_NG3_SDK.h`, data broadcast)
8. PMDG 777 (200LR/300ER/F) – via the PMDG SDK (`PMDG_777X_SDK.h`, data broadcast)
9. Fenix A320 – only these gaps: LOC light, FD, ground spoilers armed (speedbrake lever ARM), autobrake
   LO/MED/MAX lights, GPWS/terrain warning, master warning / master caution, engine fire lights and fire test

## Signal list (use these IDs exactly)
| signal_id | meaning |
|---|---|
| `ap1_engaged` | Autopilot 1 (or CMD A) engaged |
| `ap2_engaged` | Autopilot 2 (or CMD B) engaged |
| `athr_engaged` | Autothrust / autothrottle engaged (and `athr_armed` if separate) |
| `fd_on` | Flight director on |
| `loc_mode` | LOC / VOR-LOC mode armed or captured (say which) |
| `appr_mode` | APPR / APP mode armed or active |
| `gs_captured` | Glideslope captured |
| `apu_master` | APU master switch position |
| `apu_available` | APU running / AVAIL |
| `apu_bleed` | APU bleed switch / valve |
| `eng_master_n` | Engine master / fuel cut-off lever per engine (n = 1..4) |
| `eng_running_n` | Engine running per engine |
| `eng_fire_n` | Engine fire warning light per engine (and `fire_test` if the test lights it) |
| `fuel_flow_n` | Engine fuel flow per engine (units) |
| `n1_n` | N1 per engine (if not the standard `TURB ENG N1`) |
| `parking_brake` | Parking brake set |
| `autobrake` | Autobrake setting (LO/MED/MAX/RTO… – give the value mapping) |
| `flap_lever` | Flap lever detent (give the value mapping) |
| `speedbrake_lever` | Speedbrake lever position |
| `spoilers_armed` | Ground spoilers armed |
| `reversers_n` | Thrust reverser deployed per engine |
| `master_warning` | Master warning light |
| `master_caution` | Master caution light |
| `gpws_warning` | GPWS / terrain warning active (PULL UP, TERRAIN, SINK RATE…) |
| `stall_warning` | Stall warning active |
| `overspeed_warning` | Overspeed warning active |
| `light_beacon`, `light_nav`, `light_strobe`, `light_landing`, `light_taxi` | Exterior light switches |
| `xpdr_mode` | Transponder / TCAS mode |

## What to report for each aircraft × signal
Give one table per aircraft with exactly these columns:

`aircraft | sim_version | signal_id | variable | kind | access | values | source_url | confidence | notes`

- **variable**: the exact name as written in the source, e.g. `L:A32NX_AUTOPILOT_1_ACTIVE`,
  `AUTOPILOT MASTER`, or the PMDG SDK struct field, e.g. `MCP_annunCMD_A`. Do not change the spelling or case.
- **kind**: `SimVar` | `LVAR` | `PMDG_SDK` | `B_var` | `H_event` | `K_event`.
- **access**: `read` (holds the current state – light or switch position) or `input-only` (a button press /
  event that resets itself, or a command). I need `read` variables; list an input only if no read variable
  exists, and mark it `input-only`.
- **values**: what the numbers mean (e.g. `0 = off, 1 = on`; `0 = RET, 1 = 1, 2 = 2, 3 = 3, 4 = FULL`).
- **source_url**: a link to where you found it.
- **confidence**: `official` (developer documentation, SDK header shipped with the aircraft) |
  `community` (MobiFlight HubHop presets, YourControls/FSUIPC configs, forum posts) | `unverified`.
- **notes**: anything that matters for reading it, e.g. "the annunciator light test turns it on",
  "fire test lights it", "only valid with the PMDG data broadcast enabled", "differs in MSFS 2024".

## Also report per aircraft
- Which **standard SimVars the aircraft is known NOT to drive** (e.g. `AUTOPILOT MASTER`, `ENG FUEL FLOW PPH`,
  `APU PCT RPM`, `SPOILERS ARMED`, `BRAKE PARKING POSITION`, `GPWS WARNING`) – with the source.
- For PMDG: how to enable the SDK data broadcast (file and setting) and the client-data area names/IDs.

## Rules
- **Do not guess or invent variable names.** If you can't find a source for an item, write `not found`.
- Prefer official sources: FlyByWire's documentation on GitHub (`flybywire/aircraft` repo docs, e.g. the
  A32NX/A380X SimVar lists), the PMDG SDK headers, iniBuilds forum LVAR lists. Use MobiFlight HubHop
  (hubhop.mobiflight.com) and community configs as `community`.
- Keep MSFS 2020 and MSFS 2024 apart; say which one each name is for.
- Finish with a short list of the items you could not find for each aircraft.
</content>
</invoke>
