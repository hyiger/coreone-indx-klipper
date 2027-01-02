# INDX head tests

Tests of the INDX tool head support (`coreone/docs/INDX.md`). They run on a PC; there is no
printer or head involved, and passing them says nothing about the electrical side.

Use Linux for the full suite. The SD card tests need a **case-sensitive temporary
directory** because they create separate files called `later.gcode` and `LATER.GCODE`.
On a case-insensitive volume the second file overwrites the first, which can produce a
misleading `G1 X230` failure. To run the file tests elsewhere, point `TMPDIR` at an
existing writable directory on a case-sensitive volume.

```bash
TMPDIR=/path/on/case-sensitive-volume python3 coreone/test/indx/sd_error_cancel_test.py
```

To run the full suite with a Prusa firmware checkout, use the following command.

```bash
coreone/test/indx/run_tests.sh --sim --emu --prusa ~/src/Prusa-Firmware-Buddy
```

| File | What |
|---|---|
| `run_tests.sh` | Runs everything below |
| `indx_proto_test.c` | Unit test of `src/indx_proto.c` (Modbus framing, CRC, FIFO parsing) |
| `hotend_model_test.py` | Unit test of `klippy/extras/indx_hotend_model.py`: Prusa's test cases of the thermal model, the compensation, and the model run as in klippy against a calculated nozzle |
| `tool_mapping_test.py` | Unit test of the tables in `klippy/extras/indx_tool_mapping.py`: tool mapping and spool joins. And the spool join itself: what is left when a step fails, and the temperature of the print afterwards, whatever its scripts set |
| `print_bound_test.py` | Unit test of what belongs to one print, with the real print job: its tool mapping and spool joins (`klippy/extras/indx_tool_mapping.py`) and its runout (`klippy/extras/indx_filament_sensors.py`) end with it, of a file and of a host, also when the next print begins or is mapped before anybody has seen the end; what is put away for a delayed print is not used before it, nor by whoever names another number; a runout counts only for a tool that the print uses, and not in the print after the one that it was seen in, and a script that fails once the print is over pauses nothing |
| `tca6408a_pins_test.py` | Unit test of `klippy/extras/tca6408a.py`: the pins of the I/O expander (Prusa's GPIO board, the fan switches of the extension board) as digital outputs of other sections, with an I2C bus that notes what it is asked |
| `prusa_machine_xcheck.py` | The numbers of each printer model in Prusa-Firmware-Buddy (`Configuration_COREONE*.h`, `Configuration_COREONEL*.h`, the dock, sensor, input shaper and chamber sources, `printer_model_data.hpp`), each file put through the preprocessor for one model: the Core One's against `coreone/config/machine.cfg` and the defaults of `klippy/extras` (what differs on purpose is listed with what is known of why, anything else fails), the Core One L's listed for a configuration of it to start from |
| `prusa_join_xcheck.cpp`, `prusa_join_xcheck.py` | Cuts the spool join functions out of `spool_join.cpp` of a Prusa-Firmware-Buddy checkout, compiles them, and runs random operations through them and through the port |
| `telemetry_test.py` | Unit test of the collector `coreone/telemetry/klipper_telemetry.py`: the line protocol, what of a status becomes a field, tool changes as events, the framing for Prusa's metric handler (with `--prusa DIR` compared with the strings in the handler's source), the size of the datagrams in bytes, HTTP writes to a server that is away for a while or cuts its answers short, what each answer that is an error keeps or drops, every way in which an output can fail, a server that does not answer and holds up neither the samples nor the other outputs, a Klipper that restarts, and that the unit file keeps the password out of Moonraker's folders |
| `checker_model_test.py` | The models of `coreone/slicer/make_multicolor_3mf.py --checker`: how much of a model is in each cell, tools that would have empty ones only, numbers that are refused, an STL file (text or binary) that is not whole, wherever it breaks off, and an output that is the model itself or can not be written |
| `safe_start_test.py` | Unit test of what a safe start of a home needs (`klippy/extras/corexy_home_refine.py`): without it the option is refused at the start of klippy, and the command before anything moves |
| `home_shaper_test.py` | Unit test of a precise home with an input shaper (`klippy/extras/corexy_home_refine.py`): how far a shaper whose two axes differ moves the motor that should stand still at a measurement, and that the shaper is off while the stops are measured and on again after, also after an error |
| `home_calibration_test.py` | Unit test of the calibration of a precise home (`klippy/extras/corexy_home_refine.py`): the grid point that most of its homes landed around, also with one home far off, what it says about how far apart they landed, and that a home of it that fails leaves the calibration as it was |
| `homing_override_test.py` | The `[homing_override]` of `coreone/config/machine.cfg` with each of its commands failing: an axis that its script only took for homed is not homed after that (also a Z that was homed and that the script then made up for the way to where it homes), and what was homed before stays it. And the velocity limit of a home: never below the `max_velocity` of the configuration, and what was set is back after it, also after an error. A `G28 Z` right after a pick leaves X and Y as they are wherever the dock of that tool was calibrated, and `SCREEN_MOVE` moves the head on from there (the tool changer's `out_of_docks`, not a fixed line): also after the last tool, whose pick ends with a step aside, and after a jog along the docks. And the home between two tries of the pick that the script makes for an empty head is `COREXY_HOME`, not Klipper's plain `G28` |
| `head_in_dock_test.py` | A head that was put into a dock by hand (`INDX_DOCK_CALIBRATE`), with the tool changer, its state file, the homes and the table of the commands as they are: after the calibration was given up, after an error on the way out and after a restart, nothing homes, moves a tool or starts a print until `INDX_DOCK_ASIDE`. A dock is not accepted by the button of another one, nor while the X or Y motor is on. And a tool change, or `INDX_PARK_NOZZLE`, that is cut short after each of its moves: in the last dock it leaves the same note, elsewhere none that holds a home for good, and one that comes to its end writes the state file as often as before. The moves that end at a stall in a dock are as fast as a home whatever velocity limit is set. Whether the head is out of the docks, and that the status says the same (`out_of_docks`), also with no dock calibrated and after a pick and a park at the last dock |
| `lost_mcu_test.py` | A micro-controller that is lost (or a shutdown) in the middle of a home or a query: klippy's own reactor, g-code, serial and homing code against a made-up link. The script ends with an error and `FIRMWARE_RESTART` runs; its reset, which a lost link can not carry, is sent once the link is back, and only once. Needs klippy's python modules and is skipped (with a note) without them |
| `touch_rest_test.py` | Unit test of a touch (`klippy/extras/load_cell_touch.py`) whose load cell is not at rest: it triggers before the head has moved, and the touch is made again after a rest |
| `probe_rest_test.py` | Unit test of a home of Z and of a probe (`klippy/extras/load_cell_probe.py`, with the real `homing.py`) whose load cell is not at rest: it triggers before the first step, and the probe is made again after a rest; what is never made again, and a shutdown and a soft abort during the rest. And 1200 probe sessions of one run of klippy, with the probe built as klippy builds it: what shares the sensor yields it once and gets it back once per session, also after a command error |
| `chamber_protection_test.py` | Unit test of the fans of `klippy/extras/chamber_protection.py`: a command for a fan that was made before the chamber got hot and reaches the fan after, requests for fans that are held, and heaters in a critical chamber. And, with the sensor of the extension board (`stock_extension.py`) and `chamber_cooling.py` as they run: a thermistor that is unplugged or broken, for which the board says 0, from the start and later; and the temperature that counts under a hot bed |
| `delayed_gcode_test.py` | When a `[delayed_gcode]` runs that is set anew: by its own script, and by commands that it has to wait for |
| `pa_refused_test.py` | A pressure advance pattern that the extruder is not allowed to make: no result in a print, an error for a command. A calibration that a command makes right away: a temperature that the nozzle can't have is refused before anything moves, and the nozzle is out of the cleaner after an error in it |
| `swd_image_check_test.py` | Which images `coreone/swd-image-check.py` lets `swd-flash.sh` write where, of both boards, with images that are made up, also with one vector that is broken |
| `bbf_tools_test.py` | Which images `pack-bbf.sh`, `verify-bbf.py`, `bbf-to-swd.py` and `swd-image-check.py` take: all of them the same, none that is cut short or has a handler without the Thumb bit; a file that is there stays when they refuse. And `bbf-puppies.py` |
| `tool_files_test.py` | Every place in the programs and scripts of `coreone/` that writes a file writes it whole or not at all (the places are found in the source); `image/build.sh` with a release that there is none of |
| `printer_config_test.py` | The configuration in `coreone/config`: nothing in the included files that a calibration saves, and (with `--dict`, part of `--emu`) klippy takes it in batch mode with the pins of the xBuddy's firmware: as it is copied, with every optional part, and calibrated |
| `chamber_filtration_test.py` | Unit test of `klippy/extras/chamber_filtration.py` with a clock of its own: which filaments are filtered and for how long, `M147` and `M148`, the fan that it shares with `chamber_cooling.py`, the hours of the filter |
| `heater_selftest_test.py` | Unit test of the logic of `klippy/extras/indx_heater_selftest.py` against calculated heaters and a clock of its own; a test that is refused in a print or for a `TOOL` that is no tool, which changes nothing, one that is refused once it has begun and is kept as not tested, and one that a head stops which doesn't take its test mode |
| `screen_ui_test.py` | The screen of a printer with a tool changer: the graphical status screen of `klippy/extras/ili9488_ui.py` drawn into a frame buffer, also for a print that a host streams, and the menu of `klippy/extras/display/menu_indx.cfg` run by klippy's menu code against a model of the tool changer: a line that is opened and left as it was sends nothing, and the tool keeps its spool; the prompts of macros, with the knob, and a key on a dark screen (`backlight_timeout`, with the chip's own code of `klippy/extras/ili9488_display.py`), which only turns the light on. `--preview DIR` writes pictures. Needs klippy's python modules |
| `stock_menu_test.py` | The lines of klippy's own menu that `klippy/extras/display/menu_indx.cfg` replaces: in a print and in its pause, of a file and of a host, nothing moves, feeds, restarts klippy or saves the configuration, also from a list that was opened before; the homes, moves and feeds are those of `screen.cfg`, with their limits; the lines of the SD card fit the state of the print; a press on a dark screen runs no line; a line of `Tune` that is left while it is dialed is no longer dialed when the print job changes, and brings no old value back. Needs klippy's python modules |
| `prusa_model_xcheck.cpp`, `prusa_model_xcheck.py` | Compiles the temperature compensation and the thermal model of a Prusa-Firmware-Buddy checkout and runs random histories through them and through the port, step by step |
| `prusa_xcheck.cpp`, `prusa_xcheck.py` | Links `src/indx_proto.c` with the Modbus server, register structs and FIFO encoder of a Prusa-Firmware-Buddy checkout, and checks it and the register packing of `klippy/extras/indx_head.py` against them |
| `head_sim.py` | A simulated head on a pseudo-tty: bootloader, Modbus registers, load cell stream with its own (drifting, wrapping) clock, the accelerometer with a clock of its own, a nozzle with the thermal properties that the hotend model assumes (and a reading that can get stuck, a heater that can be weak, a coil current), a heatbreak fan that can stall, temperature compensation, fault and bus error injection |
| `run_sim_test.py` | Runs klippy and a Linux-process micro-controller against `head_sim.py` and checks the behaviour through klippy's API socket. For a main thread of klippy that is kept busy while the nozzle heats, `SAVE_VARIABLE` is made to wait for its file (a named pipe) |
| `sim.cfg` | The printer config of that run (`kinematics: none`) |
| `extension_sim.py` | A simulated extension board on Prusa's stock firmware, on the bus of `head_sim.py`: its bootloader, the status and settings register files of its firmware, and the power of the head, which only hears and answers while the board gives it power |
| `run_stock_extension_test.py`, `sim_stock_extension.cfg` | `[stock_extension]`: klippy has to start the board and power the head through it before it starts the head, at a first start, over a host restart and over a firmware restart; boards that are missing, wrong or refuse their settings; a head that stopped on a thermal fault, which it has forgotten after the firmware restart that took its power; the fans and leds of the board as pins of other sections, changed while the head is polled |
| `gpio_sim.c` | Preloaded into the Linux micro-controller: a GPIO chip with the step, direction and end stop lines of a CoreXY machine (and the buttons of a screen), a frame the head can not leave (a motor that a stop holds up stays behind and pushes, raises its stall line when that push grows, skips a whole electrical cycle when it is more than half a cycle behind, and pulls a head that was moved while it was off to the nearest place for its phase when it is switched on), stops that a test can move for the time klippy measures with one motor, and a clock that does not count the time the process was kept waiting while a motor is enabled |
| `machine_sim.py` | The rest of the machine: docks, the lock of the head, nozzles (one in a dock stops a head that holds one, like the frame does), the waste bin with its wall and its brush — and a list of everything that would have been a crash. Its numbers are those of one printer model (`MODELS`): `INDX_SIM_MODEL` in the environment picks it, the Core One without it. The Core One L's are Prusa's, with the Core One's bin and sensor block moved to where Prusa has the L's and no vent; no configuration of the simulated L is there yet, so no suite runs it |
| `machine_sim_model_test.py` | The models of `machine_sim.py`: the Core One's numbers are exactly those the simulated machine had before, the Core One L's are Prusa's and fit together |
| `machine_sim_blob_test.py` | A blob on a nozzle of `machine_sim.py`: a soft one that is pressed onto the bed is squeezed away, so a nozzle that cools down there is not pushed into the bed by it (#275); one that set in the air is what the bed feels; what the report of a nozzle that was pushed into the bed tells (the load cell samples of the approach, the blob) |
| `run_toolchanger_test.py` | Runs klippy and the micro-controller against all of the above and checks tool changes, dock calibration, the hotend model, the menu of the screen, the nozzle cleaner, the vent of the chamber (whose lever is a guess too), tool mapping and spool join, and the heater self-test (with a bed whose temperature the test calculates and hands to klippy in a file) |
| `sim_toolchanger.cfg` | The printer config of that run (`kinematics: corexy`) |
| `run_homing_test.py` | Runs the same machine with `[corexy_home_refine]` as its `G28`: measurement, calibration, precise homes against stalls that are noted late, belts that skipped, homes that can not be made precise, a head that the home of X moves along its stop, a dock that is measured (without a home, which would lose steps) and used, stops that one motor finds elsewhere than two |
| `prusa_sweep_xcheck.py`, `prusa_sweep_xcheck.cpp`, `prusa_scan_xcheck.cpp`, `xcheck_stubs/` | Cuts the sweep analysis and the sweep sequencing of the tool offset measurement out of a Prusa-Firmware-Buddy checkout, compiles them, and runs made-up sweeps through them and through `klippy/extras/tool_offset_sweep.py` |
| `prusa_cyphal_xcheck.py`, `prusa_cyphal_xcheck.cpp` | Builds the libcanard of a Prusa-Firmware-Buddy checkout and the message code that `nnvg` generates from its DSDL files, and checks `klippy/extras/cyphal_can.py` against them, both ways. Skipped (with a note) without `nnvg` |
| `sensor_sim.py` | A simulated tool offset sensor on the CAN FD port of the Linux micro-controller (`src/linux/canfd_port.c`, device named by `CANFD_PORT_DEVICE`): bootloader and application as Cyphal nodes, the sample stream with a delay and a clock of its own. A sample that it takes late (the simulation is no real-time system) is of where the nozzle was when it was due |
| `run_tool_offset_test.py` | Runs klippy and the micro-controller against the simulated machine (now with a bed, a load cell that feels it, nozzle offsets and a coil in `machine_sim.py`) and `sensor_sim.py`, and checks the tool offset sensor and the calibration. One scenario runs the telemetry collector against this klippy through heating and tool changes, and checks the record and that it has every field that the Grafana dashboard asks for |
| `run_stock_sensor_test.py` | The same machine and calibration with the tool offset sensor behind the simulated extension board on stock firmware: `extension_sim.py` queues the samples that the sensor streams (and halts when the queue overflows), and `[stock_tool_offset_sensor]` has the micro-controller fetch them between two requests to the head. |
| `run_touch_test.py` | The same machine with `[load_cell_touch]`: `machine_sim.py` has the walls of the waste bin, the load cell of the simulated head feels a nozzle that is pushed against one, and the test touches them from both sides. |
| `sim_tool_offset.cfg` | What that run adds to `sim_toolchanger.cfg` |
| `run_bed_test.py` | Runs the same machine with a bed that ends where the sheet does and is tilted, bowed and twisted: Z is not homed with an empty head, homes with the nozzle at Prusa's place for it (also from a start with the nozzle on the bed, and with a tool whose nozzle sits lower), a mesh of seven by seven points says what the bed is like, the nozzle keeps its height over it with two tools, and a probe beside the bed ends with an error |
| `run_filament_test.py` | Runs that machine with filament in a nozzle (a simple model in `machine_sim.py`: it flows from a hot nozzle only, lands in the waste bin, on the print or in the air, oozes, hangs on the nozzle as a blob that the brush takes off while it is soft and that the bed is probed with once it has set): purging, wiping, and a nozzle that is cleaned before Z homes |
| `run_auto_retract_test.py` | Runs that machine with `[indx_auto_retract]`: the filament is pulled back after a purge (nothing oozes then), pushed forth before the next extrusion, what g-code pulls back and pushes forth itself is left to it within a print and taken over after it, a full nozzle is emptied before probing and a nozzle that nothing is known of is not touched, the retraction at the end of a print is made over the waste bin, and all of it is kept over a restart |
| `run_print_test.py`, `print_two_tools.gcode` | Prints a file that PrusaSlicer made with the profile of `coreone/slicer` (two boxes, two tools, three layers) on that machine, from the virtual SD card, and compares what came out of which nozzle where with what the file has; the fan of the docks runs in it, and stops after a print that left it on (not while that print is paused); a tool that feeds nothing pauses the print in its first purge; a tool with another filament than the file was sliced for ends it with nothing heated, homed or picked |
| `run_filament_sensor_test.py` | Runs the machine with `extension_sim.py` on the bus and the filament sensors of the tools on it: reading them while the head is polled, calibration, a filament that is pulled out, a runout in a print (pause, and spool join), a filament that is stuck in one, a board that does not answer during probing, and a micro-controller that can not ask the board |
| `run_macro_filament_test.py` | Runs the macros of [coreone/macros](../../macros/README.md) in a print of that machine: `M600` in the second layer (also for a tool that is not in the head), from the file, and before the bed mesh, loads and unloads of one tool and of several, prompts that are aborted, a small nozzle, a cold pull, and the last step of one after the idle timeout with a bed mesh loaded. With `PAUSE` and `RESUME` of `mainsail.cfg` |
| `run_macro_autoload_test.py` | The macros that watch the printer: filament that is pushed into an empty tool, the count of the waste bin, a print that starts later, a runout |
| `run_macro_cancel_test.py` | A print that is canceled: while it prints, paused, with the nozzle in the waste bin, before it has homed Z with a bed mesh loaded, after an error; the bed and the vent of the chamber after it. And pauses: after a `G92` or a `SET_GCODE_OFFSET`, and with an empty head, which goes on without a tool. And the pause of a print whose heat break fan has stopped, and its resume. And a pause at a layer that Mainsail was asked for: the print after the one that didn't reach it is not paused, and one that is set before a print pauses that print |
| `run_macro_screen_test.py` | What a touchscreen moves the printer with: from anywhere, also from inside the waste bin, and what is refused |
| `run_macro_calibration_test.py` | The guided calibration on a machine that nobody has calibrated: the test reads the questions, presses their buttons and pushes the head into the docks; every step with its restart, docks that are left out, a step that fails, a stop and going on, a nozzle that nobody knows, and what other macros do meanwhile |
| `macros_test.py` | The macros as a set: every file is in `indx.cfg`, every template can be read, and what one macro calls is there |
| `abort_wait_test.py` | A soft abort while a command of the port waits for a temperature in a loop of its own (`check_abort` of `klippy/extras/soft_cancel.py`) |
| `heat_cancel_test.py` | Cancel, Pause and Resume of a screen while the printer heats (`klippy/extras/pause_resume.py`): a cancel ends every wait for a temperature and nothing else, and each is only for the print that there was when it was sent, however its line is written; a `CANCEL_PRINT` macro that fails, whoever sent it, leaves no heater on, no print and no pause. A `RESUME` is only for the pause that there was when it was sent, or that it names |
| `wait_end_test.py` | What ends a wait when its heater is turned off, and how a print ends that a soft abort or a critical chamber stops: every wait ends, no further line of the file runs, nor one that a host had sent by then, also if only its start had arrived; the next print is left alone. Goes over every loop of `klippy/extras` that waits: it asks `soft_cancel.py` whether it is to stop, or the test has the reason why not |
| `waiting_states_test.py` | Every command at every question, in every pause and after what may happen meanwhile, found by itself from the macros and modules; judged by what the hardware is sent (nothing moves where a hand may be, no way through the wall of the waste bin, a command that is refused has done nothing), not by the table of `indx_gate.py`. `ALLOWED` has the exceptions with their reasons, `KNOWN` what is still open |
| `auto_retract_gcode_test.py` | What `[indx_auto_retract]` pushes forth before an extrusion and what it leaves to g-code, and its count of what ends in the waste bin |
| `auto_retract_heat_test.py` | The heater target of `[indx_auto_retract]` when the nozzle does not reach the temperature it is heated to, and the nozzle out of the waste bin if the retraction took it there |
| `aux_answer_test.py` | Unit test of how `indx_head.py` puts the answer to an aux request together |
| `bed_mesh_pause_test.py` | `BED_MESH_PAUSE` / `BED_MESH_RESUME` and what happens to the mesh in between |
| `cleaner_exit_test.py` | What goes across the bed by itself (a bed mesh, `G29 P1`, a resonance test, `COREXY_HOME COARSE=0`), started with the nozzle where a wipe or a purge left it: out of the waste bin by the cleaner's way first, also as a step of a macro that has the command's name, and not through the wall of the bin (that of `machine_sim.py`). A command that is refused moves nothing, and a probe or a touch stays where the nozzle is. With the real g-code reader, cleaner, command gate, bed mesh and resonance tester |
| `bed_wait_test.py` | A wait for the bed whose heater is turned off meanwhile (`indx_gcode.py`, `heaters.py`) |
| `calibration_buttons_test.py` | Buttons of the guided calibration that are pressed late, for example when a print was started meanwhile; also the stand-in for klippy that the other macro tests below use |
| `extruded_count_test.py` | The filament that g-code feeds through each tool, as the tool changer counts it |
| `fan_watch_test.py` | The fans of a print that are only told of (`klippy/extras/indx_fan_watch.py`): one that stands still gives one message and the print goes on; what is no fan that stands |
| `filament_spool_test.py` | Which filament each tool has beyond its material: `SET_FILAMENT VENDOR= NAME= COLOR= FILAMENT_ID= SPOOL_ID=`, `SET_FILAMENT_SPOOL`, the slots of the status; filament that is pulled out in a print, in a load and out of one, which counts as a change when it comes back and not when it leaves, and a sensor without a reading; what `M865` saves, and what the heaters can't reach; a name that only begins like a preset (`PCTG`) is another material, also for the chamber vent; and that a write of the saved variables that fails loses none of them |
| `g29_phase_test.py` | The phase of a `G29` (`indx_gcode.py`): P1 measures the bed, the other phases of Prusa's firmware have nothing to do |
| `hx71x_channel_test.py` | Which samples of an HX711 or HX717 a `[load_cell]` gets: those of the channel its `gain` names |
| `indx_model_test.py` | The printer model (`indx_model.py`): its options, `M862.3` and `M862.2`, and the moves of a pause |
| `macro_deps_test.py` | The table in `coreone/macros/README.md` of which macro files each file needs, checked against the macros each file runs |
| `main_stall_test.py` | The target of the nozzle while klippy's main thread is away, with klippy's own `ClockSync` and a micro-controller of 168 MHz as the xBuddy's, in a time of its own: none from 5 s on for as long as the thread is away, also when the 32-bit clock of the reports has wrapped (12.8 s after the last answer to a clock query), and the target again when the thread is back |
| `maintenance_buttons_test.py` | Buttons of a load, a change, a cold pull, an offer to load and a released nozzle that are pressed late. A load of a tool that has filament in its nozzle already, an offer to load that comes back once the printer is free and not after a move alone, and the moves of a cold pull and of the cleanup after a cancel with a bed mesh loaded and Z not homed |
| `make_profile_test.py` | `coreone/slicer/make_profile.py`: an output file that is there stays as it was when the input is wrong or was cut short, or when writing fails |
| `make_bundle_test.py` | `coreone/slicer/make_bundle.py`: a printer profile of Prusa's with all that it inherits, what is refused, and that `coreone-indx-klipper.ini` was made from the g-code files as they are now |
| `exclude_object_test.py` | A canceled object (`klippy/extras/exclude_object.py`) and what the printer does by itself meanwhile: tool changes and the waste bin, a home, `PAUSE` and `RESUME`, a cancel, a print of a host; where the nozzle goes and that each object begins with a full nozzle, also after a line that was refused |
| `new_print_test.py` | What belongs to one print, of a file or streamed by a host: what it left pulled back, its pressure advance, the fan of the docks, speed and flow, the Z offset, and a pause at a layer that Mainsail was asked for (with Mainsail's own macros) |
| `live_z_test.py` | The nozzle height of the print that runs, set from a screen: for which print, how far, and where the nozzle goes; a move that is refused changes nothing |
| `screen_feed_test.py` | Filament that is pushed and pulled by hand from a screen (`SCREEN_FEED` of `screen.cfg`): how far, how fast, and whether the tool counts as loaded after it |
| `print_check_test.py` | The first line of a screen's script that is for one print (`_PRINT_CHECK` of `screen.cfg`), in every state that `waiting_states_test.py` finds and after something else has happened in each: the script goes on only in the print and the state that it names, with no other print since (`JOBS`), in the pause that it names (`PAUSE`), and with a tool that is still recorded as it says (`TOOL`). And the number of a pause goes up by one for each, however a print was paused and went on, and whether or not anybody looked in between |
| `nozzles_test.py` | The nozzle of each tool (`indx_nozzles.py`), and the tool offsets of some tools measured against one that keeps its own: a reference, or the first tool of a list, whose nozzle was changed since is refused while another tool is up to date, and one that only a restart without `SAVE_CONFIG` has given its older offsets is not |
| `number_params_test.py` | Numbers that no command can mean (`nan`, `inf`, `1.5` or `yes` for a 0 or 1, just out of range): every numeric parameter of every macro and button, found in the macros, is refused before anything of it runs, or becomes what was given, as klippy's own parser reads it; also `get_float` of klippy and what the modules make a number of by themselves. A new parameter counts as a 0 or 1 until the tables of the test say what it is |
| `pa_estimator_test.py` | The math of the pressure advance calibration (`pa_estimator.py`), the firmware's unit tests ported case by case |
| `beeper_test.py` | The buzzer (`klippy/extras/indx_beeper.py`): what the board gets for a beep and when, the switch that is kept, and which end or pause of a file (`virtual_sdcard.py`) beeps |
| `print_after_host_test.py` | A print that starts later (`print_delay.cfg`) and a print that a host streams to klippy: the delayed print does not start while the host prints, nor while the dock screws are tight |
| `change_retry_test.py` | A tool change of a print that failed, and its question (`tool_change.cfg`): after **Try again** every line of the print is printed once, with the same nozzle, at the same place, as fast and as hot as in a print that nothing disturbs. With docks and nozzles that are made up: nozzles that fall off, that a hand puts somewhere, or that the head can't make out. And its buttons, which do nothing for a later question, also after a restart, with a full disk or a damaged count. And a host's print that a failed line stops, as nobody can be asked or as the head is left somewhere: with the real reader of its lines, none that was read by then runs. The same behind a `RESUME` that is refused; and a nozzle that is lost while that print ends pauses no other one |
| `host_lines_test.py` | A host that sends its print line by line, one line per `ok` or up to four ahead, fast and slow: a pause that isn't its own (a screen, a console, a runout, stuck filament, the fan, a lost nozzle, the waste bin) comes after the lines that are on their way, none is lost and none runs in it, and the macro of a client looks at the printer only then. What those lines may be (the end of the print, a pause, a cancel, a tool change, one that fails). A stop drops them all, also of a file that a script writes, but for the host's own `CANCEL_PRINT` and what follows. A print that is resumed in the host, and which errors the host gets as an error: OctoPrint ends its print for each |
| `host_moves_test.py` | Where the head goes with the lines of a host, with Klipper's own moves and arcs: a line of which only the start has come when a pause comes, and an arc or a move that is refused when a part of it was made |
| `save_variables_test.py` | `SAVE_VARIABLE`: what it saves can be loaded at the next start, and a name or a value that can't be is refused with an error and leaves the file as it was |
| `bad_values_test.py` | Values that a command can't use (macro variables, template parameters, objects, meshes, profile names, resonance tests, the load cell, the tuning tower): each is an error of that command and stops nothing else, and what is kept can be sent to a client and loaded at the next start |
| `print_change_test.py` | `M600`, the filament change of a print (`filament.cfg`): its prompts and their buttons, its temperature, what the tool has on record, which spool is charged for the print (also one that ran out), and a cancel |
| `print_job_test.py` | The print job of the tool changer: one record of the print that runs or is paused, from a file or streamed by a host, and how many pauses there were |
| `print_wait_test.py` | The waits of the simulator suites, `wait_for()` of `run_sim_test.py`: one for something that a print leads to fails as soon as that print is over, and says its state, its line and its last errors (with a printer that is made up). And every wait in `run_*.py`, found in the source: those in a print look at the print, those after it do not |
| `print_state_rules_test.py` | A search of the source of the INDX modules: commands that change something before a check that can refuse them, and questions about a print that miss the one of a host. And of the macros: the number of a question is saved before it is shown, a delayed g-code decides nothing before it has its turn, and one that starts itself again does that first |
| `privacy_check_test.py` | `coreone/image/privacy-check.py` against a made-up image and firmware, clean and with one thing left in them at a time |
| `prompt_fit_test.py` | Whether the questions of the macros fit on the printer's own screen |
| `purge_current_cancel_test.py` | The extruder current of a purge (`M906 P1`) in a print that is cancelled or stops with an error before its `M906 P0` |
| `read_log_test.py` | What the simulator tests read of klippy's log (`read_log()` of `run_sim_test.py`) when it rotates between two reads |
| `runout_gcode_test.py` | The script of a runout of `[indx_filament_sensors]`: an empty `runout_gcode` of a later section is none; and what the scripts of `machine.cfg` do with a joined spool, without one and with a join that is declined |
| `sd_error_cancel_test.py` | The next print after one that stopped with an error: what `[virtual_sdcard]` tells the user to do works with `CANCEL_PRINT`; and a file that can not be read to its end, or was cut short. A delayed print starts with the tools that were kept for it and with the very file that it was set for, also if a macro waits before the start, or not at all, and that is said before anything is done for it; a name in other capitals means a file only if there is one such file. Pauses, idle timeouts and `RESUME`, also before the first layer, where the last step of a filament change is a cleaning for a probe: after one that fails, `RESUME` is held. And what `RESUME` goes on with: the tool that the print was paused with, or the one that a join, its mapping or the print itself gave it since, and no other; without a tool only if the print had none |
| `file_version_test.py` | A file prints as somebody has seen it (`SIZE`, `MODIFIED` and `SEEN` of `SDCARD_PRINT_FILE` and `PRINT_AFTER`): no other version under that name, however it differs and whenever it came, also behind a macro in place of `SDCARD_PRINT_FILE` that waits first. With the real virtual SD card, macros and tool mapping |
| `sdcard_thread_test.py` | The file of a print is read by a thread (`klippy/extras/virtual_sdcard.py`): a slow disk, errors, a shutdown, and a cancel, a pause or a runout that comes while the print reaches its end or a line of it fails: each print ends once, and the next one starts, also with a client's macros that wait |
| `selftest_macros_test.py` | The questions of the self-test (`selftest.cfg`), with made-up results, and with what the real heater test keeps when it is refused |
| `selftest_test.py` | Each check of the self-test (`indx_selftest.py`) against a made-up printer, sound and with one thing wrong at a time; an extension board that has stopped answering since Klipper started or loses one answer, and a tool offset sensor that the board no longer lists |
| `setup_macros_test.py` | The first start of a printer (`setup.cfg`): when the setup is offered by itself, and where its buttons lead |
| `setup_parts_test.py` | Setting up without an editor (`indx_setup.py`): what the printer has (also with a board that does not answer), the lines of `printer.cfg`, the firmware file of the tool offset sensor out of a `.bbf` |
| `soft_abort_test.py` | `coreone/soft-abort.sh` against a socket that answers as klippy does |
| `start_mesh_test.py` | The mesh that the slicer's start g-code asks for, for parts all over the bed |
| `sheet_check_test.py` | The `SHEET_CHECK` line of the slicer's start g-code with the real `[sheets]`: what Prusa's material guide says of a material on a sheet, for the names that a slicer has; the first material ends the print and the others are told; a glue stick that is noted, also over a restart; no sheet selected; the Z offset of the sheet at the start of a print |
| `start_filament_test.py` | The `FILAMENT_CHECK` lines of the slicer's start g-code: a file for another filament than its tool has is refused before anything heats or moves; other names of a material, a tool mapping, a tool with nothing recorded, and what was allowed for one print (`INDX_ALLOW_FILAMENT`) |
| `stuck_filament_test.py` | Filament that is stuck in a print (`klippy/extras/indx_stuck_filament.py`): the recorded force of a filament that was held by hand, what is no alarm, the pause and its message, `M591`; and a tool that feeds nothing, with the recorded force of its purge and of one that feeds. And a heat break fan that doesn't turn (`klippy/extras/indx_heatbreak_fan.py`), with the real print job: the pause of a print of a file and of a host, once for each stall, without a print, in a pause, and what is no alarm |
| `tool_commands_test.py` | Commands of the INDX modules sent where they have nothing to do or fail half way: `M109 R0`, `G427` without a tool offset sensor, `INDX_CLEAN_NOZZLE FOR_PROBING=1` (the heater as it was) and `INDX_CLEAN_TOOLS` (the nozzle out of the cleaner); `SET_INDX_HEAD_LED` and `INDX_CLEANER_CALIBRATE` with a value that is out of range; `G27 W3` with each angle of the ramp, also the 0 and the 90 that are no ramp; and an `[indx_chamber_vent]` whose tool the printer does not have, which is refused at the start |
| `tool_offset_line_test.py` | The line the nozzles probe the bed on for their Z offsets, on a tilted bed |
| `tool_offset_park_test.py` | Where `[indx_tool_offset]` leaves the head when a measurement is over |
| `tool_offset_capture_test.py` | A sweep over the tool offset sensor of which no sample arrived: an error that the measurement knows, and makes the sweep again for |
| `waste_bin_pause_test.py` | When a print is paused for a full waste bin (`klippy/extras/indx_waste_bin.py`): after the purge, out of the bin and before the next line, of a file and of a host; what may happen before that; a host that sends more lines ahead, with the real reader of its lines: the pause comes after them, and no look at the bin is lost; and errors of the macros |
| `wastebin_macros_test.py` | The count of the waste bin (`wastebin.cfg`): what klippy counted is added to the saved fill, also once a full disk has room again; the pause of a print for a full bin, once, and its buttons |
| `mainsail.cfg` | Mainsail's macros, unchanged, for the tests above (Alex Zellner, GPLv3: [mainsail-config](https://github.com/mainsail-crew/mainsail-config), commit `ff3869a`) |
| `cortexm_emu.py` | A Cortex-M machine for the firmware as it is built for the boards (the `unicorn` CPU emulator runs the code): virtual time counted in CPU cycles, the interrupt controller, the system timer, and a list of "problems" — things the hardware would not forgive |
| `stm32_emu.py` | The peripherals of the STM32F427 and the STM32H503 as their registers behave, with what is wired to them: clocks, pins, USART with DMA and an RS-485 bus, FDCAN with its message RAM and a CAN bus (arbitration, acknowledge, error frames, error counters, bus off), the USB device with a host that enumerates it. Register names and addresses are read from the CMSIS headers in `lib/` |
| `emu_host.py` | Klipper's host protocol, spoken to the emulated firmware in its virtual time |
| `run_emu_test.py` | Runs the firmware of the xBuddy against `head_sim.py` (and, for the requests to another device, `extension_sim.py`) on the emulated RS-485 bus, and the firmware of the extension board against `sensor_sim.py` and made-up traffic on the emulated CAN bus |
| `prusa_hal_xcheck.py`, `prusa_hal_xcheck_h5.cpp`, `prusa_hal_xcheck_f4.c`, `prusa_hal_xcheck_start.c`, `prusa_hal_xcheck.ld` | Checks the models of `stm32_emu.py` with code that works on the real boards: the CAN FD driver and the clock setup of Prusa's firmware for the extension board, unchanged, and ST's HAL drivers for the USART and its DMA streams set up as Prusa's xBuddy firmware sets them up, both compiled from a Prusa-Firmware-Buddy checkout and run in the emulated chips. Compares the registers that the port's drivers set with what that code sets |

The checks against Prusa's sources need `g++` with C++23 support. They were last run against
Prusa-Firmware-Buddy `61ad4820` (2026-12). If it fails to *compile* against a newer checkout, Prusa has moved code
around; if it fails to *run*, the registers or the protocol changed and the port must follow.

The simulation needs the Linux micro-controller build (`run_tests.sh --sim` builds one). The
micro-controller reaches the simulated head through the device named by the `PUPPYBUS_DEVICE`
environment variable (`src/linux/puppybus.c`). `head_sim.py /tmp/klipper_puppybus` runs the
simulator on its own for manual experiments.

The tool changer run makes real steps in real time. Klipper's stepper code gives up when a step
is late by more than a millisecond, which a process on a shared machine easily is; hence the clock
in `gpio_sim.c`, and real-time priority for the micro-controller where the user may ask for it.
That clock runs behind the real time after a wait and makes up for it afterwards; the simulated
tool offset sensor, which is compared with the motion sample by sample, takes its samples by the
same clock (`clock_lag()` of `machine_sim.py`).
The state of the simulated machine is memory shared with the micro-controller; its file is put
in `/dev/shm` where there is one (as a mapped file on a disk it made the micro-controller wait
while the system wrote it out).

The load cell probe of the tool offset run asks for more: it gives up, as it should, when
samples come late or go missing for some 10ms. That still happens now and then in a simulation
(on a virtual machine that is not given its CPU, for one). `run_tool_offset_test.py` repeats a Z
homing or a measurement that ends that way, and says at its end how often it did; the
calibration repeats such a tool by itself. The test only repeats when the simulated head was
kept waiting during the command (it notes the longest time between two reads of its samples,
and a probe cannot run out of samples without at least 6ms there): a probe that gives up while
the head was read in time fails the test. Such a wait is needed for the simulation to be at
fault, but does not prove it, as there are harmless ones — so a count that is not small, or
that grows, wants a look.

The telemetry scenario of `run_tool_offset_test.py` sends the record to a UDP socket of its own.
With `TELEMETRY_TEST_INFLUX=http://127.0.0.1:8086` in the environment the collector writes to
that InfluxDB server (database `klipper`) as well, for a look at the dashboard with the data of a
simulated printer (`coreone/telemetry/docker-compose.yml` starts a server and a Grafana).

## The emulated boards (`--emu`)

```bash
coreone/test/indx/run_tests.sh --emu
```

The runs above use the Linux micro-controller: the head and the sensor are reached through
`src/linux/puppybus.c` and `src/linux/canfd_port.c`, and the drivers that a printer uses
(`src/stm32/puppybus.c`, `src/stm32/canfd_port.c`) are never executed. `--emu` executes them.
It builds the two firmware images with `arm-none-eabi-gcc` — the extension board's exactly as
`coreone/h5/.config-h503` makes it, the xBuddy's from `coreone/.config` with the console moved
from USB to USART1, as there is no model of the F4's USB — and runs them, unchanged, in an
emulated chip. Needs the python packages `unicorn` and `pyelftools`; without them or without the
compiler it is skipped with a note.

The chip is a model of registers, not of gates. What it is strict about:

- **Clocks.** The firmware's own clock setup is followed through the RCC registers (PLL input and
  VCO ranges, flash wait states, the voltage scale), and baud rates, bit timings and the 48MHz of
  USB are worked out from what it set. A peripheral that is used without its clock is a problem.
- **Pins.** A frame only leaves or arrives through pins that are in the right alternate function,
  and through a transceiver that is enabled.
- **Time.** Bytes and frames take the time they take on the wire. An RS-485 driver that is still
  enabled when the other side starts to answer, or that is enabled on top of an answer, is a
  problem. Overruns and bytes that arrive with nothing listening are counted, and the tests
  want none.
- **The rules of the registers**: FDCAN registers that may only be written in configuration mode,
  a transmit buffer that is written while it is pending, a fifo element that is acknowledged out
  of turn, a DMA stream that is set up while it is enabled, and so on.
- **The stack.** The deepest stack use is reported and has to stay inside the stack.

What the tests do with it: start-up and identification; the bus set-up as the host asks for it;
blocking transfers (the flashing commands) and polling of a simulated head with load cell
stream, heater refresh and stepper load at the same time; injected bus errors, a head that goes
silent, shutdowns at two dozen points of a transfer. For the extension board: USB enumeration
and hosts that poll at different paces; the bit timing against the one of Prusa's firmware;
frames of every length in both directions with the arrival time checked; random traffic with
destroyed frames; overflow; a bus with nobody on it; bus off and the way back; the transceiver
pin; and the simulated tool offset sensor streaming samples.

It found three faults in the port, all fixed (see `CHANGES.md`): after a shutdown in the middle of a
transfer the "heater off" request went out on top of the head's answer; the CAN driver gave up
frames with a register (`TXBCR`) that does not do that in the fifo mode it runs the controller
in; and it never came back from "bus off" unless the host sent something.

A fourth came with the accelerometer stream: the poller could queue two full messages of
samples in one pass, more than the transmit buffer of a serial console holds, and the console
drops what does not fit. The Linux micro-controller of the simulations writes to a pipe that
takes everything, so only the emulated board showed it.

The models are written from the reference manuals and the CMSIS headers by the same reading
that wrote the drivers: a register that is misunderstood the same way on both sides passes.
With `--prusa`, `prusa_hal_xcheck.py` gives them a second opinion — code that is known to work
on these boards has to work on the models too, without a complaint from them (it is compiled
with `arm-none-eabi-g++`, which needs the C++ library for that compiler:
`libstdc++-arm-none-eabi-newlib` on Debian and Ubuntu):

- **STM32H503.** `hal_pub.cpp` and `hal_clock.cpp` of Prusa's firmware for the extension board
  (on ST's HAL), compiled unchanged into a small program: clock setup, controller setup, frames
  of every length there and back, a full Tx fifo, and reception announced by interrupt. Then the
  registers of the controller and the pins are compared with what `src/stm32/canfd_port.c`
  leaves: bit timing, frame format, filters, fifo mode.
- **STM32F427.** ST's HAL drivers for the USART and the DMA streams, with the clock values,
  pins, streams and modes of Prusa's xBuddy firmware (`core_init.cpp`, `hal_msp.cpp`), and its
  handling of the direction pin and the receiver (`PuppyBus.cpp`): requests of 1 to 200 bytes
  and their answers, received through a ring buffer. Then baud rate, frame format, streams and
  pins are compared with what `src/stm32/puppybus.c` leaves.

This found what was missing or wrong in the emulator itself (a controller could not join a CAN
bus on which somebody was already sending; the Cortex-M4 had no bit-band region, which ST's
clock code uses; DMA streams had no interrupts and no circular mode) and one difference in the
port: Prusa's firmware switches the "protocol exception" handling of the CAN controller off,
the port did not. It does now. Prusa's sources also say why the receiver of the xBuddy has to
be off while the RS-485 transceiver drives the bus (some boards pull the receive pin down, and
the receiver reads a break). The port's driver does that already; the bus model now insists on
it.

What is left: the cross-check covers what that code uses, which is not everything the port
uses — the error counters, "bus off" and the reset of the fifos through configuration mode
are only in the model as the documentation of the controller describes them. Analog matters —
edges, levels, termination, the transceivers, oscillator tolerance, how long a real head or
sensor takes to answer — are not there at all. The USB model was only ever checked by Klipper's
own USB driver enumerating on it.

What none of this can cover is listed in `coreone/docs/INDX.md`.
