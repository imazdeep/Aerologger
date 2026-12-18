# Cockpit-state variables per aircraft

Where each piece of cockpit state comes from, per aircraft. Implemented as aircraft profiles (rule version 3.7):
`profiles/fenix_a320.json`, `profiles/inibuilds_a350.json`, `profiles/generic.json` - the logger reads only the
loaded aircraft's variables into the shared cockpit columns. Researched 18 Dec 2026 for
the aircraft flown: **Fenix A320, iniBuilds A350, generic / GA** (all MSFS 2020). More aircraft: research with
`docs/aircraft_variables_research_prompt.md` and add them here in the same form.

**Confidence**
- `in-sim` – seen working in a recorded flight (date)
- `official` – MSFS SDK documentation or the aircraft developer's documentation
- `community` – MobiFlight HubHop presets, YourControls configs, forum posts: must be confirmed in a flight
- `not driven` – seen in a recorded flight to stay fixed or read nonsense

The logger only reads (`SimConnect_AddToDataDefinition`); reading a variable never presses anything. Use
`read` variables (a light or a switch position); `input-only` ones are momentary button presses.

## Fenix A320 (MSFS 2020)

Fenix naming: `L:S_…` switch position, `L:I_…` indicator light, `L:A_…` analog value.

| signal_id | variable | access | values | confidence | notes |
|---|---|---|---|---|---|
| `ap1_engaged` | `L:I_FCU_AP1` | read | 0/1 | in-sim 27 Oct | `AUTOPILOT MASTER` not driven |
| `ap2_engaged` | `L:I_FCU_AP2` | read | 0/1 | in-sim 27 Oct | |
| `athr_engaged` | `L:I_FCU_ATHR` | read | 0/1 | in-sim 27 Oct | |
| `appr_mode` | `L:I_FCU_APPR` | read | 0/1 | in-sim 27 Oct | |
| `loc_mode` | `L:I_FCU_LOC` | read | 0/1 | community | commented out in a YourControls config |
| `fd_on` | not found | | | | |
| `apu_master` | `L:S_OH_ELEC_APU_MASTER` | read | 0/1 | in-sim 27 Oct | |
| `apu_available` | `L:I_OH_ELEC_APU_START_U` | read | 0/1 | in-sim 28 Oct | AVAIL; `_L` is the ON light. `APU PCT RPM` not driven |
| `apu_bleed` | `L:S_OH_PNEUMATIC_APU_BLEED` | read | 0/1 | in-sim 27 Oct | `BLEED AIR APU` reads 1 all the time |
| `eng_master_n` | `L:S_ENG_MASTER_1`, `_2` | read | 0/1 | in-sim 29 Oct | `GENERAL ENG FUEL VALVE` also works |
| `eng_running_n` | `ENG COMBUSTION:n` | read | 0/1 | in-sim | |
| `eng_fire_n` | `L:I_ENG_FIRE_1`, `_2` | read | 0/1 | unverified | no fire yet |
| `fuel_flow_n` | `ENG FUEL FLOW PPH:n` | read | pph | in-sim | ~20 % low in flight; ~256 kg/h with the engine off |
| `parking_brake` | `L:S_MIP_PARKING_BRAKE` | read | 0/1 | in-sim 27 Oct | `BRAKE PARKING POSITION` not driven |
| `flap_lever` | `L:S_FC_FLAPS` | read | 0 = 0 … 4 = FULL | in-sim | |
| `spoilers_armed` | not found | | | | `SPOILERS ARMED` not driven |
| `autobrake` | not found | | | | |
| `reversers_n` | `TURB ENG REVERSE NOZZLE PERCENT:n` | read | % | in-sim | |
| `master_warning` / `master_caution` | not found | | | | |
| `gpws_warning` | not found | | | | `GPWS WARNING` 0 on every flight - untested |
| `light_beacon` / `light_nav` / `light_taxi` | `LIGHT BEACON` / `LIGHT NAV` / `LIGHT TAXI` | read | 0/1 | in-sim | |

## iniBuilds A350 (MSFS 2020)

From the 30 Nov flight (BAW0085) and the MobiFlight HubHop A350 (2020) presets. The `L:INI_…` names are
`community` until a flight confirms them. MSFS 2024 version: some names differ (it uses `B:AIRLINER_…`).

