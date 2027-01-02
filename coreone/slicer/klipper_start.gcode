{
global retract_toolchange = 8;
global tool_init = (0,0,0,0,0,0,0,0);
global used_tools = 0 ;
global low_temp_types = "PLA|PVA|BVOH|FLEX|TPU|TPE|PVB";
}

; number of used tools
{if is_extruder_used[0]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[1]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[2]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[3]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[4]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[5]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[6]}{used_tools = used_tools + 1}{endif}
{if is_extruder_used[7]}{used_tools = used_tools + 1}{endif}

{local probe_temp = "" + ((filament_notes[initial_tool]=~/.*MBL160.*/) ? 160 : (filament_notes[initial_tool]=~/.*HT_MBL10.*/) ? (first_layer_temperature[initial_tool] - 10) : (filament_type[initial_tool] == "PC" or filament_type[initial_tool] == "PA") ? (first_layer_temperature[initial_tool] - 55) : (filament_type[initial_tool] == "FLEX") ? 170 : (filament_type[initial_tool]=~/.*PET.*/) ? 170 : 170) + "";}

; The part of the bed that the first layer is on, for the mesh (the
; bed_mesh section of the printer configuration has the whole of it).
; 30 mm each way at least, also for a part at the right or at the back
{local mesh_x0 = max(10, min(240 - 30, first_layer_print_min[0] - 10))}
{local mesh_y0 = max(10, min(195 - 30, first_layer_print_min[1] - 10))}
{local mesh_x1 = min(240, max(mesh_x0 + 30, first_layer_print_max[0] + 10))}
{local mesh_y1 = min(195, max(mesh_y0 + 30, first_layer_print_max[1] + 10))}
{local mesh_nx = min(7, max(4, int((mesh_x1 - mesh_x0) / 35) + 2))}
{local mesh_ny = min(7, max(4, int((mesh_y1 - mesh_y0) / 35) + 2))}

; Klipper on a Core One with INDX (coreone-indx-klipper).  This is the
; start g-code of Prusa's profile for the printer with what Prusa's
; firmware alone understands taken out or said in Klipper's words; see
; coreone/slicer/README.md.

