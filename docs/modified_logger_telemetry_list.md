Sort the telemetry according the relevance and group them together according to the Category

Telemetry
latitude_deg
longitude_deg
ias_kt
tas_kt
ground_speed_kt
indicated_altitude_ft
radio_altitude_ft
heading_magnetic_deg
vertical_speed_fpm
aircraft_gross_weight_kg
fuel_total_kg
aoa_deg
bank_deg
pitch_deg
mach
pressure_altitude_ft
heading_true_deg
elevator_trim_deg
acceleration_vertical_mps2
engine_1_fuel_flow_kg_h
engine_1_n1_pct
engine_1_n2_pct
engine_2_fuel_flow_kg_h
engine_2_n1_pct
engine_2_n2_pct
engine_1_egt_c
engine_1_oil_pressure_psi
engine_1_oil_temp_c
engine_2_egt_c
engine_2_oil_pressure_psi
engine_2_oil_temp_c
engine_3_fuel_flow_kg_h
engine_3_n1_pct
engine_3_n2_pct
engine_4_fuel_flow_kg_h
engine_4_n1_pct
engine_4_n2_pct
engine_3_egt_c
engine_3_oil_pressure_psi
engine_3_oil_temp_c
engine_4_egt_c
engine_4_oil_pressure_psi
engine_4_oil_temp_c
ambient_pressure_hpa
pressure_setting_hpa
static_air_temp_c
total_air_temp_c
wind_direction_true_deg
wind_speed_kt
on_ground_state
sim_rate
slew_active
trailing_edge_flaps_left_percent
trailing_edge_flaps_right_percent
spoilers_left_position
spoilers_right_position
body_rotation_velocity_rad_s_x
body_rotation_velocity_rad_s_y
body_rotation_velocity_rad_s_z
fuel_tank_center_quantity
fuel_left_quantity
fuel_right_quantity
new_fuel_system
fuel_weight_per_gallon
fuelsystem_tank_weight_index_1
fuelsystem_tank_weight_index_2
fuelsystem_tank_weight_index_3
fuelsystem_tank_weight_index_4
fuelsystem_tank_weight_index_5
apu_pct_rpm
light_nav
brake_parking_position
light_beacon
eng_combustion_1
eng_combustion_2
eng_combustion_3
eng_combustion_4
gear_damage_by_speed
velocity_body_z
pushback_attached
light_taxi
on_any_runway
gear_is_on_ground_0
gear_is_on_ground_1
gear_is_on_ground_2
autopilot_glideslope_active
center_wheel_rpm
left_wheel_rpm
right_wheel_rpm
gear_position_0
gear_position_1
gear_position_2
plane_touchdown_normal_velocity
turb_eng_reverse_nozzle_percent_1
turb_eng_reverse_nozzle_percent_2
turb_eng_reverse_nozzle_percent_3
turb_eng_reverse_nozzle_percent_4
bleed_air_apu
gear_handle_position
flaps_handle_index_index
spoilers_armed
autothrottle_active
rejected_takeoff_brakes_active
overspeed_warning
stall_warning
plane_altitude
plane_touchdown_pitch_degrees
plane_touchdown_bank_degrees
plane_touchdown_latitude
plane_touchdown_longitude
flaps_num_handle_positions
absolute_time
zulu_time
zulu_day_of_month
zulu_month_of_year
zulu_year
pause_ex1
recv_quit
recv_exception
captured_at_utc
ap1_indicator
ap2_indicator
flap_lever_detent
GPS APPROACH APPROACH TYPE
GPS APPROACH APPROACH ID
GPS APPROACH APPROACH TYPE
GPS APPROACH MODE
FLAP DAMAGE BY SPEED
left_brake_position
right_brake_position