| signal_id | variable | access | values | confidence | notes |
|---|---|---|---|---|---|
| `ap1_engaged` | `L:INI_ap1_on` | read | 0/1 | community | `AUTOPILOT MASTER` not driven (0 all flight) |
| `ap2_engaged` | `L:INI_ap2_on` | read | 0/1 | community | |
| `athr_engaged` | `L:INI_ATHR_LIGHT` | read | 0/1 | community | `AUTOTHROTTLE ACTIVE` not driven |
| `appr_mode` | `L:INI_MCU_LAND_LIGHT` | read | 0/1 | community | FCU APPR light; button is `L:AP7_BUTTON` (input-only) |
| `loc_mode` | `L:INI_MCU_LOC_LIGHT` | read | 0/1 | community | button `L:AP6_BUTTON` (input-only) |
| `fd_on` | `L:INI_FD_ON` | read | 0/1 | community | |
| — autoland | `L:INI_AUTOLAND_LIGHT` | read | 0/1 | community | |
| `apu_master` | `L:INI_APU_MASTER_SWITCH` | read | 0/1 | community | |
| `apu_available` | `L:INI_APU_AVAILABLE` | read | 0/1 | community | `APU PCT RPM` not driven (100 % all flight) |
| `apu_bleed` | `L:INI_AIR_BLEED_APU` | read | 0/1 | community | `BLEED AIR APU` not driven (switches by itself) |
| `eng_master_n` | `GENERAL ENG FUEL VALVE:n` | read | 0/1 | in-sim 30 Nov | cut-off levers `L:INI_MIXTURE_RATIO1/2_HANDLE` are input-only |
| `eng_running_n` | `ENG COMBUSTION:n` | read | 0/1 | in-sim 30 Nov | |
| `eng_fire_n` | `L:INI_ENG_1_FIRE`, `L:INI_ENG_2_FIRE` | read | 0/1 | community | also lit by the fire test `L:INI_FIRE_TEST` |
| `fuel_flow_n` | not found | | | | `ENG FUEL FLOW PPH` not driven (0). Untested: `TURB ENG FUEL FLOW PPH`, `ENG FUEL FLOW GPH`. Fallback: fuel on board |
| `parking_brake` | `BRAKE PARKING POSITION` | read | 0/1 | in-sim 30 Nov | |
| `autobrake` | `L:INI_AUTOBRAKE_ARMED` | read | 0/1 | community | selector `L:INI_RWY_COND_BRK_ACTION_MODE_SELECTOR` input-only |
| `flap_lever` | `FLAPS HANDLE INDEX` | read | 0-4 (`FLAPS NUM HANDLE POSITIONS` = 4) | in-sim 30 Nov | |
| `spoilers_armed` | not found | | | | `SPOILERS ARMED` 0 all flight - unknown whether armed |
| `reversers_n` | `TURB ENG REVERSE NOZZLE PERCENT:n` | read | % | in-sim 30 Nov | |
| `master_warning` | `L:INI_MASTER_WARNING_CAPT_TOP` (`_BOTTOM`, `_FO_…`) | read | 0/1 | community | |
| `master_caution` | `L:INI_MASTER_CAUTION_CAPT_TOP` (`_BOTTOM`, `_FO_…`) | read | 0/1 | community | |
| `gpws_warning` | not found | | | | `GPWS WARNING` not driven (reads 2). `L:INI_GPWS_GS_STATE` is the G/S-mode button, not a warning |
| `light_taxi` | `LIGHT TAXI` | read | 0/1 | in-sim 30 Nov | |
| `light_beacon` / `light_nav` | `LIGHT BEACON` / `LIGHT NAV` | read | 0/1 | unknown | 1 all of the 30 Nov recording (probably real). Switch positions also in `L:INI_LIGHTS_BEACON`, `L:INI_LIGHTS_NAV` (listed as inputs) |
| `xpdr_mode` | `L:INI_tcas_mode_pedestal` | read | 0 STBY, 2 TA/RA, 3 TA ONLY | community | |

## Generic and GA aircraft (MSFS 2020 SDK)

Standard SimVars, from the MSFS 2020 SDK documentation. Default (Asobo) aircraft drive most of them; add-ons
may not. GA aircraft have no N1, no APU and no autobrake; what they have instead is below.