; The nozzle that each tool of the print was sliced for: its diameter,
; whether the filament is abrasive, whether it is a high flow one (as in
; Prusa's profile).  The section indx_nozzles of the printer
; configuration holds them against the nozzles that the tools have,
; before anything is heated; without that section the lines do nothing.
{if (is_extruder_used[0])}M862.1 T0 P{nozzle_diameter[0]} A{(filament_abrasive[0] ? 1 : 0)} F{(nozzle_high_flow[0] ? 1 : 0)}{endif}
{if (is_extruder_used[1])}M862.1 T1 P{nozzle_diameter[1]} A{(filament_abrasive[1] ? 1 : 0)} F{(nozzle_high_flow[1] ? 1 : 0)}{endif}
{if (is_extruder_used[2])}M862.1 T2 P{nozzle_diameter[2]} A{(filament_abrasive[2] ? 1 : 0)} F{(nozzle_high_flow[2] ? 1 : 0)}{endif}
{if (is_extruder_used[3])}M862.1 T3 P{nozzle_diameter[3]} A{(filament_abrasive[3] ? 1 : 0)} F{(nozzle_high_flow[3] ? 1 : 0)}{endif}
{if (is_extruder_used[4])}M862.1 T4 P{nozzle_diameter[4]} A{(filament_abrasive[4] ? 1 : 0)} F{(nozzle_high_flow[4] ? 1 : 0)}{endif}
{if (is_extruder_used[5])}M862.1 T5 P{nozzle_diameter[5]} A{(filament_abrasive[5] ? 1 : 0)} F{(nozzle_high_flow[5] ? 1 : 0)}{endif}
{if (is_extruder_used[6])}M862.1 T6 P{nozzle_diameter[6]} A{(filament_abrasive[6] ? 1 : 0)} F{(nozzle_high_flow[6] ? 1 : 0)}{endif}
{if (is_extruder_used[7])}M862.1 T7 P{nozzle_diameter[7]} A{(filament_abrasive[7] ? 1 : 0)} F{(nozzle_high_flow[7] ? 1 : 0)}{endif}

; The filaments of the print
{local used_types = ""}
{if is_extruder_used[0]}{used_types = used_types + filament_type[0] + ","}{endif}
{if is_extruder_used[1]}{used_types = used_types + filament_type[1] + ","}{endif}
{if is_extruder_used[2]}{used_types = used_types + filament_type[2] + ","}{endif}
{if is_extruder_used[3]}{used_types = used_types + filament_type[3] + ","}{endif}
{if is_extruder_used[4]}{used_types = used_types + filament_type[4] + ","}{endif}
{if is_extruder_used[5]}{used_types = used_types + filament_type[5] + ","}{endif}
{if is_extruder_used[6]}{used_types = used_types + filament_type[6] + ","}{endif}
{if is_extruder_used[7]}{used_types = used_types + filament_type[7] + ","}{endif}

; Whether the build sheet that was selected (SET_SHEET) is one for these
; filaments, going by Prusa's material guide: for the one that begins the
; print, or the print ends here, before anything is heated or moved; for
; the others it is only said, as they may not touch the sheet.  Then the
; Z offset that was saved for that sheet is set.  The section sheets of
; the printer configuration does both; without it the line does nothing.
SHEET_CHECK FIRST="{filament_type[initial_tool]}" MATERIALS="{used_types}"

; The filament that each tool of the print was sliced for.  The section
; filaments of the printer configuration holds it against what the tool
; that prints for it has, and a file for another one ends here, before
; anything is heated or moved; without that section the lines do nothing.
{if (is_extruder_used[0])}FILAMENT_CHECK TOOL=0 MATERIAL="{filament_type[0]}"{endif}
{if (is_extruder_used[1])}FILAMENT_CHECK TOOL=1 MATERIAL="{filament_type[1]}"{endif}
{if (is_extruder_used[2])}FILAMENT_CHECK TOOL=2 MATERIAL="{filament_type[2]}"{endif}
{if (is_extruder_used[3])}FILAMENT_CHECK TOOL=3 MATERIAL="{filament_type[3]}"{endif}
{if (is_extruder_used[4])}FILAMENT_CHECK TOOL=4 MATERIAL="{filament_type[4]}"{endif}
{if (is_extruder_used[5])}FILAMENT_CHECK TOOL=5 MATERIAL="{filament_type[5]}"{endif}
{if (is_extruder_used[6])}FILAMENT_CHECK TOOL=6 MATERIAL="{filament_type[6]}"{endif}
{if (is_extruder_used[7])}FILAMENT_CHECK TOOL=7 MATERIAL="{filament_type[7]}"{endif}

; How many layers the print has, for the print status of Klipper (what
; Mainsail shows, and what its "pause at layer" goes by).  The first
; layer is told at the end of this g-code, the others by the g-code of a
; layer change.
SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]

G90 ; use absolute coordinates
M83 ; extruder relative mode
; The limit of the acceleration: what the machine limits of the profile
; say (a print before this one may have left it lower), and never more
; than the max_accel of the printer configuration
M201 X{machine_max_acceleration_x[0]} Y{machine_max_acceleration_y[0]}
M220 S100 ; set speed to 100%

M140 S{first_layer_bed_temperature[initial_tool]} ; set bed temp

; Home XY
G28 X Y

; The vent of the chamber: open for filaments that want a cool chamber,
; closed for a print with one that wants a warm one.  The section
; indx_chamber_vent of the printer configuration moves it, where it is
; not there yet; without that section the line does nothing.
CHAMBER_VENT PRINT="{used_types}"

; Pick tool for Z homing
{if is_extruder_used[0]}T0 S1 L2 D0
{elsif is_extruder_used[1]}T1 S1 L2 D0
{elsif is_extruder_used[2]}T2 S1 L2 D0
{elsif is_extruder_used[3]}T3 S1 L2 D0
{elsif is_extruder_used[4]}T4 S1 L2 D0
{elsif is_extruder_used[5]}T5 S1 L2 D0
{elsif is_extruder_used[6]}T6 S1 L2 D0
{elsif is_extruder_used[7]}T7 S1 L2 D0
{endif}