Added for event detection (docs/event_rules.md, rule version 2.0)
autopilot_master                  AUTOPILOT MASTER (AP1 on non-Fenix aircraft)
autopilot_approach_active         AUTOPILOT APPROACH ACTIVE
autopilot_approach_captured       AUTOPILOT APPROACH CAPTURED (localizer capture)
gpws_warning                      GPWS WARNING
athr_indicator                    L:I_FCU_ATHR (Fenix A/THR light)
appr_indicator                    L:I_FCU_APPR (Fenix APPR light)
fenix_parking_brake               L:S_MIP_PARKING_BRAKE (Fenix parking brake)
fenix_apu_master                  L:S_OH_ELEC_APU_MASTER (Fenix APU master switch)
fenix_apu_avail_light             L:I_OH_ELEC_APU_START_U (Fenix APU START "AVAIL" light)
fenix_apu_on_light                L:I_OH_ELEC_APU_START_L (Fenix APU START "ON" light)
fenix_apu_bleed                   L:S_OH_PNEUMATIC_APU_BLEED (Fenix APU bleed switch)

Added 29 Oct 2026 - engine shutdown vs failure in flight (docs/event_rules.md, rule version 3.3)
eng_fuel_valve_1..4               GENERAL ENG FUEL VALVE:n (fuel to the engine open)
eng_on_fire_1..4                  ENG ON FIRE:n
eng_failed_1..4                   ENG FAILED:n (sim failure)
fenix_eng_master_1..2             L:S_ENG_MASTER_n (Fenix engine master switch; to be confirmed)
fenix_eng_fire_light_1..2         L:I_ENG_FIRE_n (Fenix FIRE light on the master panel; to be confirmed)
Fuel valves, fire flags and the Fenix master switches also trigger an immediate sample.

Fenix parking brake, APU master/AVAIL/bleed, A/THR and APPR were verified on the 27 Oct 2026 flight.
Logs before 28 Oct 2026 had the two APU START lights swapped, as fenix_apu_start_on (= AVAIL)
and fenix_apu_avail (= ON). The snapshot also reads the Fenix parking brake and APU state.
gear_position_0..2 are now read as 0..1 extension (1 = down) instead of an enum.

Changed 18 Dec 2026 - aircraft profiles (rule version 3.7). These columns are gone from new logs:
ap1_indicator, ap2_indicator, athr_indicator, appr_indicator, autopilot_master, autothrottle_active,
autopilot_approach_active, autopilot_approach_captured, autopilot_glideslope_active, flaps_handle_index_index,
flap_lever_detent, spoilers_armed (now a cockpit column), bleed_air_apu, fenix_apu_master, fenix_apu_avail_light,
fenix_apu_on_light, fenix_apu_bleed, fenix_eng_master_1..2, fenix_eng_fire_light_1..2, brake_parking_position,
fenix_parking_brake, gpws_warning (GPWS WARNING = "GPWS installed" per the SDK - no longer read).
In their place every log has the same cockpit columns, filled from the loaded aircraft's profile
(profiles/*.json; blank = this aircraft doesn't provide it):
ap1_engaged ap2_engaged athr_engaged fd_on loc_mode loc_captured appr_mode gs_captured apu_master apu_start
apu_available apu_bleed eng_master_1..4 eng_fire_1..4 fire_test parking_brake flap_lever spoilers_armed
autobrake_armed master_warning master_caution gpws_warning
A profile can also mark standard SimVars its aircraft doesn't drive (A350: engine fuel flow, APU PCT RPM) - they
are not read and stay blank. The parser reads older logs through each profile's legacy column names.

Removed 18 Dec 2026 - number_of_engines (NUMBER OF ENGINES) is no longer read on every row: it
never changes during a flight, so it is read once into the snapshot (aircraft.number_of_engines).
Older logs still have the column; the processors use it when it's there, else the snapshot.

Recorder lifecycle (saved in flight_log_<start>.snapshot.json, not the CSV)
flight_uuid, recorder_started_at_utc, ended_at_utc, end_reason, finalized,
connection_events (lost_at_utc, reason, restored_at_utc)



only fetch this telemetry during the live logging session 