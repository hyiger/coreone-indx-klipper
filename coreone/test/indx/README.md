# INDX head tests

Tests of the INDX tool head support (`coreone/docs/INDX.md`). They run on a PC; there is no
printer or head involved, and passing them says nothing about the electrical side.

```bash
coreone/test/indx/run_tests.sh --sim --prusa ~/src/Prusa-Firmware-Buddy
```

| File | What |
|---|---|
| `run_tests.sh` | Runs everything below |
| `indx_proto_test.c` | Unit test of `src/indx_proto.c` (Modbus framing, CRC, FIFO parsing) |
| `hotend_model_test.py` | Unit test of `klippy/extras/indx_hotend_model.py`: Prusa's test cases of the thermal model, the compensation, and the model run as in klippy against a calculated nozzle |
| `screen_ui_test.py` | The screen of a printer with a tool changer: the graphical status screen of `klippy/extras/ili9488_ui.py` drawn into a frame buffer, and the menu of `klippy/extras/display/menu_indx.cfg` run by klippy's menu code against a model of the tool changer. `--preview DIR` writes pictures. Needs klippy's python modules |
| `prusa_model_xcheck.cpp`, `prusa_model_xcheck.py` | Compiles the temperature compensation and the thermal model of a Prusa-Firmware-Buddy checkout and runs random histories through them and through the port, step by step |
| `prusa_xcheck.cpp`, `prusa_xcheck.py` | Links `src/indx_proto.c` with the Modbus server, register structs and FIFO encoder of a Prusa-Firmware-Buddy checkout, and checks it and the register packing of `klippy/extras/indx_head.py` against them |
| `head_sim.py` | A simulated head on a pseudo-tty: bootloader, Modbus registers, load cell stream with its own (drifting, wrapping) clock, a nozzle with the thermal properties that the hotend model assumes (and a reading that can get stuck), temperature compensation, fault and bus error injection |
| `run_sim_test.py` | Runs klippy and a Linux-process micro-controller against `head_sim.py` and checks the behaviour through klippy's API socket |
| `sim.cfg` | The printer config of that run (`kinematics: none`) |
| `gpio_sim.c` | Preloaded into the Linux micro-controller: a GPIO chip with the step, direction and end stop lines of a CoreXY machine (and the buttons of a screen), a frame the head can not leave (a step against a stop is lost and raises the end stop, like a stalled motor), and a clock that does not count the time the process was kept waiting while a motor is enabled |
| `machine_sim.py` | The rest of the machine: docks, the lock of the head, nozzles — and a list of everything that would have been a crash |
| `run_toolchanger_test.py` | Runs klippy and the micro-controller against all of the above and checks tool changes, dock calibration, the hotend model and the menu of the screen |
| `sim_toolchanger.cfg` | The printer config of that run (`kinematics: corexy`) |
| `prusa_sweep_xcheck.py`, `prusa_sweep_xcheck.cpp`, `prusa_scan_xcheck.cpp`, `xcheck_stubs/` | Cuts the sweep analysis and the sweep sequencing of the tool offset measurement out of a Prusa-Firmware-Buddy checkout, compiles them, and runs made-up sweeps through them and through `klippy/extras/tool_offset_sweep.py` |
| `prusa_cyphal_xcheck.py`, `prusa_cyphal_xcheck.cpp` | Builds the libcanard of a Prusa-Firmware-Buddy checkout and the message code that `nnvg` generates from its DSDL files, and checks `klippy/extras/cyphal_can.py` against them, both ways. Skipped (with a note) without `nnvg` |
| `sensor_sim.py` | A simulated tool offset sensor on the CAN FD port of the Linux micro-controller (`src/linux/canfd_port.c`, device named by `CANFD_PORT_DEVICE`): bootloader and application as Cyphal nodes, the sample stream with a delay and a clock of its own |
| `run_tool_offset_test.py` | Runs klippy and the micro-controller against the simulated machine (now with a bed, a load cell that feels it, nozzle offsets and a coil in `machine_sim.py`) and `sensor_sim.py`, and checks the tool offset sensor and the calibration |
| `sim_tool_offset.cfg` | What that run adds to `sim_toolchanger.cfg` |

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
The state of the simulated machine is memory shared with the micro-controller; its file is put
in `/dev/shm` where there is one (as a mapped file on a disk it made the micro-controller wait
while the system wrote it out).

The load cell probe of the tool offset run asks for more: it gives up, as it should, when
samples come late or go missing for some 10ms. That still happens now and then in a simulation
(on a virtual machine that is not given its CPU, for one). `run_tool_offset_test.py` repeats a Z
homing that ends that way and says at its end how often it did; the calibration repeats such a
tool by itself.

What the simulation cannot cover is listed in `coreone/docs/INDX.md`.
