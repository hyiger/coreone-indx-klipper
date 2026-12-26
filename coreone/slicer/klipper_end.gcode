{if layer_z < max_print_height}G1 Z{z_offset+min(max_layer_z+1, max_print_height)} F720 ; Move print head up{endif}

INDX_AUTO_RETRACT ; the filament is pulled back from the nozzle, over the waste bin

; turn off extruder heaters
{if is_extruder_used[0]}M104 T0 S0{endif}
{if is_extruder_used[1]}M104 T1 S0{endif}
{if is_extruder_used[2]}M104 T2 S0{endif}
{if is_extruder_used[3]}M104 T3 S0{endif}
{if is_extruder_used[4]}M104 T4 S0{endif}
{if is_extruder_used[5]}M104 T5 S0{endif}
{if is_extruder_used[6]}M104 T6 S0{endif}
{if is_extruder_used[7]}M104 T7 S0{endif}

M140 S0 ; turn off heatbed
M107 ; turn off fan
M106 P6 S0 ; turn off dock fan

P0 S1 ; park tool

CHAMBER_VENT PRINT_END=1 ; close the vent of the chamber, if it is open

G1 X242 Y205 F10200 ; park
{if max_layer_z + 1 < max_print_height - 2}G1 Z{z_offset+min(max(max_layer_z+50, 100), max_print_height - 2)} F720 ; Move bed down{endif}
M400 ; wait
M572 S0 ; reset PA
M220 S100 ; reset speed percentage
M221 S100 ; reset flow percentage
M84 ; disable motors
; max_layer_z = [max_layer_z]
