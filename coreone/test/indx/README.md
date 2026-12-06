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
| `prusa_xcheck.cpp`, `prusa_xcheck.py` | Links `src/indx_proto.c` with the Modbus server, register structs and FIFO encoder of a Prusa-Firmware-Buddy checkout, and checks it and the register packing of `klippy/extras/indx_head.py` against them |
| `head_sim.py` | A simulated head on a pseudo-tty: bootloader, Modbus registers, load cell stream with its own (drifting, wrapping) clock, a simple thermal model, fault and bus error injection |
| `run_sim_test.py` | Runs klippy and a Linux-process micro-controller against `head_sim.py` and checks the behaviour through klippy's API socket |
| `sim.cfg` | The printer config of that run (`kinematics: none`) |

`prusa_xcheck` needs `g++` with C++23 support. It was last run against Prusa-Firmware-Buddy
`61ad4820` (2026-12). If it fails to *compile* against a newer checkout, Prusa has moved code
around; if it fails to *run*, the registers or the protocol changed and the port must follow.

The simulation needs the Linux micro-controller build (`run_tests.sh --sim` builds one). The
micro-controller reaches the simulated head through the device named by the `PUPPYBUS_DEVICE`
environment variable (`src/linux/puppybus.c`). `head_sim.py /tmp/klipper_puppybus` runs the
simulator on its own for manual experiments.

What the simulation cannot cover is listed in `coreone/docs/INDX.md`.