M104 S120

; Home Z
G28 Z

G0 Z40 F10000
M190 S{first_layer_bed_temperature[initial_tool]} ; wait for bed temp
G1 F10000

; (Prusa's profile measures the tool offsets here, G427, for every
; print.  Here the offsets are the ones of the printer configuration:
; measure them with INDX_TOOL_OFFSET_CALIBRATE and SAVE_CONFIG.)

; Ask for the pressure advance of every tool of the print to be measured
; with the load cell, at the temperature of its filament and the flow of
; an outer perimeter (as Prusa's profile does).  The section
; indx_pressure_advance of the printer configuration makes the
; measurement when the tool is in the cleaner for the first time, and
; M573 R after the M572 of a filament puts the result to use.  Without
; that section the lines do nothing.
{local perimeter_flow_rate = 1.0 * (external_perimeter_speed > 0 ? external_perimeter_speed : (perimeter_speed > 0 ? perimeter_speed : 100)) * (layer_height * (external_perimeter_extrusion_width - layer_height) + 3.14159 * (layer_height/2) * (layer_height/2))}
{if (is_extruder_used[0] and filament_type[0] != "FLEX")}M574 S0 V35 T{temperature[0]} F{ (filament_max_volumetric_speed[0] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[0]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[0] * filament_diameter[0]) }{endif}
{if (is_extruder_used[1] and filament_type[1] != "FLEX")}M574 S1 V35 T{temperature[1]} F{ (filament_max_volumetric_speed[1] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[1]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[1] * filament_diameter[1]) }{endif}
{if (is_extruder_used[2] and filament_type[2] != "FLEX")}M574 S2 V35 T{temperature[2]} F{ (filament_max_volumetric_speed[2] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[2]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[2] * filament_diameter[2]) }{endif}
{if (is_extruder_used[3] and filament_type[3] != "FLEX")}M574 S3 V35 T{temperature[3]} F{ (filament_max_volumetric_speed[3] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[3]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[3] * filament_diameter[3]) }{endif}
{if (is_extruder_used[4] and filament_type[4] != "FLEX")}M574 S4 V35 T{temperature[4]} F{ (filament_max_volumetric_speed[4] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[4]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[4] * filament_diameter[4]) }{endif}
{if (is_extruder_used[5] and filament_type[5] != "FLEX")}M574 S5 V35 T{temperature[5]} F{ (filament_max_volumetric_speed[5] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[5]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[5] * filament_diameter[5]) }{endif}
{if (is_extruder_used[6] and filament_type[6] != "FLEX")}M574 S6 V35 T{temperature[6]} F{ (filament_max_volumetric_speed[6] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[6]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[6] * filament_diameter[6]) }{endif}
{if (is_extruder_used[7] and filament_type[7] != "FLEX")}M574 S7 V35 T{temperature[7]} F{ (filament_max_volumetric_speed[7] > 0 ? min(perimeter_flow_rate, filament_max_volumetric_speed[7]) : perimeter_flow_rate ) / (3.14159 / 4 * filament_diameter[7] * filament_diameter[7]) }{endif}

T{initial_tool} S1 L0 D0

{if first_layer_bed_temperature[initial_tool] <= 60}M106 S70{endif}
G0 Z40 F10000
M104 S{if is_nil(idle_temperature[initial_tool])}100{else}{idle_temperature[initial_tool]}{endif}
M190 S{first_layer_bed_temperature[initial_tool]} ; wait for bed temp
M107

; The nozzle that probes the bed is cleaned first, as Prusa's start does
; in G427: purged in the waste bin, wiped on the brush while what is on
; it is soft, and cooled to the temperature that its filament is probed
; at (not Prusa's probe_temp above: 150 for PLA, where that has 170).
; A nozzle that is not cleaned leaves a dot of its filament at every
; point of the mesh.
INDX_CLEAN_NOZZLE FOR_PROBING=1

;
; MBL
;
INDX_RETRACT_FOR_PROBING ; a nozzle that is full is emptied, and oozes nothing on the bed
SET_STEPPER_ENABLE STEPPER=extruder ENABLE=0 ; turn off E motor
BED_MESH_CALIBRATE MESH_MIN={mesh_x0},{mesh_y0} MESH_MAX={mesh_x1},{mesh_y1} PROBE_COUNT={mesh_nx},{mesh_ny}

G0 Z1 ; add Z clearance

G92 E0 ; reset extruder position

;-------Clean and prime initial tool------
{
local speed_tc = min(travel_speed, 350.0) * 60;
local deretract_length = 1.6;
local target_temp = first_layer_temperature[initial_tool];
local eject_temp = max(160,target_temp - 60);
local filament_area = 3.14 * filament_diameter[initial_tool] * filament_diameter[initial_tool] / 4.0;
local purge_mm = 12 / filament_area;
local purge_speed_fast = 60.0 * min(6,max(1.5,0.6*filament_max_volumetric_speed[initial_tool]/filament_area));
local purge_speed_slow = 60.0 * min(3,max(1.5,0.3*filament_max_volumetric_speed[initial_tool]/filament_area));
local tc_deretract_speed = 60.0 * min(20,max(5,deretract_speed[initial_tool]));
}

{if filament_flush_speed[initial_tool] > 0}
  {purge_speed_fast = 60.0 * min(10,max(1,filament_flush_speed[initial_tool]))}
  {purge_speed_slow = 60.0 * min(10,max(1,filament_flush_speed[initial_tool] / 2))}
{endif}

{if filament_type[initial_tool]=="FLEX"}
  {tc_deretract_speed = 60*10}
{endif}

M83

G1 F{speed_tc}

M204 S7000

M104 S{eject_temp+15}

G12 S90 ; enter cleaner

M109 C{eject_temp} ; Skip residency

M104 S{target_temp + 5}

G12 S30 ; eject poop

M106 S{255 / 100 * max_fan_speed[initial_tool]}

M906 P1 ; Set extruder current

M109 C{target_temp}

M104 S{target_temp}

G1 E{deretract_length} F{tc_deretract_speed}

G91 ; use relative coordinates
M83 ; extruder relative mode
M572 S0.0 ; Disable PressureAdvance

;FLUSH_START
G1 X-0.2 E{0.15 * purge_mm} F{0.20 / (0.15 * purge_mm) * purge_speed_slow}
G1 X0.40 E{0.30 * purge_mm} F{0.40 / (0.30 * purge_mm) * purge_speed_slow}
G1 Y-0.5 E{0.10 * purge_mm} F{0.50 / (0.10 * purge_mm) * purge_speed_slow}
G1 Y-0.5 E{0.10 * purge_mm} F{0.50 / (0.10 * purge_mm) * purge_speed_fast}
G1 X-0.4 E{0.20 * purge_mm} F{0.40 / (0.20 * purge_mm) * purge_speed_fast}
G1 Y1.00 E{0.18 * purge_mm} F{1.00 / (0.18 * purge_mm) * purge_speed_fast}
G1 X0.20 E{0.05 * purge_mm} F{0.20 / (0.05 * purge_mm) * purge_speed_fast}
G1 Y0.20 E{0.02 * purge_mm} F{0.20 / (0.02 * purge_mm) * purge_speed_slow}
;FLUSH_END

M400
M906 P0 ; Revert extruder current

G1 Y0 E-{retract_length[initial_tool]} F{retract_speed[initial_tool] * 60}
{e_retracted[initial_tool] = retract_length[initial_tool] + retract_restart_extra_toolchange[initial_tool]}

G1 Y5 F{speed_tc}

{tool_init[initial_tool] = 1}
G90 ; use absolute coordinates
M83 ; extruder relative mode
G12 S91 ; Exit cleaning station
G0 Z1.2 ; Lift
M400
M221 S100 ; set flow to 100%
SET_PRINT_STATS_INFO CURRENT_LAYER=1