| signal_id | variable | values / units | notes |
|---|---|---|---|
| engine type | `ENGINE TYPE` | 0 piston, 1 jet, 2 none, 3 helo turbine, 5 turboprop | already in the snapshot |
| `ap1_engaged` | `AUTOPILOT MASTER` | bool | modes: `AUTOPILOT HEADING LOCK`, `AUTOPILOT ALTITUDE LOCK`, `AUTOPILOT NAV1 LOCK` |
| `athr_engaged` | `AUTOTHROTTLE ACTIVE` (`AUTOPILOT THROTTLE ARM` = armed) | bool | |
| `fd_on` | `AUTOPILOT FLIGHT DIRECTOR ACTIVE` | bool | |
| `loc_mode` / `appr_mode` | `AUTOPILOT APPROACH HOLD`, `AUTOPILOT APPROACH ARM`, `AUTOPILOT APPROACH CAPTURED` | bool | |
| `gs_captured` | `AUTOPILOT GLIDESLOPE HOLD` / `AUTOPILOT GLIDESLOPE ACTIVE` | bool | |
| `apu_available` / `apu_bleed` | `APU PCT RPM` / `BLEED AIR APU` | percent / bool | airliners only |
| `eng_running_n` | `ENG COMBUSTION:n` | bool | all engine types |
| power (jet) | `TURB ENG N1:n` | percent | |
| power (piston) | `GENERAL ENG RPM:n`, `GENERAL ENG PCT MAX RPM:n`, `PROP RPM:n`, `GENERAL ENG THROTTLE LEVER POSITION:n`, `ENG MANIFOLD PRESSURE:n` (inHg) | | **no N1**: the takeoff roll and rejected takeoff need throttle / RPM instead |
| power (turboprop) | `ENG TORQUE:n` (ft-lb), `TURB ENG MAX TORQUE PERCENT:n`, `TURB ENG ITT:n` (Rankine) | | N1 = gas generator; torque is the power setting |
| `eng_master_n` | `GENERAL ENG FUEL VALVE:n`; piston: `GENERAL ENG MIXTURE LEVER POSITION:n` (idle cut-off = 0) | bool / percent | pistons are shut down with the mixture |
| magnetos | `RECIP ENG LEFT MAGNETO:n`, `RECIP ENG RIGHT MAGNETO:n`, `MASTER IGNITION SWITCH` | bool | piston only |
| `fuel_flow_n` | `ENG FUEL FLOW PPH:n` (any), `RECIP ENG FUEL FLOW:n` (piston), `TURB ENG FUEL FLOW PPH:n` (turbine) | pph | |
| `eng_fire_n` | `ENG ON FIRE:n`, `GENERAL ENG FIRE DETECTED:n` | bool | failure: `ENG FAILED:n` |
| `parking_brake` | `BRAKE PARKING POSITION` | bool | |
| `autobrake` | `AUTO BRAKE SWITCH CB` (number), `AUTOBRAKES ACTIVE`, `REJECTED TAKEOFF BRAKES ACTIVE` | | |
| `flap_lever` | `FLAPS HANDLE INDEX` + `FLAPS NUM HANDLE POSITIONS` | number | |
| `spoilers_armed` / `speedbrake_lever` | `SPOILERS ARMED` / `SPOILERS HANDLE POSITION` | bool / percent | |
| `stall_warning` / `overspeed_warning` | `STALL WARNING` / `OVERSPEED WARNING` | bool | |
| `gpws_warning` | `GPWS WARNING` | bool | **SDK: "True if GPWS installed"** - not the warning state. `GPWS SYSTEM ACTIVE` = system on. See below |
| other warnings | `WARNING LOW HEIGHT`, `WARNING FUEL`, `WARNING OIL PRESSURE`, `WARNING VOLTAGE`, `GEAR WARNING:n` | bool / enum | |
| lights | `LIGHT BEACON`, `LIGHT NAV`, `LIGHT STROBE`, `LIGHT LANDING`, `LIGHT TAXI` | bool | |

## Findings that affect the code

1. **`GPWS WARNING` means "GPWS installed"** (SDK), not "warning now". Reading 1 for the whole recording makes
   no event (the first reading is the baseline - tested), but a change during the recording, e.g. 0 → 1 when
   the aircraft is powered up, would be reported as a warning. `GPWS_WARNING` should come from a profile's
   real warning variable (none found for the three aircraft so far).
2. **GA has no N1.** The takeoff roll (`TAKEOFF_ROLL_STARTED`, `REJECTED_TAKEOFF`, TOGA in the logger's
   phases) is detected from N1 ≥ 70 %. Piston aircraft need throttle lever position or RPM instead; turboprops
   torque.
3. **A350 autopilot, A/THR, APPR, APU and APU bleed** come only from its own `L:INI_…` variables (community
   names, to confirm in one flight). Fuel flow: none found - try the other fuel-flow SimVars, else the fuel on
   board.
4. **Fenix gaps**: LOC, FD, spoilers armed, autobrake, master warning/caution and GPWS have no known variable
   yet - part of the research prompt.

## Sources
- MSFS 2020 SDK SimVars: [engine](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Engine_Variables.htm),
  [autopilot](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_AutopilotAssistant_Variables.htm),
  [brakes/gear](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Brake_Landing_Gear_Variables.htm),
  [system](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_System_Variables.htm),
  [fuel](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Fuel_Variables.htm),
  [controls](https://docs.flightsimulator.com/html/Programming_Tools/SimVars/Aircraft_SimVars/Aircraft_Control_Variables.htm)
- iniBuilds A350 (2020): [MobiFlight HubHop](https://hubhop.mobiflight.com/aircraft/msfs/inibuilds/a350-2020/),
  [autopilot outputs](https://hubhop.mobiflight.com/aircraft/msfs/inibuilds/a350-2020/autopilot/),
  [2024 version](https://hubhop.mobiflight.com/aircraft/msfs/inibuilds/a350-2024/)
- Fenix A320: own flights 27-29 Oct and 9/18 Dec 2026;
  [YourControls config](https://github.com/D1ngtalk/Yourcontrols-config-for-Fenixsim-A320/blob/main/Fenix%20Simulations%20-%20Airbus%20A320.yaml)
</content>
