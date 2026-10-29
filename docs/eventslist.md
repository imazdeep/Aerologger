List of Events to be Parsed from the Flight Logs (rule version 3.2)

Status: Detected = implemented in scripts/parse_events.py. Fenix: unsupported = the Fenix A320
doesn't report the needed state, so the event isn't emitted for it (see event_rules.md,
"Data sources by aircraft"). Unsupported = no SimConnect source on any aircraft.

SESSION_STARTED	Essential	Detected
AIRCRAFT_LOADED	Essential	Detected
AIRCRAFT_READY	Essential	Detected
REFUELING	Essential	Detected (instant or progressive, new in 3.2)
DEFUELING	Essential	Detected (new in 3.2)
PUSHBACK_STARTED	Essential	Detected
PUSHBACK_ENDED	Essential	Detected
TAXI_OUT_STARTED	Essential	Detected
TAKEOFF_ROLL_STARTED	Essential	Detected
TAXI_IN_STARTED	Essential	Detected
PARKED_AT_GATE	Essential	Detected
SESSION_ENDED	Essential	Detected
LIFTOFF	Essential	Detected
INITIAL_CLIMB	Essential	Detected
TOC	Essential	Detected
CRUISE	Essential	Detected (formerly CRUSING)
TOD	Essential	Detected
DESCENT	Essential	Detected
FINAL_APPROACH	Essential	Detected
UNSTABLE_APPROACH	Essential	Detected (stabilised-approach gates at 1,000 / 500 ft, new in 3.0)
TOUCHDOWN	Essential	Detected
GO_AROUND	Essential	Detected
FLIGHT_COMPLETED	Essential	Detected
GEAR_UP	Essential	Detected
GEAR_DOWN	Essential	Detected
FLAPS_0	Essential	Detected
FLAPS_1	Essential	Detected
FLAPS_2	Essential	Detected
FLAPS_3	Essential	Detected
FLAPS_FULL	Essential	Detected
SPOILERS_ARMED	Essential	Detected; Fenix: unsupported
SPOILERS_DISARMED	Essential	Detected; Fenix: unsupported
SPOILERS_DEPLOYED	Essential	Detected
SPOILERS_RETRACTED	Essential	Detected
ENGINE_1_START	Essential	Detected
ENGINE_2_START	Essential	Detected
ENGINE_3_START	Essential	Detected (only aircraft with 3+ engines)
ENGINE_4_START	Essential	Detected (only aircraft with 4 engines)
ENGINE_1_SHUTDOWN	Essential	Detected
ENGINE_2_SHUTDOWN	Essential	Detected
ENGINE_3_SHUTDOWN	Essential	Detected (only aircraft with 3+ engines)
ENGINE_4_SHUTDOWN	Essential	Detected (only aircraft with 4 engines)
APU_START	Essential	Detected (Fenix: fenix_apu_avail_light; verified 27 Oct 2026)
APU_SHUTDOWN	Essential	Detected (Fenix: fenix_apu_avail_light; verified 27 Oct 2026)
APU_BLEED_ON	Essential	Detected (Fenix: needs fenix_apu_bleed, recorded from now on)
APU_BLEED_OFF	Essential	Detected (Fenix: needs fenix_apu_bleed, recorded from now on)
AP1_ENGAGED	Essential	Detected
AP1_DISENGAGED	Essential	Detected
AP2_ENGAGED	Essential	Detected (Fenix only)
AP2_DISENGAGED	Essential	Detected (Fenix only)
AUTOTHRUST_ENGAGED	Essential	Detected (Fenix: needs athr_indicator, recorded from now on)
AUTOTHRUST_DISENGAGED	Essential	Detected (Fenix only; generic SimVar can't tell off from armed)
LOC_CAPTURED	Non Essential	Detected; Fenix: unsupported
GLIDESLOPE_CAPTURED	Non Essential	Detected; Fenix: unsupported
APPROACH_MODE_ACTIVE	Non Essential	Detected (Fenix: needs appr_indicator, recorded from now on)
PARKING_BRAKE_SET	Essential	Detected (Fenix: needs fenix_parking_brake, recorded from now on)
PARKING_BRAKE_RELEASED	Essential	Detected (Fenix: needs fenix_parking_brake, recorded from now on)
TAXI_OUT_ENDED	Essential	Detected
TAXI_IN_ENDED	Essential	Detected
REJECTED_TAKEOFF	Non Essential	Detected
REVERSERS_DEPLOYED	Essential	Detected
REVERSERS_STOWED	Essential	Detected
OVERSPEED_STARTED	Non Essential	Detected
OVERSPEED_ENDED	Non Essential	Detected
STALL_WARNING_STARTED	Non Essential	Detected
STALL_WARNING_ENDED	Non Essential	Detected
TCAS_TA	Non Essential	Unsupported (MSFS 2020 exposes no TCAS state)
TCAS_RA	Non Essential	Unsupported (MSFS 2020 exposes no TCAS state)
GPWS_WARNING	Non Essential	Detected (not yet validated on the Fenix)
HARD_LANDING	Essential	Detected (lower limits when overweight)
OVERWEIGHT_TAKEOFF	Essential	Detected (needs the SimBrief plan)
TAKEOFF_FUEL_BELOW_MINIMUM	Essential	Detected (needs the SimBrief plan)
OVERWEIGHT_LANDING	Essential	Detected (needs the SimBrief plan)
LANDING_BELOW_FINAL_RESERVE	Essential	Detected (needs the SimBrief plan)
DIVERSION	Essential	Detected (needs the SimBrief plan)
EXCESSIVE_BANK_STARTED	Non Essential	Detected
EXCESSIVE_BANK_ENDED	Non Essential	Detected
LANDING_GEAR_DAMAGED	Non Essential	Detected
ENGINE_1_FAILURE	Essential	Detected (in flight: fire, sim failure, fuel exhaustion or flameout)
ENGINE_2_FAILURE	Essential	Detected
ENGINE_3_FAILURE	Essential	Detected (only aircraft with 3+ engines)
ENGINE_4_FAILURE	Essential	Detected (only aircraft with 4 engines)
ENGINE_1_SHUTDOWN_IN_FLIGHT	Essential	Detected (crew shutdown, or cause undetermined without a master switch signal)
ENGINE_2_SHUTDOWN_IN_FLIGHT	Essential	Detected
ENGINE_3_SHUTDOWN_IN_FLIGHT	Essential	Detected (only aircraft with 3+ engines)
ENGINE_4_SHUTDOWN_IN_FLIGHT	Essential	Detected (only aircraft with 4 engines)
ENGINE_1_RELIGHT	Non Essential	Detected
ENGINE_2_RELIGHT	Non Essential	Detected
ENGINE_3_RELIGHT	Non Essential	Detected (only aircraft with 3+ engines)
ENGINE_4_RELIGHT	Non Essential	Detected (only aircraft with 4 engines)
SIM_PAUSED	Essential	Detected
SIM_RESUMED	Essential	Detected
SLEW_MODE_STARTED	Non Essential	Detected
SLEW_MODE_ENDED	Non Essential	Detected
SIM_CONNECTION_LOST	Essential	Detected (logs recorded from now on)
SIM_CONNECTION_RESTORED	Essential	Detected (logs recorded from now on)
SIM_RATE_CHANGED	Essential	Detected
