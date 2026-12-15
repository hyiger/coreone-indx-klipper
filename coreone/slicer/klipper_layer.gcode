;AFTER_LAYER_CHANGE
;[layer_z]
SET_PRINT_STATS_INFO CURRENT_LAYER={layer_num + 1}

; dock fan control
{if layer_num == 1 or layer_num == 3}
  M106 P6 S0 ; dock fan off (baseline)
  {if used_tools > 1}
    ;PET-family (PET/PETG/*-CF...)/CPE/PCTG - dock fan 100 from 3rd layer
    {if layer_num == 3 and ((is_extruder_used[0] and filament_type[0]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[1] and filament_type[1]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[2] and filament_type[2]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[3] and filament_type[3]=~/(PET|CPE|PCTG).*/) or
  (is_extruder_used[4] and filament_type[4]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[5] and filament_type[5]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[6] and filament_type[6]=~/(PET|CPE|PCTG).*/) or (is_extruder_used[7] and filament_type[7]=~/(PET|CPE|PCTG).*/))}
      M106 P6 S100
    {endif}

    ;low-temp materials - dock fan 100% (S255) from 1st layer (uses global low_temp_types)
    {if (is_extruder_used[0] and one_of(filament_type[0], ~low_temp_types)) or (is_extruder_used[1] and one_of(filament_type[1], ~low_temp_types)) or (is_extruder_used[2] and one_of(filament_type[2], ~low_temp_types)) or (is_extruder_used[3] and one_of(filament_type[3], ~low_temp_types)) or (is_extruder_used[4] and one_of(filament_type[4], ~low_temp_types)) or (is_extruder_used[5] and one_of(filament_type[5], ~low_temp_types)) or (is_extruder_used[6] and one_of(filament_type[6], ~low_temp_types)) or (is_extruder_used[7] and one_of(filament_type[7], ~low_temp_types))}
      M106 P6 S255
    {endif} ; PLA wins by order
  {endif}
{endif}
