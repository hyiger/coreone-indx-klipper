# CHANGES — modifications to Klipper (GPLv3 §5 disclosure)

`coreone-firmware` is a **modified version of Klipper**
([github.com/Klipper3d/klipper](https://github.com/Klipper3d/klipper), GPLv3), the open-firmware
port for the **Prusa Core One+** (STM32F427 xBuddy + STM32H503 xBuddy-extension). It is based on
upstream Klipper **v0.13.0-699** (`c707dd19214709dc23684b254a68e3bf69e4cfb3`).

Per GPLv3 §5, the significant modifications this fork carries on top of upstream are disclosed
below, with the dates they were made. The full **git commit history** in this repository is the
authoritative, dated record; the summary below is the human-readable index. Upstream Klipper's
copyright notices and per-file license headers are **retained unchanged**; the license
([COPYING](COPYING), GPLv3) is unchanged.

## Core One INDX simulator — 2026-12-29

- The simulator build of the Linux MCU uses scheduled GPIO edge times in
  `src/stepper.c` and a bounded timer backlog in `src/linux/timer.c`.
  The simulator launcher sets the analog monitor limit in
  `klippy/extras/trigger_analog.py` at runtime for its virtual FIFO.
- **A pause of the virtual machine no longer cancels a simulated print.** On a
  Mac three of five demo prints ended with `Trigger analog error: MONITOR`
  while they probed the bed: after a pause of more than 11 ms the simulated
  readings had the force of the present position and the contact had the time
  of its delivery, so such contacts were rejected. Now `src/linux/gpio.c`
  tells the simulated pins when each step was due, `gpio_sim.c` keeps the last
  steps with that time, and a late reading gets the force of its own moment.
  `src/indx_head.c` and `src/trigger_analog.c` time a contact by its reading.
  The pressure in the nozzle and the sensor for tool offsets go by the same
  steps: pauses also spoiled the measurement of pressure advance. The launcher
  lets the head answer after 250 ms (`MAX_RESPONSE_TIMEOUT` in
  `klippy/extras/indx_head.py`, still 50 ms on a printer), and `src/indx_head.c`
  waits as long for the extension board, whose late answer was taken for that
  of the head. `src/trsync.c` bears a pause at the end of a homing move that
  meets nothing, which could end a `G28` with `Communication timeout during
  homing`. A pause while homing or probing now gives the same height as none,
  up to the 100 ms of motion that Klipper queues then
  (`coreone/simulator/probe_stall_test.py` demands that, with pauses of 30 to
  70 ms).
- These changes leave the ordinary Linux MCU and physical board builds
  unchanged. No board needs a reflash.
- **One address for a browser and a slicer (2026-12-30).** Started with
  `--web`, the simulator's container serves a start page, Dockside and
  Moonraker on one port (`coreone/simulator/web.conf`, with nginx). No file
  of Klipper is changed for it.
- **One line starts the simulator (2026-12-30).** `coreone/simulator/try.sh`
  gets a ready-made image, starts it and opens its page. GitHub tests the
  image for ARM64 and AMD64 and publishes what is on `main` as
  `ghcr.io/hyiger/coreone-indx-sim` (`.github/workflows/coreone-test.yaml`).
- **A ready-made PrusaSlicer profile (2026-12-30).** New
  `coreone/slicer/coreone-indx-klipper.ini`, to import in PrusaSlicer, for
  the simulator and for a printer. `make_bundle.py` makes it from Prusa's
  profile and the g-code of `coreone/slicer`, and `make_bundle_test.py` fails
  when it is out of date. The simulator's page offers it with the simulator
  as the printer to send to. No board needs a reflash.

## Platform / HAL
- STM32F427 (xBuddy) + STM32H503 (xBuddy-extension) board support; vendored STM32H5 HAL/CMSIS. — 2026-06
- APB2 full-speed (84 MHz) clock tree, for Prusa hardware parity. — 2026-06-27
- BASEPRI critical sections; a priority-0 IRQ tier reserved for phase-stepping (serial/CAN bumped to 1). — 2026-06/07

## Motion / homing
- StallGuard (sensorless) homing. — 2026-06
- MSCNT rotor-phase, temperature-robust *validated* homing (Prusa-style: coarse StallGuard →
  travel-validate/retry → phase-snap), and native `G28.1` home under a `[gcode_macro G28]` override. — 2026-06 … 2026-06-27
  - **`CALIBRATE_HOMING_SGT` reporting rewritten — the old `MSCNT spread` column could not rank SGT and nearly
    drove two bad config changes (host-side, `mscnt_home.py`; REPORTING ONLY, no homing-behaviour change, NO reflash).**
    `spread = max|offset from the sample's mode|` is an **extreme-value** statistic: one bad landing of N sets the
    whole figure, and since the rotor settles on a quarter-period lattice at a background bad-site rate, the column
    mostly reported whether an outlier happened to appear — it ranked SGT **-2 worst at n=5 and SGT 0 worst at n=15**,
    same axis, same afternoon, cold both times (the ±512 slot just moved). It also measured against the sample's *own*
    mode, not the **persisted cal**, so it answered "do these homes agree" rather than "can live homing snap this" and
    hid an off-lattice cal. Now reports the **unsnappable rate** (`|off| > phase_snap_limit` vs the persisted cal) with
    a 95% interval (rule-of-three at both tails), a **site histogram** (makes the lattice visible), max|offset| demoted
    to labelled raw data, and an explicit **RANKING verdict** — the homes-per-SGT needed to separate the observed best
    rate from the worst (~250 for this machine's ~5% vs ~12%, ~40 min each), so it now says *"NOT RANKABLE at n=N —
    treat the ordering as NOISE"* instead of implying a winner. Recommendation logic (one notch off the premature edge
    = hot margin) deliberately unchanged. Added a second warning from an operator observation neither number can catch:
    **SGT +1 rammed the rail audibly while scoring joint-best** — a dead stall is mechanically repeatable, so a ramming
    SGT can score a *better* landing rate than a clean trip; keep MAX ≤ 0 and never sweep above the premature edge
    unattended. Also corrected a stale header claim ("retry-slower" — never implemented; every retry is byte-identical,
    and `coolstep_threshold:45` gates StallGuard above ~54 mm/s vs `homing_speed` 70). New module self-test pins both
    tail boundaries (rule of three at p=0 and p=1), the ~250-homes figure, and the equal/inverted-rate guards
    (`python3 klippy/extras/mscnt_home.py` → PASS). — 2026-10-18
- Phase-stepping executor: **open-loop** TMC2130 XDIRECT commutation on the F427, plus cogging
  compensation. — 2026-06
- Phase-stepping **per-layer registration fix**: round-robin commutation, position-continuous
  segment chaining (POS-FIT), forward-cursor shaped-trajectory build, D1 host back-pressure,
  D7 teleport tripwire (JUMP counter), firmware min-duration merge. — 2026-07-05
- Phase-stepping **MCU-side input shaping**: the input-shaping convolution moved from the host onto
  the F427 (`phase_shaper.c`); the host now streams raw un-shaped axis trapezoids and the MCU
  convolves + projects to CoreXY in the 40 kHz ISR (`MCU_SHAPE`, default-on/auto, host-shaped path
  retained as fallback). Requires the F427 built **hard-float** (`-mfpu`/`-mfloat-abi=hard`,
  `MACH_STM32F427` only; CPACR enabled early in `armcm_boot.c`; `STACK_SIZE`→2048). Offline
  equivalence gate in `coreone/test/shaper_golden/`. — 2026-08
  - ⚠ **On the gate counts below ("N gates green").** The suite includes `stale_arrival_test.py`, which
    is a *reproduction*, not a fix-check: it passes by **confirming** that an already-elapsed motion window
    still loses its motion (on-time +40.000 mm vs late 0.000 mm) when driven straight at the MCU evaluator,
    which genuinely cannot play a window whose time has passed. That loss is **irreducible** — the host no
    longer *acts on* a dead window (a past-window segment is now neutralised to a hold and the next live
    segment re-anchors — see the entry below, gated by `stale_neutralise_test.py`), which removes the LURCH
    and keeps the loss visible (`xy_trusted=0`, which gates `PRINT_END`'s park), but it cannot retro-play the
    elapsed motion. So `stale_arrival_test.py` stays green as a standing characterization of that limit. The
    takeaway for every "N gates green" count below: it means **N characterization checks hold, not N defects
    fixed** — one of them pins an unrecoverable physical limit, not a bug awaiting a patch. — 2026-10-19
  - Added `coreone/test/shaper_golden/run_all.sh` — the canonical gate runner: it enumerates `golden.py` **plus**
    every `*_test.py`, prints the count it intends to run before running, and fails if it finds none. **Prefer it over
    an ad-hoc `for t in *_test.py` glob**, which silently omits the `golden.py` oracle gate (the MCU-evaluator
    equivalence check — it *does* assert, `sys.exit(main())`), so a glob reports "all green" while never running the
    most important gate. `./run_all.sh -q` prints only failures and the summary. — 2026-10-31
    - **`run_all.sh` now gates the README against the filesystem, and the 16 missing gate rows were written (docs +
      tooling, no functional change).** The README gate table had silently drifted to documenting 6 of 22 gates — a map
      wrong about two-thirds of what it maps. `check_readme_coverage()` fails (exit 3, after the gates themselves pass)
      when a `*_test.py` gate has no backticked row in `README.md` **and**, in the other direction, when a row names a
      `*_test.py` that does not exist (so a future gate deletion drifts the same way and is caught too). `./run_all.sh
      --docs` runs the coverage check alone (instant, no harness build). No layout tolerance: the check keys on gate
      **filenames**, identical in both the overlay (flat `src/`) and fork (`src/stm32/`) layouts, so it is
      layout-agnostic by construction — and the README now carries no path, so it is byte-identical overlay↔fork (the
      expected-seam set drops from three files to two: only `golden.py`'s `ROOT` and `harness.c`'s include still differ
      because those encode where the tree sits). The 16 rows were sourced from each gate's own docstring and final
      PASS line, not recollection; the single table was split into five sections because four gates (`gc_counters`,
      `gc_refreeze`, `gc_watchdog`, `estall_telemetry`) exercise host-side `extras` and never touch the C harness, so
      the old "every sibling drives the same harness" lead-in was false for them. All 22 gates + the coverage check
      green via `run_all.sh` from the fork tree (and the check reproduces the real drift it was built for: the pre-fix
      README fails at 16 missing, the fork's old asymmetric copy at 15). Authored in the overlay (`pfb-klipper`
      `4bbf03771`) per the single-fork inversion rule and folded overlay→fork here. — 2026-11-02
- Phase-stepping engage: **clear the TIM8 NVIC pending latch on re-arm** (Prusa BFW-8383). Clearing
  `TIM8->SR` at re-arm kills the peripheral flag but not the NVIC pending bit (and `armcm_enable_irq` is
  SetPriority+EnableIRQ only, no ClearPending), so a `UIF` latched just before disengage could fire one
  tick early at the next engage → a single mistimed commutation frame. Two `NVIC_ClearPendingIRQ` in
  `phase_exec.c` (`pe_tim8_start`/`pe_tim8_stop`); justified by code inspection, re-engage exercised
  clean on hardware. — 2026-08-30
- Phase-stepping slave-stats diagnostic (host-side, `phase_exec.py`): dropped `seg_dry` from the
  starvation warn condition. An engaged-but-idle ring is dry by definition, so it false-alarmed
  ("position ratchet risk") on healthy manual engages; the honest starved signals
  (`overflow`/`jump`/`refills>0`/`minrep==0`) remain and `dry` is still printed as data. — 2026-08-30
- Phase-stepping trapq **gap-skip / pause-resume XY correctness** (host-side, `phase_exec.py`), after a
  bench move under phase-stepping finished ~65 mm off its mark with every slip counter reading zero:
  - **gap-skip fix** — on a queue-drain resume, find the first *real* move in the drained span and resume
    there instead of past it, so the move is kept rather than dropped. *Hardware-proven* (the head now
    returns on the mark); also offline-gated. — 2026-09-25
  - **`_bridge_gap`** — a multi-minute engaged idle left a ring hole longer than the signed-32 clock window
    (`phase_shaper.c:122`), so the evaluator raised `PE_EVAL_BEFORE` continuously (`lateBEF=65045`, a field
    doc'd "Must be 0"); the hole is now bridged with bounded hold segments. Offline regression gate
    `coreone/test/shaper_golden/gap_bridge_test.py` (180 s hole: 3.15M BEFORE → 0). Fixes the BEFORE storm,
    **not** the motion loss above. — 2026-09-25
  - **STALE late-arrival detector** + a `get_status()` (`gap_skips`/`stale_segs`/`xy_trusted`) that surfaces
    a segment arriving after its clock window as a loud stop-stat rather than a silent XY offset;
    reviewed-and-reasoned (has not yet fired). The `[gcode_macro]` park guards (PRINT_END / PAUSE) now gate
    on `stale_segs` — a deliberate relaxation of the prior unconditional refuse, on operator instruction. — 2026-09-26
  - **park-guard fail-open closed (`PHASE_XY_CHECK`).** Gating the park guard on `stale_segs` alone left a
    hole: a real M600 pause lost XY the *other* way — the MCU-side shaper ran out of history and held while
    the host position advanced (`lateBEF` high, `stale_segs` still 0), so `xy_trusted` read 1 and PRINT_END
    drove an absolute park to a position the machine did not have. Now a `PHASE_XY_CHECK STEPPER=<n>` mux
    command refreshes an on-demand `late_before` cache from the MCU (get_status is Moonraker-polled, too hot
    for a per-read round trip) and `xy_trusted = 0 if (stale_segs or late_before)` — both loss paths feed one
    verdict. printer.cfg calls `PHASE_XY_CHECK` then reads the verdict in the `_PRINT_END_PARK`/`_PAUSE_PARK`
    sub-macros (a gcode_macro's Jinja renders once, so the refresh must precede the read). The failure it
    closes is hardware-observed; the fix itself is reviewed-and-reasoned, not yet exercised by a real paused
    print. — 2026-09-26
  - **re-anchor-during-PAUSE rail strike closed (host-side, `phase_exec.py`).** A gap span longer than
    `GAP_MAX` (1 s) unconditionally set `_reanchor_next`, and a re-anchor rewrites the MCU position origin to
    the host's *commanded* position. When an estall PAUSE parked commanded XY to the park target while the
    gantry physically sat elsewhere (phase-stepping left engaged), each flush re-anchored toward the park
    target — driving the gantry into the rail repeatedly, for minutes, with no gcode and nothing in
    `klippy.log` (only `gap_skips` rising on a live query). Re-anchor is now gated on motion *actually
    crossing* the skipped span (`_span_has_move()`); a pure-idle span is still bridged (telescoping-clock
    invariant) but not re-anchored. Hardware-observed failure. ⚠ Two caveats: (1) where the MCU genuinely
    held a move (the open `lateBEF` case) physical position is no longer snapped to commanded, so that
    desync now **persists** rather than being silently papered over — `xy_trusted` is what must catch it (a
    visible desync over a hidden one plus a rail strike, but a trade); (2) **`lateBEF` is still unfixed** —
    short pauses (M600) should now behave, but a long pause still wants `PHASE_STEP=0`. Not "the phase-step
    pause bug is fixed". — 2026-10-09
  - **idle keep-alive — second rail strike closed (host-side, `phase_exec.py`).** The 2026-10-09 re-anchor fix
    bridged a pure-idle span but still relied on a *flush* to refresh the MCU segment ring; once the toolhead
    went fully idle under an engaged PAUSE nothing refreshed it, so the newest segment aged past the signed-32
    clock window (`phase_shaper.c:122`, 2^31 ticks = 12.783 s) and the evaluator began commanding that
    segment's *start* position — driving Y into the left rail once every ~25 s with the host silent
    (`print_time` frozen, `buffer_time=0`, five lines in `klippy.log`). A reactor timer (`_KEEPALIVE_S` = 4 s)
    now emits a contiguous zero-velocity hold from the ring head to the present whenever ENGAGED and idle,
    keeping the head within 8 s of now; `ra=0` on every hold (re-anchoring here was the *first* strike,
    2026-10-09) and it bridges only to the present, never future-dating (the 65 mm-offset failure, 2026-09-25).
    Offline C-evaluator gate `coreone/test/shaper_golden/idle_keepalive_test.py` (host-silent IDLE drifts
    −9.823 mm → KEEPALIVE +0.000 mm, zero bursts) + `keepalive_unit_test.py` (21 emitter checks); the three
    existing gap/stale/golden gates still pass. ⚠ Deployed to the Pi but **not yet live-validated** on the
    machine (needs G28 + `PHASE_STEP_ON` + a sustained idle). ⚠ The MCU evaluator itself is still defective —
    the 2^32 replay arrives through the in-segment branch, so this host keep-alive is a mitigation, not the
    cure; an MCU-side staleness latch (a separate build+flash, host chat's lane) is still owed. — 2026-10-11
  - **MCU-side staleness latch — second, independent defence (⚠ REFLASH-REQUIRED, F427 firmware + host).**
    The keep-alive above is host-side and cannot cover the host *itself* failing (klippy dies, USB drops, the
    reactor starves past the keep-alive period). `pe_axis_eval` (`src/stm32/phase_shaper.c`) now refuses to
    evaluate once the segment ring has been *uncovered* longer than `PE_STALE_S` (8 s) — returns
    `PE_EVAL_STALE`, and `pe_motor_step` holds. Sticky: only a newly arrived segment clears it, and the clearing
    tick raises `PE_EVAL_REANCHOR` so the commutation anchors to the angle already being driven instead of
    snapping to the new segment's `start_pos` (a slipped pole — what the 2026-10-11 strike sounded like). The
    measured quantity is the length of the current uncovered *episode* (timed from the clock it began),
    deliberately **not** the age of the newest segment — segments are routinely future-stamped (a bridged
    3-minute pause spans 180 s, overflowing 2^32 seven times), so a newest-segment-age metric reads garbage and
    would false-latch a healthy slow move. A new command pair `phase_exec_stale_query`/`phase_exec_stale_state`
    (`src/stm32/phase_exec.c`) surfaces events/latched/age; the host (`klippy/extras/phase_exec.py`) queries it
    in `PHASE_XY_CHECK`, folds `mcu_stale` into `xy_trusted`, and reports a dedicated MCU-STALE status line. The
    host lookup sits in its **own** try/except so a host newer than the firmware loses only the latch's
    diagnostics (`mcuSTALE=n/a(no latch in fw)`), never the shaping. Offline gate
    `coreone/test/shaper_golden/stale_latch_test.py` (10 checks: no-latch drifts −9.823 mm, latch holds
    +0.000 mm and latches at 8.008 s, latch+keep-alive never fires); golden equivalence unchanged (latch never
    reached on a healthy stream). ✅ **HW-VALIDATED 2026-10-12** (reference machine, operator present): an induced
    ring-starvation run (`SET_PHASE_KEEPALIVE PERIOD=30` + ~80 s host silence, klippy alive and observable)
    confirmed engage at ~8 s, position held unmoved through the episode, and a **clean clear with no pole slip** —
    the `PE_EVAL_REANCHOR` edge re-seeded the commutation with zero gantry motion (`snapMAX=0.000 mm`), machine
    still and quiet throughout *including the clear*, `xy_trusted` staying 0 after recovery (a stale episode does
    not auto-forgive — a re-home is required, the intended fail-safe). ⚠ **Scope:** validated for
    engage/hold/clear/no-snap via an induced starvation *with the host alive*; a genuine host **death** (USB drop,
    klippy crash — which would likely also trip Klipper's own "Lost communication with MCU") is a different path
    and stays UNTESTED. The host keep-alive remains HW-validated. ⚠ **Does NOT fix stale late-arrival** — an
    in-band 15–20 s late segment still loses its full travel; the latch only makes that loss *reported*
    (`xy_trusted=0`) rather than silent. Stale-arrival stays OPEN. — 2026-10-11 (HW-validated 2026-10-12)
  - **keep-alive period made configurable — so the MCU latch can be tested at all (host-side,
    `phase_exec.py`; firmware-inert, NO reflash).** The latch above only engages once the ring is
    uncovered past `PE_STALE_S` (8 s), and the host keep-alive exists precisely to stop that ever
    happening — so with both defences live the backstop is unreachable by idling and could only be
    bench-tested. A `keepalive_period` config option (default **4.0**, unchanged behaviour) plus a
    `SET_PHASE_KEEPALIVE PERIOD=` live mux command (mirrored onto the CoreXY slave like
    `SET_PHASE_IDLE`, re-arming immediately so a shortened period takes effect now) let an operator
    lengthen the period past 8 s to deliberately starve the ring and exercise the latch's engage →
    hold → clear. **≥8 s is a TEST-only setting** — the command warns loudly (≥8 s: the latch *will*
    engage and hold, XY commanded during the hold will not happen, re-home after; >5 s: false-latch
    margin) and the period is deliberately **not** clamped below 8 s, since clamping would make the
    latch permanently untestable. ⚠ The load-bearing part: the hold-chunk cap is now **decoupled**
    from the period (`_ka_chunk() = min(period, _BRIDGE_MAX)`), where it used to *be* the period —
    correct only by the coincidence that 4.0 < 8.0. A configurable period breaks that coincidence; a
    naïve 30 s chunk is 5.04e9 ticks (past 2^32) and would corrupt `trel` outright — re-creating the
    rail-strike fault from inside the fix. The timer *cadence* follows `_ka_period`; the segment
    *size* stays capped at `_BRIDGE_MAX` (8 s = 1.344e9 ticks < 2^31). Regression-pinned in
    `keepalive_unit_test.py` (a 30 s period still emits ≤8 s chunks). Also a diagnostic fix:
    `PHASE_SHAPE_STATS` no longer prints `thresh=0.0s | dry=covered` before the first engage (the
    `pe_axes[]` fields are only populated at engage) — it now gates on `bound` and says MCU-STALE is
    unbound, the same reporting-provenance class as `mcuSTALE=0` on a firmware with no latch. This
    does **not** change default behaviour and does **not** make the latch validated — it only makes
    validating it possible; the latch remains bench-only on hardware. — 2026-10-12
  - **XY-trust guard — `xy_trusted` now propagates to the CoreXY slave on every path, including
    fail-closed (host-side, `phase_exec.py`; SAFETY, firmware-inert, NO reflash).** `xy_trusted` is a
    per-object host cache (`_late_before`/`_mcu_stale`/`_stale_segs`) of what is largely **global** MCU
    state — `phase_exec_shape_state`/`_stale_state` report the same `pe_axes[]`/`pe_shape_*` statics
    whichever oid asks. But the caches were refreshed only on the object `PHASE_XY_CHECK` actually
    queried, so the CoreXY **slave** kept reporting `xy_trusted=1` straight through a real staleness
    episode, and an unrefreshed `1` is indistinguishable from a verified one. Observed live 2026-10-12
    right after the latch validation: `stepper_x` read `mcu_stale=2`/`xy_trusted=0` while `stepper_y`
    read `0`/`1` at the same instant. Nothing was at risk only because the live park guards happen to
    name `stepper_x` — the macro's choice of axis, not a property of the guard — so a guard naming the
    slave (or any new one) would read "trusted" through the fault. Same false-trusted-feeds-absolute-park
    family as the 2026-09-26 near-miss. Fix: a `_mirror_trust_to_slave()` helper pushes `_late_before`
    and `_mcu_stale` onto the slave, called on **all four** exits of `cmd_XY_CHECK` — including the two
    fail-closed returns (after the `-1` sentinel is stored) and the no-MCU-shaper return — so the
    invariant is unconditional: after `PHASE_XY_CHECK` returns, both axes carry the same verdict. The
    fail-closed half is the part with teeth (a master that knows it cannot tell, beside a slave still
    claiming `1`, is the same false-trusted guard with extra steps). `_stale_segs` is deliberately **not**
    mirrored — only the master streams, so copying it would invent a fault on the slave. No behaviour
    change on the master. Gates unchanged (`cmd_XY_CHECK` is a gcode handler no golden/gap/stale path
    exercises; full 6-suite re-run green). — 2026-10-12
  - **Saturating 16-bit diagnostic counters — so `lateBEF==0` cannot be a wrapped residue (⚠ REFLASH-REQUIRED,
    F427 firmware + host).** Every diagnostic counter on the shaping path (`src/stm32/phase_shaper.c`,
    `phase_exec.c`) is `uint16_t` and increments *per tick while its own exceptional condition holds* — under a
    40 kHz ISR a sustained episode advances it ~40000/s, so a bare `++` wraps back **through 0 every
    65536/40000 = 1.638 s**. That is a safety defect for exactly one of them: `PHASE_XY_CHECK` grants
    `xy_trusted` on `lateBEF == 0`, and `PRINT_END` then drives an **absolute park to X242 Y211** on that
    verdict. A counter that returns to its own "healthy" value every 1.6 s can therefore authorise a park on a
    position the machine may not have — the 2026-10-09 rail-strike consequence, reached by a route the
    2026-10-11 staleness latch does not cover. Seen for real: on the completed 4 h 10 m print 0001CD
    (2026-10-12) `PHASE_XY_CHECK` logged `lateBEF=0 → xy_trusted=1` and the disengage seconds later logged
    `lateBEF=11631` from the **same** MCU field — it had wrapped between the two reads; and two logged
    **near-misses** came within a hair of a false grant — `lateBEF=57157` on an M600 runout and `lateBEF=65045`
    on a magnet-insert pause, the latter just **490 counts (~12 ms) short of the 65535 ceiling** that reads as
    healthy (`phase_exec.c` lines 642, 1229, 1572). Fix: `pe_cnt_inc`/`pe_cnt_add` inline helpers in
    `src/stm32/phase_shaper.h` saturate at `PE_CNT_MAX` (0xFFFF); all 15 bare `++` sites converted (6 in
    `phase_shaper.c`, 9 in `phase_exec.c`), and the host (`klippy/extras/phase_exec.py`) renders the ceiling as
    `>=65535` via `_cnt()` at all 12 reporting sites including `PHASE_XY_CHECK`. **Saturating, not widening** —
    the fields live in `struct pe_axis`/`struct phase_exec`, and the asymmetry is deliberate and matches the XY
    guard's existing choice: over-reporting costs a re-home, under-reporting costs the frame. The one 40 kHz
    hot-path site (`pe_shape_reanchors`, formerly an unconditional `+=` every tick) is now branched around when
    the edge is 0, so it is *cheaper* than what it replaced; every other site already sat behind an exceptional
    condition. New offline gate `coreone/test/shaper_golden/counter_saturation_test.py` self-calibrates the
    per-tick rate, asserts EXACT below the ceiling, `== 65535` above it, and asserts explicitly that the value
    is **not** the wrapped one (a revert to `++` reported `lateBEF=12287` and the gate named it by cause). All 7
    gates green from the fork tree; target build `+144 B` (F427), the whole size delta and accounted for. ⚠
    **REFLASH-REQUIRED** on the F427; the H503 extension is unchanged. Behaviour-neutral otherwise (counters and
    reporting only, no control path touched). ⚠ Corollary: `dry`/`hold`/`past`/`bef` values in any log captured
    on the *pre-fix* firmware are residues, not counts — the 21-min dry-run `dry=2` in the bringup doc is
    demoted to unproven accordingly. — 2026-10-12
  - **`lateBEF` teardown verdict — stop crying "XY IS SILENTLY WRONG" over a parked tail; plus a GC-pause
    fix for "Timer too close" (host-side, `phase_exec.py` + new `extras/gc_tune.py`; firmware-inert, NO
    reflash).** Two parts, both host-only. **(a)** The disengage banner asserted "XY IS SILENTLY WRONG" on any
    nonzero `lateBEF`, but the real fault needs **two** things — the MCU shaper holding **and** the host
    advancing commanded position while it holds — and the banner asserted the second unconditionally. These
    counters tick in real time whether or not the host is commanding motion, so a parked, stream-idle
    `PRINT_END` tail accrues `lateBEF` with nothing to lose (holding a stationary position is a no-op). That
    false alarm fired for real on the 2026-10-12 A1 print: `PHASE_XY_CHECK` read `lateBEF=0` mid-print, the
    teardown printed `lateBEF=11631`, and every tick of it accrued in the ~14 s after the last move with the
    stream down to 108–176 B/s of pure housekeeping — `net=0.0000 mm`, `JUMP=0`, `snapMAX=0`, `segERR=0`, part
    dimensionally fine. New `_latebef_verdict(lb)` downgrades to benign **only** when measured dormancy accounts
    for the whole count, via a new `_last_motion_wall` (stamped in the flush callback when it actually advanced
    `_raw_last_xy`, seeded at engage, and **mirrored to the CoreXY slave** — only the master flushes, so an
    unmirrored clock reads idle-since-epoch and would downgrade *every* warning on the slave). It fails closed
    three ways: a value at/above `PE_CNT_MAX` is a **bound, not a count** so it can never buy a downgrade (this
    is where it composes with the saturating-counter fix above — `11631 + 7×65536 ticks ≈ 11.76 s`, the honest
    reading the pre-fix wrap hid); the dormancy is discounted by `_LATEBEF_IDLE_GUARD_S` (1.0 s, since the flush
    stamps ahead of execution); and no tick-rate (never engaged) means no credit, so it warns. **(b)** New
    `extras/gc_tune.py`: `klippy.py` runs `gc.disable()` + `Reactor(gc_checking=True)` and collects by hand,
    escalating to a level-2 whole-heap pass once the gen1/gen2 counters cross 10. That pass ran **268.7 ms**
    (2026-10-12) and **258 ms** (2026-09-12); each time klippy sent and read nothing for ~360 ms, then flushed a
    heater soft-PWM update whose clock was already **in the past** (33.8 / 17.4 ms), and `src/gpiocmds.c`
    hands it to `sched_add_timer` with no past-clock check → `sched.c` `try_shutdown("Timer too close")` →
    MCU shutdown mid-print, twice, with every host-load metric clean. On `klippy:ready` the module does
    `gc.unfreeze()` → `gc.collect(2)` → `gc.freeze()` (the unfreeze is **load-bearing**: klippy re-creates the
    `Printer` object in the same process on a restart, so freezing without releasing first would leak an entire
    printer graph per restart). Measured live: level-2 pass **93.3 ms → 0.0 ms**, on-demand now 0.4–0.5 ms. The
    two events bracket an 8× spread in session size yet produced near-identical 258/269 ms passes, so the cost
    is dominated by the long-lived **startup** graph — which is exactly what `gc.freeze()` removes from the walk
    — not accumulated runtime garbage (corollary: "restart klippy between long prints" is nearly useless; the
    10-12 process was only 22.1 h old). The `[gc_tune]` config section lives host-side in
    [coreone-host](https://github.com/packerlschupfer/coreone-host)'s `printer.cfg`, not here. New offline gate
    `coreone/test/shaper_golden/latebef_verdict_test.py` (13 checks: the real A1 case downgrades, a storm with
    no idle tail still screams and still says re-home, the exact tick boundary, the guard discounts, a ceiling
    value warns even after an hour parked, a missing interval warns, and the unmirrored-slave hazard is pinned);
    teeth-checked (forcing the verdict fail-open turns it red, 9 checks). All 8 gates green. Sequenced strictly
    **after** the saturating-counter fix (it reads `PE_CNT_MAX`); firmware-inert, so the `.py` half converges on
    the host independently of any flash (`systemctl restart klipper`). — 2026-10-13
  - **TMC bus-shadow returns per-register benign values — a longstanding latent bug that shut the printer down
    (host-side, `phase_exec.py`; SAFETY, firmware-inert, NO reflash).** While phase-stepping owns the TMC SPI bus,
    `_set_tmc_checks` shadows each driver's `get_register` so a stray read can't collide with the executor's XDIRECT
    stream. The shadow returned **one constant for every register** — `mt.get_register = lambda *a, **k: 0x001f0000` —
    with a comment reasoning that GSTAT's named bits (reset/drv_err/uv_cp) were all zero in that value. True and
    irrelevant: `TMCErrorCheck.__init__` builds `gstat_reg_info = [0, reg_name, 0xffffffff, 0xffffffff, 0]`, so GSTAT's
    `err_mask` is `0xFFFFFFFF` and **any** nonzero value is an unconditional error — the named bits are never consulted;
    and on TMC2130 `clear_gstat` is False, so `_query_register` can't even attempt a clear, it loops three times and
    raises. Triggered on hardware **2026-10-15**: a second `PHASE_STEP_ON` produced
    `TMC 'stepper_x' reports error: GSTAT: 001f0000 → Transition to shutdown state` — where the `001f0000` was this
    sentinel, never read off the bus (recovered via `FIRMWARE_RESTART`; `DUMP_TMC` after showed `GSTAT 00000000`, no
    driver damage). The single constant can't serve both registers: DRV_STATUS **must** be nonzero (`cs_actual=0x1F`,
    since `tmc.py` reads `cs_actual==0` as a driver reset and also raises), while GSTAT must be 0. Fix: a module-level
    `pe_tmc_shadow_get` returning a per-register map (`{'GSTAT': 0}`, default `0x001f0000`), installed in place of the
    lambda. **Longstanding latent bug, not a regression** — the line dates to the original phase-stepping host import
    (`44781f8ee`, 2026-06-21, ~4 months before the counter-saturation/latebef work); safe across many prints because a
    first engage in a fresh klippy session does not hit it, and the exact trigger path for the GSTAT read during
    suppression is still unidentified (the fix is placed at the shadow, the catch-all layer, not at the trigger). New
    offline gate `coreone/test/shaper_golden/tmc_shadow_test.py` replays `tmc.py`'s real `_query_register` control flow
    (not return values — the masks live in `tmc.py`) and has teeth built in: it asserts the old one-constant shadow
    **still** raises on GSTAT and that a plain `0` would raise on DRV_STATUS, so a value-only revert fails loudly.
    Bundled with it (same tip, host-only): a **keep-alive witness** — `_ka_fires`/`_ka_maxlag` in `get_status` and the
    teardown banner (`KA=%d(fires=%d maxlag=%s)`), updated **after** emission inside the protective try/except so a
    broken witness costs the counter, not the hold — which lets `KA=0` be read as "watching and not needed" rather than
    "timer dead" (the first real healthy dry episode measured `maxlag=4.90s/4.00s`, confirming ~3.1 s of margin below
    `PE_STALE_S`=8 s); and a corrected `MCU_SHAPE` comment that previously stated both that MCU shaping was and was not
    the default. ✅ The MCU staleness latch additionally got its **first HW validation under a real event** 2026-10-15:
    both steppers read `latched=0x3` together (the slave mirror the 2026-10-12 bug couldn't exercise). ✅ **RESOLVED
    (2026-10-18): the lateBEF-vs-latch "contradiction" was never one** — the two mechanisms are independent. `covered`
    is set per-impulse, so one tick can be *covered* (an impulse inside a segment → the latch can't arm) **and** *BEFORE*
    (another impulse's lookback straddling off the front of a sparse ring); `phase_exec.c`'s guard excludes STALE but not
    BEFORE. So the latch bounds the *uncovered* episode the signed-32 wrap makes dangerous, while lateBEF *also* counts a
    benign **retention** condition the latch neither sees nor should suppress. The 2026-10-12 A1 print (`lateBEF=11631`
    **with** `MCU-STALE events=2`, `net 0.0000 mm`, `JUMP=0`) was a dimensionally-fine part, not a bypass. Pinned by the
    new `latebef_vs_stale_test.py` gate; `_latebef_verdict` is **vindicated, not retired**. — 2026-10-18
  - **`gc_tune` gains a reactor-latency watchdog, and a diagnostic can no longer cause the pause it reports
    (host-side, `extras/gc_tune.py`; firmware-inert, NO reflash).** The shipped 139-line module always ran a real
    `gc.collect(2)` on `GC_TUNE_STATUS` and had no `COLLECT`/`RESET` handling — and since Klipper silently ignores
    unrecognised gcode params, a `printer.cfg` whose `PRINT_END` calls `GC_TUNE_STATUS COLLECT=0` (as the live host
    config does) got a full generational collection **with heaters live** — the exact ~260 ms pause family behind both
    "Timer too close" shutdowns. The rewrite (340 lines) makes `COLLECT=0` and `RESET=1` run **no** collection, and adds
    a watchdog that measures reactor lateness against the **deadline** (not the previous fire) and re-arms from **now**
    (so a stall can't owe a burst of catch-up fires), with cumulative buckets, a warn-once, context capture (print
    state / sd_pos suppressed when not printing / print_time), and a `get_status` headline for Moonraker. New offline
    gate `coreone/test/shaper_golden/gc_watchdog_test.py` pins both latency traps, the no-collect contract for
    `COLLECT=0`/`RESET=1`, the warn-once, and the stale-sd_pos suppression. The `[gc_tune]` config section stays
    host-side in [coreone-host](https://github.com/packerlschupfer/coreone-host). All 10 shaper gates green from the
    fork tree; the MCU half is unchanged, so the published F427 assets and their reflash status are untouched by this
    tip. — 2026-10-18
    - **`GC_TUNE` exposes read-only allocation counters in `get_status` — the gen-2 stall mechanism is now observable
      mid-print without triggering it (same file; OBSERVABILITY, no behaviour change, NO reflash).** The stall's
      mechanism is the *cost* of a gen-2 collection pass, and that cost can only be measured by **running** a pass
      (`GC_TUNE_STATUS COLLECT=1`, ~93–240 ms here) — doing that mid-print makes the instrument the fault, so the only
      live signal was `late_max_ms`, the *consequence* not the mechanism. Three new fields, all read-only and
      **non-collecting** (neither `gc.get_count()` nor `gc.get_stats()` traverses or collects): `gc_counts`
      (`list(gc.get_count())` — ⚠ only `[0]` is an object count, allocations-minus-deallocations since the last gen-0
      collection: allocation **pressure**, not heap size. `[1]`/`[2]` are **collection counters** — gen-0 collections
      since the last gen-1, gen-1 since the last gen-2 — NOT object counts; an earlier description of all three as
      "pressure per generation" was wrong [corrected with `24f904a00`]), `gc_collections` (cumulative passes per generation from
      `gc.get_stats()` — `gc_collections[2]` answers "has a gen-2 pass even run yet", which lateness cannot), and
      `gc_uncollectable` (objects GC gave up on — a **leak canary**, must stay flat). `gc.get_count()` is a plain tuple
      read, kept **uncached** so pressure is instantaneous; `gc.get_stats()` builds three dicts and is throttled behind
      `_STATS_TTL = 1.0` (`get_status` is hot — Moonraker polls it several times a second — so an unthrottled call
      would add allocation pressure to the exact hot path this module exists to measure) and **wrapped** so
      instrumentation can never break a status query. New gate `coreone/test/shaper_golden/gc_counters_test.py`
      (6 arms; **ARM C** pins that a status query NEVER collects — else the observability patch becomes a source of the
      stall it observes — and ARM D pins the throttle; teeth-verified against the pre-patch blob at 13 failures). **All
      17 shaper gates green** from the fork tree; MCU sources byte-unchanged → host-only, no reflash. **This is the
      instrument, not the fix:** the periodic-re-freeze repair is not written — `gc_uncollectable` is the canary for the
      leak that fix will carry (re-freezing makes frozen-then-dead objects unreclaimable). Authored in the overlay
      (`pfb-klipper` `46276840b`) per the single-fork inversion rule and folded overlay→fork here. — 2026-10-31
    - **`gc_tune` re-freezes periodically so the level-2 pass cost stays flat — the repair the counters were the
      prerequisite for (same file; BEHAVIOUR CHANGE, firmware-inert, NO reflash; ✅ HARDWARE-VALIDATED 2026-11-01, 3/3 — see below).** The
      at-ready freeze only fixed the startup graph; post-ready allocation stays under the collector, so the gen-2 pass
      cost climbs back during a print (measured offline **0.83 → 5.41 ms** over five rounds without re-freeze; flat
      **0.80–0.84 ms** with it). The mechanism costs nothing *by construction*: freezing an uncollected heap would make
      its cyclic garbage permanently uncollectable, and calling `collect(2)` ourselves mid-print **is** the 258–269 ms
      stall — so instead a 2 s poll watches `reactor.get_gc_stats()[2]` (reactor.py already collects by hand and records
      each level's eventtime) and calls `gc.freeze()` right after a level-2 pass it did **not** pay for. **The module
      itself never collects.** Three measured properties back it: `gc.freeze()` is O(1) (0.004 ms at 800k objects), a
      freeze resets `get_count()` so escalation restarts and passes get *rarer*, and the first post-ready pass lands
      after ~48k allocations (no unprotected window). `GC_RECLAIM` keeps a **hard refusal while printing** (its ~125 ms
      cost is precisely the documented "Timer too close" failure of 2026-09-12/2026-10-12; `FORCE=1` overrides when the
      heaters are known off); the re-freeze timer re-arms from `monotonic()` so a stall cannot queue a burst of
      catch-up polls. New status fields `refreeze`/`refreeze_available`/`refreezes`/`refreeze_frozen_added`/
      `refreeze_last_ms`; **`refreeze_frozen_added` is the LEAK BOUND** — every re-frozen object is permanently
      uncollectable if it later becomes a reference cycle, so it is the number to watch against klippy RSS, not a
      success metric. New gate `coreone/test/shaper_golden/gc_refreeze_test.py` (**ARM B** pins that the poll calls
      `collect()` zero times across 40 ticks; teeth-verified against the pre-patch blob) + `gc_counters_test.py` updated;
      **all 18 shaper gates green** from the fork tree; MCU sources byte-unchanged → host-only, no reflash.
      ✅ **HARDWARE-VALIDATED 2026-11-01 — 3 of 3 durability prints passed the full bar** (operator at the machine; see
      the pass bar below, every criterion met on all three). Closing level-2 pass **1.3 / 0.9 / 1.4 ms** (prints 1/2/3)
      against **93.4–93.6 ms** at-ready pre-freeze on the same instances and the **188.2 / 258 / 269 ms** that killed
      prints — the mechanism holds the pass cost at the post-freeze baseline over 4.15 h. The three samples are
      INTERNALLY CONSISTENT with a prediction registered *before* print 3 ran: print 3 (cold, fresh process) matched
      print 1 (cold) at 1.4/1.3 ms rather than continuing print 2's warm 0.9 ms, because the restart reset the permanent
      generation — three measurements, not three absences of failure. `late_max_ms` 17.562/13.138/17.383 (all < 50,
      `late_over_100ms`==0), `gc_uncollectable`==0, no "Timer too close"; RSS flat while `refreeze_frozen_added` rose
      (much frozen, nothing leaked). **Pre-registered hardware gate** (the single normative pass bar this validation was
      judged against — quote THIS, not a restated copy), ALL required and ALL met: **(1)** `refreezes > 0` — else inconclusive,
      the mechanism was never exercised; **(2)** `gc_collections[2]` must **ADVANCE**, with `refreezes` tracking it
      ~1:1 — *not* hold at baseline (an idle machine satisfies "at baseline" trivially, so that criterion cannot fail);
      **(3)** `late_max_ms` < 50 and `late_over_100ms` == 0; **(4)** `gc_uncollectable` == 0 and no "Timer too close";
      **(5)** klippy RSS bounded — ~108 MB at deploy with a few hundred kB of idle jitter (no single VmRSS reading is a
      precise baseline), so the leak criterion is **sustained monotonic growth over a print alongside rising
      `refreeze_frozen_added`**, never a single delta; **(6)** run in the **normal default config** (no phase-step
      toggle, which would confound); **(7)** sustained over **3 prints ≥ 2 h**. Also corrects three doc errors in this module's status
      comments that earlier framing (including the `46276840b` entry above, now fixed) had carried: only `gc_counts[0]`
      is an object count ([1]/[2] are collection counters); `gc` is disabled in klippy so there are **no automatic
      passes** and `gc_automatic` reads 0 by design; and the leak is frozen-then-dead **reference cycles** specifically
      (ordinary dead objects refcount away while frozen — measured 202.4 → 11.6 MB), not dead objects in general.
      Authored in the overlay (`pfb-klipper` `24f904a00`) per the single-fork inversion rule and folded overlay→fork
      here. — 2026-10-31
    - **`gc_tune` gains a NEVER-RESET session high-water for the worst reactor stall (same file; host-only, no
      reflash).** `PRINT_START` calls `GC_TUNE_STATUS RESET=1`, so every `late_max_ms` figure is per-print: on
      2026-11-10, after 4 d 6 h of uptime spanning several prints, `late_max_ms` read *lower* than three days earlier
      because the stats had been zeroed between — a worst-case that falls while uptime grows, which is exactly the
      signature of a reset hiding a slow degradation. New `late_max_session_*` fields, fed from the same watchdog
      sample (so the two can't disagree) and deliberately reachable by **no** `RESET=` argument — a high-water a macro
      can zero is not one. ⚠ Scope stated precisely: "since the last klippy *restart*", not process-lifetime (a
      `FIRMWARE_RESTART` rebuilds the GCTune and starts the mark at 0). The session fields are created in `__init__`
      (via `_wd_session_init`), **not** lazily at arm-time — a prior lazy version raised `AttributeError` from
      `get_status()` on a `watchdog:False` config, which webhooks turns into an unhandled-exception shutdown (a Mainsail
      subscribe would have shut the printer down). Gate `gc_session_highwater_test.py` (incl. ARM E: the no-samples-yet
      branch must still surface the session mark); `gc_counters_test.py`'s fake reverted to mimicking `__init__` only
      (an earlier "fix" had taught it to call `_wd_session_init`, silencing the detector instead of the fault). Already
      live on the Pi (host-only). Authored in the overlay (`pfb-klipper` `801803459`) per the single-fork inversion
      rule and folded overlay→fork here. — 2026-11-10
  - **Engage-path GSTAT race closed + a failed-engage unwind (host-side, `phase_exec.py`; SAFETY, firmware-inert, NO
    reflash).** A second, distinct route to the same "TMC reports error: GSTAT" shutdown as the 2026-10-15 bus-shadow
    bug — this one in the *enable* path. The engage issues `SET_STEPPER_ENABLE`; `tmc.py` answers the enable-line
    change with a **queued** `register_callback(enable_disable_cb)`, and `_do_enable` → `echeck_helper.start_checks()`
    reads GSTAT **synchronously** before arming its timer. The register shadow used to go up ~100 lines later with
    reactor yield points between, so the queued callback could land while `get_register` was shadowed but `start_checks`
    was still live — reading the shadow's GSTAT, which Klipper masks `0xFFFFFFFF`, can't clear on a TMC2130, and raises →
    shutdown (the engage that died on 2026-10-15 has a Stats line between its two "Run Current" lines; the survivor does
    not). Fix by **ordering**: `_set_tmc_checks` gains `regs=` so the engage shadows `start_checks` **before**
    `SET_STEPPER_ENABLE` and the registers later — the fatal combination (registers shadowed, checks live) is now
    unreachable by construction, not merely unlikely. Plus a **failed-engage unwind**: `cmd_TRAPQ_ENGAGE` is now a thin
    wrapper whose `_engage_undo` ledger **doubles as an arming flag** — it stays `None` through the re-entry guard, so a
    double `PHASE_STEP_ON` (or mid-print `CALIBRATE_PHASE_COGGING`) that raises while an earlier engage is still
    streaming does **not** restore the bus underneath it (an earlier draft restored unconditionally and had exactly that
    worse-than-the-race bug — the two commits are inseparable). A partial engage now restores the checks and clears
    `direct_mode` (motors enrolled in the ledger **before** the write, since `set_register` can raise *after* the flip
    lands — otherwise a failed axis is left silently in `direct_mode`, accepting step/dir without moving until
    `FIRMWARE_RESTART`). New gates `tmc_enable_race_test.py` (asserts checks are shadowed no later than the registers at
    every point, reproduces the one-constant shadow to prove teeth) and `engage_unwind_test.py` (a failed engage clears
    `direct_mode`, a raised-but-landed write is still unwound, the re-entry guard can't reach into a running print); the
    independent `latebef_vs_stale_test.py` resolves the lateBEF caveat above. **All 13 gates green** from the fork tree.
    ✅ **Validation status, plainly:** the **engage path was exercised on hardware** (2026-10-18, operator present):
    a clean engage/disengage at bed centre — no motion, no GSTAT trip, `direct_mode` cleared on both motors, no
    shutdown — and the operator **visually confirmed the gantry held** (the reported figures are all *commanded*
    position, so a physical snap would not show in them; his eyes are the discriminating instrument). Two honest
    limits remain: that engage ran under the FAST interleaving (no reactor pass landed mid-engage — the 2026-10-15
    *survivor* path), so it establishes that the rewrite does not break the normal path, **not** that the race is
    reproduced-and-fixed — the race is closed **by construction** (`start_checks` shadowed no later than the
    registers) and covered by `tmc_enable_race_test.py` (incl. the source call-site order), not by a reproduced
    failure; and the failed-engage **unwind path did not fire** (nothing failed), so it rests on
    `engage_unwind_test.py` alone. — 2026-10-18
  - **Disengage now clears the stale `homed_axes` flag (host-side, `phase_exec.py`; makes the mandatory re-home
    ENFORCEABLE, firmware-inert, NO reflash).** `PHASE_STEP_OFF` detaches the CoreXY itersolve and re-bases the
    open-loop XY position — which is exactly why the disengage banner **demands** a G28 — but the step-gen restore
    path (reached from both disengage and `PHASE_EXEC_STOP`) re-bases position via `th.set_position(th.get_position())`
    without homing or clearing the homed flag, so `homed_axes` still read `'xy'` afterwards. Nothing enforced the
    required re-home: a macro gating on `homed_axes` got a **stale-true**. Fix: `th.get_kinematics().clear_homing_state("xy")`
    after the re-base (the canonical clear path, same call `force_move`/`safe_z_home`/`stepper_enable` use; drops
    `homed_axes` to `''` or `'z'`). `"xy"` only — disengage perturbs only the CoreXY motors, Z is untouched, so no
    needless Z re-home; and **unconditional** — the re-base runs regardless of `net`, so a net-conditional clear would
    re-introduce the stale-true in the `net==0` case (exactly the clean-run signature). **Follow-up (same path, made
    observable):** the re-base and the clear used to share ONE bare `except: pass`, so a re-base failure silently
    **skipped** the clear — the worst case, since a failed re-base makes the XY reference *less* trustworthy, exactly
    when you don't want the axis left marked homed. They are now **independent** try blocks (the clear runs regardless;
    fail-safe is "unhomed", never "still homed"), and each **logs its consequence** instead of swallowing (re-base →
    "Internal error in stepcompress", restart; clear → `homed_axes` is STALE-TRUE, re-home). Both still swallow rather
    than raise — a disengage must complete or it strands `direct_mode` on the drivers (a silently-dead axis) — but
    they now say so. That also makes the hardware check **two-directional**: "clear worked" and "clear never reached"
    no longer both produce an empty log. New offline gate `disengage_clear_homing_test.py` (6 arms, 19 checks — the
    independence arm pinned, each failure distinguishable, engage direction never clears; teeth-verified against the
    real pre-fix blob). No behaviour change when nothing fails; **all 14 gates green**. ✅ **Validated on hardware**
    (2026-10-19, operator present; Pi at `ce3c19fab`, phase_exec blob `333cff2a`): a supervised engage →
    `PHASE_STEP_OFF REHOME=0` dropped `homed_axes` `'xyz' → 'z'` — XY cleared, Z left homed (observed: no needless Z
    re-home), the exact `"xy"` the gate asserts. **Reproduce with `REHOME=0`:** `PHASE_STEP_OFF` defaults `REHOME=1`
    and runs a full G28 right after the disengage, which re-homes everything back to `'xyz'` (Z lifted) inside the same
    macro — the clear *does* fire but is overwritten in-macro, so a plain `PHASE_STEP_OFF` will mislead you into
    thinking it failed. The except-split made the result two-directional: zero `RE-BASE failed` / `STALE-TRUE` /
    tracebacks across two engage/disengage cycles is a *real* negative, not an empty log. This run exercised the
    **normal path only** — the failed-re-base and failed-clear branches never fired (nothing failed), so their
    evidence remains `disengage_clear_homing_test.py`, not this run. — 2026-10-19
  - **Stale-arrival: the host no longer *acts on* a dead window — past-window segments neutralised, next live
    segment re-anchors (host-side, `phase_exec.py`; firmware-inert, NO reflash).** When a motion-carrying
    segment's clock window has already elapsed beyond `_stale_slack`, emitting it is what turns a loss into a
    **lurch**: the MCU either drops it (lost) or freezes at the segment *endpoint*, which at the gantry is an
    instantaneous jump (measured as the 40 mm event — the class that rams a rail). The fix **neutralises** it
    instead — strips velocity/accel and sends it as a HOLD carrying only its own start position — and sets a
    new `_stale_reanchor` flag so the next segment that still carries motion re-seeds the MCU phase origin
    (`reanchor=1`); the flag is cleared on engage. **Why neutralise and not skip** (the obvious fix is wrong):
    dropping the send punches a HOLE in the ring, and the emitter's contract is that clocks **telescope** —
    each segment's `start_clock` is the previous one's exact end clock, which `pe_axis_eval`'s forward cursor
    requires, and whose signed-32 compare goes garbage past 12.783 s @168 MHz. A hole is exactly what produced
    the 3,151,364-event `PE_EVAL_BEFORE` storm. Neutralising keeps `start_clock` and duration **identical**, so
    the ring stays contiguous while the window commands nothing (a late HOLD is harmless — that is why the
    staleness counter only ever counted segments carrying velocity/accel). The re-anchor is **load-bearing, not
    cosmetic**: after a neutralised run the MCU sits at the held position while the host's belief has advanced,
    and without re-seeding it would cross that difference in one segment interval — reintroducing the exact
    lurch. **Three honest limits.** (1) It does **not** recover the lost motion — an elapsed window is
    unrecoverable; what it removes is the lurch, and it keeps the loss **visible** (`xy_trusted=0`, re-home
    demanded). "Stale-arrival solved" would be false; "the host no longer acts on a dead window" is true.
    (2) **Not hardware-validated**: deployed and loaded (Pi `phase_exec.py` blob `940c3312`, klippy ready, zero
    tracebacks, object responding), but a dead window cannot be forced on demand, so the trigger path has never
    fired on the machine — evidence is the gate plus the ordering argument, the **same standing as the TMC
    enable-race entry** above; cite the gate, not a hardware run. (3) `stale_arrival_test.py` still prints
    "STALE-ARRIVAL REPRODUCED … lost 40.000 mm", and that is **correct** — it drives the MCU evaluator, which
    genuinely cannot play an elapsed window, so it stays a characterization check, not a regression. New gate
    `stale_neutralise_test.py` (7 arms, 22 checks), teeth-verified against the real pre-fix blob `333cff2a`
    (5 failures = exactly this fix's own assertions — velocity not stripped, no re-anchor, old log wording —
    while the contiguity, counting, slack, late-hold and inert-when-slack-0 arms still pass there, so the gate
    discriminates this change and nothing else). **All 15 gates green** from the fork tree; MCU sources
    byte-unchanged → host-only, no reflash. Authored in the overlay (`pfb-klipper` `feature/9b-h503-rs485`
    `8a0fad519`) per the single-fork inversion rule and folded overlay→fork here. — 2026-10-26
  - **lateBEF trust guard closed — a non-benign MCU lateBEF seen during a report now actually drops
    `xy_trusted` (host-side, `phase_exec.py`; SAFETY, firmware-inert, NO reflash).** `xy_trusted` is
    `0 if (stale_segs or late_before or mcu_stale)`, but the inputs were **not symmetric**: `_stale_segs` is
    host-side and counted as it happens, so it drops trust immediately, whereas `_late_before` is MCU-side and
    **cached**, written in exactly one place (`cmd_XY_CHECK`). The teardown report read lateBEF fresh from the
    MCU to render its banner and then **discarded the verdict** (`_benign, latewarn = …`), so a run could PRINT
    "XY IS WRONG" while `xy_trusted` still read `1` — the same **fail-OPEN** shape as the 2026-09-26 incident,
    where `stale_segs=0 → xy_trusted=1` let `PRINT_END` drive an absolute park to X242 Y211 on a position the
    machine did not have. (That is why the earlier "SILENTLY WRONG" wording could not be fixed by rewording —
    on this path it was *true*.) Fix: `_adopt_latebef(lb, benign)` adopts a **non-benign** lateBEF into
    `_late_before` and mirrors it to the CoreXY slave (a fail-closed verdict must propagate), so the banner and
    `xy_trusted` agree; it persists until the next ENGAGE (which zeroes the caches), landing the untrusted
    verdict in the idle window where the park guard actually reads it. A **benign** lateBEF is deliberately NOT
    adopted — the parked-tail case is real and common (2026-10-12: lateBEF=11631 accrued entirely after the
    last move, part dimensionally fine), and adopting it would invent a fault and make `PRINT_END`'s park guard
    skip for nothing. ⚠ **Scope qualifier (not overstated):** this closes the guard *where a report queries the
    MCU*, not continuously — outside a report, `xy_trusted` still only tracks lateBEF after a `PHASE_XY_CHECK`
    refresh, so an unrefreshed `1` proves nothing. Gate `latebef_verdict_test.py`: the `"SILENTLY WRONG"`
    assertion was **moved** to the new semantics (must say XY IS WRONG, must NOT say SILENT, must name
    `xy_trusted` and `PHASE_XY_CHECK`) — moved, not relaxed, and commented so nobody later reads it as a
    weakened test — plus new arms pinning `_adopt_latebef` (non-benign adopted, benign not, `lb==0` never).
    **All 15 gates green** from the fork tree; MCU sources byte-unchanged → host-only, no reflash. Not
    hardware-reproduced (the trigger cannot be forced on demand); evidence is the gate plus the real 2026-09-26
    incident shape, the **same standing as the TMC enable-race entry**. Authored in the overlay (`pfb-klipper`
    `7d6af503b`) per the single-fork inversion rule and folded overlay→fork here. — 2026-10-26
  - **Teardown diagnostics snapshot the MCU counters BEFORE the disengage stops its own keep-alive (host-side,
    `phase_exec.py`; REPORTING ONLY, no behaviour change, NO reflash).** `cmd_TRAPQ_DISENGAGE` stopped the keep-alive as
    its first action and read the shape/stale counters only after, so the teardown reported a small window it had just
    created. New `_counter_snapshot()` reads the counters FIRST, before the keep-alive stop; `_report_shape_stats(…,
    snap=…)` reports the snapshot, falls back to a live query for standalone `PHASE_SHAPE_STATS`, and **warns** rather
    than silently using the old contaminated read if the snapshot fails. ⚠ It does **not** keep the keep-alive live
    through the unwind — only *when* the counters are read changes, not teardown behaviour. New gate
    `disengage_snapshot_test.py` (7 arms; **ARM B** pins the snapshot-before-stop ORDER). ⚠ **Scope, corrected (do not
    over-read this):** this was first believed to fix the end-of-print "XY IS WRONG" cry-wolf. It does **not** — the
    disengage window is only ~198 of the ~39135 observed ticks (0.5%); the false alarm recurred with this live. The
    banner fix is the **next** entry (`ebeb0d7f2`). This commit is still correct and is **KEPT, not reverted** — and is
    now load-bearing for a different reason: its pre-teardown snapshot is what lets the verdict read the MCU dry age
    without an extra round-trip on the disengage path. Authored in the overlay (`pfb-klipper` `cf56e8f86`) per the
    single-fork inversion rule and folded overlay→fork here. — 2026-11-01
  - **The end-of-print "position desynced / XY IS WRONG" cry-wolf fixed, properly — lateBEF credited against the MCU's
    own DRY EPISODE (host-side, `phase_exec.py`; REPORTING ONLY, no behaviour change, NO reflash; ⚠ deployed but
    UNVALIDATED).** `_latebef_verdict` excused a nonzero lateBEF only if `now − _last_motion_wall − 1 s guard` covered
    it — but lateBEF accrues at `tick_hz` for exactly as long as the ring is dry, so accrual == dormancy *by
    construction*, and the guard then demanded `dormancy ≥ dormancy + 1 s`: **structurally unsatisfiable for the parked
    tail it was written for.** Worse, `PRINT_END`'s park move stamped `_last_motion_wall` ~1 s before the teardown, so
    `idle_s` read 0.0 and credited nothing → false "XY IS WRONG" at every print end, which `_adopt_latebef` then turned
    into `xy_trusted=0`; the *same* counter was ruled benign 51 s later once nothing had flushed, i.e. the verdict was
    **time-of-asking dependent**. Fix: credit lateBEF against the MCU's own dry episode (`x_age`/`y_age` — the window
    the ticks accrued in, in the same clock they are counted in, so no flush-lead correction and no guard), resolved
    from the `cf56e8f86` snapshot (no extra round-trip) with a live fallback. **Fail-closed:** benign only if the last
    flush was at/before the episode start (`_last_motion_wall ≤ now − dry_s`); a stamp *inside* the episode is motion
    commanded-and-held = real loss, still flagged. Plus a still-time accumulator (`_latebef_still_sum`, banked per
    flush, reset only on `lb==0`/engage, mirrored to the slave) that closes a related fail-open on the dormancy
    fallback. Saturated counters stay un-creditable (the 11631 lesson). New gate `latebef_stilltime_test.py` (10 arms;
    **ARM H** is the real-data arm — print 3's verbatim `lb=39135`/`dry=0.98 s` must be benign AND the same input
    *without* `dry_s` must still flag; **ARM C** pins time-of-asking independence at +1/+3/+10/+51/+300 s, which the
    pre-fix blob fails `[F,T,T,T,T]`). **All 20 gates green** via `run_all.sh`; MCU sources byte-unchanged → host-only,
    no reflash. ⚠ **Fired on print 4 (2026-11-01) but it credited a REAL loss as benign — a latent FAIL-OPEN, now
    closed.** The teardown credited `lateBEF=32275` to the MCU's own 0.81 s dry episode and printed no "XY IS WRONG" —
    but the gantry had not parked (the segment-duration truncation below), so "nothing was lost" was false. Root of the
    mis-credit: this fix credits lateBEF against the **current** dry episode, and its fail-closed check
    (`_last_motion_wall <= now − dry_s`) can PASS while the ticks and the loss belong to an **earlier** long episode
    that already closed — `dry` only ever shows the current one. Same attribute-to-the-wrong-window shape as the
    diagnoses around it, this time inside the repair. **Closed 2026-11-02 by `5fc763dd9` (the latch VETO):** if the MCU
    staleness latch fired at all during the run (`events > 0`), or its count can't be read (`None` — *unknown is not
    zero*, fail-closed), NO benign path may credit the ticks; `events` is resolved from the same stale payload as
    `dry_s` at the same instant so veto and credit can't disagree about which run they describe. Gate
    `latebef_latch_veto_test.py` (5 arms): **ARM A** is print 4 verbatim (`lb=32275, dry=0.81 s, events=2`) → NOT benign
    (teeth: the pre-veto code called that real loss benign); **ARM D** keeps the benign path reachable at `events=0`, so
    the veto can't later be "fixed" into unreachability and resurrect the every-PRINT_END false alarm. ✅ **SHIPPED +
    DEPLOYED; logic covered by ARM A only; HARDWARE EXPOSURE NIL by construction.** `_latebef_verdict` short-circuits
    `if not lb: return True` *ahead* of the veto, and `lateBEF==0` on a healthy machine (the truncation is fixed), so
    the veto is UNREACHABLE on a healthy print — not merely dormant. A "banner stayed silent" result therefore confirms
    only the plumbing (the event count resolves without throwing), NEVER the veto decision; the veto's only test is
    ARM A, and exercising it on hardware would mean deliberately starving the ring (not done). There is deliberately no
    hardware-validation line for it. **Residual, coherent:** `MCU-STALE
    events=2` was **ONE** uncovered episode counted **per-axis** (`events = x_events + y_events`; on CoreXY both axes
    read the same ring; `dry X=Y` identical = one shared episode); the "2×8 s" framing is retired as mis-framed. ⚠ **The
    ≥8 s PRINT_END episode is now root-caused — see `78bcbfdf8` below — to the segment-duration truncation, NOT the
    keep-alive race.** The `_keepalive_event` "no idling can reach the backstop with both defences live" claim was FALSE
    for *that* reason; an earlier revision of this changelog attributed it to a keep-alive race and called it fixed by
    `dac9428b7` — that was wrong (that fix is inert; see its entry). A separate pending fix will report the per-axis
    split (`x=1 y=1`) instead of a summed "events" count. (The summed presentation carried a one-episode event as a
    two-episode mystery for a day — the reusable shape: arithmetic/counters that check out but are attributed to the
    wrong window or unit, refuted only by measurement.) Authored in the overlay (`pfb-klipper` `ebeb0d7f2`) per the
    single-fork inversion rule and folded overlay→fork here. — 2026-11-01
  - **Keep-alive emitted at HALF the period — the MCU-latch race had ZERO margin (host-side, `phase_exec.py`; SAFETY,
    firmware-inert, NO reflash; ⚠ deployed but UNVALIDATED).** The keep-alive bridges the segment ring during idle so
    the MCU staleness latch (`PE_STALE_S` = 8 s) never fires — but emitting at the FULL period gave a worst-case
    first-emit latency of **2 × `_ka_period` = 8.0 s** (the lag must climb from 0 to the threshold = one period, and
    the timer only *checks* each period, so a tick can land just under = another period) against the **8.0 s**
    threshold: **0 s margin**, so the latch could fire before the first bridging hold ever landed. That is the ≥8 s
    uncovered PRINT_END episode measured on print 3, and — this unifies two findings previously filed as
    *incommensurable* — the **same** 4+4-vs-8 collision as the pause-side `maxlag 7.59 s vs latch 8.0 s` already on
    record: **one** cause, not two. Fix: `_KA_EMIT_FRAC = 0.5` emits a bridge at half the period → worst case
    **1.5 × `_ka_period` = 6.0 s, i.e. 2.0 s of margin**. ✅ **Steady state UNCHANGED** (after an emit `t0 := est`, so
    lag restarts ~0 and the next tick sees `lag == _ka_period`, clearing either threshold — one emit per tick before
    and after, only the FIRST-emit latency moves, so no new MCU traffic); `_BRIDGE_MAX` (8.0) still bounds a single
    span, and `SET_PHASE_KEEPALIVE` above 8 s still reaches the latch (period 10 → worst 15 s), so the documented test
    knob survives. **Found from data already on disk** — print 3's teardown carried `KA=0(fires=3732 maxlag=-0.40s)`,
    i.e. the timer ran throughout but emitted ZERO segments (correct while printing, the toolhead buffers ahead), which
    is why the first-emit latency the old comment leaned on had **never once been exercised**. ⚠ Also **corrects a
    FALSE comment** (not merely optimistic): the old `_keepalive_event` note "with both defences live no amount of
    idling can exercise the backstop" — idling is precisely what exercised it; the correction carries the arithmetic
    beside the constant. New gate `keepalive_margin_test.py` (4 arms; **ARM A** recomputes the worst case from the live
    constants and reads `PE_STALE_S` out of the MCU header rather than hardcoding 8.0, so any later edit raising
    `_ka_period`/`_KA_EMIT_FRAC` or lowering `PE_STALE_S` reopens the gap and FAILS; it defaults a missing
    `_KA_EMIT_FRAC` to 1.0 so the pre-fix blob reports `worst 8.0 s, margin 0.0 s` and fails). The gate finds the header
    via a recursive `src/` search (`_find_shaper_h`) so it survives both the flat overlay layout and the fork's
    `src/stm32/` nesting — a first cut hardcoded `src/phase_shaper.h` (overlay-only) and FAILED in the fork tree, caught
    by `run_all.sh` before it shipped and re-folded to the search. `keepalive_unit_test.py` updated — two assertions
    encoded the old full-period rule (the zero-margin design itself); retargeted below the new boundary AND a case
    added pinning the boundary FIRES, so it is held from both sides, not relaxed to match. **All 21 gates green** via
    `run_all.sh` **run from the fork tree**; MCU sources byte-unchanged → host-only, no reflash. ⚠ **INERT — this is
    NOT the fix for the PRINT_END episode (determined on print 4, 2026-11-01).** The teardown showed `KA=0` with
    `maxlag` never reaching even the *old* 4 s threshold, so lowering it to 2 s changed nothing — the gate it loosens is
    never hit on this path. The 4+4-vs-8 zero-margin computation is correct *as arithmetic* but describes a threshold
    crossing that does not occur; the real cause is the segment-duration truncation (next entry). **Kept, not reverted:**
    a lower emit threshold can only ever fire *sooner*, it is harmless, and `keepalive_margin_test.py` still guards
    against anyone reopening the margin later. Just not a cause or a cure. Authored in the overlay (`pfb-klipper`
    `dac9428b7`, gate layout-fix `33118274f`) per the single-fork inversion rule and folded overlay→fork here.
    — 2026-11-01
  - **🚨 Segment durations capped at 2³⁰ ticks — the gantry had NOT been parking on short prints for 19 days (host-side,
    `phase_exec.py`; SAFETY, firmware-inert, NO reflash; ⚠ deployed, physical validation pending).** The MCU packs the
    re-anchor flag into **bit 31 of the duration field** (`src/stm32/phase_exec.c:1486` ORs `PE_SEG_REANCHOR 0x80000000`
    into the duration; `PE_SEG_DUR_MASK 0x7fffffff`), and the host emitted the duration as a plain uint32 with **no
    range check** — so any segment ≥ 2³¹ ticks (12.783 s @168 MHz) arrived **truncated and with the re-anchor flag
    spuriously set**. `PRINT_END`'s presentation lift (`G1 Z{zpres} F900`, `zpres = max(axis_max.z−50, z+20) = 220 mm`,
    ~15 mm/s) is **Z-only**, so it emits ONE XY hold for the whole lift: on a 7 mm-tall part that is a 213 mm / ~14.2 s
    hold = 2.386×10⁹ ticks → the MCU saw a 1.42 s hold plus a bogus re-anchor, the segment ring stopped being covered,
    the staleness latch engaged 8 s later, **and the end-of-print park segments were never evaluated — the head was
    left MID-BED instead of at X242 Y211 (operator-confirmed 2026-11-01).** Present on **every short print** (any part
    **< 28.3 mm tall**) since `f4aa0db35` (2026-10-13) raised the lift floor `168 → zmax−50`; at the old floor the
    longest lift was 11.2 s and could never reach the ceiling. **This is the true root cause of the ≥8 s PRINT_END
    uncovered episode** — the keep-alive race (`dac9428b7`) and the earlier "XY-agnostic reference" hypothesis were
    both plausible-arithmetic misses. Fix: **`PE_SEG_DUR_CAP = 2³⁰`** (6.39 s, a factor of two under the ceiling)
    applied at **all three** long-capable emit sites — the gap hold, the move, and the trailing hold — with each piece
    **recomputed from the move's own constant-accel parameters at its own offset** (never propagated, so no drift and
    `golden.py`'s ULP comparison still holds), clocks telescoping, re-anchor on the **first piece only** (duplicating it
    rewrites the MCU origin per piece — the 2026-10-09 rail strike). New gate `seg_duration_cap_test.py` (5 arms;
    **ARM A** is the check nobody ran on 10-13 — a 14.20 s Z-only lift, assert every duration < 2³¹; pre-fix it reports
    one 2.386×10⁹-tick segment and FAILS. An append-site **enumeration** arm found the *third* emit site a first patch
    left uncapped at up to 30 s). ⚠ **`golden.py` did NOT cover this** — its longest scenario is ~24k ticks against a
    2³⁰ cap, so it proved no-regression and said nothing about the overflow path; **that coverage gap is how this
    shipped for 19 days, and is the reusable lesson.** **All 22 gates green** via `run_all.sh` from the fork tree; MCU
    sources byte-unchanged → host-only, no reflash. ✅ **VALIDATED — PHYSICALLY + MECHANISM-LEVEL 2026-11-02 (operator
    at the machine, 10 mm part < 28.3 mm threshold).** Head confirmed at **X242 Y211** after a post-fix phase-stepped
    short print. Before→after: `MCU-STALE events 2→0`, `dry 0.81s→covered`, `lateBEF 32275→0`, **`reanch 2→0`** (those
    two re-anchors were the SPURIOUS ones minted by the overflow into bit 31 — gone because nothing reaches bit 31 now;
    that is what ties the fix to the cause), banner "XY IS WRONG"→nothing, head MID-BED→X242 Y211. `dry=covered` means
    the ring was never uncovered = mechanism confirmation, not just symptom-absence. Found by an independent subagent
    given the symptom data and none of the (five wrong) prior conclusions; the decisive evidence was the operator's eye
    on the physical park. Authored in the overlay (`pfb-klipper` `78bcbfdf8`) per the single-fork inversion rule and
    folded overlay→fork here. — 2026-11-01
  - **Phase-stepping pause validation — the 2026-10-09 "a long pause still wants `PHASE_STEP=0`" caveat
    relaxed for validated cases (host-side; VALIDATION milestone, no code or firmware change).** A
    `PAUSE_VALIDATE` campaign on the reference machine (operator present) exercised real paused prints under
    phase-stepping: **between-layer pauses 5/5 clean** and **mid-extrusion pauses 2/2 clean** — the
    mid-extrusion bar is deliberately **2**, a weaker *pre-registered* standard than the 5 between-layer —
    each at **one insertion position** (between-layer at position 3; mid-extrusion at layer 35, mid-wall
    ~29 mm). ⇒ Both pause classes are validated **at one position each — NOT "any pause anywhere."** The
    `_PAUSE_PARK` fail-safe stays in place, and this holds for the **current input-shaper config** (a belt or
    mechanical change would require re-validating). **No firmware or behaviour change:** the correctness work
    this rests on already shipped in `v0.13.0-core-one.3`; this entry records that the behaviour was validated
    on hardware and relaxes the earlier "a long pause still wants `PHASE_STEP=0`" caveat **for the validated
    cases only** — it is not a claim that the underlying `lateBEF` path is fixed. — 2026-11-21
  engaged (shared SPI3). — 2026-06 … 2026-07-03
  - optional **shadow telemetry** (`CRASH_DETECT SHADOW=1`): MCU-side accumulation of the gated-in
    `sg_result` distribution + a would-trip counter, reported to the host on disarm instead of
    shutting down — for tuning `sg_floor`/`crash_sgt` from real prints. Off by default. — 2026-07-26
- **Crash detection never armed across a homing move (host-side, `crash_detect.py`; SAFETY, no reflash).** Sensorless
  homing reads the same TMC `sg_result` this detector watches, so a `G28` while armed would present the homing stall as
  "Crash detected: StallGuard stall" and shut the MCU down. A `homing:home_rails_begin` handler now **disarms** across
  any homing move and deliberately does **not** auto-re-arm (silently re-arming would hide the state change, and TMC
  write-ordering around homing's SGT save/restore could leave it armed at the wrong sensitivity) — re-run
  `CRASH_DETECT ENABLE=1` after. ⚠ Today only *ordering* saved it (PRINT_START arms after homing), it has **never fired
  in ~2 months of logs**, and it is inert under phase-stepping (the default) — so this closes a **narrow,
  never-triggered gap**, not an incident. Overlay `efeadbd2c` (Prusa PD-21372 does the same); host-only, deployed by a
  repin, no reflash. — 2026-11-27

## Sensing
- HX717 load cell as loadcell **Z-probe**; extruder **filament-presence** sensor on the same HX717
  (channel B), with a 12:1 channel **interleave** so both run during a print. — 2026-06 … 2026-06-28
- Extruder filament sensor **armed for runout** (not insert-only), per Prusa's design of running
  runout on both the hotend and spool sensors independently, with an **edge gate** in
  `_eval_presence` (`hx71x_filament_sensor.py`; port of `filament_sensor.cpp:19-34`): no edge event
  is emitted across a non-working window (out-of-range / uncalibrated / the probe holding HX717
  channel A) — the new state is adopted silently, so a first-after-resume sample cannot fire a false
  runout mid-print. — 2026-09-26
- Loadcell-based extruder **clog / stuck-filament detection** (`estall_detect`; 5-tap FIR over the
  loadcell force stream). — 2026-06-28
  - **Shadow-telemetry histogram re-binned 80 → 2100 — the report percentiles were quantised into noise
    (host-side, `estall_detect.py`; REPORTING ONLY, no detection change, NO reflash).** The per-print
    `filtered`-edge histogram used `TELE_NBINS = 80`, so the bin width was `3*thr/NBINS = 26250` raw counts at
    the default `thr = 700000` — wide enough that >90 % of a print landed in a single bin and `p50`/`p90` read
    identical run-to-run, reporting the bin **centre** rather than the data (seen as percentile values exactly
    one bin apart). Now `TELE_NBINS = 2100` (1000-wide); `_tele_pct` returns the exactly-tracked `_tele_min` /
    `_tele_max` for the two **unbounded** end bins (bin 0 and the last clamp everything outside `[lo, hi)`, so a
    bin-centre estimate there is a constant regardless of the true tail) instead of that constant; and the
    report adds `p1` / `p10` and echoes `bw=` (bin width). ⚠ **Comparability:** `min`/`mean`/`max`/`would-trip`
    are tracked exactly *outside* the histogram and stay comparable across the bin-count change, but the
    **percentiles do not** — a bin-centre estimate shifts up to half a bin (±13125 counts between 80 and 2100),
    so diffing a new `p50` against a pre-patch log reads quantisation as a real change (hence the `bw=` echo).
    **Reporting only: it changes no detection behaviour, no threshold, and cannot alter whether a print trips.**
    New gate `estall_telemetry_test.py` (7 arms) — teeth-verified against the pre-patch file (10 failures; the
    sharpest: the old code returned `p1 = -336875`, the bin-0 centre, for a sample set whose true minimum is
    −5e6). **All 16 gates green** from the fork tree; MCU sources byte-unchanged → host-only, no reflash.
    Authored in the overlay (`pfb-klipper` `9f1f6aca1`) per the single-fork inversion rule and folded
    overlay→fork here. — 2026-10-26
    - **End-bin percentile guard made size-robust (same file; LATENT, no behaviour change today, NO
      reflash).** `_tele_pct`'s top-bin test used the module constant `TELE_NBINS - 1` while the loop walks
      `self._tele_hist`; the two agree only because `_tele_reset` allocates `[0] * TELE_NBINS`, so the
      constant was correct *by coincidence*, not by construction. If the histogram sizing ever diverged, the
      test would silently stop matching and the unbounded top bin would fall through to the bin-centre formula
      — reporting exactly the constant that branch exists to avoid, with no visible break. Now keyed to
      `len(self._tele_hist) - 1`. Gate `estall_telemetry_test.py` gains ARM G, which **forces** the divergence
      (a 10-bin hand-built histogram with everything in the top bin) because a test against today's code passes
      on both versions and proves nothing — teeth-verified against `5596129ba` (ARM G there returns −340500.0,
      the bin-centre constant, instead of the tracked 4242). **All 16 gates green**; MCU sources byte-unchanged
      → host-only, no reflash. Authored in the overlay (`pfb-klipper` `88686af6a`) per the single-fork
      inversion rule and folded overlay→fork here. — 2026-10-26
- Per-tool **filament / material profiles** (`[filaments]`): a port of Prusa's `config_store` filament
  model — the preset table from `src/common/filament.cpp`, `M865`, and the mismatch guard from
  `marlin_print_preview.cpp` (`check_correct_filament_type`). Per-tool throughout (for INDX). Runtime
  state lives host-side in `save_variables`; the module is inert unless `[filaments]` is configured. — 2026-08-30
  - `get_status` exposes a clear state view — `material_unknown` / `must_declare_material` / `has_parameters`
    (old `known` / `awaiting_material` retained as deprecated aliases so config can migrate independently),
    fixing a UI trap where a named-but-preset-less material read as "not set". Plus a **material-change
    purge**: a longer purge (`PURGE_LEN_CHANGE = 60`) when the loaded material actually changes vs the
    standard prime (`PURGE_LEN_NORMAL = 20`) on a same-material reload — tracked via `prev_material` (kept
    across the removal's NONE interlude) and a new `FILAMENT_PURGED` command that `LOAD_FILAMENT` calls after
    purging. The 60 mm is 2× a measured ~30 mm PLA→PETG colour transition; the purge code itself is
    **reviewed-and-reasoned, not yet field-exercised**. — 2026-09-26
  - **Override resolution fixed — a `[filaments <NAME>]` override now resolves its base preset BEFORE applying
    (host-side, `filaments.py`; SAFETY, no reflash).** `_normalise` previously tested `name in self.overrides` *before*
    preset/alias resolution, so an override on an alias (`TPU`/`TPE`/`NYLON`/`POLYCARBONATE`) or a preset-prefixed name
    (`PETG-CF`) silently **detached its base preset** — a flexible override dropped `is_flexible` True→False and `mvs`
    2.5→12.0 (losing the slow load/unload cap and the capped PAUSE retract), and `PETG-CF` lost PETG's `bed 85`. The base
    is now resolved first, so `[filaments TPU]` keeps `base=FLEX` / `mvs 2.5` / `is_flexible True` and `[filaments
    PETG-CF]` keeps `bed 85`; an exact preset name and a truly novel name are unchanged. `available` now also lists the
    aliases (**14 entries, was 10**) so the UI/LCD can offer `TPU`. Overlay `58590582a`, overlay-gated
    (`filaments_test.py` 39/39); host-only, deployed by a repin. — 2026-11-28
- Loadcell **pressure-advance bench probe** (`loadcell_pa_probe.py`): a calibration tool (enable temporarily
  in `printer.cfg`) that drives a slow→fast extrude step in air across a list of PA values and captures the
  HX717 nozzle-loadcell force, writing one CSV + a summary line per PA, to pick an optimal pressure-advance K.
  Reuses the estall HX717 ch-A client and suppresses estall around the sweep. Bench/diagnostic, **not a
  print-path module**; honours `soft_cancel` via `_check_abort`. — 2026-09-26
  - Command help string corrected from the `SPIKE:` placeholder to real operator guidance: the tool
    **extrudes in air**, traces r=40 mm circles, and holds the gcode mutex for 20-30 min — so it must be
    aborted via the `soft_cancel` **webhook**, not the mutex-bound `SOFT_ABORT` gcode (which queues *behind*
    the macro — the 2026-09-26 run that extruded until an emergency stop). Help string only, no code path;
    no gate (nothing references it). Clears the Pi's last held-dirty file so Moonraker `is_valid` returns to
    True. — 2026-10-18

## Peripherals
- ILI9488 colour TFT display type (SPI6 TX-DMA). — 2026-06
  - **MCU-side glyph expansion (reflash-required).** The host used to render each character cell to pixels
    and ship them as ~72 `display_dma_seg` messages per glyph; it now sends the 16-byte mono bitmap +
    position/colour in ONE `display_dma_glyph` message (`src/stm32/display_dma.c`) and the MCU expands it
    into the existing DMA ring — 72 messages → 1, ~98.6% fewer command-link messages per glyph (that flood is
    the same mechanism implicated in the original loadcell shutdowns: `command_task` busy → `sensor_bulk_status`
    late). No MCU font ROM (the host still defines glyphs at runtime, e.g. the heater/chamber icons); no new
    SRAM buffers (expansion streams into the ring in `SEG_MAX` chunks — bss unchanged). `dma_cells_per_flush`
    cap 4→6 (a glyph is 78 ring segments; 6×78=468 ≤ NSEG 512; the cap is now ring-bound, not link-bound).
    The host (`ili9488_display.py`) auto-falls-back to the expanded-pixel path if the MCU predates the
    command, so a host-only deploy cannot break. HW-validated (pixel-identical, visibly snappier). ⚠
    **Unexercised regime:** `menu_dma_cells=32` exceeds the ring (78 segs/cell) so the MCU back-pressures —
    true before too (not a regression), but the spin now happens inside one longer glyph command;
    menu-open-during-a-probe has NOT been re-tested. — 2026-09-28
  - **Wedged-PANEL detection by reading the panel's own status register back — ⚠ REFLASH-REQUIRED; shipped-unvalidated
    at first, VALIDATED on hardware 2026-11-10 (host `ili9488_display.py` + MCU `src/stm32/display_dma.c`; see
    follow-up below).** On 2026-10-25 the panel wedged
    mid-print: six grey rows, no glyphs, **nothing in the log**. The DMA engine was healthy — it was streaming pixels
    at a panel *controller* that had latched up, and every engine-side signal reads normal while the screen is frozen
    (the host only pushes on a cell CHANGE, so an idle screen never fills the ring and never trips the ring-full
    bound). So the detector reads the ILI9488's own status register back over SDO (PG12 MISO) at a **slow 4 MHz** read
    clock (the write clock is 42 MHz; the panel's read cycle min is ~150 ns ≈ 6.6 MHz, so a read at the write clock
    returns garbage — hence a second `spi_config`), a **liveness test of the controller** that the engine counters
    cannot give. `DISPLAY_HEALTH` reports it; the detector never blocks a print (a dead cosmetic LCD must not cost a
    job — `display_dma_wait` already shuts down on expiry, so health is read via new NON-blocking counter commands).
    The engine counters (`tc`/`dmaerr`/`pushes`/`maxcount`/`last_tc`) are added as diagnostic colour. ⚠ **FAILS SAFE
    but UNVALIDATED:** a board that does not route SDO reads all-0x00 / all-0xFF — indistinguishable from a dead panel
    — so the at-ready baseline read **DISARMS** the check and logs why, rather than alarming on healthy hardware;
    whether this board actually drives SDO is **unverified until `DISPLAY_HEALTH` is run post-flash**, so the detector
    may simply be inert and the 10-25 defect stays unobservable. Recorded as shipped-not-fixed at the time — the
    host-crash follow-up below then fixed a connect-time shutdown and the detector was validated on hardware (armed,
    reads the live `0x9c` display-on value, SDO confirmed driven). (Replaces an earlier
    DMA-engine-watchdog design, killed in review by arithmetic: a changed cell costs ~78 ring segments against NSEG
    512, so the 7th change fills the ring and `dd_push` spins → `shutdown("display_dma ring stall")` within seconds on
    a live print screen; a two-poll 30 s detector loses that race every time — which also proved the 10-25 freeze was
    never a dead engine.) Gate `display_health_test.py` — **8/8 mutations killed in the fork layout** (incl. three a
    reviewer found surviving the previous version, and `display_dma.c` deleted outright); resolves the MCU source via a
    recursive `src/` search (`_find_src`, mirroring `keepalive_margin`'s `_find_shaper_h`) so it runs in both layouts.
    All 25 gates green from the fork tree. ⚠ **Reflash reference: `build.sh katapult` = 60496-superseded → the
    canonical fork build is `61132` bytes, sha256 `c47fa66f…`, reproduced on three clean builds at the tag.** —
    2026-11-10
    - **Follow-up — the detector's host half shut klippy down on its FIRST hardware deploy; fixed (host-only, NO
      reflash: `src/` is byte-identical, firmware stays `61132`/`c47fa66f`).** The flash itself was a clean success and
      the MCU half is proven on hardware (the panel answered `display_dma_rdata busy=0 n=3 data=08 00 00`: read clock,
      busy-decline and slow/fast SPI switch all work). But `ili9488_display.py`'s `_hq_ready` issued a **blocking MCU
      query from a `klippy:ready` handler**, and ready handlers run inside `reactor.assert_no_pause()`: the query's
      completion appended its greenlet to `waiting` *before* `pause()` raised, nothing took it back out, the command had
      already reached the MCU, the module's broad `except` logged the reactor's own "pause disabled" diagnostic as a
      retryable blip, ready completed, the connect greenlet retired (`timer = None`), and the ack ~ms later ran
      `complete()` over the stale waiter → `update_timer(None)` AttributeError → shutdown, **2.7 ms after ready**. ⚠ **The
      rule is NOT "never query from a timer"** — two earlier diagnoses said so and both were wrong (upstream `tmc.py`
      queries from a timer every day); it is **never block inside a no-pause section** (`klippy:ready`,
      `klippy:shutdown`, `get_status`, flush callbacks). Fix: `_hq_ready` now only **arms the timer**; the baseline is
      taken by the poll *after* `init()` (so it reads the initialised panel, not the pre-init `0x08` reset default that
      the first deploy sampled); and a `_cannot_block()` guard sits before **every** send so no future caller can
      reintroduce it. ⚠ **Honest lesson for the record:** the fake-reactor gate `display_health_test.py` **passed 66/66
      against the code that crashed** — its fake had no concept of a no-pause section, so it could not express the
      constraint; what caught this was deploying to hardware. New `ready_pause_repro.py` drives the **real** `reactor.py`
      / `Printer._connect` / `raw_send_wait_ack` / gcode dispatcher against a simulated MCU and **reproduces the shutdown
      on the old module and passes on the new** (verified both ways on this fork); `display_health_test.py` gains ARM J
      (ready sends nothing; no send in a no-pause section) + ARM K (busy/None baseline retries, does not disarm). It is
      **not** a `*_test.py` (needs a built `c_helper.so` + `greenlet`), so `run_all.sh` stays 25/25. **A sweep of all
      seven reactor no-pause sections across the module set found no other instance of this bug** — `get_status` in
      seven modules and `phase_exec`'s flush callbacks (which do run inside `motion_queuing`'s no-pause section) are
      plain sends only; measured, not assumed. The pre-fix logs also carried `Internal error - reactor pause disabled`
      **three times**, hardware confirmation of the traced cause. ✅ **VALIDATED ON HARDWARE 2026-11-10 — the detector is
      live (this supersedes the SHIPPED-UNVALIDATED note above).** After the host-only converge (no reflash), klippy
      reached ready in 3 s and held — no crash — and the check armed at +30 s: baseline `reg 0x0a = 00 9c 00`, two
      `DISPLAY_HEALTH` samples both `00 9c 00` = baseline → verdict **panel alive**, register stable, `dmaerr=0`. The
      board DOES drive SDO (so the "may be inert" worry is closed), and the reading has **semantics**, independently
      corroborated against real ILI9488 panels: RDDPM (byte[1]) reads `0x9c` on a fully-initialised awake panel (booster
      on, sleep out, normal mode, **display ON**) and `0x08` at power-up (display OFF / sleep in), so a reset, sleep, or
      wedge demonstrably drops those bits. ⚠ **The detector tests INEQUALITY, not interpretation:** it compares the
      read value against the baseline and warns on any change — it does NOT decode the bits. The bits are meaningful to a
      *human reading the log*, which is why a value change corresponds to a real state change; the detector itself never
      interprets them (and the caught value is partly read-timing-dependent — see the wedge-test follow-up). ⚠ **Boundary
      at the time of this entry (since closed):** a real panel wedge had **not** been induced on live hardware, so the
      catch rested on the RDDPM semantics + gate `display_health_test.py` ARM A + the real-reactor repro's simulated
      wedge — strong inference. **That boundary was later closed — the catch is now DEMONSTRATED on hardware; see the
      `DISPLAY_WEDGE_TEST` follow-up below.** — 2026-11-10
    - **Mechanism that closed that boundary — `DISPLAY_WEDGE_TEST CONFIRM=1` (host-only, NO reflash).** A new gcode
      command that induces a fault **the panel itself
      produces** — `SLPIN` drops RDDPM's sleep-out (bit4) and display-on (bit2), landing on the same `~00 08 00` shape
      as a reset/wedged controller — then drives the **real** `_hq_event` (not a reimplementation), so the production
      warning path is what gets exercised; `SLPOUT`+`DISPON` wake it. The panel command goes **through the DMA engine**
      as a command-phase segment (like the glyph path), never generic SPI, so it cannot drain the ring to a
      `shutdown()` — a cosmetic diagnostic must never cost a print. Guards: `CONFIRM=1` mandatory, refuses mid-print
      (`print_stats` printing/paused), refuses when the detector is unarmed or read-back unavailable. Gate ARM L (15
      checks) pins the guards, the catch-then-recover sequence, and a **FAIL path** — a panel that does not change
      under `SLPIN` reports FAIL, so the test cannot pass itself by construction. The mechanism supplied the test; the
      catch itself is decided by its raw PASS/FAIL on real hardware (see the demonstrated-catch statement below). Suite
      25/25, `--docs` green, gate count unchanged. — 2026-11-10
    - **The wedge test earned its keep on first run — it found a real detector defect, now fixed (host-only, NO
      reflash).** On hardware the induced `SLPIN`/`SLPOUT` cycle left the panel's read state machine WITHOUT its dummy
      byte, so the same healthy register came back `9c 00 00` instead of `00 9c 00` — the value **shifted framing** into
      byte[0]. The old raw-byte comparison read that as a liveness change and re-flagged `PANEL LIVENESS CHANGED` on an
      awake panel, stuck until a `FIRMWARE_RESTART`. That is the exact cry-wolf mode ARM B guards against, reached
      through another door, at the worst timing: a **real wedge that then recovers** is precisely when the framing can
      shift, so the detector would have false-alarmed right after correctly doing its job. Fix: compare the panel
      **VALUE** (`_value()` = first non-zero byte, framing-invariant) — `00 9c 00` and `9c 00 00` both read `0x9c`,
      while a genuine `00 0c 00` → `0x0c` still differs; a framing shift with an unchanged value now logs INFO and
      **adopts the new frame** (no warning, not re-logged), and a real value change still warns in **either** framing so
      the catch is not blunted. `DISPLAY_HEALTH`'s verdict moved to the value too. Gate **ARM M** pins all three
      (framing shift silent, real change warns in either framing, `_value` unit cases). Suite 25/25, `--docs` green,
      gate count unchanged. — 2026-11-10
    - **Detector CATCH: DEMONSTRATED on hardware (clean re-run against the framing fix, 2026-11-10) — recorded as two
      separate statements, because they have different evidence behind them.**
      **(1) The catch is demonstrated.** `DISPLAY_WEDGE_TEST CONFIRM=1` at standby drove the production `_hq_event`
      warning path, caught the induced panel fault, and cleared on recovery — **twice, with two different stimuli**
      (`0x9c`→`0x0c` full sleep, and `0x9c`→`0x98` display-off-but-awake), new-code-live proven by the klippy `MainPID`
      swap. The `PANEL LIVENESS CHANGED` warning is emitted strictly **after** the `SLPIN` in source execution order
      (`cmd_DISPLAY_WEDGE_TEST`: `_panel_cmd(SLPIN)` then `_hq_event`, which is the one and only site that logs it); a
      klippy.log line-order inversion is a two-sink flush artefact (immediate `logging.warning` vs deferred
      `respond_info` mirror) and timestamps cannot settle it — source order can. The caught value is **nondeterministic**
      (`0x0c` vs `0x98` — the 150 ms read catches a panel-state transition in progress), which is exactly why the
      detector tests **inequality, not interpretation**.
      **(2) The framing-absorption fix (`_value()`) is GATE-COVERED ONLY — not hardware-observed.** The clean re-run's
      post-recovery silence happened with **no framing shift present**, so there was nothing to absorb: that silence is
      *consistent with* the fix, not *evidence for* it (a clean result from a condition that never arose). It is pinned
      by gate `display_health_test.py` ARM M in both directions (a framing shift is silent; a real value change still
      warns in either framing) and deliberately **not chased further on hardware** — the trigger is nondeterministic, the
      logic is a few lines pinned both ways, and the failure mode is a *false alarm*, not a *missed catch*, so repeated
      sleep/wake cycles on a live panel would be the wrong trade. — 2026-11-10
    - **Detector no longer cries wolf on our OWN idle-dim (host-only, NO reflash).** The liveness check logged
      `PANEL LIVENESS CHANGED` five times over 2026-11-10…12, every one healthy hardware: `backlight_timeout` +
      `idle_brightness: 0` makes the idle-dim send `DISPOFF`, which clears RDDPM **bit 2**, so the poll read `0x98`
      against a `0x9c` baseline and announced a probable freeze (the "back to baseline" lines were the user touching the
      encoder). Proved 2026-11-12 with `SET_DISPLAY_BACKLIGHT ON=1`. Fix: the poll now judges the read against **what we
      COMMANDED**, masking only bit 2 (full sensitivity to booster / sleep-out / normal-mode kept, and a display-off we
      did NOT ask for still warns); the baseline is deferred while the display is commanded off, and the bit-2 mask
      closes **on observation** (a read that shows the commanded state), not a poll count — because the dim is queued at
      background priority and may not have executed yet. Hooked at `_set_backlight`, the single choke point for both
      opcodes; `DISPLAY_WEDGE_TEST` deliberately bypasses it so its `SLPIN` still reads as a fault. Gate **ARM N** pins
      it; warnings now decode the RDDPM bits and show expected-vs-read + commanded state. — 2026-11-12
- **ILI9488 graphical UI + GT911 touch (reflash-required; UI off by default).** A graphical menu UI for the ILI9488
  panel (`klippy/extras/ili9488_ui.py`) with anti-aliased fonts (`klippy/extras/display/font_aa.py`, rendered by
  `scripts/gen_aa_fonts.py` from the **DejaVu** fonts — **Bitstream Vera** licence, reproduced verbatim in
  `klippy/extras/display/font_aa.LICENSE`), plus a GT911 capacitive-touch driver (`klippy/extras/gt911_touch.py`). The
  host (`ili9488_display.py`) gains the graphical path, and the F427 (`src/stm32/display_dma.c`) gains three fill/blit
  commands (`display_dma_fill`, `display_dma_aa`, `display_dma_aa_data`) the UI draws through — **a dictionary change,
  so the F427 must be reflashed** (build with `rm -rf out` first, or a stale `compile_time_request.o` keeps the old
  dict). **H503 untouched — no H503 reflash** (`display_dma.c` is `CONFIG_MACH_STM32F427`-gated, so no H503 build is
  affected). ⚠ The UI **ships OFF**: the default is `ui: text`, so nothing draws through the new commands and no
  behaviour changes unless an operator sets `ui: graphic` in `printer.cfg`. ⚠ **Touch is UNWIRED on the Core One+**
  pending the GT911 bus/pins — this is not yet a working touchscreen on the +. `gt911_touch` is a `[gt911_touch]`
  config section (inert unless present); `ili9488_ui` is constructed only under `ui: graphic`. Ported by JsemOlik
  (CORE One L), reconciled to keep our panel-health probe. — 2026-11-21
  - **`ui: graphic` call-site fix (host-side, `ili9488_display.py`; no reflash).** The graphical-UI build omitted
    `self.ui.build(self.mcu)`; the absent call is what **took the MCU down on 2026-11-22**, and adding it also restores
    the fallback (a `False` return nulls `self.ui` → the character grid). ⚠ **`ui: text` stays the default** and the fix
    has **not run on hardware yet** — it makes a future *validated* `ui: graphic` retry possible, it is not itself a
    validated feature. Overlay `3fed8e39a`; host-only, deployed by a repin. — 2026-11-27
- PuppyBus RS-485 master, used to *flash* the H503 enclosure MCU (at runtime the H503 is a
  second Klipper MCU on its own USB); TCA6408A I/O expander. — 2026-06
- **INDX tool head support — first milestone, ⚠ NOT RUN ON HARDWARE.** Klipper drives a Prusa/Bondtech INDX
  head that keeps its stock Prusa firmware, by speaking the head's Modbus RTU protocol on the RS-485 bus.
  MCU side: `src/stm32/puppybus.c` gains an interrupt/DMA driven, non-blocking transfer engine next to the
  blocking flashing commands (`src/generic/puppybus.h`; `config_puppybus_bus` configures the bus without
  touching the extension port's power pins), `src/indx_head.c` polls the head (load cell FIFO →
  `trigger_analog` + `sensor_bulk`, status registers, config registers) and owns the heater watchdog and the
  safe state after a shutdown, `src/indx_proto.c` holds the framing. `src/linux/puppybus.c` gives the Linux
  micro-controller the same bus over a serial device, for tests. Host side: `klippy/extras/indx_head.py`
  (bootloader handshake, `indx_head:heater` / `indx_head:print_fan` pins, `sensor_type: indx_head` for
  temperatures and load cells, faults, nozzle presence, LEDs), `[puppybus] port_control: False`, and the
  hooks that make the sensor types known (`heaters.py`, `load_cell.py`, `load_cell_probe.py`). Not ported:
  tool changing, Prusa's hotend temperature compensation model, the accelerometer stream. Verified only by
  builds, by `coreone/test/indx/` (unit test, a check against Prusa's own Modbus server / register structs /
  FIFO encoder, and klippy + a Linux micro-controller against a simulated head), never on a printer — see
  `coreone/docs/INDX.md` for the list of what that leaves open. — 2026-12-06
- **INDX tool changing and dock calibration, ⚠ NOT RUN ON HARDWARE.** New host module
  `klippy/extras/indx_toolchanger.py` (`[indx_toolchanger]`), a port of the sequences and constants of
  Prusa's `toolchanger_indx.cpp` / `indx_dock_calibration.cpp`: `T0`…`T7` and `P0` (park) with the lock moves
  of the extruder motor (through `force_move`, with the TMC run current changed around them), the nozzle
  check after each park and pick with retries after re-homing, the extrusion that tightens a fresh lock
  before a first retraction, a Z hop and return, per-tool temperature targets (`M104`/`M109` are taken over;
  only the nozzle in the head is heated; `TURN_OFF_HEATERS` clears all targets), per-tool offsets as a move
  transform, the tool in the head kept in a state file and reconciled with the nozzle sensor at start-up
  and after an unfinished change, a periodic check for a lost nozzle, and dock calibration by a low-current
  stall in the dock followed by homing (`INDX_DOCK_CALIBRATE` / `INDX_DOCK_ACCEPT`, stored by
  `SAVE_CONFIG`). `indx_head.py` gains `set_heater_inhibit()`, which keeps the heater off while there is no
  nozzle in the head. Tests: `coreone/test/indx/run_toolchanger_test.py` runs klippy and a Linux
  micro-controller against a simulated CoreXY machine (`gpio_sim.c`, preloaded into the micro-controller:
  step/dir/end stop lines, hard stops, and a clock that ignores time the process was descheduled;
  `machine_sim.py`: docks, lock, nozzles, and a record of every move that would have been a crash). The
  mechanics model is a guess from Prusa's sequences - see `coreone/docs/INDX.md`. — 2026-12-06
- **INDX hotend temperature compensation and thermal model, ⚠ NOT RUN ON HARDWARE (host-side, no reflash).**
  New host module `klippy/extras/indx_hotend_model.py` (`[indx_hotend_model]`), a port of Prusa's
  `src/feature/indx_hotend_temp_model/`: on every status report of the head it estimates how far the head's
  contact-less nozzle reading is from the melt (extrusion speed from the extruder motor's step history with
  retractions left out, print fan, heating slope, chamber temperature, the heat capacity of the filament from
  `[filaments]`) and sends that to the head, which regulates on the corrected reading. Without the section
  the compensation stays zero, as before. A second model integrates the energy the head reports against the
  expected losses; if it ends up above 200°C and 60°C above the reading the heater is stopped, the nozzle is
  checked, and Klipper shuts down - unless the nozzle fell off, which is handed to the tool changer
  (`runaway_check: False` leaves only the compensation). One deliberate difference: a filament that is not
  known counts as an average one, where Prusa calculates without filament - Klipper prints without knowing
  what is loaded, and that would read as a runaway. `indx_head.py` reports the slope of the nozzle reading
  and the time of each status read, only sends a compensation that changed, and `query_nozzle()` accepts
  the answer to a later request; `indx_toolchanger.py` gains `get_held_tool()` / `note_lost_tool()` and its
  lost-nozzle handling now covers a nozzle of unknown identity; `filaments.py` gains `base_preset()`.
  `INDX_HOTEND_MODEL_STATUS` and `printer.indx_hotend_model` report the model. Tests:
  `hotend_model_test.py` (Prusa's test cases of the thermal model, and the model run as in klippy),
  `prusa_model_xcheck` (Prusa's own compensation and thermal model compiled for the host and compared with
  the port step by step over random histories), and new scenarios in `run_toolchanger_test.py`, for which
  `head_sim.py` got a nozzle with the thermal properties the model assumes. — 2026-12-06
- **INDX on the printer's screen, ⚠ NOT RUN ON HARDWARE (host-side, no reflash).** A printer with an
  `[indx_toolchanger]` section gets a "Tools" list in Klipper's menu
  (`klippy/extras/display/menu_indx.cfg`, loaded by `display/menu.py` after `menu.cfg`): pick and park a
  tool, the target and the filament of each tool, telling which nozzle is in the head, and dock calibration
  (start, accept, give up, `SAVE_CONFIG`). The "Ex0" lines of `menu.cfg` become the nozzle in the head. The
  graphical status screen (`ili9488_ui.py`) names the nozzle tile after the tool in the head and its
  filament, shows a row of tools (filament or target, the tool in the head highlighted, docks that are not
  calibrated), "Changing tool" / "Dock calibration" in the header, and a line for what needs attention: a
  lost nozzle, the next step of a dock calibration, a nozzle that is not known. **Two additions apply to
  every printer with the graphical screen:** the last error of a command is shown on the status screen for
  30 seconds and in place of the menu title for 8 (a menu line that fails used to fail silently), and a
  shutdown shows its reason. The screen of a printer without a tool changer is otherwise unchanged, pixel
  for pixel (zero-width fills are no longer sent for an empty or a full progress bar). `filaments.py`:
  `active_tool()` - the seam left for INDX - follows the tool changer (`NO_TOOL` for an empty head or an
  unknown nozzle), and `SET_FILAMENT` without `TOOL=` then says that it needs one. `indx_toolchanger.py`
  reports `busy` and `notice` (a lost nozzle). Tests: `coreone/test/indx/screen_ui_test.py` (the status
  screen drawn into a frame buffer through the real drawing code; the menu run by klippy's menu code
  against a model of the tool changer) and a scenario in `run_toolchanger_test.py` that works the menu
  with simulated buttons in real klippy. The menu and status layout of the printer configuration
  (`coreone-host`) were not available; see `coreone/docs/INDX.md`. — 2026-12-07
- **INDX tool offset calibration, ⚠ NOT RUN ON HARDWARE (new micro-controller code: the extension board
  must be rebuilt and reflashed).** Where each nozzle sits in the head is measured the way Prusa's firmware
  does it (`tool_offset_calibration.cpp`, `contactless_offset.cpp`, `G427`): Z by probing the bed with the
  load cell of the head, X and Y with the contactless tool offset sensor.
  **Micro-controller:** a raw CAN FD port (`src/canfd_port.c`, `src/generic/canfd_port.h`,
  `src/stm32/canfd_port.c` for the FDCAN1 of the STM32H503 on PB5/PB6, `src/linux/canfd_port.c` for the
  simulator; `WANT_CANFD_PORT`, on in `coreone/h5/.config-h503*`). It forwards frames between the host and
  the "PUB CAN" bus of the extension board and notes when each frame arrived; the protocol is on the host.
  `stm32h5.c` gets the clock of the FDCAN peripheral. **Host:** `cyphal_can.py` (the part of Cyphal/CAN
  that is needed: transfers, CRC, the messages of Prusa's sensor), `tool_offset_sensor.py`
  (`[tool_offset_sensor]`: master of the bus - node ids, start of the sensor's application from its
  bootloader, heartbeat, configuration, sample capture with the sample period taken from frame arrival
  times; `TOOL_OFFSET_SENSOR_STATUS`), `tool_offset_sweep.py` (the analysis of a sweep over the coil -
  four passes at two speeds, which gives the position without knowing the delay of the signal - and the
  state machine that decides which sweeps to make, both with the steps and constants of the firmware) and
  `indx_tool_offset.py` (`[indx_tool_offset]`: `INDX_TOOL_OFFSET_CALIBRATE`, `G427`,
  `INDX_TOOL_OFFSET_MEASURE`; probing temperature with fan cooling, Z along a probed line, probe of the
  sensor top, sweeps compared with the motion as Klipper planned it, checks of the spread between tools
  and of the sensor position, retries, results into `tool<n>_offset` and `calibrated_sensor_position` by
  `SAVE_CONFIG`). `indx_toolchanger.py`: `set_tool_offset()`, and Z homing and probe results follow the Z
  offset of the nozzle in the head when the nozzle is the probe (`[load_cell_probe]`). Not ported: nozzle
  cleaning before the Z measurement, the retry dialogs, flashing and version check of the sensor firmware.
  Tests: `prusa_sweep_xcheck.py` (analysis and state machine against the firmware's own code, compiled on
  the host), `prusa_cyphal_xcheck.py` (frames against Prusa's libcanard and generated message code),
  `run_tool_offset_test.py` (klippy and a Linux micro-controller against a simulated sensor, load cell and
  machine: bus start-up and faults, Z homing with the nozzle, measurement, calibration of three tools,
  `SAVE_CONFIG`, an outlier, a sensor that goes silent). Two faults of the simulator itself were found
  and fixed on the way: its shared machine state moved to `/dev/shm` (a mapped file on disk stalled the
  simulated micro-controller during writeback), and its clock now hides stalls only while a motor is
  enabled (a stall while klippy connected left klippy with a wrong clock pace and, seconds later,
  "Timer too close" in the tool changer run). Unknown
  without hardware: everything about the real sensor and bus (bit timing, bootloader behavior, signal
  level, whether the sensor needs a pin of the extension board to be powered) - see
  `coreone/docs/INDX.md`. — 2026-12-07
  A third fault of the simulator: a simulated sensor that was kept waiting took its samples late, of
  a nozzle that had moved on, and one such stall of 51ms put an offset 0.041mm off in a run on a
  loaded computer. A late sample is now of where the nozzle was when it was due (`sensor_sim.py`,
  `machine_sim.py`); a measurement with a sensor that is held up on purpose is 0.1mm off without
  that and as good as the others with it. — 2026-12-10
  *Later (2026-12-11), faults of the tests, none of the port.* A whole run failed where the
  calibration with an outlier checks its offsets: one was 0.038mm off, of 0.035mm. A calibration
  moves the sensor only when its nozzles have more than `sensor_position_update` in common. After
  that the offsets are from where the sensor was found, and a home that ends a step of each motor
  from the one before it (0.04mm of Y in the simulated machine, after the restart that the test
  does) is in every one of them alike. The check did not allow for that and passed whenever the
  home had ended less far off. It now expects what homing had moved by when each tool was
  measured. So that every run has such offsets, the test tells klippy after that home that the
  head is 0.08mm further the same way than it is; with the check as it was, that run fails.
  A whole run before that one ended in this stage with the simulated micro-controller shut down:
  "Stepper too far in past", a step that was handled 1.9ms late in a tool change. **Its cause is
  not found**, and it has not shown again. `gpio_sim.c` now keeps the last 256 looks of the
  micro-controller at its clock while a motor is on; a test that fails prints the longest step
  among them and writes them to `clock_trace.txt`. And a session of the tests now names an API
  socket whose path is too long for a Unix socket (107 bytes): klippy ended at once with it, and
  the test only said that it had waited for klippy's API. — 2026-12-11
- **The numbers of each printer model checked against Prusa's sources (tests only; a few defaults
  of `klippy/extras` became named constants, same values).** The third step towards a Core One L with
  INDX. New `coreone/test/indx/prusa_machine_xcheck.py`, run by `run_tests.sh --prusa`: Prusa's
  headers for the Core One and the Core One L (`Configuration_COREONE*.h` and `_COREONEL*`, the dock
  defaults, `toolchanger_utils.h`, `clo_config.hpp`, `input_shaper_config.hpp`, `chamber.cpp`,
  `store_c_api.cpp`, `printer_model_data.hpp`) go through the C preprocessor for one model each, and
  the values are read from what remains. The Core One's are compared with `machine.cfg` (with what
  it includes), `printer.cfg` and the defaults of `klippy/extras`: travel, steps per mm (the port's
  belts are the 1.5GT ones), currents, docks, unlock and safe offsets, the cleaner's origin, the
  sensor, the chamber, the input shaper, the model's name, code and printer type all agree. Where the
  port differs it is listed, not failed: the acceleration of X and Y, the microsteps, the first approach
  of a Z home, the speed and acceleration of Z (12 and 200: Prusa's limits in stealth mode, checked;
  in normal mode it has 30 and 1000), and the height of Z (270 against 275), whose reason is not
  written down. The Core One L's numbers are listed for a configuration of it to start from. —
  2026-12-20
- **INDX: the firmware of both boards run in an emulated chip, and the faults that this found
  (⚠ still NOT RUN ON HARDWARE; the xBuddy and the extension board must be rebuilt and reflashed for the
  fixes).** New test tooling in `coreone/test/indx/` (`run_tests.sh --emu`; needs `arm-none-eabi-gcc` and
  the python packages `unicorn` and `pyelftools`): `cortexm_emu.py` executes the unchanged ARM image in a
  virtual time counted in CPU cycles, with its own interrupt controller; `stm32_emu.py` models the
  registers of the peripherals that the INDX drivers use - RCC with the clock tree, GPIO, USART with DMA
  and an RS-485 bus for the STM32F427; RCC, FDCAN with its message RAM on a CAN bus (arbitration,
  acknowledge, error frames, error counters, bus off) and the USB device with an enumerating host for the
  STM32H503 - and reports what hardware would not forgive; `emu_host.py` speaks Klipper's host protocol
  to the image; `run_emu_test.py` puts the simulated head and the simulated tool offset sensor on those
  buses. This is the first time `src/stm32/puppybus.c` (non-blocking part) and `src/stm32/canfd_port.c`
  are executed at all. Found and fixed: **(1)** `src/indx_head.c`: after a shutdown that hit a transfer
  in flight, the "heater off" write was sent at once, on top of the head's answer - two drivers on the
  bus, both frames destroyed, and the heater only off with a retry; the shutdown code now waits for the
  answer or the response deadline, as the poller does. **(2)** `src/stm32/canfd_port.c` gave up frames by writing
  `TXBCR`, which is not meant for the Tx fifo mode the controller runs in (it would have sent frames out
  of order or not at all after a cancellation); frames that could not be sent are now dropped 100ms after
  the last one was queued, by the fifo reset that comes with configuration mode, and a full fifo drops
  the new frame only (`canfd_port_note_dropped()` in `src/canfd_port.c`; counted in `tx_dropped`).
  **(3)** The same driver stayed "bus off" until the host sent a frame; it now restarts the controller
  from the same timer. Known and left as it is: a received CAN frame that does not fit into the USB
  transmit buffer of the extension board is dropped without being counted (documented). **The models
  have a second opinion:** `prusa_hal_xcheck.py` (with `run_tests.sh --emu --prusa DIR`) compiles code
  that works on the real boards from a Prusa-Firmware-Buddy checkout - the CAN FD driver and clock setup
  of Prusa's extension board firmware (`hal_pub.cpp`, `hal_clock.cpp`), unchanged, and ST's HAL drivers
  for the USART and its DMA streams with the settings of Prusa's xBuddy firmware - and runs it in the
  same emulated chips, where it has to work without a complaint from the models; then it compares the
  registers that the port's drivers set with what that code sets. That showed gaps in the emulator
  (joining a busy CAN bus, the bit-band region of the Cortex-M4, DMA interrupts and circular mode) and
  **(4)** one difference in the port: `src/stm32/canfd_port.c` now switches the protocol exception
  handling of the controller off (`CCCR.PXHD`), as Prusa's firmware does. Also: the check of
  `run_tool_offset_test.py` that every nozzle reaches the same place allowed less than what the 0.04mm
  steps of the simulated motors can put between two nozzles, and failed once in a while; it now allows
  for the steps. What the cross-check does not reach (error counters, "bus off", analog matters, the
  USB model) is listed in `coreone/docs/INDX.md` and `coreone/test/indx/README.md`. — 2026-12-07
- **INDX: the accelerometer of the head, ⚠ NOT RUN ON HARDWARE (new micro-controller code: the xBuddy
  must be rebuilt and reflashed).** `src/indx_head.c` forwards the samples that the head adds to its fifo
  when told to (pairs of samples of 10 bits per axis, without a time) as a second `sensor_bulk` stream
  (`config_indx_head_accel`, `query_indx_head_accel`), and notes what it had received at every fifo read
  that emptied the head's fifo (`query_indx_head_accel_status`): the host module
  `klippy/extras/indx_accelerometer.py` hands that to Klipper's `FixedFreqReader`, which finds the rate
  of the chip and the time of each sample from it. `[indx_accelerometer]` is an accelerometer for
  `[resonance_tester]` and the `ACCELEROMETER_*` commands, with the axes as Prusa's firmware maps them;
  it counts lost samples and tells the user of a recording that hit the ±2g that the chip measures.
  `indx_head.py` gained the config bit that makes the head send. Tests: the simulated head has the
  accelerometer (`head_sim.py`, with a chip clock that is off by 1.3%); `run_sim_test.py` checks a
  vibration and a push of known frequency and time, lost reads and clipping; `run_toolchanger_test.py`
  runs Klipper's `MEASURE_AXES_NOISE` on it; `prusa_xcheck` puts accelerometer messages through Prusa's
  fifo encoder and compares the scale. **The emulated xBuddy found a fault that the other tests could
  not:** with both streams on, one pass of the poller could queue two full messages of samples, more
  than the 96 bytes of the transmit buffer of a serial console, which drops what does not fit (a USB
  console has 192 bytes). The poller now sends at most one message of samples per fifo read, and the
  load cell samples in shorter messages while the accelerometer stream is on. Also: the simulated head
  no longer fails a request that it finds queued behind others because its thread was kept waiting
  (it answers the last one and counts the event). — 2026-12-07
  *Later (2026-12-10), two faults of this test, none of the port:* it expected exactly one marked gap
  after reads that fail for 40ms. The simulated head, with the few samples it is given there, gets six
  of them into an answer for as long as load cell samples wait as well, and marks a second gap when a
  read then takes 4ms (seen once in a whole run, and in about 3 of 100 on a machine that is kept busy;
  klippy counted two each time). The head now notes each gap that it marks and the test compares
  klippy's count with that. And the recording was read as soon as the file had 20kB, while the process
  that writes it was still at it; the test now waits for its lines.
- **INDX: the simulated machine of a printer model (tests only).** The fourth step towards a Core
  One L with INDX. The numbers of `coreone/test/indx/machine_sim.py` - the step scale of its motors,
  the frame, the docks, the vent's lever, the sheet, the waste bin and the part beside it, the tool
  offset sensor, the cleaner's origin - are a table per model (`MODELS`), and `INDX_SIM_MODEL` in the
  environment picks one; without it the simulated machine is the Core One it was, number for number.
  The Core One L's are Prusa's (frame, docks, sheet, cleaner's origin, sensor; 1.8 degree motors: half
  the steps per mm and an electrical cycle twice as long; Z 800 steps per mm), with the Core One's bin
  and sensor block moved to where Prusa has the L's, and no vent, because where the L's lever is in
  the way of the head is not known. There is no configuration of the simulated L yet, so no suite runs
  it. New `machine_sim_model_test.py`. — 2026-12-20
- **INDX: park a nozzle that is not known, after a check that the dock is free, ⚠ NOT RUN ON HARDWARE
  (host-side, NO reflash).** `INDX_PARK_NOZZLE [DOCK=<n>]` and `M1984 [T<n>]` in
  `klippy/extras/indx_toolchanger.py`, after `bump_to_dock()` and `manual_tool_park()` of Prusa's
  firmware: the head goes in front of the dock and into it as a homing move on the Y end stop (the stall
  detection). A head that is stopped short of the dock backs out, X and Y lose their homing and the
  command fails; one that gets in parks the nozzle as the tool of that dock. Options `bump_speed`,
  `bump_current`, `bump_tolerance`, `bump_retreat`. The message about an unknown nozzle names the
  command, and the menu of the screen has it (`Nozzle in head` → `Park in dock`). Tests: in
  `machine_sim.py` a nozzle in a dock now stops a head that holds one (through the limit that
  `gpio_sim.c` already had for the docks), and only motors that push on for more than a millimeter count
  as a crash; `run_toolchanger_test.py` sends an unknown nozzle to an occupied dock and to its own, does
  the same with a known tool, and checks that a nozzle told to be another one is still reported as
  pushed into a nozzle; `screen_ui_test.py` covers the menu line. Unlike Prusa's firmware it needs a
  calibrated dock. — 2026-12-07
- **Three ways into something: a failed home, a second PAUSE, the way back from the last dock (host-side,
  NO reflash).** (1) A `[homing_override]` whose script fails no longer leaves an axis homed that the script
  only took for homed (`SET_KINEMATIC_POSITION`): a print that was cancelled for a home that failed moved
  the bed down from a height that nobody knew (`homing_override.py`, `force_move.py`). (2) `PAUSE` while
  the print is paused is refused: it forgot that the nozzle had been in the waste bin, and `RESUME` went
  back there through the wall (`client.cfg`; `pause_resume` has a `pause_count`). (3) `T7` with a return in X
  and Y goes around the corner of the waste bin, and to behind the cleaner around its wall
  (`indx_toolchanger.py`, `indx_nozzle_cleaner.py`). A print of `coreone/slicer` has no such return. Found
  by a review, in the simulated machine only. — 2026-12-16
- **INDX: the bed mesh is looked up at the nozzle, not at the tool head (host-side, NO reflash).**
  The tool offset is a move transform above `[bed_mesh]`, which therefore got the position of the
  head. `indx_toolchanger.py` now keeps the X/Y offset of the tool in the head as the lookup offset of
  the loaded mesh (`ZMesh.set_mesh_offsets()`, what `BED_MESH_OFFSET` sets), on a tool change, on a
  changed offset and when a mesh is loaded (it wraps `set_mesh()` of the `bed_mesh` object;
  `bed_mesh.py` is not changed). — 2026-12-07
- **No print starts while a nozzle is missing from the head (host-side, no reflash).** When the head
  had lost its nozzle, a print that was set to start later still started at its time, and so did one that
  somebody started: it homed and went for a tool while a hand could be putting the nozzle back. These
  starts (`SDCARD_PRINT_FILE`, `M24`, `PRINT_AFTER`, `HOST_PRINT STATE=start`) are refused now, with what to
  do, until a tool is picked or `INDX_SET_TOOL` says what is in the head. The same goes for a nozzle in the
  head that the printer doesn't know, which let the print home and then stopped it at its first tool
  change. A paused print goes on as before (Dockside #348). — 2026-12-31
- **A delayed print doesn't start while the dock screws are tight (macros, no reflash).** The guided
  calibration has the screws of the docks tightened to measure them, and asks for one turn back at the end.
  Whoever stopped in between and set a print for later (`PRINT_AFTER`) had it pick its first tool from docks
  that can't give way, with nobody at the printer. It is refused now while the saved variable
  `calibrate_screws` says that they are tight, and one that waited already is dropped when its time comes,
  with a message that says what to do. A print that somebody starts by hand is not. Nothing changes for a
  printer that was never calibrated with the guide. — 2026-12-26
- **The waste bin: standard or extended (macros, no reflash).** The count of `coreone/macros`
  took every bin as full after 3000 pellets. Prusa's firmware counts alike for both bins and
  has 3000 for the standard and 150000 for the extended one (`Configuration_COREONE_adv.h`).
  New `WASTEBIN BIN=STANDARD|EXTENDED`, kept as `wastebin_capacity` as before; `CALIBRATE_PRINTER`
  asks which bin there is, and so does the prompt of a full bin on a printer that was never
  told. Without an answer it stays 3000, as in the firmware. — 2026-12-17
- **The last line of a file, and what is known of earlier prints (host-side, NO reflash).** The virtual SD
  card runs the last line of a file that does not end with a newline: it was left out, and the print was
  reported as complete (`virtual_sdcard.py`). `print_stats` has `job_count`, the prints that have begun
  since klippy started, which unloading a file does not reset: `PRINT_AFTER` asks whether the plate is
  clear by that, and it starts only the print whose time has come, and not one that was set in its place
  while other commands ran. A `[delayed_gcode]` whose time is set anew while it waits for other commands
  counts from then, and not from when its old time was over (`delayed_gcode.py`). The tool changer counts the tools that prints pick (`stats.print_picks`), so
  that `WASTEBIN` misses none at the end of a print and counts a change of tool once. Found by a review. — 2026-12-16
- **Homing: an old `G92` counts for nothing in it (host-side, NO reflash).** A home of Z with a probe did not
  end what a `G92 Z` before had called the heights, as a home with an endstop does: the next print went on
  by that. And the script of a `[homing_override]` moved by such names before it had homed anything: `G28`
  ended with "Move out of range", or moved the bed by more than it was to (`homing.py`, `gcode_move.py`,
  `homing_override.py`). An axis that is not homed keeps its name. Found by a test of the calibration. — 2026-12-17
- **A host's line is read whole, and a wait for a heater that was turned off ends (host-side, NO reflash).**
  Klipper decoded each block that it read from a host by itself: a block that ended within a character
  of a comment (a degree sign) was thrown away with all of its commands, and so was the next one. Whole
  lines are decoded now (`gcode.py`). A line that is not UTF-8 is an error of its own, with the `ok` that
  the host waits for, and the lines around it run (#377). `scripts/logextract.py` writes the g-code of a
  shutdown log with the bytes that came. `TEMPERATURE_WAIT` with a `MINIMUM` went on for
  ever when `[chamber_protection]` turned its heater off, and the cancel of the print waited behind it.
  It ends with an error now, with and without `[soft_cancel]`, and the print is cancelled once (#384),
  also where there is no `CANCEL_PRINT` or one that fails: the file is unloaded in any case. The
  same wait ends when the nozzle is lost, and the print is paused, as with `M109`. Waits to cool down go
  on. So do waits for a sensor that nothing regulates, except one for a `MINIMUM` in a print that is being
  stopped. Two more of the kind: `PID_CALIBRATE` turned a heater on again that the chamber protection had
  turned off, and the heater self-test waited for ever for a reading or a nozzle that was gone while a
  heater cooled down. New `gcode_input_test.py` and `wait_end_test.py`, which lists every loop of
  `klippy/extras` that waits, with what ends it. — 2026-12-24
- **Pause works while the bed or the chamber heats (host-side, NO reflash; ⚠ SIMULATED ONLY).** A Pause
  of a screen during `M190` or `M191` of a file had to wait until they were warm. It now ends that wait
  as a Cancel does, the targets stay, and `RESUME` runs the line again (`is_wait_line()` of
  `klippy/extras/virtual_sdcard.py`). In any other wait it comes after that command, as before.
  — 2026-12-26
- **Cancel works while the printer heats (host-side, NO reflash; ⚠ SIMULATED ONLY).** A Cancel on a
  screen waited until the nozzle, the bed or the chamber was warm, as a wait for a temperature keeps
  g-code to itself. `klippy/extras/pause_resume.py` now notes what a screen sends before it waits for
  its turn, and `check_abort()` of `soft_cancel.py` ends the wait for a cancel. That is no error of the
  print. A pause says that it comes after the step that runs. Cancel, Pause and Resume are also only for
  the print that there was when they were sent, or that they name (`CANCEL_PRINT JOB=3`): one that came
  too late used to hit the next print. New test `coreone/test/indx/heat_cancel_test.py`. — 2026-12-26
- **INDX: a nozzle lost while it is heated no longer blocks g-code (host-side, NO reflash).** A lost
  nozzle turns the heater off at once and does the rest when the running g-code lets it. A running
  `M109` never did: with a target of zero the heater of the head counted as busy until the nozzle
  was at 0°C. `IndxHeaterControl.check_busy()` in `indx_head.py` is no longer busy without a target
  (Klipper itself does not wait for a target of zero either), and the heating waits of
  `indx_nozzle_cleaner.py` and `indx_tool_offset.py` end with an error when the heater is turned off
  under them. Tested on the simulated machine: a nozzle lost during the `M109` of a printed file
  (the print is paused) and while the cleaner heats it. — 2026-12-07
- **A screen can have the question of a failed tool change asked again, with X and Y switched off
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** `INDX_RETRY_CHANGE CHANGE=<n> ASK=1`: where the head has to
  be pushed out of a dock by hand, X and Y are switched off (also if something had switched them on in the
  meantime), and the question comes again with a new number. Nothing moves and nothing is heated. Without
  `ASK` the command did the same while the motors were on, but if they had gone off by the time it ran, it
  meant that the head is out, and X and Y were homed, maybe with a hand at the head. `_SCREEN_CHECK.covers`
  lists it as `change_ask`. Tested in `change_retry_test.py`: every change of a print, of a file and of a
  host, that fails with the head in a dock. The test of `covers` was never called, nor was the simulated
  cancel of a print that heats (`test_cancel_heating`); both run now, and `ci_suites_test.py` fails for a
  test function that nothing calls. — 2026-12-27
- **INDX: a tool change that fails in a print asks what to do, ⚠ NOT RUN ON HARDWARE (host-side, NO
  reflash).** A `T<n>` or `P0` of a print that failed, also after the tries that the printer makes by
  itself, canceled the print. Now the print is paused: the bed goes down, X and Y are homed, the head
  parks where a pause does, and the printer asks. **Try again** repeats the tool change and continues the
  print from where it would have been, as often as needed; **Cancel print** ends it. If X and Y can't be
  homed, or the head is still in the dock, their motors go off and a hand has to pull the head out first
  (**Head is out**). Prusa's firmware asks the same (`handle_toolchange_failure()` of
  `toolchanger_indx.cpp`), but waits inside the command, which would lock out the buttons, a cancel and the
  idle timeout here. New `INDX_RETRY_CHANGE`, the status `change_due` of `[indx_toolchanger]` and
  `coreone/macros/tool_change.cfg`, which `indx.cfg` includes; without that file such a print is canceled
  as before, and so is one whose tool change is a step of a macro. While the question waits, `RESUME` shows
  it again, whatever would move the head is refused, and g-code moves no filament
  (`hold_filament_callback` of `gcode_move.py`), as the extruder's motor turns the lock. A nozzle that is
  stuck half way, where the head can't tell, now counts as still there after a park, which is repeated;
  before, that ended the print at once. A home between two tries no longer loses what a `G92` of the print
  called X and Y, nor its `G91` and its speed (the homing script moves with `G90`): the next relative move
  went to that place as an absolute one. A host that has sent lines ahead gets the error as before
  (`get_waiting_lines()` of `gcode.py`). New `change_retry_test.py`; two simulated prints in `run_macro_cancel_test.py`. —
  2026-12-26
- **INDX: a nozzle lost during a print no longer blocks g-code (host-side, NO reflash).** The check
  for a lost nozzle paused a running print with `run_script("PAUSE")` while it held the mutex of the
  g-code dispatcher, which that call takes again: the handler waited for itself, the print was not
  paused and no further command ran. It now pauses with `run_script_from_command()`. The simulated
  machine got `[virtual_sdcard]` and `[pause_resume]`, and the test loses its nozzle while a file is
  printed. — 2026-12-07
- **A filament change and a skipped object name their print (host-side, NO reflash; ⚠ SIMULATED ONLY).** A
  command that a screen sends may wait behind a long step, and could then begin a second filament change or
  skip an object of the next print. `M600 CHANGE=<c>` only goes on with that change, `M600 JOB=<j>` and
  `EXCLUDE_OBJECT NAME=<name> JOB=<j>` only work in that print, and with `JOB` the last object that is
  left isn't skipped. Without these parameters both are as before. `covers` of `_SCREEN_CHECK` lists what the
  printer looks at, for a screen that also runs with older versions. — 2026-12-26
- **A cancel also stops the line that a computer sends last (host-side, NO reflash; ⚠ SIMULATED ONLY).** A
  computer that streams a print sends its next line for each `ok`. When a cancel waited behind a long line
  (`M109`, `G28`), that next line was on its way as the cancel ran, and ran after it: the nozzle could heat
  again, or the printer home, with nobody printing. `CANCEL_PRINT` now reads it first (0.1 s) and leaves it
  out. What the computer sends once it reads `action:cancel` runs as before. — 2026-12-26
- **INDX: a tool change at the end of an axis no longer fails (host-side, NO reflash).** The head
  returns to where the new nozzle is at the place of the last one. With tool offsets that can be
  past the end of an axis — after `G28 X Y`, when the head stands at both endstops, or when a tool
  change homes X and Y itself — and the change then ended with "Move out of range" after the pick.
  `indx_toolchanger.py` now limits the return position to the range of the axes, as
  `apply_motion_limits()` does in `final_tool_change_moves()` of Prusa's `toolchanger_indx.cpp`
  (tested at a corner of the simulated machine). — 2026-12-07
- **INDX: `SET_HEATER_TEMPERATURE` sets the target of the tool in the head (host-side, NO reflash).**
  `indx_toolchanger.py` takes over `SET_HEATER_TEMPERATURE HEATER=<the heater of the head>` (what the
  web interfaces send; `heaters.py` is not changed) and handles it as `M104` without a tool. Before,
  the heater followed it but the stored target of the tool did not, and the next park and pick
  brought back the target of the last `M104`. — 2026-12-07
- **INDX: tool mapping and spool join, ⚠ NOT RUN ON HARDWARE (host-side, NO reflash).** New
  `klippy/extras/indx_tool_mapping.py` (`[indx_tool_mapping]`), after `tool_mapper.cpp`,
  `spool_join.cpp`, `M863` and `M864` of Prusa's firmware: `M863` maps the tools that g-code names to
  other tools of the printer (`T<n>` and the `T<n>` of `M104`/`M109` go through the mapping, by a hook
  in `indx_toolchanger.py`), `M864` joins spools, and `INDX_SPOOL_JOIN` goes on with the joined tool:
  the old one is parked cold, the new one picked with its target, purged (in the nozzle cleaner, or by
  a `purge_gcode`) and returned to the position and the extruder position of the print. Unlike the
  firmware, nothing starts a join by itself (the per-tool filament sensors are not ported), there is no
  unload procedure (`unload_gcode`), and mapping and joins stay until they are reset. What names a
  tool of the printer is not mapped: new `INDX_PICK_TOOL TOOL=` and `SET_INDX_TOOL_TEMPERATURE TOOL=
  TARGET=` in `indx_toolchanger.py`, which the menu of the screen (`menu_indx.cfg`) now sends in
  place of `T<n>` and `M104 T<n>`. A join while the mapping is switched off starts from no mapping,
  not from the table that `M863 E0` keeps. Tests:
  `tool_mapping_test.py` (the tables), `prusa_join_xcheck` (20000 random operations through the
  functions cut out of Prusa's `spool_join.cpp` and through the port), `run_toolchanger_test.py` (mapped
  tool changes and a join on the simulated machine). — 2026-12-07
- **INDX: the nozzle cleaner and waste bin, ⚠ NOT RUN ON HARDWARE (host-side, NO reflash).** New
  `klippy/extras/indx_nozzle_cleaner.py` (`[indx_nozzle_cleaner]`), after `nozzle_cleaner.cpp`,
  `tool_nozzle_cleaning.cpp`, `G750.cpp` and `G12.cpp` of Prusa's firmware: `G750` (a move in the
  coordinates of the cleaner, past tool offset handling and bed mesh), the sequences of the firmware
  with its numbers (`G12 S<n>`, `INDX_CLEAN_NOZZLE SEQUENCE=`; each can be replaced in the
  configuration), the cleaning of a nozzle before it is measured (`INDX_CLEAN_NOZZLE FOR_PROBING=1`:
  purge hot, wipe at the temperature where the filament is soft, cool down for probing) and
  `INDX_CLEAN_TOOLS` (the firmware's `M1970`). `INDX_TOOL_OFFSET_CALIBRATE` gained `CLEAN=0|1` and
  cleans each nozzle first when there is a cleaner (`clean_before_measuring`) — which removes the
  largest known difference between this calibration and Prusa's. Not ported: the calibration of the
  cleaner's position (`origin_offset` is set by hand), the fill level of the bin, the retraction after
  a purge. Tests: `machine_sim.py` has the bin, its wall and the brush and reports a nozzle that goes
  through the wall or purges outside the bin; `run_toolchanger_test.py` runs every sequence, the
  cleaning before a measurement and `INDX_CLEAN_TOOLS`; `run_tool_offset_test.py` calibrates with
  cleaned nozzles. The simulated bin found a fault while this was written: from in front of the last
  dock, the approach to the cleaner went through the wall of the bin (it now goes around the corner, as
  the parking code of the firmware does). **The position of the cleaner is a constant of Prusa's firmware that the firmware
  corrects per printer; the moves are made at the full speed of the printer** — see
  `coreone/docs/INDX.md` before the first `G12`. — 2026-12-07
- **INDX: a message when a fan stops in a print (host-side, NO reflash; ⚠ SIMULATED ONLY).** Only the
  heat break fan was watched. New `klippy/extras/indx_fan_watch.py`, `[indx_fan_watch]` of
  `machine-common.cfg`: the print fan, the dock fan, the chamber fans and the fan of the filter. One
  that is on and hasn't turned for ten seconds gets a message, once in a print, and the print goes
  on. (Prusa's firmware pauses for the print fan.) The head reads its print fan at full power only,
  so it is only judged there. `printer.indx_fan_watch` has `fans` and `stopped`, and
  `printer.indx_head` the head's own `print_fan_ok`. — 2026-12-26
- **INDX: the heater self-test, ⚠ NOT RUN ON HARDWARE (host-side, NO reflash).** New
  `klippy/extras/indx_heater_selftest.py` (`[indx_heater_selftest]`, `INDX_HEATER_SELFTEST`), after
  `heaters_selftest.cpp` and the self-test mode of `indx_hotend.cpp` in Prusa's firmware: the nozzle is
  heated to 290°C and judged by the current of its coil (a nozzle that does not sit right takes
  little), by how it heats and by the hotend model, whose runaway check becomes the verdict of the
  test instead of a shutdown (`set_runaway_handler` in `indx_hotend_model.py`); the bed gets full
  power for a minute and must end in a temperature window. A hot heater is turned off and cools down
  first, and the nozzle is not heated if the heatbreak fan does not turn in the head's self-test mode
  (`set_selftest_mode` in `indx_head.py`, a config bit that was always sent as 0). The test has a
  heating watch of its own (Prusa's `heater_watch.cpp`) so that a dead heater is a result before
  Klipper's `verify_heater` makes it a shutdown; thermal faults of the head and `verify_heater` itself
  still shut down. Results are kept in memory only. Tests: `heater_selftest_test.py` (the logic
  against calculated heaters), `run_toolchanger_test.py` (the simulated head got a coil current, a
  heater that can be weak and a heatbreak fan that can stall; a simulated bed). The simulated head
  regulates more tightly than before (it stayed a degree under a 290°C target). The current window
  (1.7A to 2.5A) is marked "to be tuned on hardware" in Prusa's sources. — 2026-12-07
- **INDX: a purge in the nozzle cleaner counts for the lock of a fresh nozzle (host-side, NO reflash).**
  The lock of a nozzle that was just picked is only tight after some extrusion, and a retraction that
  comes first is preceded by an extrusion of `finish_lock_distance` and back. An extrusion of `G750`
  does not pass the tool changer's moves and was not counted since the change that counts an
  extrusion only once its move is accepted: after a purge in the bin (a spool join does one) the next
  retraction of the print still extruded and retracted 1.2mm first, over the print. `G750` now reports
  what it extruded (`note_extruded()` of `indx_toolchanger.py`). The simulated machine notes the
  furthest that the extruder went, and the test failed without the fix. — 2026-12-08
- **INDX: probing takes the X/Y offset of the nozzle into account (host-side, NO reflash).** With a
  load cell probe the nozzle is the probe, and `indx_toolchanger.py` already reported the Z offset of
  the tool in the head as part of the Z offset of the probe. Its X/Y offset was left out: what probes a
  list of points (`BED_MESH_CALIBRATE`) moves the tool head directly, so the nozzle touched the bed
  beside each point, by its offset, and the height was noted for the point — while the mesh is looked
  up where the nozzle is. The X/Y offset of the tool is now the X/Y offset of the probe. Tested on the
  simulated machine: `PROBE` with a nozzle at 100, 100 and an offset of 2, -1 reported 98, 101 without
  the fix. — 2026-12-08
- **INDX: a firmware file that the bootloader of a Core One with INDX takes (build tooling).** The
  BBF of `pack-bbf.sh` said "Core One, version 1". The bootloader of a printer that was converted to
  INDX expects version 10, as Prusa's `COREONE_INDX` firmware has it (`CMakeLists.txt` of
  Prusa-Firmware-Buddy), and refused the file with error #36611 — seen on a printer.
  `PRINTER_VERSION=10 pack-bbf.sh` packs for it; the default is unchanged. Seen on that printer:
  the bootloader took the file packed so, and the firmware (coexist, INDX head support compiled
  in) answered `identify` over USB with its version. The screen went on showing the bootloader's
  last picture, as nothing draws on it before the host connects. — 2026-12-09
- **A Klipper host in containers, ⚠ NOT RUN ON DOCKER DESKTOP OR WITH A REAL BOARD (host tooling,
  nothing in Klipper changed).** New `coreone/docker/`: for a computer with Docker Desktop, which
  cannot give a container the USB port of the board. `serial_bridge.py` (Python 3, no packages)
  carries the port over TCP — `serve` on the computer offers it to one client, `attach` in the
  container joins it to a pseudo terminal that klippy opens as its `serial`; both ends wait when
  the other is away, as on a `FIRMWARE_RESTART`. `Dockerfile` builds klippy of the checkout and
  Moonraker (from PyPI), `docker-compose.yml` adds the Mainsail image and offers the web interface
  and Moonraker to the computer itself only. Configuration and logs are in
  `coreone/docker/printer_data/`, which is not committed. Meant for bringing a printer up: the
  delay that the bridge adds to every message is not measured. Checked on Linux against the
  simulated micro-controller: connect, commands from Mainsail in a browser, loss and return of the
  board. — 2026-12-09
  A client that reset its connection while the port was away ended the bridge's server (an error
  of the socket that was not caught); it now goes on to the next client. Test:
  `coreone/docker/serial_bridge_test.py`. — 2026-12-10
- **INDX: telemetry for Grafana, ⚠ NOT RUN ON HARDWARE (new micro-controller code: the xBuddy has to
  be reflashed).** What it takes to watch a printer over days. In Klipper only the status grew:
  `printer.indx_head` has the error counters of the bus to the head (`bus_timeouts`, `bus_bad_frames`,
  `bus_exceptions`), the longest that the head took to answer in the last second and since its start
  (`bus_response_time`, `bus_response_time_peak`; `src/indx_head.c` measures it and reports it with
  `indx_head_stats`, which got the field `max_response`, and `indx_head.py` now asks for the
  statistics once a second) and a count of status reports; `printer.indx_toolchanger` has `stats`
  (tool changes, failed ones, retries of parking and picking, lost nozzles) and `last_change` (tools,
  whether it completed, its duration and how much of it was parking and picking). `get_status()` of
  the head now has all its keys from the start, as a subscription only sees the keys of the first
  status. Everything else is outside Klipper, in the new `coreone/telemetry/`:
  `klipper_telemetry.py` (Python 3, no packages) reads the status of the printer objects through
  Klipper's API socket once a second and writes InfluxDB line protocol — over HTTP to InfluxDB 1.x or
  2.x, as UDP datagrams, or in the framing of the metric handler of Prusa-Firmware-Buddy
  (`utils/metrics`), so that a printer with Klipper lands in the same database as printers with
  Prusa's firmware; a Grafana dashboard for a Core One with INDX, a `docker-compose.yml` for InfluxDB
  and Grafana, and a systemd unit. Credentials of a database are read from the environment of the
  collector only. The samples of the load cell and the accelerometer are not recorded. Tested with
  `telemetry_test.py`, with the collector running against the simulated printer through tool changes
  (every field that the dashboard asks for has to be in the record), and with the answer times
  compared with the emulated RS-485 bus (reported 4 to 45µs longer than they are on the bus). Run
  once by hand against a real InfluxDB 1.8 with Grafana and against Prusa's unchanged handler; that
  is not part of `run_tests.sh`. See `coreone/telemetry/README.md`. — 2026-12-08
- **A full waste bin pauses the print (host-side, NO reflash; ⚠ SIMULATED ONLY).** The count of
  `wastebin.cfg` only showed a message, and the print went on with waste that no longer drops into
  the bin. New `klippy/extras/indx_waste_bin.py`, `[indx_waste_bin]` of `wastebin.cfg`: when the purge of a
  tool change is over and the nozzle is out of the bin, and before the next line of the print, the
  bin is counted, and a full one pauses the print, of a file or of a host: parked, nozzle off, three
  beeps, and a question with `Emptied`, `Go on anyway` and `Extended bin`. Once in a print, until
  there is room again. `WASTEBIN PAUSE=0` leaves it out. An error on the way never ends the print. A tool
  that fed nothing in the same purge comes first (`[indx_stuck_filament]`): the bin pauses at the next one.
  Prusa's firmware does the same, and purges once more before it goes on; this doesn't. New event
  `indx_nozzle_cleaner:purge_over` of `G12 S91`. — 2026-12-26
- **INDX: head power through an extension board on Prusa's stock firmware (host-side, NO
  reflash; run on one printer after the fix in the next entry).** The head is powered from a port of the extension board, which
  is off until the board's firmware is told to turn it on - so far that took the board on this fork's
  firmware (`[tca6408a]`), which has to be flashed with a strap or a programmer. New
  `klippy/extras/stock_extension.py` (`[stock_extension]`) leaves the board as it is: while klippy
  connects it has the board's bootloader (bus address 0x11) start the firmware that is on the board
  (the bootloader takes back the salted hash that it calculates itself), waits for the firmware at
  0x21 and writes its settings register file (0x9000: fans, leds, USB power, the power and the reset
  line of the port), as Prusa's `PuppyBootstrap` and `indx_head_power_on()` do. It registers its
  connect handler while the config is read, so it is done before `[indx_head]` starts the head.
  `STOCK_EXTENSION_STATUS` and `printer.stock_extension` report the board's readings. The outputs are
  set once: the bus can not be shared with a head that is polled, and nothing else of the board (tool
  offset sensor, CAN) is reachable this way. `indx_head.py` gained `stop_polling()`, used before the
  board is talked to when a micro-controller that was not reset still polls the head. Tests:
  `extension_sim.py` (bootloader and the two register files of the stock firmware, on the bus of the
  simulated head, which now only hears and answers while the board powers it) and
  `run_stock_extension_test.py` (first start, a host restart with a board that keeps running, a
  firmware restart, a slow bootloader, no board, a wrong board, settings refused, every output from
  the config), in `run_tests.sh --sim`. See `coreone/docs/INDX.md`, "Head power". — 2026-12-10
- **INDX: a bootloader that is busy while it calculates its hash (host-side, NO reflash).** The first
  run of `[stock_extension]` on a printer stopped with "no response from addr 0x11 cmd 0x0f": the
  board's bootloader answers the request to calculate the hash of its firmware only when it is done,
  not at once as the simulated bootloaders did, and `[indx_head]` waited for the same answer from the
  head's bootloader. Both now use `read_fingerprint()` in `puppybus.py`, which does what Prusa's
  `PuppyBootstrap` does: send the request without waiting for an answer, ask for the hash a second
  later, and ask again when the bootloader is still busy or when the late answer to the request comes
  in its place. The simulated head and the simulated extension board are busy and answer late now.
  With that, a Core One with INDX started its extension board and its head and polled the head
  without bus errors (communication only; see "Head power" and "Not yet verified on hardware" in
  `coreone/docs/INDX.md`). — 2026-12-10

- **INDX: precise homing of X and Y, ⚠ NOT RUN ON HARDWARE (host-side, NO reflash).** On the first
  printer a tool pick failed after a home that had started a few millimeters from the frame: the head
  stood about 1mm beside the docked nozzle. Homing against the frame is only good to some tenths of a
  millimeter there. New `klippy/extras/corexy_home_refine.py` (`[corexy_home_refine]`: `COREXY_HOME`,
  `COREXY_HOME_CALIBRATE`, `COREXY_HOME_MEASURE`) follows the precise homing of Prusa's firmware for
  CoreXY printers (`homing_corexy.cpp`): after a coarse home both motors go to a set phase, one motor
  alone runs the head into the frame once each way, and the two distances - less a fraction that a
  calibration has measured - give the whole electrical cycles that each motor stands on, checked at a
  second point. X and Y are then set to the microstep. It differs from the fork's `mscnt_home.py`,
  which corrects one axis at a time by the phase at its stall and can not tell which way a home that
  is half a cycle off has to go. The measuring moves are Klipper homing moves of one stepper
  (`HomingMove` on that rail's end stops), so they stop on the driver's stall line as any sensorless
  home does. To test it the motors of the simulated machine (`coreone/test/indx/gpio_sim.c`) no longer
  lose single steps at a stop: they stay behind and push, skip by whole cycles, raise their stall
  line when the push grows, and pull a head that was moved while they were off to their phase when
  they are switched on; `sim_toolchanger.cfg` backs each axis off its stop after homing, as a
  motor that still presses the head on one stop is noted late at the other (0.1mm in the simulation).
  Tests: `coreone/test/indx/run_homing_test.py`. See "Precise homing" in `coreone/docs/INDX.md`.
  — 2026-12-10

- **INDX: precise homing looks for the stops (host-side, NO reflash).** The measurement ran on the
  first printer (`COREXY_HOME_MEASURE`): every stall was noted and the numbers repeat, but one motor
  does not find the stops where two do - the back one after 2.6 to 3.5mm and the left one after 5.6
  to 6.2mm, with the origin point 5mm from where both motors had stalled. `corexy_home_refine.py`
  expected them at 5mm give or take 1.2mm, as Prusa's firmware does, and would have refused every
  calibration and every home ("the motor stalled before a stop"). The first measurement of a
  calibration now takes a stop anywhere within the new `max_stop_offset` (3mm) of `origin_offset`,
  the rest of the calibration expects the stops where that found them (give or take one and a half
  cycles, which also bounds a missed stall there), and a home expects them where the calibration had
  them, give or take `max_error`. `calibrated_origin` holds those distances already, so nothing new
  is saved. After a precise home the position counts from where one motor finds the stops, so a home
  that is made precise once more (`COARSE=0`) expects them `origin_offset` away. A stop that is
  nearer than the motor needs to get to speed is refused with a message of its own. Two measurements in a row agree when they are half a cycle and a step apart (they came
  out 0, 16, 17, 32 and 33 steps apart, as a driver looks for a stall once per full step; under
  "less than half a cycle" three of four pairs would have been repeated). `COREXY_HOME_CALIBRATE`
  and `COREXY_HOME_MEASURE` say how far the stops are. The simulated
  frame (`gpio_sim.c`) can move its stops while klippy measures, and `run_homing_test.py` calibrates
  and homes with such stops. The calibration and a precise home have still not run on hardware.
  — 2026-12-10
- **INDX: a target above what the head takes is refused (host-side, NO reflash).** The head takes
  targets up to 300°C and `indx_head.py` sent it no more than that, without a word. With a `max_temp`
  of the extruder above 300 (room for an overshoot) Klipper took `M109 S310`, the head got 300, the
  heater waited for 310 that never came and `verify_heater` ended in a shutdown. The guarded
  `set_temp()` of the heater now refuses such a target at once. The tool changer (a target that is
  kept for a tool in its dock), the nozzle cleaner (`TEMP`) and the heater self-test check against
  the same limit (`get_max_target_temp()`). The simulated heaters have a `max_temp` of 320 for this;
  the test of the simulated head fails without the fix. — 2026-12-10

- **INDX: the coarse home of precise homing homes its first axis again (host-side, NO reflash).**
  The calibration and precise homes ran on the first printer. Two calibrations came out 0.03 of a
  cycle apart (0.01mm of belt), and six `G28` from all over the bed ended precise - but only with
  `max_error` at 2.5mm, and one of them had to home twice. The entry above has the reason wrong:
  it is not that one motor finds the back stop 2mm from where two do, it is that the home of X moves
  Y. Klipper looks at the stall of one motor when an axis homes, and until that is noted the two
  motors move the head along the stop it stands at. Homing Y and then X, the back stop was between
  less than 2.1 and 5.5mm from the origin point over 24 homes (the left one 4.7 to 6.2mm); homing X
  and then Y, it was at 4.4 to 4.6mm (the left one 5.1 to 5.9mm, 4 homes). `_home_coarse()` in
  `corexy_home_refine.py` now homes the first axis once, the second one twice and the first one
  twice again (new option `home_first_again`, default on; Y stays first, as that takes the head
  away from the docks). The simulated machine (`gpio_sim.c`: `home_slide`) can have the home of X
  move the head along its stop by a number of cycles, and `run_homing_test.py` homes with that
  (`test_home_slide`). The new order then ran on the printer: over four measured homes and six `G28`
  the back stop was at 4.4 to 4.6mm and the left one at 5.2 to 6.3mm, and all six `G28` ended precise
  at the first try with `max_error` back at its default of 1mm. — 2026-12-10

- **INDX: a dock is measured without a home (host-side, NO reflash).** With precise homing in
  place dock 0 of the first printer was measured twice (4.36, -27.82 and 4.36, -27.90) and four
  picks from it failed: the open head stood 2 to 3mm short of its seat and met the nozzle to one
  side. `INDX_DOCK_ACCEPT` counts the motor steps from the dock to where the head is homed, as
  Prusa's wizard does (`indx_dock_calibration.cpp`), and a home against the frame loses steps here:
  two `G28` in a row ended at the same position to the microstep with the step count of one motor
  16 cycles (1024 steps, 5mm of belt) further and the other one unchanged - a motor that the other
  one pushes back while both stand at a stop. That puts a dock 1.3 to 2.5mm off in X and in Y, the
  same way each time, and it explains docks that were 0.5 to 1.6mm from Prusa's positions before.
  New `locate()` in `corexy_home_refine.py` (`COREXY_HOME COARSE=0 SEARCH=1`) makes a position
  precise that is only known to `max_stop_offset`, by looking for the stops as a calibration does
  and without a coarse home; `indx_toolchanger.py` takes the head to be where the dock is expected
  once it has stalled in it, and uses that in place of the home (new `_locate_xy()`; without a
  calibrated `[corexy_home_refine]` it homes as before, and it homes and refuses the dock if the
  head is not found). `run_homing_test.py` measures its dock with a home of X that moves the head
  (7mm off with the old code) and makes a position precise that `COARSE=0` alone refuses. On the
  printer, after that: dock 0 at 3.10, -29.00 (1.26mm and 1.10mm from where the home had put it),
  the open head seated there, all eight docks found at the first try and within 1.1mm of Prusa's
  positions, and every tool picked and parked once at 20mm/s without a second try. Read against Prusa-Firmware-Buddy 7d9a6f1e13: the sequence, distances and
  currents of the dock calibration and of a pick are the same there; the speeds are not (into a dock
  at 100mm/s, homing at 70mm/s with sensitivity -2 and 1250mm/s2; the first printer runs 20, 50,
  0/-1 and 500 for its bring-up). — 2026-12-10
- **INDX: a lost nozzle also pauses a print that a host streams (host-side, NO reflash).** A lost
  nozzle paused a print only when `print_stats` said "printing", which only a file of
  `[virtual_sdcard]` makes it say. A host that prints a file itself (OctoPrint) got the message and
  a heater that was off, and went on sending moves. `indx_toolchanger.py` now also pauses when
  g-code arrived at the pseudo-terminal of klippy lately (or runs from there) and the printer is
  "Printing" for `idle_timeout` - how `filament_switch_sensor.py` tells a print. `PAUSE` then sends
  that host `action:paused`. G-code of the API alone pauses nothing, on purpose: `PAUSE` without a
  print leaves `pause_resume` paused, and the next `PAUSE` (of a print, or of its user) then only
  says "Print already paused". The sessions of the tests give klippy a pseudo-terminal of their own
  (`-I`, they shared `/tmp/printer`), and the test of the simulated machine loses a nozzle while it
  moves by g-code of the API (no pause) and by g-code sent to that pseudo-terminal (paused, the
  host told); the second fails without the fix. — 2026-12-11

- **INDX: a tool change does not leave the head in front of the last dock (host-side, NO reflash).**
  A home goes back (Y) first, on this fork as in Prusa's firmware for the printer
  (`HOME_Y_BEFORE_X`), and what is beside and behind the last dock is in the way of that: Prusa's
  firmware steps 40mm aside there before a home that it starts itself (`ensure_tool_homeable()`,
  and in the dock calibration "to avoid hardware collision with motor during homing"), and so did
  `indx_toolchanger.py` after a dock measurement or a failed change. But the head also rested in
  front of that dock after the last tool was parked - and once the motors have been off, or after a
  restart, the next home is an ordinary `G28` that knows nothing of where the head is. On the first
  printer that was noticed with the head standing there, before a home was sent. New
  `_leave_last_dock()`: a tool change (`T`, `P0`, `M1984`, `INDX_PARK_NOZZLE`) that would end in
  front of the last dock ends `LAST_DOCK_HOME_CLEARANCE` (40mm) to the side of it.
  `run_toolchanger_test.py` checks both ways there. — 2026-12-10

- **INDX: nothing is probed with an empty head, and a simulated bed that is not flat (host-side, NO
  reflash; ⚠ Z homing and bed leveling have NOT RUN ON HARDWARE).** The nozzle is the Z probe, and a
  head without one has nothing to feel the bed with: `G28 Z` would have moved the bed up into the
  head (Prusa's firmware picks a tool before it homes Z). `IndxLoadCell.check_can_probe()` in
  `indx_head.py` refuses while the head reports no nozzle, and `load_cell_probe.py` asks its sensor
  for that before a probing move (a sensor without the method is not asked). For the tests the bed
  of `machine_sim.py` can end where the sheet of a Core One with INDX does and have a shape, and
  the simulated machine reports a bed that is moved up into an empty head and a nozzle that is
  moved over the bed while it is pushed into it. New `coreone/test/indx/run_bed_test.py`
  (`run_tests.sh --sim`): a home that raises Z before anything else moves and homes Z at Prusa's
  `Z_SAFE_HOMING` point, also from a start with the nozzle on the bed; a mesh of seven by seven
  points on a bed that is tilted, bowed and twisted (0.58mm from its lowest to its highest point),
  which came out within 0.009mm of the bed; the nozzle within 0.006mm of its height over it with
  two tools; a probe beside the bed. With the check for a nozzle taken out, and with a home that
  does not raise Z first, the test fails. See "Z homing and bed leveling" in
  `coreone/docs/INDX.md`. — 2026-12-10

- **INDX: the g-code of a PrusaSlicer profile, and a printer profile for Klipper (host-side, NO
  reflash; ⚠ SIMULATED ONLY, nothing has been printed).** New `klippy/extras/indx_gcode.py`
  (`[indx_gcode]`): `M572` (pressure advance), `M906 P` (the extruder current of a purge),
  `M84`/`M18` with axes (only those motors), `M190 R`, `M106 P<n>` (not the print fan), `M555`
  and `G29 P1` (a mesh on the part of the bed that is printed on), `M600`/`M601` (`PAUSE`),
  `M201` and `M204` (the acceleration of a print stays within the `max_accel` of the printer
  configuration, which Klipper's own `M204` does not mind), and some two dozen commands of
  Prusa's firmware that are taken without a word. The sequence of `indx_nozzle_cleaner.py`
  that shakes a blob off a nozzle asked for 5000 mm/s² with `SET_VELOCITY_LIMIT`, on any
  printer; it now asks with the new `SET_INDX_CLEANER_ACCEL`, which gives it no more than the
  configuration has. In
  `indx_toolchanger.py`: `M109 R` and `M109 C` (both were read as a target of zero), `G27 W3`
  (to the dock of the tool in the head, with the lift, the ramp and the retraction on the way
  that Prusa's tool change g-code asks for) and `INDX_FINISH_LOCK` (tightens the lock of a
  picked nozzle without an extrusion: Prusa's profile extrudes for that below the temperature
  that Klipper extrudes at). New `coreone/slicer/`: Prusa's start, tool change and end g-code
  for the printer in a form that this fork takes, `make_profile.py`, which puts them into an
  exported PrusaSlicer configuration, and `make_multicolor_3mf.py` for models to try tool
  changes with. New `coreone/test/indx/run_print_test.py` with `print_two_tools.gcode`: klippy
  prints a file that PrusaSlicer 2.9 made with that profile on the simulated machine — home,
  mesh, prime, three layers with a tool change each, end — and what came out of which nozzle
  where is what the file has. A four-tool 3DBenchy sliced the same way (250000 lines, 408 tool
  changes) goes through klippy's batch mode without an unknown command or an error; that is
  not part of the tests. See "Printing from PrusaSlicer" in `coreone/docs/INDX.md` and
  `coreone/slicer/README.md`. — 2026-12-10

- **INDX: the fan of the docks (host-side, NO reflash; the pins were checked on a printer, the
  g-code is ⚠ SIMULATED ONLY).** The fan hangs on the print fan output of the xBuddy (PE11,
  tachometer PE10 with PF13 low), which no section drove: it ran all the time. With a
  `[fan_generic dock_fan]` on that pin it is off until asked for (on a printer, 2026-12-11: off
  after a restart, about 5800 rpm at full speed). `indx_gcode.py` passes `M106 P6` and
  `M107 P6` on to that fan (they were dropped; `M107 P<n>` was Klipper's own and turned the
  print fan off), gives it no less than 9 % when it is to run, and turns it off when a print
  from the virtual SD card is over that left it on - complete, cancelled or in error, not
  paused. That is what Prusa's firmware does (`M106_M107.cpp`, `finalize_print()`); it has no
  rule of its own for this fan. The rules are in the layer g-code of Prusa's profile, which
  `coreone/slicer` now has as well (`klipper_layer.gcode`, with `low_temp_types` in the start
  and `M106 P6 S0` in the end g-code): on from the second layer for a print with more than one
  tool and PLA or the like, at `S100` from the fourth for PETG and the like, else off.
  `print_two_tools.gcode` is sliced again with that. Tests: `M106 P6`, `M107 P6`, the least
  speed, other fan numbers and the print fan next to it (`run_toolchanger_test.py`); the fan
  runs in the print with two tools and is off after it, and a file that leaves it on has it
  stopped when it ends, not while it is paused, and when it is cancelled then
  (`run_print_test.py`). — 2026-12-11

- **Load cell probe: a safety limit that counts from the tare (host-side, NO reflash; found on
  a printer).** `klippy/extras/load_cell_probe.py` refuses a probe when the load cell reads
  more than `force_safety_limit` (5000 g at most) from the `reference_tare_counts` of the
  configuration. The load cell of an INDX head does not rest at one reading: on the first
  printer it rested between 10.8 % and 17.2 % of its range within a day, and after heating,
  wiping and a power cycle 5750 g from where the reference had been set that morning - a Z
  home ended with "Trigger analog error: RAW_RANGE" before anything had touched. New option
  `force_safety_limit_from_tare` in `[load_cell_probe]` (default off: Klipper's behaviour): the
  limit is counted from the tare that every probing move starts with, as Prusa's firmware
  does it. `run_bed_test.py` homes Z with the reading at rest moved 6000 g either way and runs
  on with it moved; without the option in the configuration of the test that home fails with
  RAW_RANGE. See "Z homing and bed leveling" in `coreone/docs/INDX.md`. — 2026-12-11

- **INDX: the thermistor of the chamber as a temperature sensor (host-side, NO reflash).** The
  thermistor hangs on the extension board, whose status `[stock_extension]` already read; it
  was in `printer.stock_extension.temperature` only. New `sensor_type: stock_extension` for a
  `[temperature_sensor]` (`klippy/extras/stock_extension.py`): it asks the board once in its
  `report_time` (5 s), takes what somebody else read in that time, and leaves the bus alone
  during a probing move. On the first printer the board is read while the head is polled since
  its xBuddy has a firmware with `indx_head_aux_request` (2026-12-11; 21 °C in a cold chamber).
  Prusa's correction for the temperature of the bed is not ported. `run_stock_extension_test.py`
  has the sensor follow the board, with and without a head that is polled, ask no more often
  than it should, and keep its reading while the board does not answer. `heaters.py` loads the
  section of the board when a sensor of the type is set up, as it does for `[indx_head]`, so
  the sensor may come before `[stock_extension]` in the configuration (the test has it there
  once; without that it ends with "Unknown temperature sensor"). — 2026-12-11

- **INDX: after a print - "Home all" with an empty head, and a bed that goes down (config and
  slicer profile, NO reflash; both asked for at the first printer after its first print).** A
  print ends with its tool parked, and a home of all axes was then refused at its Z ("There is
  no nozzle in the INDX head"). The `[homing_override]` of `coreone/docs/INDX.md` now picks
  tool 0 once X and Y are homed when the head is empty (`INDX_PICK_TOOL TOOL=0 S=1 L=0 D=0`,
  the tool of the printer whatever a print mapped its tools to, after the made-up Z is taken
  back: the tool change does not move a Z that is not known), as Prusa's firmware picks a
  tool before it homes Z; a head with a nozzle homes with it, `G28 X Y` picks nothing, and a
  `PROBE` with an empty head is refused as before. Run on the printer on 2026-12-11.
  `run_bed_test.py` has that home: tool 0 is picked without the bed moving up, and Z homes with
  it. The end g-code of `coreone/slicer` lowers the bed by 50 mm after the park
  (`klipper_end.gcode`; Prusa's profile for the Core One without INDX has the move, its INDX
  profile not), `print_two_tools.gcode` is sliced again and `run_print_test.py` checks where
  the bed ends up. The section on Z homing of `INDX.md` says what was run on the first printer.
  — 2026-12-11

- **INDX: what the stock extension board knows of its CAN FD bus (host-side, NO reflash;
  reading only).** Prusa's firmware on the board is the Cyphal master of the bus that the tool
  offset sensor hangs on, and passes the sensor's samples on over the puppy bus
  (`src/puppy/xbuddy_extension`, register files `CyphalNodeTable` 0x8200 and `CyphalBridge`
  0x8100; the sensor's control at address 0xDF) once the printer has answered its request for
  the digest of the sensor's firmware. `STOCK_EXTENSION_STATUS` now reads the node table, the
  requests for a digest or a piece of a file that are in the board's status, and the status of
  a sensor that is ready; `printer.stock_extension` has `nodes`, `digest_request`,
  `chunk_request`. A first step towards the X and Y of the tool offsets with the board on
  Prusa's firmware: the samples need more than an answer of 40 bytes, which is what the
  micro-controller passes on today. `run_stock_extension_test.py` has a board with a sensor to
  verify, to flash and ready. — 2026-12-11

- **INDX: the digest that the stock extension board asks for (MCU + host; ⚠ REFLASH of the
  xBuddy for the answer to go out - with the firmware of before the option does nothing).** The
  board takes the tool offset sensor into use once the printer has shown it the SHA-256 of a
  salt and the firmware that the sensor is to have (`src/buddy/digest.cpp`,
  `src/puppies/cyphal_flash_files.cpp` of Prusa's firmware). With the new option
  `tool_offset_sensor_firmware` of `[stock_extension]` (the file) the request is answered
  while klippy connects and the bus is its own - 49 bytes, too long for a request that the
  micro-controller passes on while the head is polled, and one more than `puppybus_txrx` took:
  its buffer is 52 bytes now (`src/stm32/puppybus.c`, `src/linux/puppybus.c`), and the new
  constant `PUPPYBUS_TXRX_MAX` tells klippy, which does not send what a micro-controller would
  stop for. A digest of another file has the board
  want the sensor flashed, which is said in the log and in `STOCK_EXTENSION_STATUS` and not
  done. klippy logs the fingerprints that the bootloaders of the board and of the head give of
  their firmware, and the new `coreone/bbf-puppies.py` lists and extracts the firmware of the
  puppies in a `.bbf` of Prusa's and tells which of them such a fingerprint belongs to: on the
  first printer both were of the files of one `.bbf`, whose sensor firmware is then the one to
  use. `run_stock_extension_test.py` has a board that is shown the right digest (the sensor is
  ready, and nothing is asked again after a restart of klippy) and a wrong one. — 2026-12-11

- **INDX: automatic retraction (host-side, NO reflash; ⚠ SIMULATED ONLY).** On the first
  printer the mesh of its first print, probed at 170 °C with a full nozzle, left a dot of
  filament at each point (and measured the first one 0.13 mm high). Prusa's firmware keeps a
  nozzle that is not printing empty (`src/feature/auto_retract`, `src/feature/filament_tracker`).
  New `klippy/extras/indx_auto_retract.py` (`[indx_auto_retract]`): per tool how far the
  filament is back from the tip of the nozzle, kept in a state file; `INDX_AUTO_RETRACT` /
  `M1705` (Prusa's sequence +8 @ 8, -8 @ 80, +1, -1 @ 24 mm/s at the temperature of the
  filament, over the waste bin), `INDX_RETRACT_FOR_PROBING` (a nozzle known to be full is
  heated, emptied and cooled down again; one that nothing is known of is left alone),
  `SET_INDX_RETRACTED`, `INDX_AUTO_RETRACT_STATUS`. `indx_toolchanger.py` passes every move of
  the extruder to it: what the printer pulled back is pushed forth before the next extrusion
  (15 mm/s, with the motor alone), what g-code pulls back and pushes forth is followed and
  left to it within a print and taken over after it. `indx_nozzle_cleaner.py`: `purge_clean`
  has Prusa's `M1705 N` again (dropped without the section), and `G750 E` is followed. The
  profile of `coreone/slicer` asks for an empty nozzle before its mesh and for the retraction
  at the end (`print_two_tools.gcode` sliced again). New `run_auto_retract_test.py`;
  `run_print_test.py` runs with the section and accounts for the retraction. Not ported: the
  retraction around a load and an unload (there are no such procedures yet). See "Automatic
  retraction" in `coreone/docs/INDX.md`. — 2026-12-11

- **INDX: long answers of another device of the bus, a pause around them and a final request
  (MCU + host; ⚠ REFLASH of the xBuddy - with the firmware of before nothing changes; on the
  first printer since 2026-12-12).** For the samples of the tool offset sensor, which Prusa's
  firmware on the extension board hands out 249 bytes at a time. `src/indx_head.c`: the answer
  to an `indx_head_aux_request` may be up to 255 bytes (`PUPPYBUS_RESP_MAX`,
  `indx_resp_check_max()`; the constant `INDX_HEAD_AUX_MAX` tells klippy) and reaches the host
  in `indx_head_aux_data` messages of 40 bytes, 1.5 ms apart and not next to the reports of the
  head, with the clock at which the request had left the wire; `indx_head_aux_response` is the
  last piece, as before. The bus is left alone for 0.3 ms before a request to another device
  and after its answer (`AUX_GAP_US`): on the first printer some requests to the head that
  followed an answer of the extension board at once went unanswered (`bus_timeouts`), and
  Modbus asks for 3.5 characters of silence between two frames. New command
  `indx_head_aux_final`: a request that the micro-controller makes by itself when the host has
  not repeated that command for a given time, and when it shuts down (there right after the write that turns
  the heater of the head off) - the extension board halts when nobody takes the sensor's
  samples out of its queue, so the request that stops the sensor is left with the
  micro-controller. `klippy/extras/indx_head.py`: `aux_request()` puts the pieces together
  and checks the checksum of the whole, so that an answer with a piece lost on the way to the
  host is none (`aux_answer_test.py`); it can return the print time of the request;
  `get_aux_max()`, `set_aux_final()`.
  `run_emu_test.py` has the firmware of the xBuddy fetch twenty such answers from a simulated
  board (`extension_sim.py` now streams and queues like Prusa's, and halts on overflow) and
  make the final request in time; its test of the blocking transfers knows the buffer of 52
  bytes. On the first printer, flashed: no bus timeout of the head in three minutes with the
  board read as before (about ten a minute until then), and answers of 249 bytes fetched by
  the hundred without one lost. The final request was not needed there yet. — 2026-12-11

- **Docs: what has been printed, and that the tool offset sensor is reached on stock
  firmware.** `coreone/slicer/README.md` still said that nothing sliced with the profile had
  been printed and that the sensor can not be reached while the extension board runs Prusa's
  firmware. Both were overtaken: boxes with two tools were printed on 2026-12-11 and a
  checkerboard block on 2026-12-12, and the calibrations of that day ran through
  `[stock_tool_offset_sensor]` (`INDX.md` called that path simulated and emulated only).
  The texts now say what was done, on one printer, with PLA. — 2026-12-12
- **INDX: the tool offset sensor behind the extension board on stock firmware (host-side; needs
  the xBuddy firmware of the entry above; the stream runs on the first printer, ⚠ the
  measurement of X and Y is SIMULATED ONLY).** New section
  `[stock_tool_offset_sensor]` (`klippy/extras/stock_tool_offset_sensor.py`): the sensor for
  `[indx_tool_offset]` when the extension board runs Prusa's firmware, so X and Y of the tool
  offsets can be measured without flashing that board. It has the sensor stream for the time of
  a measurement, reads the queue of the board about every 60 ms through the micro-controller
  (`read_bridge()` in `stock_extension.py`, which also got long reads and register writes while
  the head is polled), leaves the request that stops the stream with the micro-controller and
  renews it with every read, stops the stream before a probing move and before a restart, reads
  the queue on until the sensor has confirmed that it stopped, and works out the pace of the
  samples and the time of the first one from when the reads were made (the samples carry no
  time). New commands `STOCK_TOOL_OFFSET_SENSOR_STATUS` and `STOCK_TOOL_OFFSET_SENSOR_TEST` (a
  stream of three seconds; nothing moves). `cyphal_can.tos_sample_period()`: the 24 bits that
  tell the pace of the samples are a period in microseconds in the sensor firmware that came
  with printer firmware 9.1.0 and a frequency in Prusa's later sources; both are understood
  now (`tool_offset_sensor.py` too). New `run_stock_sensor_test.py`: the calibration of three
  tools on the simulated machine with the sensor behind the simulated board, to the same
  tolerance as before, and an emergency stop in the middle of a stream. On the first printer
  (2026-12-12) the board took the sensor into use on the digest of the 9.1.0-hy.1 file, and
  the sensor streamed: 9156 samples in thirty seconds, no frame missing, no failed request to
  the head. Three things were not as simulated and are in the code: the sensor's own word on
  its pace is right to 0.04% and better than what the reads of a short stream give, so it is
  taken; what the board says of the sensor's coils lags; and a stream waits out the first
  eight seconds of klippy, in which the screen is drawn. — 2026-12-11

- **INDX tool offsets: the head is moved away from the sensor when a measurement is over
  (host-side, no reflash).** `INDX_TOOL_OFFSET_CALIBRATE`, `G427` and
  `INDX_TOOL_OFFSET_MEASURE` could end with the head above the tool offset sensor, which is
  in front of the purge bin. The motors switch off there after a while, and a home from
  there runs straight back into the bin: on 2026-12-12 it did. They now end with the head at
  `end_position` (new option of `[indx_tool_offset]`; the middle of the X and Y travel if it
  is not set), also when they fail: up to `travel_z_height`, along X at the Y the head has,
  then in Y - not diagonally, and not through the bin. A head that a failed tool change left
  in a dock is not moved, and the message says so. New `tool_offset_park_test.py`. This
  does not make a home safe from everywhere; it takes away the place that the calibration
  itself left the head in. NOT yet run on the printer. — 2026-12-12
- **INDX: a model that shows the tool offsets (a script, no code of the printer).**
  `coreone/slicer/make_multicolor_3mf.py --checker NX,NY,NZ` cuts a model or a block
  (`--block X,Y,Z`) into cells that take turns between the tools along X, Y and Z, so that an
  offset that is wrong in any direction shows as a step where two cells meet. — 2026-12-12
- **CI runs the fork's own tests; the stale-arrival gate no longer needs gigabytes (tests and
  CI only).** Two findings of a review of the repository. (1) The build test that this
  repository inherited compiles upstream's configs and runs upstream's klippy tests; none of
  the Core One or INDX tests ran on a push, and no config of this printer was built. New
  workflow `coreone-test.yaml` with four jobs: the unit tests (`run_tests.sh`, the flashing
  checks, the serial bridge, the 27 phase-stepping gates), the firmware of both boards from
  the shipped configs through `build.sh` and `h5/build-h5.sh` (with the checks those scripts
  make, and `swd-image-check.py` on the results), the simulated machine (`run_tests.sh
  --sim`) and the firmware in the CPU emulator (`--emu`). Not in CI: the checks against the
  Prusa firmware sources, which need a checkout of them. (2) `stale_arrival_test.py`
  simulates a 180 s pause at 40 kHz, 7.2 million ticks for each of five runs, and held them
  as lists of events, of text lines and of one dictionary per tick: it was killed at 7.4 GB.
  It now generates the timeline and counts the answer as it comes
  (`golden.run_harness_timeline_stream()`): 53 s and 39 MB under a limit of 512 MB, with
  the same numbers in every row as before. `run_all.sh` also failed its own README check
  (no row for `pause_validate_test.py`); the row is added, and all 27 gates and the check
  pass. (3) What the new simulator job found at its first run: `gpio_sim.c`, the library
  in front of the simulated micro-controller, looked the C library's `timer_settime()` up
  without a version. On x86-64 that gives the function from before glibc 2.3.3, which sets
  the first timer of a process and takes any other for none (`EINVAL`) - and the timer of
  a micro-controller that has restarted itself (`FIRMWARE_RESTART`) is the second of its
  process. Its timer was never set, nothing was polled, and `test_restart` failed with "the
  INDX head did not accept its settings". Not on ARM, where there is no such old function,
  so never on the Pi. The lookup now asks for the current version. For the next time: a
  machine-suite test that fails prints what the simulated head saw last, klippy logs its
  messages to and from the mcu when the head does not start, and the job keeps the logs of
  a failed suite. — 2026-12-12
- **INDX: a touch of the nozzle from the side (host-side, NO reflash; ⚠ SIMULATED ONLY).** New
  section `[load_cell_touch]` (`klippy/extras/load_cell_touch.py`) and command
  `LOAD_CELL_TOUCH AXIS=X|Y TARGET=|DISTANCE= [SAMPLES=]`: a move along X or Y that the load
  cell of the head ends when the nozzle meets something sideways, as Prusa's firmware finds the
  wall of the nozzle cleaner (80 g, 3 mm/s, 500 mm/s², half a second of rest and a tare before
  each touch, the head back to where it started). For that `trigger_analog.py` has
  `TriggerAnalogEndstop` - the same trigger as the endstop of other steppers than those of the
  probe - and `LoadCellProbingMove` a `touch_move()`. It is the move alone: what will use it
  (where the cleaner is; a home that is safe wherever the head starts) is to come. On the first
  printer a touch made step by step, by hand, showed the load cell flat within 3 g up to the
  wall of the waste bin and 95 g above that 0.15 mm further on. `machine_sim.py` has the walls
  of the bin, placed from the model of the part and Prusa's numbers, and complains when a
  nozzle is pushed half a millimetre into one; the new `run_touch_test.py` touches the long
  wall from both sides (its middle to a motor step, the width of the nozzle with it) and the front
  wall, finds nothing where there is nothing, and probes the bed in between. — 2026-12-12

- **Telemetry: the database of the quick start is offered to its own computer only
  (tooling).** A finding of a review of the repository. `coreone/telemetry/docker-compose.yml`
  published InfluxDB on every address of the computer, and that database has no users: whoever
  reached port 8086 could write to it and read it. It is now published on `127.0.0.1`. For a
  collector on another computer there is `docker-compose.remote.yml` (with
  `remote.env.example`): authentication on, a user that may only write for the collector and
  one that may only read for Grafana's data source, a password for Grafana's own admin, and
  one named address of the network to listen on; it does not start while a value is
  missing. The README has both setups, an SSH tunnel as the way that opens nothing, and what
  to do with a database that has a record already - InfluxDB makes the users only on an
  empty volume, and with authentication on and no users the first client could make itself
  the administrator; Grafana likewise keeps the admin password that its volume has. Run here
  with the real containers: local only by default (refused on the network address); with
  the second file 401 without a user, 403 for the wrong role, the collector's writer with
  its user, Grafana's data source working; and the same for a database with a record after
  the users were made by hand. — 2026-12-12
- **CI: the suites of the simulated machine run side by side (tests and CI only).** One
  after the other they took 1 h 38 min on GitHub's runner, of the 2 h that the job had.
  `run_tests.sh --suites NAME,...` runs the named suites of `--sim` (head, extension,
  toolchanger, homing, tool_offset, touch, stock_sensor, bed, filament, auto_retract,
  print, filament_sensor); the workflow has three jobs of about 35 minutes with them.
  It also runs once for a pull request and not twice (a push of a branch no longer starts
  it; a push to `main` does). — 2026-12-13
- **INDX tool offsets: how well a measurement repeats, and the first tool once more at the end
  (host-side, no reflash), ⚠ NOT RUN ON HARDWARE.** Two things that the inductive tool alignment
  of Bondtech's INDX Suite (`BondtechAB/INDX`, branch `suite-beta`: `docs/tool-align.md`) has and
  this port lacked; the code is this port's own. `INDX_TOOL_OFFSET_MEASURE REPEAT=<n>` measures
  the nozzle in the head several times and reports the mean, the spread and the standard
  deviation; with `REPICK=1` the tool is parked and picked again in between, which shows what
  the seat of a nozzle adds. `INDX_TOOL_OFFSET_CALIBRATE` picks and measures its first tool
  once more after the last one (`closing_check`, `CLOSE=0|1`; not `G427`, which stays what
  Prusa's firmware does): more than `max_closing_error` (0.1 mm) between the two measurements
  means that the machine or the sensor moved during the calibration, and all tools are measured
  again (`pass_retries`) or the calibration fails with the offsets as they were. Nothing is
  corrected by the closing measurement. `run_tool_offset_test.py` has both (a nozzle that seats
  0.2 mm off on its second pickup, a first tool that is 0.2 mm off at the end of one pass, and
  of every pass). — 2026-12-12
- **Serial bridge of the Docker setup: one direction that is stuck no longer stops the other;
  the guide no longer names Windows (tooling).** Two findings of a review of the repository.
  (1) `serial_bridge.py` wrote what it had read from one end to the other in a loop that
  waited until all of it was taken. With an end that takes nothing (a full buffer), nothing
  was read from either end meanwhile: the other direction stood still, and an end that went
  away was not noticed. Each direction now has its own buffer of at most 64 KiB, reading
  and writing are waited for together, and an end that takes nothing of what waits for it
  for 30 s is given up as lost, so that both sides start over as after any other loss. (2)
  The guide named Windows, where `serve` cannot start (it uses POSIX terminals). The guide
  now says macOS, and what a Windows setup would need; started with a Python for Windows
  the script says so instead of failing in an import. `serial_bridge_test.py` has the new
  cases (on `main` it fails with "nothing passes one way while the other way is full");
  run on macOS and on Linux. Not tried with a real board, as before. — 2026-12-12
- **INDX tool offsets: a nozzle that was just picked (host-side, no reflash).** Found on the
  first printer on 2026-12-12: `INDX_TOOL_OFFSET_MEASURE REPICK=1` failed after its first
  pickup, because the probe of the sensor's top ended in the air - the load cell of the head
  drifts by hundreds of grams in the minutes after a pickup, and the lock of the nozzle, once
  made tight, adds about 1.8 kg that settle for a minute. Now the lock of a nozzle that was
  picked for a measurement is made tight before it is measured (`tighten_lock()` of
  `[indx_toolchanger]`, what `INDX_FINISH_LOCK` runs; then `pick_settle_time`), and a probe of
  the sensor's top that is not where the last one was is made again until two agree
  (`sensor_top_tolerance`). `printer.indx_toolchanger.lock_pending` tells whether a lock is
  still to be made tight. `run_tool_offset_test.py` pushes the simulated load cell during such
  a probe. And for every probe with the load cell of the head: the motor of the extruder is
  switched off first (`stepper_off_for_probing` of `[load_cell_probe]`), as Prusa's firmware
  does - on the printer a sample had 20.6 g of noise with it on and 6.6 g with it off, which
  is the difference between a probe that ends on noise and one that does not. — 2026-12-12
- **Precise homing: a start that is safe wherever the head is (host-side, no reflash).** A
  home goes to the stop of its first axis from wherever the head is, at the full current of
  the motors. The waste bin of a Core One with INDX has a front wall and 60 mm of a wall
  towards the bed that a nozzle meets: a head with a nozzle in front of the bin runs into the
  front wall on its way back (the first printer did on 2026-12-12, from above the tool offset
  sensor, after the motors had timed out there). Klipper can not know where a head is that
  somebody may have pushed, and Prusa's firmware homes the same way. With `safe_start: True`
  in `[corexy_home_refine]` a head with a nozzle starts every `COREXY_HOME` with a step to
  the side that the load cell ends (`[load_cell_touch]`; `safe_start_touch` 12 mm, the width
  of the lane in front of the bin): from in front of the bin nothing is met and the way back
  is beside it, inside the bin the wall ends the step and the way back is free. An empty head
  has nothing to feel with and nothing that the bin could meet (`has_probe_tip` of the head's
  load cell, `has_tip` of `[load_cell_touch]`); a step that can not be made for any other
  reason ends the home. `safe_start_feel` (off) adds
  a feeling with the motors at `safe_start_current` (0.35 A): back until a motor stalls, 3 mm
  off, 40 mm to the side. `SAFE_START=` and `FEEL=` on the command; the status has
  `safe_starts` and `last_safe_start`. Off by default: nothing changes without the option.
  Tests: `test_safe_start` in `run_touch_test.py` (the step, with a `[corexy_home_refine]` in
  that suite's config) and in `run_homing_test.py` (the feeling; for it the simulated machine
  can have the walls of the bin stop the head as the frame does - `gpio_sim.c`: blocks,
  `machine_sim.py`: `set_bin_stops`). On the first printer the same day: the bin was found by
  touches (front wall Y97.5, the wall towards the bed X252.4 to 257.2 - 40 mm further back
  than the simulated one), the step ran from the middle of the bed, from in line with the
  wall (nothing met, 186.5 mm back without a touch) and from inside the bin (the wall after
  1.3 mm), and the feeling ran six times with an empty head, each stall where the frame is.
  **While that last test was set up the nozzle was driven into the bin by a plain move
  through the line of the front wall, and met it** (the owner heard it): not a move of this
  change, and the reason for the rule that a place by the bin is reached by a guarded move.
  **A home is refused while a stop reads as met with the head at rest** (`check_stops`, on
  by default): every homing move would end where it starts, and the moves between the parts
  of a home, and of the homes that a failed measurement repeats, walk the head away at full
  current. It happened on the first printer the same day: the stall outputs of the X and Y
  drivers are open drain and read as met until `diag1_pushpull` is set, which a
  `[delayed_gcode]` of the configuration did a second after the start of klippy; a home
  that a test script asked for within that second (and that kept the delayed g-code from
  running) took the head from the middle of the bed into the docks between tools 6 and 7 in
  four tries, and the owner reset the printer. `tmc2130.py` takes `driver_DIAG1_PUSHPULL`
  and `driver_DIAG0_INT_PUSHPULL` now, so the outputs are set with the driver.
  `gpio_sim.c` has stall lines that are stuck high (`set_stall_stuck`), and
  `run_homing_test.py` `test_stuck_stops`: a home is refused and nothing moves. Also:
  `test_output_pins` of `run_stock_extension_test.py` asked for the status once, a moment
  after it had seen a change pending, and failed on a slower computer where the change was
  not on its way yet; it asks until the board has refused. — 2026-12-13
- **INDX tool offsets: the jitter of the Z probes stays on the line (host-side, no reflash).**
  With `JITTER` (or `G427 R`) each probe of the bed was moved at random along X and along Y,
  and the nozzles were compared by X alone on the line that the first one had probed: on a bed
  that is tilted across that line a nozzle of the same length came out up to a tenth of a
  millimetre long or short, inside the limit of the spread. A probe is now moved along the
  line only, a point that would leave the travel of the machine is kept on the line too, and
  the comparison goes by the distance along it. New `tool_offset_line_test.py`. — 2026-12-12
- **The vent of the chamber: `[indx_chamber_vent]`, `M870` and `CHAMBER_VENT` (host-side, no
  reflash).** New `klippy/extras/indx_chamber_vent.py`, the moves and the rule of Prusa's
  firmware (`automatic_chamber_vents.cpp`, `Chamber::manage_ventilation_state`): the head
  picks tool 3 and passes the lever beside its empty dock, then puts everything back. A print
  has the vent open unless one of its filaments wants a chamber warmer than 45 °C, and it is
  closed after. `coreone/slicer`: the start g-code names the filaments of the print, the end
  g-code says that it is over; without the section both do nothing. The simulated machine has
  a lever (`MachineSim.set_vent`), and `run_toolchanger_test.py` a `test_vent`. Opened and
  closed by `M870` on the first printer on 2026-12-15; from a print SIMULATED ONLY.
  — 2026-12-15
- **The filter of the chamber: `[chamber_filtration]`, `M147` and `M148` (host-side, no
  reflash).** New `klippy/extras/chamber_filtration.py`, the rule of Prusa's firmware
  (`src/feature/chamber_filtration`): the fan of the filter at 40 % from when a nozzle is hot
  that has a filament which needs it (`filtration` of `[filaments]`) until the print ends,
  and for ten minutes after. `M147` and `M148` decide it for one print. The hours of the
  filter are counted, also those in which its fan only cools. `chamber_cooling.py` shares a
  fan with it, for a printer whose filter fan cools the chamber as well (Prusa's advanced
  filtration): it gets the more of the two.
  Without the section `M147` and `M148` do nothing. Tests: `chamber_filtration_test.py` (with a
  clock of its own) and `test_chamber_filtration` of `run_stock_extension_test.py`.
  ⚠ SIMULATED ONLY. — 2026-12-15
- **The extension board with its stock firmware: no old temperature, no heater (host-side, no
  reflash).** When the board stopped answering, its last temperature was passed on as a new
  one for ever, and `[chamber_protection]` saw a chamber that was well. A reading is passed on
  once now, with its own time, and a chamber without one counts as overheating after a minute
  (`max_reading_age`) and as critical after five (`critical_reading_age`): the heaters go off
  and the print is stopped, until there is a reading again. And an output of the board is
  refused as the pin of a heater: the board keeps it on when klippy is gone. (Issues 70 and
  76.) ⚠ SIMULATED ONLY. — 2026-12-15
- **Macros: old buttons, no tool, an old filament change, a bin that was emptied (configuration, no
  reflash).** `Abort` of a load, a change or a cold pull that is over - on another screen, in a later
  print - turns nothing off any more: each turns off its own nozzle, and nothing while there is a print.
  `TOOL=T3`, `TOOL=1.5` and the like are refused, where they were tool 0 or 1. `M600` knows its pause by
  its number (`pause_resume.pause_count`) and not by the place in the file, and a cancelled print takes
  its filament change with it: the same file once more, paused at the same place, went on with the load
  of before. `WASTEBIN EMPTIED=1` counts from then, and not again what went into the bin shortly before.
  Found by a review. — 2026-12-16
- **The macros of the first printer: `coreone/macros` (configuration, no reflash).** Load,
  unload and change of a tool's filament or of several, `M600` in a print (also after a runout
  and for a colour change), a purge, a guided cold pull, filament that is offered to be loaded
  when it is pushed in, the count of the waste bin, a print that starts later, what happens
  after a cancelled print and while a paused one waits, and the moves that a touchscreen may
  send. `[include ../../klipper/coreone/macros/indx.cfg]` after Mainsail's `mainsail.cfg`; its
  README says what they need and which of them have run on a printer. New in them:
  `M600 TOOL=<n>` is refused when that tool is not in the head, `screen.cfg`, and the way of a
  pause out of the waste bin: a print that was paused while its nozzle purged took it through
  the wall of the bin to the place of the pause, and back (in the simulated machine; Mainsail's
  macros know nothing of the bin). For that `printer.indx_nozzle_cleaner` has `in_cleaner`. They run in
  the simulated machine: `run_macro_filament_test.py`, `run_macro_autoload_test.py`,
  `run_macro_cancel_test.py`, `run_macro_screen_test.py`, and `macros_test.py` for the set
  (suites `macro_filament` and `macros` of `run_tests.sh`, two more jobs of the CI). For the
  tests Mainsail's `mainsail.cfg` is here unchanged (GPLv3). — 2026-12-15
- **The configuration of a printer: `coreone/config` (configuration, no reflash).** The machine
  that every Core One with INDX has in common (`machine.cfg`, from the first printer), included
  from the checkout as the macros are, optional parts (tool offset sensor, filtration, GPIO board),
  and a `printer.cfg` to copy that has neither a serial nor the calibration of a printer. What a
  calibration saves is in none of the included files, as `SAVE_CONFIG` refuses to save it then.
  `printer_config_test.py` checks that, and loads the configuration in klippy's batch mode with the
  data dictionary of the xBuddy's firmware. The printer that the values come from runs them from a
  file of its own; this form of them has not run on a printer. — 2026-12-16
- **Macros: an old question of the calibration leaves a print alone (configuration, no reflash).** A
  question of `CALIBRATE_PRINTER` stays on the screen when a print is started in the meantime. Its `Leave
  out` saved what had been measured, and `SAVE_CONFIG` starts Klipper anew in the middle of the print; so
  did `Save` after `Stop`. Every answer that changes, saves or moves something is refused now while a print
  runs or is paused, and the question stays there for later; `Stop` still works and leaves the print's
  heaters alone (`coreone/macros/calibration.cfg`). Found by a review; `calibration_buttons_test.py`, which
  presses all buttons, and `run_macro_calibration_test.py`. — 2026-12-17
- **Macros: the guided calibration, ⚠ SIMULATED ONLY (configuration, no reflash).**
  `CALIBRATE_PRINTER` (`coreone/macros/calibration.cfg`) asks its way through the calibrations of a
  new printer, in the order in which each has what it needs, and saves after each: precise homing,
  the docks (the head pushed in by hand), every tool fetched once, the home of Z, the filament
  sensors, the waste bin, the bed's heater, the nozzle offsets, the input shaper. A step that ends
  with an error asks what to do; a dock that is left out has the head pushed to the middle of the bed
  before anything homes. The other macros leave a calibration that waits alone. — 2026-12-16
- **`coreone/image`, `.github/workflows/coreone-image.yaml`: the SD card image of a release (tooling,
  no reflash).** GitHub runs `install.sh` in the image of MainsailOS 3.0.2 (fixed by its checksum),
  looks at the result as after its first start with an account of another name, and adds a file
  that opens Raspberry Pi Imager with the image, so that Imager asks for Wi-Fi, name and account.
  No image has been started on a Raspberry Pi yet. — 2026-12-16
- **`coreone/install.sh` takes a release only when it can be installed (tooling, no reflash).** Without
  `--version` it goes by GitHub's list of releases - published, and with the firmware file that belongs to
  it - and not by the tags, which are there before the files are. Without an answer from GitHub it stops.
  — 2026-12-16
- **`coreone/install.sh`: the Raspberry Pi of a Core One with INDX (tooling, no reflash).** On a
  MainsailOS it puts the Klipper of this repository in the place of the official one (a release, or
  `main`), installs NumPy and SciPy in the versions that the first printer runs, places the
  configuration of `coreone/config`, gives the xBuddy a fixed device name by a udev rule, takes the
  firmware file of the tool offset sensor out of a `.bbf` of Prusa's, and pins Klipper in
  Moonraker, whose update would otherwise part it from the printer's firmware. It refuses during a
  print and when changes made by hand would be lost. Tried in a container that was set up as
  MainsailOS 3.0.2 sets itself up, with Moonraker running; not on a Raspberry Pi yet. — 2026-12-16
- **The guides in plain American English, with pictures of the printer's screen (documentation).** The
  README, the installation guide, the page about the command window and the part of the slicer page that
  is done by hand are written anew: shorter, with what an owner does first. Filament DB, the NFC reader
  and what to do about filament that is stuck are on a page of their own (`coreone/docs/FILAMENTS.md`),
  and what the practice installation still has to confirm is in `PRACTICE_INSTALL.md`. The guide no
  longer says that filament that is stuck is not noticed, and it explains the buttons of the setup that
  nobody explained. The pictures are drawn by the screen's own code from the
  prompts of the macros. — 2026-12-25
- **What a tool has loaded, a runout and `M600`: seven faults (macros, configuration and host-side,
  NO reflash).** Found by reading the code; ⚠ none of it has run on the printer.
  - A print that was cancelled while `M600` waited for the new filament, or a restart of Klipper then,
    left the tool on record with the filament that had been pulled out. What is saved says that the
    tool is empty from the unload on; `printer.filaments` keeps the material until the new filament is
    fed (with `out` for the tool), as the load and a screen go by it, and drops it if the print ends
    first. New command `_NOTE_FILAMENT_OUT`, for `M600`. A print cancelled there is still charged to
    its old spool in Filament DB (`filament_db_bridge.py`).
  - A runout paused a print for a tool that was only left in the head from before, when the print had
    not picked its first tool yet. It counts for a tool that the print has picked (`T<n>`) or fed
    filament with, or that a spool join took.
  - `M600` right after a pick unloaded and purged at the 175 °C (PLA) that the slicer heats to first. If
    the target is more than 15 °C below the nozzle temperature of the filament, it takes that one, and
    the print gets its own back.
  - `M865` took a temperature that the next start of Klipper refused as an error of the configuration.
    It is refused at once, and a saved one that is too high is left out and reported.
  - A cancel closes the prompt of the `M600` that waited, and no other prompt.
  - The `printer.cfg` of `coreone/config` links the filament sensors of the eight tools in `[filaments]`
    (`sensor_tool0` to `sensor_tool7`), which nobody was told to do: filament that is pulled out is
    forgotten. A `printer.cfg` that was copied before needs the eight lines by hand. A sensor that is off
    or has no reading (not calibrated, not connected) counts for nothing there, and what was removed in
    a print is forgotten when the print is over and the filament is not back.
  - The parameters that `M865` saved for a name with `+` or `_` (`PLA+`, `MY_PLA`) came back under another
    name after a restart. They are saved as `fil_set_<name>_<field>` now; the old `fil_ovr_` ones are read.
  Tests: `print_change_test.py`, `print_bound_test.py`, `filament_spool_test.py`,
  `maintenance_buttons_test.py`, `tool_mapping_test.py`, `printer_config_test.py`,
  `filament_db_bridge_test.py`; the simulator suites `run_filament_sensor_test.py`,
  `run_macro_autoload_test.py` and `run_macro_cancel_test.py` are extended. — 2026-12-25
- **Clearer words on the printer's own screen and in its prompts (configuration and host code, no
  reflash; issue #206).** The dock lines of the knob menu name what they do: `Calibrate dock 0`,
  `Recalibrate dock 0` for a dock that has a position, `Accept dock 0` while it is calibrated, and
  `Cancel calibration` in place of `Give up dock 0`. The status line says `Hold the knob to answer
  the question`, `Push the head into dock 2, then pick Accept dock 2`, and points an unknown nozzle
  to `Tools > Nozzle in head`. `M862.1` names the tool first and then what the file needs and what
  is installed; `QUERY_NOZZLES` marks a nozzle nobody set as the configured default. The purge
  question of a filament change asks whether only the new color comes out, a feed of a cold nozzle
  gives both temperatures, and the setup says how to open it again. Command names and the commands
  behind every button are unchanged; the longest dock labels are checked against the menu's width
  and the screen's font. — 2026-12-21
- **Macros: a pause, a cold pull and the filament macros move by the printer, whatever a G92 or
  the flow and speed sliders say (configuration, no reflash; issues #185, #194, #192).** A G92 of
  X, Y or Z (typed, or in foreign g-code; the slicer's files make none, and a home undoes one) made
  the park of a pause lift the wrong way (down into the sheet after `G92 Z275`), the park of a
  cold pull or of a filament change cross the wall of the waste bin, and the park after a cancel
  that closes the vent go out of range. The new `_MACHINE_BEGIN` /
  `_MACHINE_END` of `filament.cfg` keep the state of the g-code (`SAVE_GCODE_STATE`), undo a G92 of
  X, Y and Z (`_MACHINE_PLACES`) and set the flow and the speed to 100 %, and bring all of that
  back afterwards: around the park of the cold pull (`_COLD_PULL_PARK`), the step back of the
  filament macros (`_FILAMENT_STEP_BACK`), the park after a cancel (`_CLOSE_VENT_AFTER_CANCEL`), the unload, the feed of a load, the purge and the pack
  of the cold pull. A pause does the same in `_PAUSE_AT_BIN_FIRST`; its own saved state
  (`PAUSE_BASE`) brings it back at `RESUME`, so the park, the lift, the retraction of 1 mm and
  what `M600` does in the pause are by the machine. `SCREEN_FEED` moves so many mm at 100 % as
  well. `run_macro_cancel_test.py`: `test_pause_renamed`; `run_macro_filament_test.py`:
  `test_cold_pull_renamed`; `run_macro_screen_test.py`: `test_feed`. ⚠ SIMULATED ONLY. — 2026-12-21
- **Macros: a longer pull by hand (configuration, NO reflash; ⚠ SIMULATED ONLY).** On 2026-12-26 a piece
  of filament stayed in a tool after a cold pull, and 10 mm a command is little to get it out with.
  `SCREEN_FEED` pulls up to 60 mm now, at 10 mm/s; it still pushes 10 mm at the most. A screen reads the
  two limits from the macro (`max_push`, `max_pull`). Filament that is as far back as after an unload
  (55 mm, in one pull or in several) counts as unloaded: before, six pulls of 10 mm left the tool
  recorded as loaded, and the next print would have pushed all of that forth. For a tool whose distance
  is not known, the pulls are added up too (`back_at_least` of `indx_auto_retract`). `screen_feed_test.py`,
  `number_params_test.py`; `run_macro_screen_test.py`: `test_feed`. — 2026-12-26
- **Macros: filament by hand, a stuck nozzle, a delayed print and the plate (configuration, no
  reflash).** `SCREEN_FEED TOOL=<n> LENGTH=<mm>` pushes or pulls 10 mm at the most, for the tool in
  the head and not below the temperature that its filament needs. `INDX_RELEASE_NOZZLE` is
  "Release stuck nozzle" of Prusa's menu (`M1984`, here `INDX_PARK_NOZZLE`) with prompts that ask
  for the dock where the nozzle is not known. And `PRINT_AFTER` does not start onto a plate that
  another print used since it was set: it asks whether the plate is clear. For the touchscreen
  ([Dockside](https://github.com/hyiger/dockside)), and to be typed. `run_macro_screen_test.py`:
  `test_feed`, `test_release`; `run_macro_autoload_test.py`: `test_plate`.
  ⚠ SIMULATED ONLY. — 2026-12-15
- **Nothing drives the head to where a hand is (configuration, no reflash; issues #190, #200).**
  The screen's commands (`SCREEN_HOME`, `SCREEN_PICK`, `SCREEN_PARK`, `SCREEN_MOVE`, `SCREEN_FEED`,
  `INDX_RELEASE_NOZZLE`) are refused while a filament change waits for a hand at a tool in its
  dock (`CHANGE_FILAMENT`, `CHANGE_ALL`): a second screen, or a preheat preset of Dockside, could
  drive the head back to that dock. They, a delayed print (`PRINT_AFTER`) and every `G28`
  (`[homing_override]` of `machine.cfg`) are also refused while a dock is calibrated by hand
  (`INDX_DOCK_CALIBRATE`, dock 0 too), when the X and Y motors are off and the head is pushed by
  hand; the home that `INDX_DOCK_ACCEPT` makes itself, while the changer is busy, still runs. A
  print started by hand then stops at its first home. `homing_override_test.py`:
  `test_calibrating`; `run_macro_screen_test.py`: `test_hands`. ⚠ SIMULATED ONLY. — 2026-12-21
- **Macros: late answers to a question that is over do nothing, and a host's print counts as a print
  (host-side and configuration, no reflash; issues #186, #191, #201).** The buttons of "Is the plate
  clear?" (`PRINT_AFTER`) say which delayed print they are about and how many prints had begun when
  they were shown: an answer from a screen that still shows an older question is refused and leaves
  the print that waits now alone, and "Clear, start" after another print asks again. A button of an
  autoload offer that is over (the filament pulled out, the tool loaded otherwise, `AUTOLOAD
  ENABLE=0`) loads nothing, `AUTOLOAD ENABLE=0` and `AUTOLOAD` end the offer that is up, and "Not
  now" of an old offer leaves a newer one. `LOAD_FILAMENT` is refused while a filament change waits
  for a hand at a tool, while a cold pull waits and while a dock is calibrated by hand (a load of a
  row of `LOAD_ALL` / `CHANGE_ALL` goes on). And `indx_toolchanger` reports `print_active`: also a
  print that a host streams to the pseudo-terminal, or has paused, which `print_stats` does not
  see; `PRINT_AFTER` is not set and does not start then, and the screen's commands are refused.
  `run_macro_autoload_test.py`: `test_stale_answers`. ⚠ SIMULATED ONLY. — 2026-12-21
- **INDX: a temperature, a tool offset or a nozzle diameter that is no number is refused (host-side,
  NO reflash; issues #193, #195, #208).** Klipper's `get_float` takes `nan` and `inf`, and every
  range check is false for a NaN. A target of `nan` (`SET_HEATER_TEMPERATURE`,
  `SET_INDX_TOOL_TEMPERATURE`, `M104`/`M109`, also `M109 C`/`R`) is refused before it is kept for
  any tool; the head's own guard refuses it too, and a target that reaches the head as no number
  is sent as off (`min()` of a NaN gave its highest target, 300 °C). `SET_INDX_TOOL_OFFSET` with a
  coordinate that is no number is refused before the offset is staged for `SAVE_CONFIG` and
  before the nozzle calibration warning is cleared, and a `tool<n>_offset` of that kind in the
  config is an error at startup. `SET_NOZZLE DIAMETER=nan` is refused, a nozzle whose save fails
  leaves the tool as it was, a kept NaN is not taken at a restart, and the `NOZZLE=` check of the
  filament macros refuses one. `tool_commands_test.py`: `test_not_a_number`; `nozzles_test.py`:
  `test_not_a_number`. — 2026-12-21
- **Macros: a new printer offers its setup by itself (configuration, no reflash).** `SETUP_PRINTER`
  (`coreone/macros/setup.cfg`) runs the self-test and leads on to the calibration from its result. A printer
  without a calibrated dock, on which no calibration was begun, brings the question up some seconds after a
  start: "Not now" until the next start, "Do not ask again" for good. `setup_macros_test.py`, `test_startup`
  and `test_setup` of `run_macro_calibration_test.py`. ⚠ SIMULATED ONLY. — 2026-12-17
- **A self-test of the printer, with questions (host-side and configuration, no reflash).** New
  `klippy/extras/indx_selftest.py`: `INDX_SELFTEST` checks what the printer can tell of itself without
  moving or heating - the head, the extension board and the tool offset sensor are there and report no
  fault, the temperature sensors read something that can be true, the load cell is quiet, the filament
  sensors answer, and every fan gets to its speed (print fan, the two chamber fans, filtration, docks,
  heat break; the limits are well below what the first printer's fans run at). `SELFTEST_PRINTER`
  (`coreone/macros/selftest.cfg`) asks, runs it and shows what each check found, as prompts for the
  printer's screen, a touchscreen and Mainsail; from there the heaters can be tested
  (`INDX_HEATER_SELFTEST`, which `coreone/config/machine.cfg` has a section for now, as for the new one).
  For the first start of a new printer. `selftest_test.py`, `selftest_macros_test.py`, `test_selftest` of
  `run_macro_calibration_test.py`. ⚠ SIMULATED ONLY. — 2026-12-17
- **The files of a release are looked through for what belongs to a person or a printer (tooling, no
  reflash).** New `coreone/image/privacy-check.py`, run by GitHub when it builds the SD card image and the
  firmware file: the image has no account but the one that Raspberry Pi Imager renames, no keys, no Wi-Fi,
  no histories, no logs, prints or saved settings, no serial number of a board and no address of a home
  network in its configuration, and no login in its checkouts; the firmware was built from a clean checkout
  (one that was not carries the time and the name of the machine) and has no path of a home directory.
  A list of words that must be nowhere in the files - names, addresses - can be given as the secret
  `PRIVACY_WORDS` of the repository; what is found of it is told by its number, not by the word.
  `privacy_check_test.py`. — 2026-12-17
- **The check for personal data needs no list of names (tooling, no reflash).**
  `coreone/image/privacy-check.py` finds by itself what the machine that builds an image could leave in it
  - its addresses, its name and the name of who builds as `name@machine` and as a home directory - and
  searches the image and the firmware for them; `PRIVACY_WORDS` is for more words and no longer needed.
  `coreone/image/build.sh` removes the logs of the Klipper checkout, where git had written the account at
  the name of the building machine. New `--repo`: the files of the port name no serial number of a board,
  no address of a home network or of a network card and nobody's home directory, run with the unit tests.
  The test of the script had the address of a computer in a home network as its example: replaced.
  `privacy_check_test.py`. — 2026-12-17
- **INDX: a nozzle is wiped while its filament is soft, and once more before it is probed (host-side, no
  reflash).** `INDX_CLEAN_NOZZLE FOR_PROBING=1` (the start of a print, the tool offset calibration) wiped
  a nozzle with PLA at 150 °C, the temperature that it is probed at: the strand that it had drawn while it
  cooled down from the purge was stiff by then, and stayed on (seen on the first printer on 2026-12-17).
  The wipe is at 170 °C at least now (`soft_temp_min` of `[indx_nozzle_cleaner]`; where Prusa's firmware
  wipes PLA), the fan stays on until the nozzle is at the temperature for probing, and a short wipe
  (`quick_clean`) follows there. `tool_commands_test.py`, `run_toolchanger_test.py`.
  ⚠ SIMULATED ONLY. — 2026-12-17
- **Setup without an editor: the parts that not every printer has (host-side and configuration, no
  reflash).** New `klippy/extras/indx_setup.py`, with `[indx_setup]` in `coreone/config/machine.cfg`:
  `INDX_SETUP_DETECT` looks for the tool offset sensor among the devices of the extension board and for the
  fan of the advanced filtration by running the third fan output for some seconds; `INDX_SETUP_PART`
  switches the line of a part in `printer.cfg` on or off and keeps the file that was there;
  `INDX_SETUP_SENSOR_FIRMWARE` takes the firmware file of the sensor out of an uploaded `.bbf` of Prusa's
  firmware, and only out of the one that the head and the extension board run (`indx_head` and
  `stock_extension` keep the fingerprint that they have logged so far). `SETUP_PRINTER` asks for it between
  the self-test and the calibration and goes on after the restart (`setup_resume`). `setup_parts_test.py`,
  `setup_macros_test.py`, `test_setup` of `run_macro_calibration_test.py`. ⚠ SIMULATED ONLY. — 2026-12-17
- **A soft abort ends every wait for a temperature, and a cleaning that fails at its end turns the nozzle
  off (host-side, no reflash).** The waits that modules of the port make themselves did not look at
  `soft_cancel`: `M109 R` and `C`, `M191`, the nozzle cleaner, the tool offset calibration, the auto
  retraction and the heater self-test. One for something to cool down went on to its end, or forever, and
  `CANCEL_PRINT` with it. All of them ask `check_abort` (`soft_cancel.py`) now; a tool that is measured is
  not measured again after an abort, and no heater gets its old target back. `M109 R` also ends when
  something else turns the heater off. And `INDX_CLEAN_NOZZLE FOR_PROBING=1` left the nozzle at 170 °C when
  it failed while it cooled down or on its way out of the cleaner (`indx_nozzle_cleaner.py`). Found by a
  review; `abort_wait_test.py`, `tool_commands_test.py`. — 2026-12-17
- **The filament inventory of Filament DB through Moonraker (tooling, no reflash).** New
  `coreone/host/filament_db_bridge.py`, a Moonraker agent (its `extensions` component, over its Unix
  socket, Python alone): any client of Moonraker asks `server.extensions.request` with `agent:
  "filament_db"` for `status` (switched on or not; connecting, answering or unreachable, and why),
  `inventory` (the filaments that have a spool in use, with those spools: grams on the scale and
  left over the empty spool, label, location, instance id; templates and retired spools left out;
  `refresh` reads first), `refresh`, and `switch` (on, off), `connect` (the connection string: kept as
  `filament-db.sh connect` keeps it, never given out again, refused and not said back when it is none)
  and `forget`, and gets agent events `state` and `inventory` at a change.
  Filament DB is read only (GET), and only while it is switched on; what was read last is kept in
  Moonraker's database (namespace `filament_db`) and given out, marked as stale, while Filament DB
  does not answer, also after a restart. What Filament DB says in an error is not passed on.
  `filament-db.sh install` makes it the service `filament-db-bridge`, as the user of Klipper by
  number; `check.sh` looks at it after the account was renamed. `filament_db_bridge_test.py` (new,
  CI) against stand-ins for Moonraker and Filament DB. Tried in a Debian 13 container with Moonraker
  v0.11.0 and Filament DB 1.86.0 on a test MongoDB with invented filaments: switched on through
  Moonraker, inventory, kept, Filament DB stopped, the bridge restarted while it was down, back,
  off, and the events a page connected to Moonraker gets. **Not on a Raspberry Pi yet.** Dockside
  does not use it yet. `forget` deletes the string before it switches off, so a refused stop leaves
  no string; a start that Moonraker refuses takes the switch back; a read that ends after a switch
  is not used, nor a start of the service that a later switch overtook; switch, connect and forget
  go one at a time (and so do what `filament-db.sh` switches, and the reads: none of the database
  before), and a new connection string, also one of `filament-db.sh connect`, drops what was read of
  the database before; what is kept is kept with the connection file it was read through (its
  inode and time, nothing of the string), and one of another file is not used after a restart. A connect whose restart Moonraker refuses,
  or does not answer in time, keeps the new string: what Filament DB answers counts for it once it
  was seen to start with it (below), and an answer of Filament DB
  that is cut off or no JSON is one that it does not know: it ends no read and not the bridge. A save of the inventory that Moonraker refused is made
  again at the next read. And for every way a connection string changes (connect, `filament-db.sh
  connect`, an edit): nothing Filament DB answers is taken for it until systemd shows the service
  started after the file was written (`systemctl show --timestamp=unix`, read only; to the second). `status` says `moonraker_logs_requests` (Moonraker runs with `-v` and would write a
  connection string into its log; found in its command line), for a client to send none then.
  — 2026-12-19
- **Filament DB bridge: a key that Moonraker does not have yet is "nothing kept" (host-side,
  no reflash).** Over its Unix socket Moonraker answers a missing database key with the
  JSON-RPC code -32601, not 404 (it turns its 404 into that, `moonraker/common.py`). The bridge
  took only 404 for "nothing kept", so on a printer where it had never kept anything every
  connect to Moonraker failed with "Key 'inventory' in namespace 'filament_db' not found" and
  began again: the bridge never registered, and Dockside showed no Filament DB. Found at the
  first start on the first printer (2026-12-20); Filament DB itself answered. `nothing_kept()`
  takes 404 and -32601; the test stand-in now answers as Moonraker does (without the fix 41 of
  its 49 tests fail). — 2026-12-20
- **The filament each print used, recorded in Filament DB (tooling, no reflash).**
  `filament_db_bridge.py` gets `record` (on, off; off at first, kept in Moonraker's database). With it
  on, the bridge notes at the start of a print (Moonraker's `notify_history_changed`, `added`) what
  `printer.indx_toolchanger.extruded` has counted per tool and the spool of each tool
  (`printer.filaments.slots`), and at its end (`finished`: completed, cancelled or an error) takes the
  difference, mm to grams with the filament diameter of `[extruder]` and the density of the filament
  in Filament DB, and records it: `POST /api/print-history`, one usage per tool, **each naming its
  spool** (a usage without a spool can make a spool in Filament DB). A tool is left out when it has
  no spool of Filament DB, its spool changed during the print, the spool is not in the inventory
  (deleted or retired) or has no density; nothing at all when Klipper started again in between
  (`extruded_id`). A record that Filament DB does not take yet waits in Moonraker's database and
  goes when it answers, for a week (also after 408, 409, 425, 429, 502, 503 or 504; when Filament DB
  did not answer at the end of the print, what Klipper counted waits, and its spools are worked out
  on the inventory read when it answers, not on a kept one; while the record of prints or Filament DB
  is switched off nothing that waits is sent, also by a sender that waited for that; a try is sent only once Moonraker kept it); before sending one again the bridge looks whether Filament DB
  has it already (the job's mark in `notes`, with an id of this printer that the bridge makes once
  and keeps: printers can share a Filament DB), so a lost answer does not record it twice (it is sent again only when Filament DB's print history,
  up to 1000 of the filament, newest first, shows that it is not there: all of it came, or a print
  older than this one; otherwise it is dropped, `unsure`, with a word to weigh its spools; an answer to it that is cut off
  is one that did not come: it waits, and is looked up; a record goes only to the database it was
  counted on: it carries an HMAC of the connection string under a key of the bridge, `bridge.key`
  next to it and as private, and waits through a connection to another one; a print belongs to the database connected at its
  start, and one that ends with another connected waits with what Klipper counted; a record is checked and
  sent under the lock of switch, connect and forget, so no database comes in between, and right
  before its POST against the connection file as it is then, which `filament-db.sh connect` changes
  without that lock; the
  notifications of prints are taken one at a time in the order they came, so a short print does not
  end before its start was read, for what Klipper counted only: nothing else is waited for inside that lock, and the keeping,
  the telling, and the record that is worked out and sent come after it); what is
  kept of the record (and of the inventory) is read again after a connection lost while it was read,
  or an error of Moonraker's database other than a key that is not there (404), and until it was read
  nothing of it is changed or written over. Refused
  (400, 404) or half done (500) is dropped and said. `status` gives `record` (on, waiting, the last
  print and what became of it, per tool), and the agent event `recorded`. The inventory gets each
  filament's `density`. `filament_db_bridge_test.py`: the grams, the tools left out, the body, and
  through the stand-ins a print recorded, a lost answer sent once, a print that waits for the spools
  and one after a 503, refused, Klipper started again,
  off, kept across a restart. Moonraker v0.11.0 gives an agent on its socket its notifications
  (tried in the Debian 13 container). Needs `extruded` of `[indx_toolchanger]`. **Not on a printer
  yet.** — 2026-12-19
- **Filament DB on the Raspberry Pi, off until its owner switches it on (tooling, no reflash).** New
  `coreone/host/filament-db.sh`: `sudo … install` puts Podman and a service for the published
  container of [Filament DB](https://github.com/hyiger/filament-db) (pinned, `1.86.0` by its digest;
  no capabilities, no new privileges) on the
  Raspberry Pi; it answers on `127.0.0.1:3456` only and connects to the owner's own MongoDB (Atlas).
  As the user of Klipper, without sudo: `connect` takes the connection string (typed and not shown,
  or from its input; never on a command line, never printed) into `/etc/filament-db/connection.env`,
  which only that user and root can read; `on`, `off` and `forget` switch it, and Moonraker starts
  and stops the service (it is added to `moonraker.asvc`, which starts from Moonraker's own list where
  it is not there yet, as in the image; the service starts only while switched on,
  also after a reboot); `state` says off, starting, answering, or that Filament DB does not get to
  its database. `coreone/image/build.sh` runs `install --image`; `check.sh` looks at Podman, the
  service as Podman makes it, that it is off and has no connection, and that the directory belongs
  to the renamed account. `filament_db_test.sh` (new, CI) against a stand-in for Moonraker and
  Filament DB. Tried in a Debian 13 container with systemd and a test MongoDB: install, on,
  answering after the download, off (a clean stop), a reboot while on and while off, a string to
  nowhere. **Not on a Raspberry Pi, not with Atlas yet.** Nothing uses it yet; the bridge to
  Moonraker and Dockside come next. — 2026-12-19
- **The SD card image shows Dockside on a display of the Raspberry Pi (tooling, no reflash).**
  `coreone/image/build.sh` runs Dockside's own `pi/install.sh --image` in the image: the browser and
  what shows it (`cage`, `chromium`, `wlr-randr`, about 380 MB; the root partition grows by 1.5 GB
  now), and the service `dockside`, which is skipped as long as no display is connected. The screen
  may act on the printer (`--control`), as `/dockside/` in a browser may; `sudo
  ~/dockside/pi/install.sh --look-only` takes that away. Dockside's service
  names its user by number and its files from that user's home, as MainsailOS corrects only its
  own services when it renames the account at the first start; `coreone/image/check.sh` renames
  the account and then looks at the service, its user, the groups, the programs, and runs what the
  service starts. `dockside-web.sh` names the version of Dockside that has this. Tried in a
  container with systemd and a pretend display; **not on a display yet**. — 2026-12-18
- **The waste bin's count has the patterns of the pressure advance calibration (host and macro,
  no reflash).** `[indx_pressure_advance]` adds up what its patterns extrude into the bin
  (`printer.indx_pressure_advance.bin_extruded`, mm), and `WASTEBIN` counts a pellet for every 10 mm
  of it, as `WastebinWatcher::account_extruded_filament` of Prusa's firmware does. The purge that
  ends a calibration was counted before. `run_filament_test.py` looks at the sum. — 2026-12-18
- **Which filament each tool has, beyond its material (host, no reflash).** `[filaments]` keeps per
  tool, as Prusa's filament slots do, the vendor, the name and the colour of its filament, and the
  filament and spool of the owner's inventory (Filament DB) it is: `SET_FILAMENT` takes `VENDOR=`,
  `NAME=`, `COLOR=` (`rrggbb`: G-code takes `#` for a comment), `FILAMENT_ID=` and `SPOOL_ID=`, and
  the new `SET_FILAMENT_SPOOL` names or forgets the spool of the material that a tool has. Whatever
  sets a tool's material forgets its spool (`SET_FILAMENT` without them, a load, `M865 L`, a print
  that adopts its material, a removal, `CLEAR_FILAMENT`). `printer.filaments.slots` gives it per
  tool; it is kept in `save_variables` (`fil_spool<n>`), and names lose what G-code and that file
  cannot carry. `QUERY_FILAMENT` and `LIST_FILAMENTS` say it. `filament_spool_test.py` (new: with the
  real `save_variables` and klippy's quoting, across a restart), `run_macro_filament_test.py`
  (through klippy's parser, and forgotten by `LOAD_ALL`). Nothing uses it yet: Dockside and the
  slicers come next. — 2026-12-19
- **How much filament each tool fed (host, no reflash).** `[indx_toolchanger]` counts, per tool, the
  filament that G-code moves feed through the tool in the head, retractions taken off, since Klipper
  started: `printer.indx_toolchanger.extruded` (mm, one per tool) and `extruded_id`, new at each start
  of Klipper so that a count that started over is not read as one that went on. What a print used is
  the difference between its start and its end, whatever the tool mapping, a spool join, the purges
  and a cancel did. The purges of the nozzle cleaner (`G750 E`, the pressure advance calibration),
  whose moves do not pass the tool changer, count too, and so do the moves of the motor alone of
  `[indx_auto_retract]` (a ram, and what pushes the filament forth again: new `count_fed` of the tool
  changer); a move that is refused and the motor moves of the nozzle lock do not. `extruded_count_test.py` (new). For the record of used filament in
  Filament DB. — 2026-12-19
- **Three small things of the filament handling (host and macros, no reflash).**
  **A print that starts later keeps its tools:** `PRINT_AFTER` notes the tool mapping and the spool
  joins as they are when it is sent (new `INDX_TOOL_MAPPING KEEP=1` of `[indx_tool_mapping]`) and
  puts them back right before it starts the file (`RESTORE=1`); a mapping that somebody made while
  it waited was used for it before, and it printed with the wrong tools.
  **The waste bin's count has the rams:** each run of the printer's own retraction with the nozzle
  in the bin (`printer.indx_auto_retract.bin_rams`; after every purge, as `M1705 N` of
  `purge_clean`) counts 2.8 pellets, as `WastebinWatcher::account_ramming` of Prusa's firmware
  does, and the ram of an unload (`UNLOAD_FILAMENT`, `M600`) by the 19 mm that it pushes out; a
  load counted 8.6 pellets and is 11.4 now.
  **No 1 mm of filament at the place of a pause after a purge:** a print that was paused between
  the printer's retraction after a purge and its first extrusion had 9 mm pushed forth before
  the 1 mm of the resume, which then left the nozzle. `[indx_auto_retract]` now keeps apart what
  g-code pulled back on top of its own retraction (`by_gcode`) and leaves that to the g-code.
  Tests: `auto_retract_gcode_test.py` (new), `tool_mapping_test.py`, and the simulator suites
  `run_auto_retract_test.py`, `run_macro_autoload_test.py`, `run_macro_filament_test.py`.
  **Not on a printer yet.** — 2026-12-18
- **The SD card image has Dockside, for a browser in the home network (tooling, no reflash).** New
  `coreone/host/dockside-web.sh`: it gets [Dockside](https://github.com/hyiger/dockside), the touchscreen
  page of this printer, into `~/dockside` at the version that belongs to this Klipper, and has the web
  server of Mainsail serve it: `http://<name>.local/dockside/` (may act on the printer) and
  `/dockside/look` (only shows it); the page talks to Moonraker through that server. `--remove` takes the
  lines out of the web server again. `coreone/image/build.sh` runs it, `check.sh` looks for the page, its
  version and the web server's configuration after the account was renamed. Tried in a container with
  nginx; not on a Raspberry Pi. — 2026-12-17
- **The heater self-test does not shut the printer down any more (host, no reflash).** The first
  run on a printer (2026-12-18): the nozzle was heated to 290 C, which is the `max_temp` of the
  extruder in the standard configuration, got from 21 to 285 C in 13 s and was at 290.1 C a second
  later; Klipper shut down for a temperature out of range (the head's heater went off as it
  should). The target now stays `nozzle_max_temp_margin` (10 C) below that limit: 280 C. The
  question before the test names the temperature that it really heats to
  (`printer.indx_heater_selftest.nozzle_target`). `heater_selftest_test.py`. — 2026-12-18
- **A chamber that was too hot, and a bed that is turned off for it (host-side, no reflash).** A chamber
  that had been critical counted as merely too hot, and let a heater be set, once the extension board had
  not been read for a minute; and a board that was read again for the filament sensors gave its new time to
  the old temperature (`chamber_protection.py`, `stock_extension.py`). A wait for a temperature (`M190` with
  `S` or `R`, `SET_HEATER_TEMPERATURE` of other modules) ends when the heater is turned off meanwhile: it
  went on for a bed that nothing heated, and the print could not be cancelled until it had cooled down, or
  ever (`heaters.py`, `indx_gcode.py`). Found by a review; `chamber_protection_test.py`,
  `bed_wait_test.py`. — 2026-12-16
- **A question on the printer's own screen starts on its main button (host, no reflash).** The knob
  started on the button that was drawn first, and buttons that stand above the main one came first:
  "Calibration only" in "Set up this printer", "No, redo docks" in "Did that go smoothly?", "Missing
  only" in the docks step. Now it starts on the first button of the style `primary`, the one that
  Mainsail and Dockside color too; without one, on the first button as before. Eight questions of
  `coreone/macros` start on another button by this. Tested in `screen_ui_test.py`; not run on the
  printer. — 2026-12-25
- **The questions of macros come up faster on the printer's own screen (host, no reflash).** Three
  things made a prompt slow on the ILI9488: it was only noticed at the next turn of the screen, up
  to half a second later; while a command ran it was drawn with the small budget that protects the
  load cell during a probe (6 cells, 20 kB) and not with that of a menu (16 cells, 55 kB); and a
  budget followed the one before after a fixed 50 ms, however long it took on the wire. Now a
  prompt that comes or goes asks for a redraw at once (`PromptManager(changed=...)`), it gets the
  budget of a menu (`ILI9488._prompt_showing`; during a probe it stays the small one), and the
  next budget goes out when the last one has left for the panel (`GraphicUI._drain_delay`, 10 to
  50 ms, counted with half of `spi_speed`, which is the least that the board makes of it). By the
  model of `screen_ui_test.py` a whole prompt takes about 0.4 s instead of about 1.1 s plus the
  wait for the turn. **Not looked at on a screen yet.** Not changed: `spi_speed`. The board makes
  10.5 MHz of the default of 20 MHz, where Prusa's firmware drives the same panel at 42 MHz
  (`spi_speed: 42000000` in `[display]`; untried here). — 2026-12-18
- **A guide to the installation, as a draft (documentation).** New `coreone/docs/INSTALL.md`: from Prusa's
  firmware to the first print in plain steps - what is needed, the card for the Raspberry Pi, the firmware,
  the setup with its self-test, parts and calibration, the slicer, updating, going back - with a list at its
  end of what a practice installation has to confirm before it is final. — 2026-12-17
- **The questions on the screens, in plainer English (macros, no reflash).** The owner of the
  first printer, in front of it for the first guided calibration: the texts read as if they were
  not written by a native speaker. All texts of the prompts of `calibration.cfg`, `setup.cfg`,
  `selftest.cfg`, `filament.cfg`, `autoload.cfg`, `print_delay.cfg`, `screen.cfg` and
  `wastebin.cfg` are written anew: what will happen, what to check, what to press. Some buttons
  and titles too: "Skip" (was "Leave out"), "Continue" ("Go on"), "Try again" / "Run again"
  ("Again"), "Start over", "Skip this dock", "All tools are empty" / "All tools are loaded",
  "Enable sensor", "Enable filter", "Find file", "Optional parts", "Step complete",
  "Calibration stopped", "... no problems found" (also the line of `INDX_SELFTEST`); the steps
  "Bed height" and "Bed heater". The commands behind the buttons are the same. **"Power switch"
  is "reset button" everywhere**, also in the guides: the button beside the knob stops the
  printer at once. And one text that was wrong: a filter that a printer.cfg has written into it
  was told as "not looked for"; it is "already in use by this configuration" now
  (`_SETUP_PARTS_SHOW`).
  **And what did not fit the printer's own screen** ("The nozzles are..", "Purge and wipe t..",
  at step 8 of that calibration): new `prompt_fit_test.py` draws the prompts that the real
  macros make with the code of the screen, in every state that changes them, and with messages
  as long as a printer's. With the old texts it found 12 labels and 6 texts cut. So: the screen
  uses its small font for the buttons of a prompt whose labels do not all fit in the bold one,
  and puts up to nine buttons three in a row and not four (`ili9488_ui.py`); the labels that
  were too wide are shorter ("Nozzles are clean", "Purge and wipe", "All empty", "All loaded",
  "Standard bin", "Extended bin", "Skip dock", "One step", "Continue" with the step in the
  title, "Lower bed 20 mm", "Missing only", "No, redo docks", "Yes, continue"); the texts of the
  bin, of the nozzle offsets and of the heater test are shorter; and the result of the
  self-test names the checks in a line or two, with what was wrong for one that failed, and
  leaves the five lines of what each found to the console. The unit tests and
  `run_macro_calibration_test.py` quote the new texts. — 2026-12-18
- **A chamber that gets too hot: `[chamber_protection]` (host-side, no reflash).** New
  `klippy/extras/chamber_protection.py`, the protective part of what Prusa's firmware does
  with the chamber of a Core One (`fan_cooling.hpp`, `overheating_alarm.cpp`): from 60 °C
  the fans that the section is given run at full power whatever they were set to, from
  65 °C a print is cancelled and all heaters are turned off as well, and below 55 °C the fans
  are what they were set to again. It regulates nothing below those temperatures. Until now
  nothing in this port looked at the thermistor of the chamber. Test: `test_chamber_protection`
  of `run_stock_extension_test.py`, with the thermistor and the fans of the simulated
  extension board. ⚠ SIMULATED ONLY. — 2026-12-14
- **`G29` with a phase that is none (host-side, no reflash).** `G29 P` without a number stopped klippy,
  and `G29 P1.5` measured the bed as `G29 P1` does. Both are errors of that line now, as with every other
  command; the other phases of Prusa's firmware (`P0`, `P2`, `P3.2`, ...) still do nothing
  (`indx_gcode.py`). Found by a review; `g29_phase_test.py`. — 2026-12-17
- **INDX: four commands at their edges (host-side, no reflash).** `M109 R0` turns the nozzle off and goes
  on: it waited for the nozzle to get to 3 °C (`indx_toolchanger.py`). `M862.1` for a tool that the printer
  does not have is an error of the file, also with the tool mapping on, where it stopped klippy
  (`indx_nozzles.py`, `indx_tool_mapping.py`). `G427` without a tool offset sensor measures Z alone, as
  `INDX_TOOL_OFFSET_CALIBRATE` does (`indx_tool_offset.py`). `INDX_CLEAN_NOZZLE FOR_PROBING=1` that fails
  leaves the heater and the fan as they were before, and never turns on a heater again that something else
  has turned off (`indx_nozzle_cleaner.py`). Found by a review; `tool_commands_test.py`, `nozzles_test.py`. — 2026-12-16
- **INDX: three commands that did more than they were asked for (host-side, no reflash).**
  `SET_INDX_TOOL_OFFSET` with one axis made all offsets of a tool count as measured with its
  new nozzle: only the axes that are named do now, X and Y when both were. A pressure advance
  calibration that a print asks for (`M574`) and whose pattern the extruder is not allowed to
  make stopped the print: it goes on with the slicer's value, as after any other calibration
  without a result. And `M148` left the filtration fan on for the ten minutes that follow a
  print: it stops at once. New `pa_refused_test.py`. (Issues 74, 77 and 78.)
  ⚠ SIMULATED ONLY. — 2026-12-15
- **INDX: a purge of the cleaner goes with the nozzle (host-side, no reflash).** The purges
  of the cleaner's sequences are 25 mm at 4 mm/s, 9.6 mm³/s: right for the high flow nozzles
  of 0.4 mm that a printer comes with, far too much for a nozzle of 0.25 mm (before a first
  printer got one, 2026-12-14). With `[indx_nozzles]` an extrusion of the cleaner with the
  nozzle at rest is slowed by the area of the nozzle in the head over that of a 0.4 mm one
  (`indx_nozzle_cleaner.py`, `_purge_speed_factor`); 0.4 mm and wider are as before.
  `run_tool_offset_test.py`, `test_changed_nozzle`: the purge through 0.25 mm takes its
  16 s. ⚠ SIMULATED ONLY. — 2026-12-14
- **INDX: a tool change knows the waste bin (host-side, no reflash).** A park, a pick and
  `G27 W3` took the head to a dock in a straight line from where it was. With a nozzle inside
  the bin that line is through the bin's wall: on the first printer (2026-12-14) a macro of the
  printer configuration wiped a nozzle and sent `P0` without `G12 S91`, and the wall dragged
  the nozzle part of the way out of the head. And from the cleaner's exit to the last dock,
  which is to the right of the bin's corner, the line is through the wall of a standard bin
  and past the front end of the extended one's with nothing to spare (0.4 mm of overlap by
  touches on that printer). `indx_nozzle_cleaner.py`, `clear_way`: a nozzle in the cleaner
  (the bin or the brush) leaves by `exit_cleaner` and the point in front of the bin's corner;
  one behind the cleaner goes to the left of it first; one that goes to the right of that
  corner from behind it passes that point first. `indx_toolchanger.py` asks
  for it before every way to a dock (`_goto_dock_front`, `G27`) when the head holds a nozzle,
  and a change that returns to where it began does not take a nozzle back into the bin.
  `run_toolchanger_test.py`, `test_cleaner`: a park from inside the bin, a change from
  inside it, and the park and the `G27` of the last tool from the cleaner's exit. INDX.md
  also names what the touches of 2026-12-14 met beside the purge position: the silicone V
  notch that the filament is purged into.
  The way of a measurement to the tool offset sensor (`indx_tool_offset.py`), which is in front
  of the bin, goes around the corner as well: after a `G12 S91`, `INDX_TOOL_OFFSET_MEASURE` went
  straight to the sensor from the cleaner's exit, through the wall of a standard bin (found by a
  test in the simulator, where the nozzle was pushed 0.5 mm into the wall and through its front
  end). ⚠ SIMULATED ONLY. — 2026-12-14
- **The temperature of the chamber: `[chamber_cooling]`, `M141` and `M191` (host-side, no
  reflash).** New `klippy/extras/chamber_cooling.py`. PrusaSlicer writes the chamber
  temperature of a filament into every file (`M141 S20` for PLA), and this port ignored it.
  With the section the fans of the chamber are run towards that target as Prusa's firmware
  runs them (`fan_cooling.cpp`, the regulator a print starts with: 1.5 of 255 per degree and
  second, at most 40 %, 40 of 255 at least for fans that run and 100 to start them) - so they
  run at 40 % through a print with PLA, as on stock firmware. No target without a print's
  `M141`, none after a print, at most 55 °C. `M191` waits for the chamber (and gives up
  after `wait_timeout`). The temperature is corrected by the bed as the firmware does it.
  `[chamber_protection]` comes first: while it holds the fans, what they are set to is kept
  for when it releases them. `M141` and `M191` do
  nothing without the section, as before. Test: `test_chamber_cooling` of
  `run_stock_extension_test.py`. ⚠ SIMULATED ONLY. — 2026-12-15
- **Slicer profile: the layers of a print, and `M600` for a colour change.** The start g-code
  of `coreone/slicer` now tells Klipper how many layers a print has, and the g-code of a layer
  change which one is printed (`SET_PRINT_STATS_INFO`; PrusaSlicer writes no layer g-code for
  the first layer, so the start g-code ends with `CURRENT_LAYER=1`). Mainsail shows the layer,
  and its `SET_PAUSE_AT_LAYER` and `SET_PAUSE_NEXT_LAYER` work: there was nothing to pause a
  print at a layer with. `make_profile.py` writes `M600` for a colour change where it wrote
  `PAUSE`: the same pause in this port (`indx_gcode.py`), and a filament change on a printer
  whose configuration has a macro of that name. `print_two_tools.gcode` has the new lines as
  PrusaSlicer writes them, and `run_print_test.py` checks the layers of the print status.
  A file that was sliced before has none of this: slice again with a profile made anew.
  ⚠ SIMULATED ONLY. — 2026-12-14
- **A touch from the side ends at a limit of the force too (host-side, no reflash).** The
  trigger of `[load_cell_touch]` sees the load cell through the filter that takes its drift
  out, and so does not see a force that builds up slowly. On the first printer (2026-12-14) two
  touches of a part beside the purge position - one with `TRIGGER_FORCE=250`, one along the
  part's sloped front - pushed the nozzle on until the 2 kg of `force_safety_limit` ended
  them. New option `force_limit` (500 g; `FORCE_LIMIT` on `LOAD_CELL_TOUCH`): that far from
  the zero of the touch, unfiltered, the head stops as well, and the touch is a "slow" one - a
  contact for the moves that guard, an error for a measurement of several, told as such for a
  single one. `load_cell_probe.py`: for a touch the safety range is counted from the tare of
  the move whatever `force_safety_limit_from_tare` says. `run_touch_test.py`, `test_touch`:
  a touch that the limit ends. ⚠ SIMULATED ONLY. — 2026-12-14
- **Three more ways into the wall of the waste bin (host-side, no reflash).** A measurement of Z without
  cleaning (`INDX_TOOL_OFFSET_CALIBRATE CLEAN=0`) whose first tool was in the head already went from the
  purge position straight to the bed. A spool join in a print that purges came back to the purge position
  through the wall: it goes in by the cleaner's way now (`get_place()`, `return_to_place()` of
  `indx_nozzle_cleaner.py`), also after a `purge_gcode` that ends in the bin. `SCREEN_MOVE` took the name
  of a place for the place: after a `G92` or with a `SET_GCODE_OFFSET` it did not see the bin. Found by a
  review, in the simulated machine only. — 2026-12-16
- **INDX: the nozzle cleaner is found with the load cell (host-side, no reflash).** The sequences of the cleaner went to where a cleaner is meant to be, with an
  `origin_offset` for a printer to set by hand; Prusa's firmware finds the cleaner
  (`indx_nozzle_cleaner_calibration.cpp`), and owners report that it is what keeps blobs out
  of prints. New `INDX_CLEANER_CALIBRATE`: the wall of the bin is touched from both sides
  (`[load_cell_touch]`) - the middle is where the cleaner is in X, and the radius of the
  nozzle comes out of it - then the end of the wall from behind, for Y. What is found is
  `origin_offset` (`SAVE_CONFIG`); a cleaner more than 3 mm from its place, a nozzle that
  comes out wider than 2.1 mm or narrower than 1.0, a hot nozzle and touches that disagree
  are refused, with the nozzle left clear of the bin. `run_touch_test.py`,
  `test_cleaner_calibration` (new); the simulated cleaner can be mounted off its place
  (`machine_sim.set_bin_shift`). The firmware's wizard around it is not ported. Run on the
  first printer on 2026-12-14: 0.51 mm in X and 0.56 mm in Y at the first try, the touches
  within 0.005 mm; the refusals on the simulated machine only. — 2026-12-13
- **Screen: the prompts of macros (host-side, no reflash).** What a macro asks with
  `action:prompt_...` was shown by a web interface only. With `ui: graphic` the screen of the
  printer has the same dialog: the knob chooses a button, a press sends its g-code, holding the
  knob hides the dialog and brings it back, and an answer in one place ends it in both. A press
  in the first second of a dialog, one that woke a dark screen and one while a button's g-code
  runs do nothing. New `klippy/extras/ili9488_prompt.py`; `ili9488_ui.py` draws it,
  `display/menu.py` lets something in front of the menu take the keys (`key_filter`).
  `screen_ui_test.py`: `test_prompt`, `test_prompt_safety`, `test_prompt_sizes`.
  ⚠ SIMULATED ONLY. — 2026-12-15
- **Screen: the nozzle of each tool (host-side, no reflash).** The row of tools of the
  status screen had the filament of each tool; the owner of the first printer, with a
  0.25 mm and a plain 0.4 mm nozzle among six high flow ones (2026-12-14), wanted the nozzle
  there as well. With `[indx_nozzles]` every tool has three lines - its name, its nozzle
  (`0.4 HF`, `0.4`, `0.25`; shortened where a name is too wide for a cell), its filament - the
  nozzle in amber while the tool's offsets are those of another nozzle, and the tile of the
  tool in the head names the nozzle too. The line comes out of 3 pixels of the tiles, 7 of
  the buttons and the gaps between the rows (`NOZZLE_STATUS_ROWS` in `ili9488_ui.py`);
  without the section nothing changes. `screen_ui_test.py`, `test_nozzles`. INDX.md also
  says what of `[indx_nozzles]` has run on that printer. — 2026-12-14
- **A touch waits for a load cell that is not at rest (host-side, no reflash).** The load cell
  drifts after a nozzle was picked. A touch that triggered before the head had moved was an
  error, and the step to the side of a safe home is a touch: on the first printer (2026-12-15)
  a print ended that way before it began. Such a touch is made again after a rest
  (`[load_cell_touch]`: `retries` 3, `retry_rest` 4 s). One that the limit of the force ended
  before the head had moved counted as a contact, and the home went on without its step: that
  is the same case now. And the `[homing_override]` of INDX.md leaves X and Y as they are for a
  `G28 Z` when they are homed: the second home in front of dock 0 knocked on the left stop at
  the start of every print (four prints on that printer since, none did). New
  `touch_rest_test.py`. The rest SIMULATED ONLY. — 2026-12-15
- **Two ways into the wall of the waste bin (host-side, no reflash).** `COREXY_HOME
  SAFE_START=1` and `safe_start: True` homed without their step to the side, and without a
  word, where there is no `[load_cell_touch]` (or `safe_start_touch` is 0): the command moves
  nothing now and the option is refused at the start of klippy, unless the motors feel the
  way. And a tool offset calibration whose cleaning failed with the nozzle in the waste bin
  parked the head straight along X, through the wall: it leaves by the cleaner's way out. New
  `safe_start_test.py`; a failed cleaning in `run_tool_offset_test.py`. (Issues 71 and 72.)
  ⚠ SIMULATED ONLY. — 2026-12-15
- **A safe start goes back to where its step began (host-side, no reflash).** A home with
  `safe_start` whose step met something went 1 mm off it and back from there. On the first
  printer (2026-12-14) the step and the home right after it ran with a nozzle from in front of
  the bin (12 mm, nothing met) and from the purge position inside it (a contact after
  0.33 mm), both precise - and touches showed why the second step ended so early: a part of
  the cleaner stands between the wall and the lane beside the purge position, 0.24 mm from a
  nozzle in the lane, and a guarded move back along the wall, 1 mm off it, ran into it. So
  from the lane in front of that part the old step left the nozzle where the home could not
  pass. Now the head returns to where the step began: a nozzle that was in the lane is in it
  again. Not covered, and said so in INDX.md: a nozzle put by hand between the lane and the
  wall. `machine_sim.py`: that part, as an option (`set_bin_part`); `run_touch_test.py`,
  `test_safe_start`: from the lane in front of it and from the purge position.
  ⚠ The change SIMULATED ONLY. — 2026-12-14
- **Prusa's GPIO "hackerboard": its pins as digital outputs (host-side, no reflash).**
  `klippy/extras/tca6408a.py` wrote the eight pins of a TCA6408A once, at the start, for the
  fan switches of the xBuddy extension. A section with a name is a pin chip now
  (`[tca6408a hackerboard]`, `pin: hackerboard:P0` … `P7`, `digital_out` only), for Prusa's
  GPIO board on I2C2 of the xBuddy (`i2c_bus: i2c2_PF1_PF0`, address 0x20; `io_expander2` and
  `M262` to `M268` of Prusa's firmware). Only the pins that a section uses become outputs; the
  others stay inputs unless `enable_bits` names them. A change is an I2C write that the host
  holds back until its print time (the pins share a register, and the sections that use them
  are not asked in the order of their times). A chip that does not answer at the start is a config error and not a shutdown (the
  module looks at the status of `i2c_transfer` itself), and a write that fails later is logged
  and in the status. No pwm, no inputs, no shutdown value, and so no pin for a heater. A
  section without pins in use does what it did (`enable_bits`, default `0x38`, all pins
  outputs). `coreone/h5/tca6408a.py`, the copy for the original's host setup, is as it was.
  `tca6408a_pins_test.py` (in `run_tests.sh`), and klippy in batch mode with the dictionary of
  the xBuddy firmware. On the first printer the board answers and an LED strip on its first
  pin is switched with `SET_PIN`. See `coreone/docs/GPIO_HACKERBOARD.md`. — 2026-12-13
- **Precise homing: a home that is in doubt is made again (host-side, no reflash).** A home
  that is close to the middle between two places of the motors may be taken for the wrong one,
  which is a cycle off: 0.16mm in X and in Y on the Core One. It was only reported. Now
  `corexy_home_refine.py` homes again, up to `unstable_retries` times (new option, default 2; 0
  is what it did before), and reports it if it stays that way. `COREXY_HOME COARSE=0`, which
  makes no home, still only reports it. `run_homing_test.py`, `test_unstable` (new): such a home
  once, and each time. Seen on the first printer in one home of 102, the first one after two
  days with the motors off; the four after it were not. — 2026-12-17
- **The install guide says what has run on the first printer (documentation).**
  `coreone/docs/INSTALL.md`: the self-test, the heater test (280 °C, not 290) and the nine steps
  of the calibration as they ran from the printer's own screen on 2026-12-18, with what each step
  asks of the owner and how long it took there; that Klipper restarts during the setup and the
  setup comes back by itself; the buttons by the names they have on the screen (Try again, Skip,
  Stop, Not now); Dockside updated with a release; and its last list without what has been
  tried since. `coreone/macros/README.md` and the README's status say the same. — 2026-12-19
- **Slicer profile, soft abort check and two flaky simulator tests (tooling, #198, #204, #187,
  #188).** `coreone/slicer/make_profile.py` converts all of its input before it writes, into a
  new file next to the output that then takes its place: an input that is not a whole
  configuration, or a write that fails, leaves an output that was there as it was, and an output
  that is the input is refused (`make_profile_test.py`, new). `coreone/soft-abort.sh --info`
  asks klippy for its list of endpoints and says whether `soft_cancel/abort` is one of them; it
  ends with status 4 and says to add `[soft_cancel]` when it is not, and it never sends an abort
  (before, it asked `info` and said "ok" on any klippy). The script says what needs it and which
  waits it ends (`soft_abort_test.py`, new, with a socket that answers as klippy). The tests of
  the simulated machine read klippy's log by file and position: when it rotated at midnight
  between two reads, the rest of the old file and then the new one are read, where the read was
  empty before and the stock sensor test failed at 00:01 (`read_log` of
  `run_tool_offset_test.py`, `read_log_test.py`, new). `test_colour_change` of
  `run_macro_filament_test.py` starts the print once more, and says so, when its Z home ended
  with `Trigger analog error: MONITOR` while the simulated head was kept waiting for 6 ms or more
  and has no fault - as the probes of the tool offset tests already do; klippy's check of the
  samples is as it was. — 2026-12-21
- **Image scripts: an unmount that is busy for a moment is tried again (tooling).** The check
  of a built image passed every point for one pull request on 2026-12-20 and then failed its
  job with `umount: ... target is busy` (exit 32): a program that had just ended in the chroot
  still held the directory. `unmount_image` in `coreone/image/mount-image.sh` now tries for ten
  seconds. If the directory is still busy it says what holds it; a throwaway mount (the
  check, where nothing is written into the image) is then left to the kernel to unmount, a
  mount that writes (the build) fails as before. — 2026-12-20
- **The image and `dockside-web.sh` get Dockside as it is on 2026-12-19 (host-side, no
  reflash).** `DOCKSIDE_COMMIT` in `coreone/host/dockside-web.sh` names `1c3b32b` of
  hyiger/dockside (was `96b258a`): your own filaments with an editor and a keyboard, a way
  into the printer's own setup with "Not set up" on Home, a search in Files, a tool put right
  from the page of a file, what is chosen said to a screen reader, and the fixes of its pull
  requests 61 to 88. Nothing under `pi/` of Dockside changed between the two, so the display's
  installer and service are what the image build already ran. That version runs on the first
  printer's display since 2026-12-19, put there by hand; an image with it is built by this
  pull request's CI for the first time. The install guide's list says what the display has
  shown on that printer. — 2026-12-19
- **One command installs and updates all of the Raspberry Pi, and checks it (tooling, no
  reflash).** `coreone/install.sh` also puts Dockside at the version of the Klipper it installs
  (the checkout as the user; the lines of the web server and Dockside on a connected display
  with sudo, and only when they are new or changed), restarts the display through Moonraker
  after an update (`dockside` in `moonraker.asvc`, also in the image), and checks the
  installation at its end. `--no-dockside` leaves Dockside alone, `--check` only checks. An
  installer that differs from the one of the version it installs hands over to that one once
  Klipper is checked out (compared with itself as it was when it started; the path of the
  `.bbf` passed on in full; Klipper started again if that one fails), so that an update is done
  as the new version needs it; an installer from before this one does not, and is run a
  second time. The version that the display was last set up for is kept beside the checkout of
  Dockside, so that a run after a failed one sets the display up again.
  `coreone/host/dockside-web.sh` runs without sudo too: it then updates `~/dockside` only, and
  ends with 3 when the web server needs other lines. New `coreone/host/check-install.sh`: in
  plain words, with what to do, whether Klipper is this project's, Moonraker answers, Klipper is
  ready or why not (no board, a firmware that does not fit), the printer is on USB, the
  firmware is the version of Klipper (a release's tag, or the commit in it), Dockside is its version and served, the display shows it,
  the power and the space of the Raspberry Pi; it changes nothing and needs no sudo. Tests:
  `coreone/test/check_install_test.sh` (23 cases against a fake Moonraker) and
  `install_dockside_test.sh` (the Dockside step with stand-ins for sudo and Moonraker) and
  `install_update_test.sh` (a whole update in a home of its own: by an installer from before,
  run twice, and by one that hands over), in the
  unit job; `coreone/image/check.sh` checks the `moonraker.asvc` line. Run on macOS and in
  Debian 13 in a container; **not run on a Raspberry Pi yet.** — 2026-12-19
- **Precise homing: a home may land 1.5 mm from where most do, not 1 mm (host-side, no
  reflash).** `max_error` of `[corexy_home_refine]` is 1.5 by default (was 1.0). The first
  calibration of five homes on the first printer (2026-12-19) found its homes up to 0.95 mm
  from the point that most land at, at both stops, and said so; one of nine homes after it
  landed as far. With 1 mm a home passes then with 0.3 mm to spare, and a stop that a cold
  motor reads later fails it with "a stop is further than expected". The position of a home
  does not depend on the option: it comes from the measured stops, so no dock or offset
  moves. What it costs: a reading up to 1.5 mm from where a stop is expected is taken for the
  stop (each is read several times, and a second point has to agree), and a stall that is
  not noted lets the one motor push about 1 mm further. A printer that sets `max_error`
  keeps its value. Test: `home_calibration_test.py` (the printer's landings, with 1 mm and
  with the default). Not run on the printer with 1.5 yet. — 2026-12-19
- **The install guide for owners who have never used Klipper (documentation).**
  `coreone/docs/INSTALL.md` needs no command up to the first print: "Before you start" (time, no
  commands, what to do when a step does not go as written), a list to tick off, and after each
  step "You should now see" with what to do when that is not what is seen. Imager is described
  question by question (name, account, Wi-Fi, SSH), the USB stick formatted on Windows and on a
  Mac (FAT32 only up to 32 GB on Windows; the hidden `._` file), the printer found by its number
  address when `.local` does not work (Android), Mainsail's console for `SETUP_PRINTER`, and an
  update in four steps with `install.sh --version` and `install.sh --check`. New
  `coreone/docs/INSTALL_SSH.md`: opening a command window on Windows and on a Mac, what the
  check says, the update, turning the display and a screen that only shows, the SSD (moved from
  the guide), and an existing MainsailOS. The README points to both. The Filament DB section of
  the guide is unchanged. — 2026-12-19
- **CI: the simulated machine in seven jobs, not five (test only).** The suites of the
  simulated machine ran in five jobs of `coreone-test.yaml`, the longest of them 65 minutes
  (homing, head, extension board, touch, stock sensor, print and filament sensors), so a pull
  request waited about 70 minutes for its checks even with no queue. They are now in seven
  jobs, grouped by the times of a run on 2026-12-20, the longest about 38 minutes (the tool
  offset suite, which is one suite). The free plan runs 20 jobs at once: one pull request now
  starts 11 instead of 9. `ci_suites_test.py` (new, in the unit-test job) checks that every
  suite of `run_tests.sh` is in exactly one job, so that a regrouping cannot drop one.
  — 2026-12-20
- **Touch suite: the step of a safe start may push a wall 0.2 mm in (test only).**
  `test_safe_start` of `run_touch_test.py` allowed 0.16 mm, the depth at which the load cell
  has its force plus the tolerance of a touch at 3 mm/s. The step of a safe start is made at
  20 mm/s, where the head moves 0.055 mm between two samples of the load cell, and a step
  that pushed 0.16 mm failed two pull requests' checks on 2026-12-19 ("touch met after 1.16
  (the part is 0.85mm away), 0.16mm in it or in a wall") that had nothing to do with it. It
  now allows 0.2 mm, as the homing suite does for the same step. — 2026-12-20
- **A home of Z approaches the sheet at 8 mm/s, not 2 (configuration, no reflash).**
  `homing_speed` of `[stepper_z]` in `coreone/config/machine.cfg` was the 2 mm/s of the
  bring-up: a bed that stood 100 mm below the nozzle took 50 seconds to arrive, and from the
  bottom over two minutes, which looked like a home that had stopped (Prusa's firmware asks
  for 19 mm/s there, of the 30 mm/s that its Z may go in normal mode, 12 in stealth mode). The first printer's owner said so on 2026-12-19. Measured
  there with `PROBE PROBE_SPEED=`: the nozzle meets the sheet with 140 to 170 g over rest at
  1.2 and 2 mm/s, about 355 g at 8 and at 10, and 400 to 600 g at 12, of a limit of 2000 g.
  The second touch, which sets Z, stays at 1.2 mm/s: after three homes from 100, 60 and 10 mm
  the sheet was within 0.005 mm of Z 0. A printer with its own `printer.cfg` changes the line
  there. — 2026-12-19
- **INDX.md says what has run on the first printer since 2026-12-13 (documentation).**
  `coreone/docs/INDX.md`: the header and the table "What works" as of 2026-12-19, with rows for
  the self-test, the parts that not every printer has and the guided setup and calibration; the
  self-test, the heater test (its first numbers: 280 °C in 12.7 s at 1.90 A, the bed at 57 °C),
  the search for the parts and the prompts on the printer's screen as they ran on 2026-12-18,
  in place of "simulated only" and "not seen on a panel yet"; a third list in "Not yet verified
  on hardware" for 2026-12-18 and 19; how often a home has to be made again, with `max_error`
  1.5. — 2026-12-19
- **Precise homing: the calibration looks at five homes, not one (host-side, no reflash).** A
  coarse home lands a millimeter apart from one time to the next, a home is only made precise
  within `max_error` (1mm) of where the calibration expects the stops, and the calibration
  took its own one home as that place. On the first printer the guided calibration of
  2026-12-18 hit a home that had landed 1.2mm from the others at the left stop
  (`calibrated_origin` 28.02, 1.17 where the one before had 32.92, -1.78): every home after it
  was at the edge of `max_error`, and one in three failed, more with cold motors. The same
  event read as "stepper_y moved with a measurement" before the entry below and as "a stop is
  further than expected" after it. `COREXY_HOME_CALIBRATE` now homes `calibration_homes`
  times (new option, 5; `HOMES=`), notes the grid point of each home (`_measure_located`) and
  counts from the grid point next to the median at each stop (`landing_centre`; the same
  grid, so no position changes). It says how far the furthest of them landed and, above 0.7
  of `max_error`, what to set `max_error` to. A home that fails with a stop further or nearer
  than expected names `COREXY_HOME_CALIBRATE`, and a failed attempt logs what each of its
  measuring moves read (that log is what showed the cause). Tests: `home_calibration_test.py`
  (new), `test_calibration_landings` in `run_homing_test.py` (new: a calibration and six
  homes with a head that the home of X moves; the simulated homes land on one grid point or
  the next, so the centring itself is shown by the unit test). On the printer a new calibration of one home
  (32.10, -2.81) was followed by 16 homes of 16 without a retry; the calibration of five has
  not run there. — 2026-12-18
- **Precise homing: the input shaper is off while the stops are measured (host-side, no
  reflash).** A measurement turns one motor alone and stops with an error if the other one
  moved. An input shaper whose two axes differ makes the other motor follow while the head
  gets to speed and while it slows down: with 62Hz and 44.4Hz and a home at 500mm/s^2 by 0.7
  of a step, which is one step for 70ms at each end of a measuring move. A stall that was
  noted in that time ended the home with "stepper_y moved with a measurement" - in practice
  one at the end, of a stop that is further than expected (see the entry above; not, as this
  entry said at first, a stall at the start). `_run_measurements` of `corexy_home_refine.py` now
  switches an input shaper that is on off before the head moves to measure and on again
  after, also after an error; one that something else has switched off stays off. The error
  now names the steps. Tests: `home_shaper_test.py` (new: the 0.7 steps from the shaper's own
  pulses, and the order with a measurement that passes, one that fails and an end g-code that
  fails) and `test_input_shaper` in `run_homing_test.py` (new: three homes with such a
  shaper). Seen on the first printer on 2026-12-18, three homes of about twenty; with this
  the same homes fail as "a stop is further than expected" and are tried again, and the
  cause of both is in the entry above. — 2026-12-18
- **Precise homing: an acceleration of its own (host-side, no reflash).** `COREXY_HOME`, its
  calibration and its measurements ran at whatever acceleration the printer had: `max_accel`,
  or what a print's last `M204` left. A printer that was calibrated at a bring-up limit and then
  got the limits of its slicer profile would have homed at fourteen times the acceleration its
  stops were found with. New option `accel` of `[corexy_home_refine]`: the acceleration of
  every home, calibration, measurement and of the search that a dock measurement makes (the
  printer's own, if that is lower); what was there before is put back, also after an error.
  Without the option nothing changes. `run_homing_test.py`, `test_home_accel` (new): a home at a
  higher and at a lower limit of the printer, and one that is refused. Found on the first
  printer on 2026-12-13, when `max_accel` went from 500 to 7000; there the two lines around
  `COREXY_HOME` in `[homing_override]` did the same until this. — 2026-12-13
- **INDX: the nozzle of each tool, and one tool measured against another (host-side, no
  reflash; ⚠ SIMULATED ONLY).** New `[indx_nozzles]`: the diameter of the nozzle of every
  tool, whether it is a high flow one and whether it is hardened (`SET_NOZZLE`,
  `QUERY_NOZZLES`; kept with `[save_variables]`). `M862.1` of a file - which `[indx_gcode]`
  took for nothing, and does without the section - is held against it: a file that was
  sliced for another nozzle than its tool has is stopped before anything is heated (`check`).
  A tool whose nozzle was changed has the offsets of the nozzle before: it counts as not
  measured until its offsets are measured or set, a file that uses it is told
  (`stale_offsets`), and a restart without `SAVE_CONFIG` after the measurement has it not
  measured again. `indx_tool_offset.py`: `REFERENCE=<n>` measures tools against one that
  keeps its offsets (what that one reads off by is taken off the others; the other tools and
  the sensor stay), `STALE=1` the tools that are not measured against the first that is, and
  the event `indx_tool_offset:calibrated`; `indx_toolchanger.py`: the event
  `indx_toolchanger:offset_set`. `klipper_start.gcode` has the `M862.1` lines of Prusa's
  profile again. `nozzles_test.py` (new), `run_tool_offset_test.py` `test_changed_nozzle`
  (new); the simulated printer has `[indx_nozzles]` with high flow nozzles. A print does not
  measure such tools by itself: that is not decided. — 2026-12-13
- **INDX: pressure advance measured with the load cell (host-side, no reflash).** New
  `[indx_pressure_advance]`: the tool in the head extrudes a pattern of slow and fast flow in
  the waste bin, on the lane of the nozzle cleaner, with a few values of pressure advance, and
  the value with which the force on the nozzle changes when the flow is commanded to is the
  result. A port of `src/feature/pressure_advance_calibration` of
  hyiger/Prusa-Firmware-Buddy: `pa_estimator.py` is its estimator class by class, with its
  unit tests (`pa_estimator_test.py`). `M574` asks for it (made when the tool is in the cleaner
  about to purge, or with `I` at once), `M573 R` uses it, `INDX_PA_CALIBRATE` makes it by
  hand; `[indx_gcode]` took both M-codes for nothing before, and does so without the section.
  `klipper_start.gcode` has the `M574` lines of Prusa's profile again. `indx_nozzle_cleaner.py`:
  the move of `G750` is a method, and the cleaner tells when a tool is at the purge position
  with its blob off. The simulated machine has a nozzle whose pressure follows the extruder
  (`machine_sim.set_nozzle_pressure`), and the simulated head a force by the time of a sample;
  `run_filament_test.py`, `test_pressure_advance`. One number is not the firmware's: the lag
  may fall by 2 s per s of pressure advance (1.5 there) - on the first printer it falls by 1.4
  to 1.6. On that printer (2026-12-13): tool 0 three times 0.025 to 0.026, four tools between
  0.028 and 0.046 from recordings; no print with it yet. — 2026-12-13
- **INDX slicer profile: the mesh of a small part at the back or at the right.** The start g-code asked
  for a mesh of 2.5 mm there, which `BED_MESH_CALIBRATE` refuses - after the bed was heated and the nozzle
  cleaned: it is 30 mm each way at least now, wherever the part is. `start_mesh_test.py` works out the
  mesh for parts all over the bed. A profile that was imported before has the old line. The notes on files
  for Prusa's firmware in `INDX.md` say what the commands do now; `serial_bridge_test.py` fails when the
  copying fails. Found by a review. — 2026-12-16
- **INDX slicer profile: the nozzle is cleaned before it probes the mesh.** The start g-code
  left Prusa's `G427` out and with it the cleaning of the nozzles before the bed is probed:
  the first tool probed the mesh at 170 °C as it came out of its dock, and left a dot of
  filament at every point (reported on the first printer, 2026-12-13; lighter since the
  filament is pulled back first). `INDX_CLEAN_NOZZLE FOR_PROBING=1` is in the place of
  `M109 R{probe_temp}` now: a purge, a wipe on the brush while what is on the nozzle is soft,
  and the temperature that `[filaments]` has for probing (150 °C for PLA). About two minutes
  and one purge a print. `print_two_tools.gcode` sliced again (it has the `M574` lines of
  the profile as well now); `run_print_test.py` counts the purge, and runs without the
  pressure advance calibration of a print. Printed with on the first printer on 2026-12-14
  (eight tools, 97 changes, 38.7 min from start to end): one purge and one wipe before the
  mesh. — 2026-12-13
- **INDX slicer profile: the bed ends at least 100 mm below the nozzle.** After the first low
  print with two tools on the printer (2026-12-12) the bed was 50 mm below the print's top, as
  the end g-code had it, and the sheet did not come out under the docks. The end g-code now
  lowers it by 50 mm and to 100 mm at least; the macro for a cancelled print in
  `coreone/slicer/README.md` the same. `print_two_tools.gcode` sliced again. — 2026-12-12
- **README: this repository and where it comes from; the status in the other documents
  (documentation only).** `README.md` was still the text of the Core One port this repository
  starts from ([coreone-firmware](https://github.com/packerlschupfer/coreone-firmware), at
  `de91147e`): its name, its record of prints, its releases and its community. It now says what
  this repository is (Klipper on a Core One with INDX, the head and the extension board on
  Prusa's stock firmware), what it takes from the original and from Klipper and what it adds,
  what has run on the first printer and what has not (as of 2026-12-13), and that there is no
  guided installation yet. A Core One without INDX is sent to the original. The copy of
  upstream's README at the end is replaced by links.
  `coreone/docs/INDX.md` said at its head that nothing in it had run on hardware, and in four
  more places that a part was "simulated only" or had not seen a printer, long after a printer
  ran them. The table of functions has a column "On the printer"; the notes on tool changing,
  the filament sensors, the automatic retraction and printing say what has run and what has not
  (a runout, the hotend model, the heater self-test, tool mapping and spool join, the
  accelerometer, the telemetry collector, an extension board on this fork's firmware with a
  head on it); "Not yet verified on hardware" has a second dated list (to 2026-12-13) and its
  paragraphs no longer say "nothing" where something is known. `coreone/slicer/README.md` has
  the print with four tools. The documents that come from the original say so at their head and
  say what differs here: `FORK.md` (the history is kept and `main` is not force-pushed, no
  releases, INDX is an addition), `coreone/README.md`, `coreone/docs/OWNERS_GUIDE.md` (on a
  Core One with INDX only the F427 is flashed, with `PRINTER_VERSION=10`; the H503 keeps
  Prusa's firmware), `h503_dfu_flashing.md` and the two records of the input shaping on the
  micro-controller. `klipper-port/flash.sh` in three of them is `coreone/flash.sh`. — 2026-12-13
- **INDX auto retract: a heat wait that fails puts the heater target back (host-side, no
  reflash).** `INDX_AUTO_RETRACT` / `M1705` and `INDX_RETRACT_FOR_PROBING` set the filament's
  temperature and waited for it before the part of the code that puts the old target back: a
  nozzle that did not get there kept the higher target after the command had failed. Now the
  old target is put back in that case too (a heater that was turned off meanwhile stays off).
  New `auto_retract_heat_test.py`. Also: the screen test's stand-in for the tool changer has
  the `finish_lock` that its status reads since the lock is reported as pending - without it
  `run_tests.sh` stopped at that test. — 2026-12-12
- **Bed mesh: `BED_MESH_RESUME` no longer brings back a mesh that was replaced meanwhile
  (host-side, no reflash).** A finding of a review of the repository. `BED_MESH_PAUSE` puts
  the active mesh aside, and nothing forgot it again: after a `BED_MESH_CLEAR`, a
  `BED_MESH_CALIBRATE` or a `BED_MESH_PROFILE LOAD`, a later `BED_MESH_RESUME` (also one of
  a later job, after a sequence that failed between pause and resume) turned the old mesh
  back on, over the new one or over no mesh at all. Now a mesh that is set, cleared or
  measured anew drops the paused one, and the resume does nothing. An ordinary pause and
  resume also lost the `ZFADE` of `BED_MESH_OFFSET` (0.25 mm read 0 after the resume): it
  now comes back with its mesh, and is dropped with a mesh that was replaced. New
  `bed_mesh_pause_test.py`, with a case for each of the three. — 2026-12-12
- **Flashing over SWD: the H503's app is not written over its bootloader (tools, no reflash).**
  `swd-image-check.py` looked at no more than the stack pointer of an H503 image, so
  `klipper-h503-puppy.bin`, which belongs at `0x08002000`, passed for a write at `0x08000000`.
  It is told by where it was linked now, as an F427 image is: `h5/build-h5.sh` writes a
  `.layout` file too, and the combined image of `h5/build-autoboot.sh` is known by its two
  parts and its descriptor. In CI two of the three images that have to be refused could be
  accepted without a failure (`!` before a command keeps the shell from stopping). New
  `swd_image_check_test.py`. (Issues 73 and 81.) — 2026-12-15
- **Flashing over SWD: an image goes only where it was linked for, and the H503 is written
  only in the Open state, whoever calls the script (tooling, no reflash).** Two findings of a
  review of the repository. (1) `swd-flash.sh` only looked whether the first word of an image
  is a stack pointer. All three F427 layouts have one, so a Katapult app (linked at
  `0x08008000`) passed for a write at `0x08000000`, over the bootloader, with vectors that
  point at the wrong addresses. New `swd-image-check.py`: the reset and exception vectors
  have to point into the image at the address of the write, and the layout has to be told -
  from the `.layout` file that `build.sh` now writes next to each image (link address from
  the ELF, and the SHA-256 of the image it is said of), or else from the image's own vector
  base. Checked on real builds of the three layouts: each is accepted at its own address
  only. An image whose layout cannot be told is refused (`SWD_ALLOW_UNVERIFIED=1` for one
  that is known to belong there). `flash-noboot.sh` asks the same check. (2) The check of
  the H503's product state was in `flash.sh` only; `swd-flash.sh h503 <image>` and
  `swd-flash.sh stock h503`, which the autoboot build prints as a way to flash, wrote
  without it. Now `swd-flash.sh` runs `h5/check-rdp.sh` itself, with the probe it writes
  with (`STLINK_SERIAL` names one) and right before the write, and writes nothing if the
  state is not read or is not Open. New `coreone/test/swd_flash_test.sh` (a stand-in for
  OpenOCD, no hardware): 20 cases, among them a wrong-layout image and an H503 whose state
  is unreadable or not Open, all of which stop before any write. — 2026-12-12
- **HX711/HX717: a load cell on channel B gets its samples (host-side, no reflash).** A
  finding of a review of the repository. Since the chip can alternate between its two
  channels, every sample carries its channel and a client gets one channel only - and a
  client that named none got A. A `[load_cell]` or `[load_cell_probe]` on a chip that is
  configured with `gain: B-32` (HX711), `B-64` or `B-8` (HX717) names none, so it got an
  empty list every time: no tare, no calibration, no force. A client that names no channel
  now gets the one of the `gain` option. Unchanged: on the Core One's shared chip the load
  cell (configured on A) still gets A only, also while the filament sensor has the chip on
  B, and the filament sensor and the stall detection name their channel as before. New
  `hx71x_channel_test.py`: B alone on both chips, A alone, and the shared chip interleaved
  and one channel at a time. — 2026-12-12
- **The checker model counts only cells with something in them (tools).** With `--stl`
  `make_multicolor_3mf.py --checker` took every cell of the grid around a model for one that is
  printed, and named tools that had only empty ones. It works out how much of the model is in
  each cell now: every tool gets one with something to print, or the script says that it can
  not be done. New `checker_model_test.py`. (Issue 79.) — 2026-12-15
- **The Klipper container has SciPy; the checker model uses every tool or says that it can
  not.** `coreone/docker/Dockerfile` installs SciPy next to NumPy, and its build makes a
  filter of the load cell probe once: a configuration with `drift_filter_cutoff_frequency`,
  which the INDX guide asks for, stopped the container's klippy with "DigitalFilter require the
  SciPy module". `make_multicolor_3mf.py --checker` took the tool of a cell from the sum of its
  three indexes, which in 2 by 2 by 2 cells has four values: of eight tools four got a cell and
  nothing said so. It now looks for a layout in which every tool has a cell and no two cells
  that touch share one (the chess board wherever that does it: files made before come out the
  same), refuses if there is none, and prints the tools of each band along Z. — 2026-12-12
- **INDX: a long answer of the extension board leaves room for the load cell (MCU; a reflash of
  the xBuddy brings it, nothing needs it).** A piece of such an answer could go into the
  transmit buffer of a serial console right before samples of the load cell, which then had no
  room and were dropped. `src/indx_head.c` sends the pieces only while nothing is asked of the
  head, one between two requests at most. The emulator found it, and nobody knew: the job in CI
  passed whatever the tests said (no `pipefail`). Both are put right. (Issues 75 and 80.)
  ⚠ EMULATOR ONLY. — 2026-12-15
- **The telemetry test runs on macOS; the inherited documentation workflow is off (tests and
  CI only).** Two findings of a review of the repository. (1) `telemetry_test.py` stopped at
  the first stop of its made up Klipper with "Socket is not connected" on macOS: the
  collector had closed its side already, and a `shutdown()` of such a connection is an error
  there (not on Linux). It also ended `run_tests.sh` before the tests after it. The made up
  Klipper's serving thread now owns its connection, and a stop tells it to end, wakes it
  wherever it waits and waits for it, so that nothing answers after a stop whichever side
  closed first. Run five times each with Python 3.10 and 3.13 on macOS and three times on
  Linux. (2) `klipper3d-deploy.yaml` builds and publishes upstream's documentation site: on
  this repository its nightly run failed (no Python 3.8 on the runner) and its push trigger
  names a branch that is not here. It now runs for `Klipper3d/klipper` only, as the other
  inherited workflows do. — 2026-12-12
- **Virtual SD: a `PAUSE` after `M25` and the idle timeout goes on hot, and a host is told
  of its cancel after an SD pause (host-side, NO reflash; ⚠ SIMULATED ONLY).** Two findings
  of a review. (1) After `M25` the idle timeout switches the nozzle off and notes its
  target in `M24`. A `PAUSE` in that pause (also the one of `M600`) took the nozzle as it was
  then: off. Mainsail's `RESUME` restored 0 °C after a second timeout and the file went on with
  the nozzle off, and `M600` heated to the `[filaments]` temperature or 215 °C instead of the
  print's. Now `_PAUSE_AT_BIN_FIRST` (`client.cfg`) takes the note for `RESUME`, when it is
  of this print and of the `M25` right before this pause, and marks its `idle_state`, so
  `RESUME` heats again. `M600` reads the note too before it falls back to `[filaments]`
  (`filament.cfg`). `_RESUME_AT_BIN` refuses to go on while the nozzle is set below
  `min_extrude_temp`, whatever `RESUME` restored (issue 258). (2) `pause_resume` kept
  `sd_paused` after an SD print was paused and then cancelled, or its pause cleared. A later
  `CANCEL_PRINT` of a host's print, as a critical chamber and `SOFT_ABORT` send it, then sent
  no `action:cancel`, and the host went on streaming. `CLEAR_PAUSE`, which `CANCEL_PRINT`
  runs, now resets it (`pause_resume.py`, issue 259). `sd_error_cancel_test.py` (new:
  `test_pause_after_m25_idle`, `test_resume_cold`, `test_host_cancel_after_sd_pause`, the
  last through `CANCEL_PRINT`, `chamber_protection` and `soft_cancel`). — 2026-12-21
- **Virtual SD: `M24` after `PAUSE`, a file that can not be read, and the bed after a cancel (host-side,
  no reflash).** `M24` went on with a print that `PAUSE` had paused, without the way back to where it was
  and also while the filament of an `M600` was in somebody's hands: it is refused now, `RESUME` is the way
  (`virtual_sdcard.py`, `pause_resume.py`; after `M25` and `M23` it is as before). A print whose file can
  not be read to its end stops with an error and runs `on_error_gcode`: it was only paused, with its
  heaters on and no word. And the bed goes down after `CANCEL_PRINT` has ended, by how far it is from the
  nozzle on the machine: after a `G92 Z` that move could fail, and the print went on with cold heaters
  (`cancel.cfg`). Found by a review; `sd_error_cancel_test.py`, `run_macro_cancel_test.py`. — 2026-12-16
- **Virtual SD: a print that `M25` paused, in a filament change and over the idle timeout
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** `M25` stops the worker of the virtual SD card
  directly, and `pause_resume` did not know of it. (1) A `PAUSE` in such a print, as the
  `M600` of `filament.cfg` runs, was taken for one of a host's print: `M24` then ran the rest
  of the file while the nozzle was in the waste bin, and the `RESUME` at the end of the
  change told a host and left the file stopped. Such a `PAUSE` now belongs to the paused file
  (`pause_resume.py`, `virtual_sdcard.py`): `M24` is refused while it is asked for or
  active, and `RESUME` brings the head back and goes on with the file, once. `M25` then
  `M24`, and the pause of a print that a host streams, are as before (issue 221). (2) The
  idle timeout only looked at `pause_resume.is_paused` and turned the bed and the motors off
  in such a pause. It now keeps them for every paused print and switches only the nozzle
  off; after `M25` it notes the nozzle's target, and `M24` (a macro of `idle_timeout.cfg`
  now, around klippy's, which is `M24.1`) heats the nozzle to it again and waits before the
  print goes on, in that pause of that print only. A printer without a paused print still
  turns its heaters and motors off (issue 240). Found by a review; `sd_error_cancel_test.py`
  (new: `M600` after `M25`, `PAUSE` after `M25`, a host's pause, the idle timeout after
  `PAUSE`, after `M25` and with no paused print, with the real macros run by the stand-in
  of `calibration_buttons_test.py`, which now also runs `[idle_timeout]` and gives a
  macro its own variables). — 2026-12-21
- **Virtual SD: `CANCEL_PRINT` clears a print that stopped with an error (host-side, no
  reflash).** A finding of a review of the repository. After an SD print stops with a command
  error, loading another file is refused with "Use SDCARD_RESET_FILE (or CANCEL_PRINT)
  first" - but the `CANCEL_PRINT` of `[pause_resume]` did nothing for such a job (it is
  neither running nor paused by `PAUSE`), so the state stayed `error` and `M23` and
  `SDCARD_PRINT_FILE` stayed refused. Now `CANCEL_PRINT` unloads a failed job as
  `SDCARD_RESET_FILE` does (also one whose file is closed already, and also after an earlier
  pause and cancel), and cancels a job that `M25` paused, the other case in which the
  message was not true. A paused job is still not overwritten by a load, a file that is
  selected and not started stays selected, and a host that streams a print still gets its
  `action:cancel`. New `sd_error_cancel_test.py`, with the real `[virtual_sdcard]`,
  `[pause_resume]` and `[print_stats]` code: error, cancel, next print. — 2026-12-12
- **Firmware build scripts: the H503 builds from the tree alone, and a git worktree is a
  checkout (tooling, no reflash).** Two findings of a review of the repository. (1)
  `h5/build-h5.sh` stopped unless a separate clone of ST's `cmsis_device_h5` was present,
  copied that unpinned clone over the tracked headers in `lib/stm32h5/include`, tried four
  patches that are not in the repository, and overwrote `src/stm32/stm32h5.c` with a second
  copy from `coreone/h5/` - so the image depended on the workstation, and an edit of the
  file that the build really uses was lost at the next build. All of that is gone: the
  script builds what is committed and writes nothing into the source tree but `.config`.
  The second copy (identical to the first) is removed; `src/stm32/stm32h5.c` is the one
  source. The Prusa puppy bootloader is still needed for the combined autoboot image only
  (`build-autoboot.sh`). (2) `build.sh` and `h5/build-h5.sh` asked for a `.git` directory,
  which a linked worktree does not have (its `.git` is a file): they now ask git whether
  `KLIPPER_DIR` is the root of a checkout. Built in a container from a normal checkout and
  from a linked worktree: H503 no-boot and puppy, F427 no-boot and Katapult; no tracked
  file changed; a subdirectory and a directory without git are refused. — 2026-12-12
- **INDX: a print that a host streams line by line counts for the chamber, the soft abort, the
  heater self-test and `INDX_CLEAN_TOOLS` (host-side, NO reflash; ⚠ SIMULATED ONLY).** A host
  that streams its print, as OctoPrint does, leaves `print_stats` at `standby`, and five places
  looked at `print_stats` alone (#223, #239, #236, #235). The tool changer has a public
  `print_or_pause()` now (a print of a file or of a host, running or paused; g-code that arrived
  since its last look at the stream counts at once), and those places ask it where there is a
  tool changer - without one they are as before. (1) `[chamber_protection]`: a critical chamber
  cancels such a print too, with `CANCEL_PRINT` (`[pause_resume]` sends `action:cancel` and ends
  a pause), or with `action:cancel` alone where there is no such command - once, and again only
  for a print that the host starts after that one; the heaters still go off at once, without
  waiting for g-code, and a print of a file is cancelled as before. (2) `[soft_cancel]`: whether
  an abort is one of such a print is noted when it is asked for, before the wait that it ends
  unwinds; its cleanup is then `CANCEL_PRINT` once, as for a file, and a macro without a print
  still gets `TURN_OFF_HEATERS` alone. (3) `INDX_HEATER_SELFTEST` and `INDX_CLEAN_TOOLS` are
  refused in a print and in a pause of one (of a file, also one that is paused, or of a host)
  before they change anything: the test turned the bed of a paused print off, the cleaning
  parked its tool cold. A host's print is what the tool changer's last look at the stream saw,
  not the line of the command itself: typed in the terminal of a host after a `G28`, it is no
  print (so also for `M141`, `M147` and `M148` below). (4) `M147`, `M148` (`[chamber_filtration]`) and `M141`
  (`[chamber_cooling]`) given in a print of a host are that print's and end with it; a print of
  a file that follows one of a host at once is another print; given without a print they are
  still for the next one. A pause that the printer does not know of (one of the host alone)
  is not seen. Tests: `chamber_protection_test.py` (`test_host_print`, with the real check of
  the tool changer and the `CANCEL_PRINT` of `[pause_resume]`), `abort_wait_test.py`
  (`test_soft_abort_host`), `heater_selftest_test.py` (`test_refused_in_print`),
  `tool_commands_test.py` (`test_clean_tools_in_print`), `chamber_filtration_test.py`
  (`test_host`). — 2026-12-21
- **INDX: the printer model as an option, and the numbers of the Core One that were in the code and
  the macros as options (host-side, NO reflash; nothing changes on a Core One).** The first step
  towards a Core One L with INDX, which has the same boards, head and docks but other numbers. New
  section `[indx_model]` (`klippy/extras/indx_model.py`, in `machine.cfg`, loaded by
  `[indx_gcode]` where it is not): `model: coreone` (`coreone_l` is known and refused: not
  supported yet), and the places that the macros moved the head to as numbers of their own: the
  middle of the bed, where a pause and a cancelled print park, the area of `SCREEN_MOVE` and its
  test for the waste bin. The macros of `calibration.cfg`, `cancel.cfg`, `cold_pull.cfg`,
  `filament.cfg` and `screen.cfg` take them from `printer.indx_model`. `M862.3 P` and `M862.2 P`
  (Prusa's model name and code, `printer_model_data.hpp`) were ignored; a file for another printer
  now gets a warning and runs, as on Prusa's firmware by default, and `Q` says which printer this
  is. `[indx_toolchanger]`: the rule that the last dock is beside the bin and that the head steps
  40 mm to the left of it before a home are `home_clearance_docks` and `home_clearance`.
  `[chamber_cooling]`: the gain and the chamber maximum of the correction under a hot bed are
  `correction_gain` and `correction_chamber_max` (Prusa's `chamber.cpp`: 6 and 60 on a Core One,
  8 and 65 on the L). The defaults are the numbers that were there. New `indx_model_test.py`.
  — 2026-12-20
- **The installer: an update that is cut off, the services of Filament DB in an update, a damaged
  NFC tag, and two smaller cases (Raspberry Pi only, NO reflash).** From a review before the first
  release. (1) A checkout that was cut off (a full card, Ctrl-C, a closed SSH window, no power) left
  a mix of two versions: git ends without an error when it can not write a file, so Klipper was
  started with it, and every later run stopped with "changed by hand". `install.sh` now notes the
  checkout in `.git` (`coreone-checkout`) before it begins, and looks at the files after it. Cut off,
  it puts the files of before back and starts Klipper; when that fails too, Klipper stays off and it
  says what to type. A run that finds the note finishes that checkout first, but only when no other
  file was changed. A file of the owner's where the new version has one stops the update before
  anything is written. `dockside-web.sh` does the same for `~/dockside`, also for its first clone,
  and `check-install.sh` names an update that was cut off. (2) An update left the container and the
  bridge of Filament DB, and the NFC reader's code in it, at the version of before. New
  `filament-db.sh stale` (what is older than this Klipper) and `update` (renews that alone; the
  connection string and the switch stay, and the container starts again only when its version
  changed and it is switched on). `install.sh` runs it with sudo when something is older; a failure
  there does not end the update, and `check-install.sh` names it. (3) `nfc-reader.sh install` took
  packages that were removed, and not purged, for installed. (4) A tag whose main region is said to
  be outside its data (also a negative number, or no number) was read at a wrong place or ended in
  an error of Python: it is "not an OpenPrintTag" now. (5) `filament-db.sh install` refuses a system
  whose Podman can not make a service of the container's file (it looks for Podman's generator),
  before it sets anything up. Tests in `install_update_test.sh`, `install_dockside_test.sh`,
  `check_install_test.sh`, `filament_db_test.sh`, `nfc_reader_install_test.sh` and
  `nfc_reader_test.py`. — 2026-12-25
- **Old prompts and the cleanup after a cancel wait for a host's print too (macros, NO
  reflash; ⚠ SIMULATED ONLY).** A print that a host streams line by line leaves
  `print_stats` at `standby`, also while it is paused, and the guards of the macros only asked
  `print_stats`: a question that was still on a screen could home (`_CAL_HOME_FIND`), save
  and restart (`_CAL_SKIP`, `_SETUP_RESTART`) or pick another tool (`LOAD_FILAMENT`) under
  such a print (#224). The guard of the calibration (`_CAL_FREE`, which every answer that
  moves or saves passes, and what `_CAL_STOP` and `_CAL_WATCHED` leave alone in a print), of
  the self-test and the setup (`_ST_FREE`, `_SETUP_RESTART`, the offer after a start), of a
  load (`LOAD_FILAMENT`, Continue, Feed again, Yes, and Abort, which leaves the heaters alone)
  and of a cold pull (`COLD_PULL`, each step, Abort) now also take
  `printer.indx_toolchanger.print_active` (a print of a file or a host that runs or is paused)
  for a print; without `[indx_toolchanger]` they are as before. The cleanup a second after a
  cancel (`cancel.cfg`: the bed down, the vent closed and the head parked) looks at the moment it
  runs, in the new `_AFTER_CANCEL_CLEANUP`: when another print (also a host's) runs or is
  paused, or a load, a filament change, a cold pull, a calibration, a dock measured by hand or
  a self-test waits, nothing moves and the console says why, and that the vent stays open
  (#238). `calibration_buttons_test.py` presses every button also while a host prints and while
  it has paused, `test_home_in_a_host_print` and `test_leave_out` press them again after it;
  `setup_macros_test.py` covers the restart, the setup's buttons and the offer; new
  `maintenance_buttons_test.py`: a load, its abort and a cold pull in a host's print and after
  it, and the cleanup after a cancel behind a load (with and without a vent), behind a host's
  print, a print of a file, a cold pull, a filament change and a calibration, and after an
  ordinary cancel. — 2026-12-21
- **A print of a host is a run of its moves, and the host may say what its print does
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** The tool changer took any g-code that reached
  the pseudo-terminal while the printer was busy for a print of a host: the `M105` polls of an
  idle OctoPrint, one of them waiting for the mutex behind a console macro, and a command typed in
  OctoPrint's terminal. A console `G28` then dropped the chamber settings for the next print, a
  critical chamber or `SOFT_ABORT` cancelled a console command, and the next load of `LOAD_ALL`
  was refused (#257). `GCodeIO` of `klippy/gcode.py` now counts the moves (`G0` to `G3`) that
  arrive (`moves_read`), and a print of a host is a run of at least 20 of them while the printer
  stays busy; other lines and `is_processing_data` count for nothing. A host may also say what its
  print does with the new `HOST_PRINT STATE=start|pause|resume|end`, for OctoPrint's GCODE scripts
  (`coreone/docs/INDX.md` has them). A print of a host now stays one until it is over: the host
  says so, or the printer is idle with the X and Y motors off, or (for one that said nothing) idle
  with no heater on and not paused by Klipper. So a pause made in OctoPrint alone keeps the
  print's chamber target and filtration override, and the print is not counted again after
  Resume (#261). A pause of Klipper with no print (`PAUSE` at idle, or one left of a host's print
  that was cancelled in the host) is no print for chamber cooling, filtration and `M600`, and the
  refusals of the tool changer, the heater self-test, `INDX_CLEAN_TOOLS` and the macros add "a
  pause with no print: CANCEL_PRINT or CLEAR_PAUSE ends it" (#262; new `pause_without_print`,
  `pause_hint` and `host_print` in `printer.indx_toolchanger`). `_AFTER_CANCEL` notes which print
  it cancelled (`print_stats.job_count` plus `host_prints`, and `pause_count`) and ends a host's
  print (`HOST_PRINT STATE=end`); the cleanup a second after takes only a different print for
  another print (#260). `[indx_nozzles]` drops what `M862.1` asked when a print of a host ends,
  and when one that its host announced begins, and a file reset while a host prints keeps that
  print's own (#265; the event `indx_toolchanger:host_print`). Tests: `print_after_host_test.py`
  (an idle host's polls, also behind the mutex, a typed command, `HOST_PRINT`, a pause in
  OctoPrint, a pause with no print), `chamber_filtration_test.py` (the same with the real tool
  changer, chamber cooling and filtration), `chamber_protection_test.py`, `abort_wait_test.py`
  (polls beside a console command), `maintenance_buttons_test.py` (the cleanup after the cancel
  of a host's print and of a file beside a polling host, a new print within the second, the
  refusals in a pause with no print), `nozzles_test.py` (two host prints in a row),
  `print_change_test.py` (`M600` in a pause with no print) and `tool_commands_test.py`. The
  fakes of the other tests count moves now; `run_filament_sensor_test.py` and
  `run_toolchanger_test.py` stream shorter moves, many to a check, and end the host's print
  with `HOST_PRINT STATE=end`. — 2026-12-21
- **INDX: out of the waste bin before a bed mesh, no second home after a pick, and three more
  of homing and the tool offsets (host-side, shipped configuration and macros, NO reflash;
  ⚠ UNIT TESTS ONLY, not run in the simulated machine or on a printer).** Five findings of a
  review of homing, probing and calibration:
  - `BED_MESH_CALIBRATE` (also `G29 P1`, and Calibrate in a web interface) that was started with
    the nozzle where `G12` or `INDX_CLEAN_NOZZLE` leaves it went to its first point in one
    straight line, through the wall between the waste bin and the bed; `SHAPER_CALIBRATE` and
    `TEST_RESONANCES` did the same on their way to the middle of the bed (#547). The check of
    the commands (`klippy/extras/indx_gate.py`, new `ACROSS_THE_BED`) now takes the nozzle out
    by the cleaner's way first, as a tool change does, once such a command is let in: also as a
    step of a macro, and under the name that a macro has given it. A command that is refused
    moves nothing. `BELT_TUNE` and `CALIBRATE_PHASE_COGGING` are in that list too, and
    `COREXY_HOME COARSE=0` does the same in `corexy_home_refine.py` before it goes to its
    corner: from the place of a purge that line was through the wall as well. Left as they
    are: what stays where the nozzle is or goes where it is told (`PROBE`, `PROBE_ACCURACY`,
    `PROBE_CALIBRATE`, `NOZZLE_CLEAN_GATE`, and `LOAD_CELL_TOUCH`, which feels the bin from
    inside), a home, and the tool offset commands, which knew the bin already.
  - With a dock that was calibrated 0.6 mm or more in front of where it is expected (3 mm are
    allowed), the `G28 Z` after the first pick of every print homed X and Y a second time, from
    in front of that dock, and `SCREEN_MOVE` refused to move the head after a pick: both went
    by a fixed line at Y-1 (#550). `printer.indx_toolchanger` has `out_of_docks` now (X and Y
    homed and the head in front of the docks as they were calibrated; where none is, where
    they are expected), and the homing script of `coreone/config/machine.cfg` and `SCREEN_MOVE`
    of `coreone/macros/screen.cfg` ask that. The line is the front of the dock with the
    smallest Y, for the whole row. `is_out_of_docks` of `indx_toolchanger.py`, which a spool
    join asks after a tool change that failed, went by the dock nearest in X: another one than
    the head has left after the step aside from the last dock, or after a jog along the row,
    and no two docks are calibrated at just the same Y. A `printer.cfg` with a homing script
    of its own keeps the fixed line until that script is changed.
  - `G28` with an empty head picks tool 0 for the home of Z. When that pick took a second try,
    the home between the two was Klipper's plain `G28 X Y`, which a `G28` is while the script
    of `[homing_override]` runs: each axis once, with no safe start and nothing measured
    (#551). `indx_toolchanger.py` asks for `COREXY_HOME` there now, where the configuration has
    `[corexy_home_refine]`, as the same pick got it outside of a home.
  - `INDX_TOOL_OFFSET_CALIBRATE TOOLS=3,4` after the nozzle of tool 3 was changed left tool 3
    with the Z of its old nozzle, set tool 4 against that, and counted both as measured: off
    against the other tools by what the two nozzles differ in length, with no warning left
    (#564). A tool whose nozzle was changed since may not be the one that the others are
    measured against now (`indx_tool_offset.py`, with the new `is_changed` of
    `indx_nozzles.py`): the first tool of such a list, by its Z, and a `REFERENCE`, by all of
    its offsets, which only `STALE=1` looked at. Such a calibration is refused before anything
    moves, and says to use `STALE=1` or a `REFERENCE` that is up to date. It runs as before
    when every tool with a calibrated dock is in the list, when no other tool is up to date,
    and after a restart without `SAVE_CONFIG`, which changes no nozzle: a start macro can't
    save what its `TOOLS=` line measures, and that line is taken at every print. (So a new
    nozzle that was measured with `STALE=1` and not saved is not known as one any more after
    a restart, and such a list is taken then as well.)
  - `coreone/docs/INDX.md` had `position_min: -2` and `horizontal_move_z: 2` in its listings
    where the shipped configuration has -5 and 5, and a console line `Tool 0 once more:` that
    reads `Tool 0 measured again:` (#579).

  Tests: new `cleaner_exit_test.py` (the real cleaner, command check, bed mesh and resonance
  tester against the walls of the simulated bin), `homing_override_test.py` (`test_after_pick`,
  `test_pick_twice`), `head_in_dock_test.py` (`test_out_of_docks`), `nozzles_test.py`
  (`test_base_not_up_to_date`), `command_gate_test.py`. — 2026-12-30
- **INDX stock extension board: its fans and leds can be changed while Klipper runs (host-side,
  no reflash).** `[stock_extension]` wrote the outputs of the board once, at the start, and
  offered nothing that another section could use: a fan of the chamber ran at one speed for a
  whole session or not at all. The three fans, the white led and the four channels of the RGBW
  strip are pwm pins now (`stock_extension:fan1` … `fan3`, `white_led`, `led_red`,
  `led_green`, `led_blue`, `led_white`), for `[fan_generic]`, `[temperature_fan]`, `[led]` and
  `[output_pin]`. A change is held back until its print time and then written as the board's
  whole settings file (the board takes no part of it), through the request that the
  micro-controller passes on between two requests to the head - 35 bytes, which is exactly
  what the firmware takes - or directly where no head is polled. No write during a homing or
  probing move; a board that does not answer is told again every second, also when the
  outputs are back at what it took last (it may have taken the write whose answer was lost).
  A change may come from another thread than the reactor's (a `[temperature_fan]` on a sensor
  of the micro-controller) and is handed over accordingly. An output that a
  section uses as a pin and that the options of `[stock_extension]` also set is a config
  error. The status has `fan_speed`, `white_led`, `rgbw_led` and `outputs_pending`, and
  `STOCK_EXTENSION_STATUS` a line for them. Requests of klippy itself to the board (no head
  polled) are one at a time now. Limits, in `coreone/docs/INDX.md`: no `shutdown_value` (after
  a shutdown the board keeps what it had), no tachometer pin, some ten milliseconds late.
  `run_stock_extension_test.py` has `test_output_pins` (fans, leds, a fan that follows the
  thermistor of the board, a board that refuses, a restart, no head, an output set twice). On
  the first printer the same day: `fan2` runs two fans (8600 rpm), `fan3` a third (3370 rpm),
  `fan1` nothing; the white led lights the chamber and the RGBW strip shows the colours it is
  set to (red, green, blue and their mixes; its white channel lights nothing there); no
  request to the head was lost. That is
  what the sources of the board's firmware say: the two cooling fans of the chamber share a
  pwm signal that the board sets from `fan1` and then from `fan2`, and `fan3` is the
  filtration fan. — 2026-12-13
- **INDX head: a busy main thread no longer shuts the printer down while the nozzle heats, the end
  of a probe session is wrapped once, and the documents say when the lockout after a thermal fault
  holds (host-side, NO reflash; ⚠ SIMULATED ONLY; issues #548, #559, #560).** While the nozzle had a
  target, a blocking call of 3 to 4 seconds in Klipper's main thread (a state file written with
  `os.fsync()` to a busy SD card) ended in `Missed scheduling of next INDX head update` and the
  print was lost: the keepalive that makes the micro-controller report came only from a timer of the
  main thread and is good for one second, and without reports the target of the heater was not
  refreshed. `klippy/extras/indx_head.py` now renews a keepalive that is due with each status report
  as well (`_renew_keepalive`), in the thread that receives the reports and refreshes the target;
  the end of the reports at a `RESTART` and that renewal share the lock of the head, so that nothing
  is renewed after it. Reports and refresh go on for as long as the Klipper process lives. A main
  thread that stays away for 5 s (`MAX_MAINTHREAD_TIME`) has the target taken from the head without
  a shutdown, and given back when it returns, as `heaters.py` does for a heater on a pin.
  `IndxHeaterControl` counts those 5 s by the host's own estimate of the present time as well as by
  the time of the report: that time follows the 32-bit clock of the micro-controller from the
  answers to clock queries, which the main thread asks for, and with the 168 MHz of the xBuddy it
  alone would have given the target back to the nozzle 12.8 s into a stall that still went on. A
  Klipper that has stopped as a whole still ends in the shutdown of the micro-controller.
  `run_sim_test.py`: `test_main_stall` (4.5 s with a target, and a longer stall until the heater is
  off; the main thread is kept by a `SAVE_VARIABLE` whose file is a named pipe, for which `sim.cfg`
  has `[save_variables]`). The new `main_stall_test.py` runs klippy's `ClockSync` at 168 MHz in a
  time of its own: no target from 5 s to the end of a minute without the main thread, and the target
  again once that thread is back. `LoadCellPrinterProbe.start_probe_session` of
  `klippy/extras/load_cell_probe.py` put a new wrapper around the end of the one session object of
  `probe.py` at every start: the end of session N ran through N wrappers and resumed a shared sensor
  N times, and about the 950th home of Z, mesh or probe of one run of Klipper (a print makes two)
  ended in a `RecursionError`, which is a shutdown. The end is wrapped once now, when Klipper
  starts. `probe_rest_test.py`: `test_sessions` (1200 sessions of a probe that is built as Klipper
  builds it, a command error in a session, a session that cannot start). `coreone/docs/INDX.md`
  promised that after a thermal fault of the head the heater stays locked out until
  `INDX_HEAD_CLEAR_FAULTS`. The lockout is what the head still reports when Klipper starts, and a
  head without power has forgotten its faults: the head hangs on the extension board, the
  `FIRMWARE_RESTART` after the shutdown takes its power, and afterward nothing is latched and the
  nozzle heats again, with `latched faults: power_reset` in the log. That stays as it is, and
  nothing is kept on the host; INDX.md now says so in the table of what is ported, under "Safety",
  under "Head power" and at the command, and that such a head reports a `power_reset` after a
  `FIRMWARE_RESTART`, not a `watchdog_reset`. `run_stock_extension_test.py`: `test_thermal_fault`,
  which reads the log of that start with `read_log()` (moved from `run_tool_offset_test.py` to
  `run_sim_test.py`: klippy starts a new log at midnight). No board needs a reflash. — 2026-12-30
- **Macros: the park of a pause and of a cold pull, and the way of load and unload to the docks,
  are places of the machine also after a SET_GCODE_OFFSET (macros, NO reflash; ⚠ SIMULATED ONLY;
  issues #226, #232).** `_MACHINE_PLACES` of `filament.cfg` undid a G92 but kept the offset of
  `SET_GCODE_OFFSET`, and the park of a pause (`_PAUSE_AT_BIN_FIRST` and Mainsail's park at
  X125 Y190) went to where that offset put it: after `SET_GCODE_OFFSET X=135 Y=-60`, X260 Y130,
  through the wall of the waste bin. X and Y are now those of the machine whatever a G92 or a
  `SET_GCODE_OFFSET` made of them (Z keeps the offset of `SET_GCODE_OFFSET`, as before), for
  everything that uses `_MACHINE_BEGIN` / `_MACHINE_END` (the cold pull's park, the step back of
  the filament macros, the park after a cancel) and for the pause; `RESUME` goes back to where the
  print was and gives it its G92, its offset and its mode back. And the way of the nozzle from
  the waste bin to the line in front of the docks, `G1 Y2` after `G12 S91` in `_FILAMENT_LEAVE`
  (unload, the end of a load, a purge, a change) and in `_COLD_PULL_DOCK`, was made in the names
  of the caller: after `G92 Y120` Y2 was the machine's Y-18, past the front of the docks between
  their lanes. It goes to the machine's Y2 now, with the caller's state kept and brought back.
  `run_macro_cancel_test.py`: `test_pause_offset`; `run_macro_filament_test.py`:
  `test_cold_pull_renamed` (also with a `SET_GCODE_OFFSET`, alone and after a G92),
  `test_filament_renamed` (unload and load after `G92 Y120`, `SET_GCODE_OFFSET Y=-20` and both,
  the way down the cleaner's lane to Y2 checked on the simulated machine); `machine_sim.py` keeps
  the path of the head for a test that asks. — 2026-12-21
- **Filament: a cold pull and a cancel with the mesh of a print loaded, a load that meets filament in
  the nozzle, an autoload offer that was lost, and PCTG taken for PC (macros and `filaments.py`,
  host-side, NO reflash; ⚠ SIMULATED ONLY; issues #549, #561, #562, #563).** Four faults that the
  adversarial review of 2026-12-30 found. **The last step of a cold pull** (`_COLD_PULL_DOCK`) stopped
  with "Must home axis first" and left the tool in the head when its prompt had waited until the idle
  timeout and the bed mesh of a print was still loaded: it homes X and Y only, and its `G1 Y2` from
  the cleaner's exit to the line in front of the docks has a move of Z in it with a mesh. It calls
  `_FILAMENT_NO_MESH` after its home now, as `_FILAMENT_LEAVE` does before the same move. The cleanup
  after a cancel (`_CLOSE_VENT_AFTER_CANCEL` of `cancel.cfg`) failed in the same way, at its `G1` to
  the back once the vent was closed, for a print that is canceled before it has homed Z (its start
  homes X and Y, moves the vent and picks its tool first) while the mesh of the print before it is
  loaded, and the head stayed in front of the docks: the same call. The other moves of g-code in the
  macros were traced. They run with Z homed, or clear the mesh already, and the extruder moves of the
  steps of a cold pull have no move of Z in them. **A load that met filament in the nozzle** pushed it
  15 mm with the motor alone before it heated: the load that the printer tells to start again after
  the idle timeout at "Did filament come out?", `LOAD_FILAMENT` or `LOAD_ALL TOOLS=` of a tool that
  has filament, and a load after one that had fed and was aborted, which records the tool as empty.
  `_LOAD_FILAMENT_RUN` feeds such a tool as **Feed again** does (heat, 40 mm at the speed of the
  purge, the purge): a tool that has filament in `[filaments]`, which is also what a load that fed has
  noted there, or whose filament `[indx_auto_retract]` knows to be pulled back by some length. For
  that, the Abort of a load that fed keeps that length (it clears the record of the material as
  before), and `LOAD_FILAMENT` forgets it when it feeds and not before its first prompt. A tool that
  was unloaded is an empty one, with the cold push of before. `CHANGE_ALL` unloads a tool of its list
  that has nothing recorded if its sensor sees filament, as `CHANGE_FILAMENT` does. **An autoload
  offer** that was not answered when a load of another tool, a change, a cold pull, the calibration or
  a print began was on no screen afterward - the other prompt had taken its place, and was ended -
  but still counted as asked: no other tool was offered, and the idle warning of a full waste bin
  stayed away, until that tool was loaded or its filament pulled out. `_AUTOLOAD_LOOK` notes that it
  found a print, or another macro waiting at a prompt, while an offer was open (new variable of
  `AUTOLOAD`: `behind`) and asks again, with the same buttons, at the first look that finds the
  printer free; a spool that was scanned meanwhile is shown instead, as before. A printer that only
  moves or heats (a jog, a home, a heater that is set) is not noted: that puts up no prompt, and the
  offer's list of spools, a scanned spool's page or the result of a self-test stays on the screens.
  The offer comes back once the other one waits for no step, also while its last message is still
  up ("Cold pull complete", or "Calibration stopped" with its Save), which it replaces. **A material
  whose name only begins like a preset** (PCTG, PPS, PPA, PAHT) had the parameters of that preset:
  `_normalise` of `klippy/extras/filaments.py` matched the presets by plain prefix, and only the
  aliases as variants. A print with PCTG closed the chamber vent as for PC, a `[filaments PCTG]`
  section with nozzle and bed kept the chamber temperature, filtration, heat break and probe
  temperature of PC, and a file that was sliced for PCTG passed `FILAMENT_CHECK` with PC in the tool.
  A preset is the base of a name only if no letter follows it (`PETG-CF`, `PLA+`, `PA6-CF`), as for a
  load. ⚠ A name with a blank after its preset, or with nothing between the two, is another material
  now as well: `PC Blend` is noted as `PCBLEND`, and that and `PETGCF` had the parameters of PC and
  of PETG before. Write `PC-BLEND` and `PETG-CF`, and run `SET_FILAMENT TOOL=<n> TYPE=<material>` once
  for a tool that has such a name saved: until then the printer has no temperatures for it, and a
  print of a file that was sliced for PC stops at its start with "FILAMENT MISMATCH". Tests that
  failed before: `maintenance_buttons_test.py` (`test_cold_pull_docks_with_a_mesh`,
  `test_moves_with_a_mesh`, `test_load_meets_filament`, `test_offer_comes_back`) and
  `filament_spool_test.py` (`test_names_that_begin_like_a_preset`);
  `test_offer_stays_away_after_a_move` holds what an offer may not replace. For the simulated
  machine, with real Klipper: `run_macro_filament_test.py` (`test_cold_pull_idle`) and
  `run_macro_cancel_test.py` (`test_cancel_before_z`). `coreone/docs/INDX.md` and `FILAMENTS.md` say
  what changed for an owner. — 2026-12-30
- **The machine in two files: what Prusa's printers with INDX share, and the numbers of a Core One
  (configuration only, NO reflash; nothing changes on a Core One).** The second step towards a Core
  One L with INDX. New `coreone/config/machine-common.cfg`: the pins of the xBuddy, the extension
  board, the head, the tools, the chamber, the screen. `machine.cfg`, which every `printer.cfg`
  includes, is the Core One's now: it includes `machine-common.cfg` and adds to its sections the
  numbers of a Core One (speed limits, the 0.9 degree motors on X and Y and their currents and stall
  values, the travel of X, Y and Z, Z's lead, the script of `[homing_override]`, the measure of
  precise homing, the resonance point, the mesh, the title of the screen, `[indx_model]`) and the bed
  heater on the xBuddy, which a Core One L does not have. A `printer.cfg` stays as it is. klippy in
  batch mode with the firmware's data dictionary reads the same sections and options as before
  and sends the board the same commands; only the order in which it creates the bed heater, and with
  it the checksum of the board's configuration and when two of its queries start, changed.
  `printer_config_test.py` knows the new file. — 2026-12-20
- **INDX: the self-test and the setup ask the extension board, a heater test that was refused is not shown
  as passed, and a pressure advance calibration looks at its temperature before it moves (host-side, and a
  comment in `selftest.cfg`; NO reflash; ⚠ SIMULATED ONLY).** Three faults that the review of 2026-12-30
  found, each with the other places that had the same cause:
  - The boards check of `INDX_SELFTEST` judged the tool offset sensor by the `state` that
    `[stock_tool_offset_sensor]` had kept from its last read of the board, which may be the one at the start
    of Klipper. A sensor that the board no longer listed as ready passed, and one whose first read got no
    answer failed every self-test until `STOCK_TOOL_OFFSET_SENSOR_STATUS`, a measurement or a restart, and
    the setup had no Continue button then (#565). The check asks the board now, as that command does. So does
    everything else in the self-test and the setup that hangs on the extension board, whose section says
    `ready` from the start of Klipper on and keeps what the board told last, also when the board no longer
    answers: the board itself ("the extension board can't be read", with the reason), the temperature of the
    chamber, the speeds of the chamber fans and the filter fan, and the search for the filter fan of
    `INDX_SETUP_DETECT`. A chamber fan or the filter fan whose speed the board doesn't tell, because it
    doesn't answer or because one answer was lost, fails `fans` ("the speed of the chamber fans can't be
    read from the extension board"), as a chamber without a reading fails `temperatures`: left unjudged, a
    fan that is stuck would pass. A fan without a tachometer is named and not judged, as before. The search
    took the speed from before the fan ran for "not found" when the board said nothing; it says `unknown`
    now. The filament sensors are left as they are: their section tells by itself when the board has not
    answered for five seconds. `klippy/extras/indx_selftest.py`, `indx_setup.py`.
  - `SELFTEST_PRINTER` sets the timer that shows the heaters' result before it sends `INDX_HEATER_SELFTEST`,
    as that command ends with an error when a heater fails. A test that was refused once it had begun - the
    head is locked out after a thermal fault - had kept no result, and a second later the prompt read
    "Heaters: no problems found", with the bed's result of an earlier test as if it were this one's
    (#566). Such a test is kept as `skipped` now, the nozzle with the reason and the bed with
    "the test didn't start", and the prompt says `NOT TESTED`. From there on the bed is marked
    "the test didn't finish" together with the nozzle, before the head is put into its test mode: a head
    that doesn't take the mode left the bed's earlier result in place. And `TOOL` is read with `NOZZLE` and
    `BED`, before the test begins: a `TOOL` that is no tool is refused there, and changes nothing that is
    kept. No other prompt of the macros shows a kept result after a command that may have refused: the
    watch of the calibration is set before its step as well, and shows "That didn't work".
    `klippy/extras/indx_heater_selftest.py`.
  - `INDX_PA_CALIBRATE TEMP=295 FEEDRATE=5` (and `M574 T295 F5 I`) took the nozzle into the cleaner and
    shook the blob off before the heater refused the temperature, and left the nozzle in the waste bin,
    where a jog from a console begins behind the bin's wall; a temperature below `min_extrude_temp` ended
    the same way at the first extrusion (#567). `TEMP`, and the `T` of `M574 I`, must be from
    `min_extrude_temp` to what the nozzle may be set to, and are looked at before anything moves, as the
    `TEMP` of `INDX_CLEAN_TOOLS` is. (The `T` of a print's `M574` is the temperature that the print heats to
    itself, and is taken as before.) And the calibration now takes the nozzle out of the cleaner after an
    error in there as well, by the cleaner's exit, unless Klipper is shut down: the new
    `leave_after_error()` of `indx_nozzle_cleaner.py`. So do `INDX_CLEAN_TOOLS`, which is not available in
    a print or its pause, and `INDX_AUTO_RETRACT` where it went over the bin itself: a head that takes no
    heat, for one, left each of them in the cleaner. The error that is told is the one that led there.
    `INDX_CLEAN_NOZZLE FOR_PROBING=1` is as it was, and with it `G427` and the tool offset calibration: it
    is the last step of a filament change before the first layer as well, and by a nozzle that is still in
    the bin `RESUME` knows that this step didn't finish, and is held ("Run M600 and answer its question
    again. Or run G12 S91 ..."). `G12`, `G750` and the macros leave the nozzle where they stop, as before;
    `G12 S91` is their way out.
    `klippy/extras/indx_pressure_advance.py`, `indx_nozzle_cleaner.py`, `indx_auto_retract.py`.

  `coreone/docs/INDX.md` says all of it. Tests: `selftest_test.py` (`test_asked_now`), `setup_parts_test.py`
  (`test_board_silent`), `heater_selftest_test.py` (`test_refused_before_a_test`), `selftest_macros_test.py`
  (`test_heaters_refused`), `prompt_fit_test.py`, `pa_refused_test.py` (`test_temperature`,
  `test_leaves_cleaner`), `tool_commands_test.py` (`test_clean_tools_error`),
  `auto_retract_heat_test.py` (`test_error_over_the_bin`), and `sd_error_cancel_test.py`
  (`test_resume_after_a_failed_cleaning`: the hold of `RESUME` after a cleaning that fails in the last step
  of a filament change, which had no test). — 2026-12-30
- **INDX: no home out of the last dock after a tool change that was cut short there, and three more
  of the motion review (host-side, `machine.cfg`, macros, NO reflash).** Behind the last dock stands
  the front wall of the waste bin, and a home goes back first. A stop in the middle of a pick or a
  park of that tool (an emergency stop, the power, an error) left the head in there with a nozzle,
  and the next `G28` drove it into the wall: the step to the side that a home begins with
  (`safe_start`) can not leave a dock. The tool changer now notes the dock with the write that a
  pick and a park begin with (`head_in_dock` in its state file), and the write at their end takes
  the note away: a tool change writes to the card as often as before, four times. After a stop in
  between, nothing homes, changes a tool or starts a print until the head was pushed to the middle of
  the bed and `INDX_DOCK_ASIDE` was sent, as after a dock calibration that was given up; the text no
  longer says "where it was pushed by hand". `INDX_PARK_NOZZLE` into the last dock writes once more,
  before it goes in. An error that klippy survives holds the home only if the head is still in the
  dock. No move is new. The script of `[homing_override]` made up a Z of 3 mm after it had picked
  tool 0, also for a Z that was homed: a home that was stopped before its `G28 Z` left that Z for
  homed, and it is not homed now. A home, precise homing, the check that a dock is free and the push
  into a dock that is calibrated ran at the velocity limit of the printer: after
  `SET_VELOCITY_LIMIT VELOCITY=30` the motors reported no stall (`coolstep_threshold`). They lift the
  limit and put it back, also after an error, as was done for the acceleration. `SCREEN_PICK` (the
  touchscreen's "Pick up T5 from its dock") was taken in the pause of a print whose nozzle was lost
  also while its filament change waits for somebody whose hand may be at the tool, where
  `INDX_PICK_TOOL` is refused: it is refused too, and `M600` picks the tool up again and goes on with
  the change (it refused an empty head, and the print could only be canceled). Tests:
  `head_in_dock_test.py` (a stop after each move of a change), `homing_override_test.py`,
  `command_gate_test.py`, `print_change_test.py`; `run_toolchanger_test.py` for the note over a
  restart. ⚠ SIMULATED ONLY. — 2026-12-25
- **The printer's screen: a press that only lights it, lines that are left as they were, and three
  more finds of a review (host-side and `menu_indx.cfg`, NO reflash; ⚠ SIMULATED ONLY).**
  - With `backlight_timeout`, the press of the knob that lit a dark screen was also passed to the
    menu, which ran the line that had been left selected: `Home All`, or the calibration of a dock,
    with nobody able to read it (#552). The key hook of the chip (`ili9488_display.py`) now keeps
    every key that finds the screen dimmed, as the touch driver does. The prompts had a check of
    their own for this (`woken` in `ili9488_prompt.py`); it is gone, so that the menu and the prompts
    go by one rule.
  - A line of `Tools > Tool filaments` that was opened and pressed again as it was sent
    `SET_FILAMENT` with the same material, and the tool forgot its spool: no color and vendor on the
    screens any more, and the bridge of Filament DB stopped charging the spool (#553). Klipper's menu
    runs the g-code of an input at the second press whether the knob was turned or not, and that
    press is the only way out of the line. The lines of `Tool filaments` and `Tool temps` and the
    two for the target of the nozzle in the head now send nothing when the value is the one that the
    tool has. `Park in dock` and `Feed` are commands with a number and still run with the one they
    show. `Offset Z` is sent as before: it goes out as the knob is turned, and the offset that is
    set says nothing while an earlier step still waits behind a move of the print.
  - `Tune > Offset Z` that was left dialed over the end of a print read the old value in the next
    print, and one step of the knob applied all of it at once: 0.205 mm for a value of 0.200 (#568).
    `Speed` and `Flow` did the same. The menu (`display/menu.py`) now looks at the print job before
    each key and each drawing, and ends an edit when the job has changed: a print that begins, is
    paused, goes on (`RESUME` sets the three back as well) or ends. The line shows what is set
    again. It also reads the printer again then: a press within half a second of such a change began
    a new edit with what the last drawing had shown, and that went out without a turn of the knob.
  - The status screen read `Ready` while a host streamed a print or had paused it, or `Finished`,
    `Canceled` or `Error` after a file before it (#580). Its header says `Printing` or `Paused` for
    such a print now (`ili9488_ui.py`).
  - `INDX.md` said that the screen shows why the printer shut down, and that `Setup > Restart FW`
    is there then (#569). Neither is so: a board that is shut down draws nothing and reads no knob,
    as in stock Klipper, and the screen keeps its last picture. The document says that now; the
    firmware is unchanged.

  Tests: `stock_menu_test.py` (`test_dark_screen`, `test_edit_over_prints`,
  `test_press_before_drawing`), `screen_ui_test.py`
  (`test_menu_unchanged`, `test_host_print`, `test_prompt_safety`). — 2026-12-30
- **INDX: a self-test that passed broken parts, and an extension board that was not asked again
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** Finds of a review. `INDX_SELFTEST` passed a
  load cell whose reading never changed at all, as "steady within 0 g": it fails now. No floor for
  the noise is made up, only a reading that is the same to the last digit counts. `boards` looked
  at the requests to the head that got no answer, and not at the damaged answers and the refusals:
  60000 damaged ones of 190000 passed. The three count together now, under the same limit (five,
  or one in a thousand reports), and the message says how many there are of each. All of them are
  counted from the start of klippy: the micro-controller counts on through a `RESTART`, while the
  reports begin again there. `fans` asked for
  full power once, and `[chamber_filtration]` sets the filter's fan back every second for ten
  minutes after a print that needs it: a good fan failed, at the 40 % of its section. Full power
  is asked for again at each look, four times a second; what the fan did before is still restored.
  And `[stock_extension]` and `[indx_filament_sensors]` counted the homing moves that began and
  ended. One that failed at its start (a motor driver that can't be written) has no end, so the
  count stayed up: the filament sensors were not read any more, and the fans and lights of the
  board kept what they had, until klippy was restarted. It is a flag now, which a new homing move,
  the end of one and a command that failed set right; `homing.py` is unchanged. Tests:
  `selftest_test.py`, and `homing_override_test.py` for the homing moves. — 2026-12-25
- **The chamber: a thermistor that is unplugged, the temperature under a hot bed, a vent without its tool
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** Finds of a review.
  - The extension board says 0 for a chamber thermistor that is unplugged or broken (read from its
    firmware, not measured on a printer). `[chamber_protection]` and `[chamber_cooling]` took that for
    "no reading yet", or after good readings for a chamber of 0 °C: no fans at full power at 60 °C, no
    stop at 65 °C, no fan for `M141`, and `M191` waited its 30 minutes, all without a word (#554). A 0
    is no reading now (`stock_extension.py`), and a sensor without a reading goes by the rule that there
    was for a board that doesn't answer, also when it has read nothing since Klipper started: the fans
    at full power after a minute, the heaters off and the print stopped after five, with "The chamber
    sensor has given no reading for 61 seconds (is its thermistor plugged in?)". Klipper keeps running.
    `M191` ends when the chamber counts as critical; `CHAMBER_COOLING_STATUS` and
    `STOCK_EXTENSION_STATUS` say that there is no temperature. So a printer without its chamber
    thermistor heats nothing after five minutes, where Prusa's firmware stops with a MINTEMP error.
  - `[chamber_protection]` compared what the thermistor reads. Prusa's firmware (since 6.6.0) and
    `[chamber_cooling]` go by the temperature that is corrected for the bed, so under a bed of 110 °C the
    fans went to full power and the print was stopped 3 °C later than there (#570). It goes by the
    temperature of `[chamber_cooling]` now, with the options of that section, and its status and its
    messages name what the thermistor reads beside it. `INDX.md` still said that the correction was not
    ported.
  - `[indx_chamber_vent]` without a `tool:` line on a printer with fewer than four `tools` was taken at
    the start, and each `M870` or `CHAMBER_VENT`, so each start of a print, ended with "Internal error" and
    a shutdown: its default, tool 3, was not held against the number of tools (#578). It is an error at
    the start now, which names the tool and the last one that the printer has.

  `chamber_protection.py`, `chamber_cooling.py`, `stock_extension.py`, `indx_chamber_vent.py`. Tests:
  `chamber_protection_test.py` (`test_no_thermistor`, `test_hot_bed`), `tool_commands_test.py`
  (`test_vent_tool_count`), `run_stock_extension_test.py`. — 2026-12-30
- **A nozzle that is not full yet is no tool that feeds nothing (`indx_stuck_filament.py`, NO reflash).**
  In a print of 2026-12-26 tool 7 was reported as not feeding, and the print was paused, although its
  filament came out. It had waited for a day, and the pull went up slowly in its first purge: by 0.8 kg
  in the 2 mm that the check looked at (1 kg is the least), and by 4.4 kg later in the same purge. Now
  each 2 mm of a purge are looked at, one with enough of a pull will do, and a tool is reported only when
  its purge is over. A tool that does feed nothing is reported about half a second later than before in
  the purge of a tool change, still before it prints. Tried on the recordings of three prints with 149
  purges: the 8 that fed nothing are found as before, and none of the others is taken for one. A purge
  that is short (13 mm at a tool change, 4 mm of them new filament) still has little time to show a pull.
  Tests: `stuck_filament_test.py` `test_fills`. ⚠ NOT TRIED ON THE PRINTER. — 2026-12-26
- **A layer pause that a print didn't reach, and a tool change without a ramp (`indx_gcode.py`,
  `indx_toolchanger.py`, NO reflash; ⚠ SIMULATED ONLY).**
  Two finds of a review. Mainsail's "pause at next layer" and "pause at layer" (`SET_PAUSE_NEXT_LAYER`,
  `SET_PAUSE_AT_LAYER`) stayed set when a print ended normally without reaching them: set in its last
  layer, or for a layer that the file doesn't have. They paused the next print instead, "at next layer" at
  its first line, before it homed or heated, so a print that was started remotely or with `PRINT_AFTER`
  didn't happen (#557). Mainsail clears the two only when they pause a print and in its `CANCEL_PRINT`.
  `[indx_gcode]` now clears them when the print is over, of a file or of a host and however it ends, where
  it sets speed, flow and the Z offset back, and the console says so. It doesn't when the next print is
  loaded: a pause that is set before a print starts is for that print. A limit, with no rule in the code:
  one that is set in the first seconds after a print (at most 5), before the printer has seen that the
  print is over, is cleared with that print. `INDX.md` says so. Nothing is done on a printer without
  Mainsail's macros, and no file has to be sliced again.
  `G27 W3`, the way to the dock in the tool change of a print, refused `A0` ("A must be above 0.0"). That
  is PrusaSlicer's default for "Ramping slope angle" (Prusa's INDX profiles have 1), and the error of a
  line of the file: such a print was canceled at its first tool change (#558). `A` is now 0 to 90 degrees,
  and 0 is no ramp as 90 is, as in Prusa's firmware and in the slicer: Z is raised first, then X and Y
  move. `INDX.md` has the range.
  Tests: `new_print_test.py` `test_layer_pause` (the real print job and Mainsail's own macros),
  `run_macro_cancel_test.py` `test_layer_pause` (two prints in the simulated machine),
  `tool_commands_test.py` `test_g27_slope`. — 2026-12-30
- **A tool change is no stuck filament (`indx_stuck_filament.py`, `indx_toolchanger.py`, NO reflash).**
  The motor of the extruder turns the lock of the tools, and that pulls the filament of the tool
  tight. In a print of 2026-12-26 tool 3 was noted that way with 13.4 kg, more than the limit of 12 kg:
  the printer had picked it to open the chamber vent, and put it away again. That print went on, because
  another tool was in the head by then. With `[indx_chamber_vent]` a print could have been paused for no
  reason, if the vent was moved with a tool in the head whose own filament was that tight, or by a start
  macro that picks tool 3 as well. The tool changer now says when a change begins and when it is over
  (event `indx_toolchanger:change`), and the check leaves out what is measured in between, by its time.
  The highest pull of a tool (`M591`, `highest_pull`) no longer has the pull of a tool change in it, so it
  can be lower than before. A filament that is stuck right after a change is found as ever. Tests:
  `stuck_filament_test.py` `test_tool_change`; `head_in_dock_test.py` `test_change_event`.
  ⚠ SIMULATED ONLY. — 2026-12-26
- **The installer and its check: five faults that a review found (Raspberry Pi only, NO reflash).**
  (1) `install.sh --prusa-bbf` took the firmware file of the tool offset sensor out of any INDX
  `.bbf`, put it in the place of the one that was there and switched the sensor on, without the
  check that `INDX_SETUP_SENSOR_FIRMWARE` makes. Shown the digest of another file than the sensor
  has, the board sets the sensor to "flash", and X and Y can't be measured. The installer now puts
  the `.bbf` with the configuration files. When there is no file of the sensor yet,
  `SETUP_PRINTER` finds it there and takes the sensor's file out of it, only when the head and the
  board run that firmware. A file that is there stays: the installer says so, and that
  `INDX_SETUP_SENSOR_FIRMWARE`, typed in Mainsail's console, replaces it after the same check. The
  installer takes nothing out of the `.bbf` itself, replaces no file of the sensor and doesn't
  switch the sensor on (#571). (2)
  `install.sh --check` ended with "Everything that was looked at is right" when the printer's
  firmware was of another release than Klipper, unless `refs/tags` of `~/klipper` had both tags,
  which it has only of versions that were installed there. Two releases with two names are a
  PROBLEM now, whether their tags are known or not, and a tag is also looked up among those that
  the installer fetched (`refs/coreone/tags`) (#572). (3) On a card made from the image nothing
  had noted which version the display shows. When the display's step of the first update failed
  (a wrong password for sudo), the next run took the new checkout for that version, ran no
  installer and restarted nothing. `install.sh` now notes the version before the checkout moves.
  A restart of the display that fails is no longer noted as done either: the next run tries it
  again (#573). (4) The check advised `install.sh` without a version, which puts the newest
  release in the place of the Klipper that is there, and for a Klipper from main a `--version`
  that the installer refuses. Each advice now names the version: the tag of the release, or
  `main` with the remark that this moves Klipper to today's main and needs a new firmware. For
  the lines of the web server it names `sudo dockside-web.sh`, which leaves Klipper alone, and
  for another Klipper in `~/klipper` the two commands of the install guide (#574). (5) An update
  moved `main` of `~/dockside` to the pinned version also when the owner had committed a change
  there: the commit was on no branch after it, and nothing was said. `dockside-web.sh` now stops
  as `install.sh` does for `~/klipper`, with the same words ("commits ... that are nowhere
  else") (#575). `coreone/config/README.md`, the comment in `tool_offset_sensor.cfg` and the
  example in `INSTALL_SSH.md` are corrected with it. Tests in `install_update_test.sh`,
  `check_install_test.sh` and `install_dockside_test.sh`. Run on macOS with stand-ins for GNU
  sed and mktemp; **not run on a Raspberry Pi.** — 2026-12-30
- **INDX: a heat break fan that doesn't turn pauses the print (host-side and macros, NO reflash;
  ⚠ SIMULATED ONLY).** The head runs the fan of its heat break by itself, reports when it doesn't
  turn, and goes on heating; nothing in the port looked at that report outside the two self-tests.
  Without that fan the filament goes soft above the nozzle and clogs it. New
  `[indx_heatbreak_fan]` (`klippy/extras/indx_heatbreak_fan.py`), on in `machine-common.cfg`,
  `enable: False` switches it off. When the nozzle is hot or heated and the reports of 10 seconds
  in a row have the fan switched on, not fine and below 2000 rpm, a message says so. A print, of a
  file or of a host, is paused then with `_HEATBREAK_FAN_STALLED` of `filament.cfg`, which turns
  the nozzle off after the pause noted its temperature (`RESUME` heats it again), and the printer
  beeps three times. Without a print the nozzle goes off, each time that it is heated; in a pause
  that somebody else made there is the message only, and the print is paused when it goes on. Prusa's firmware does the same at
  its first bad report, also turns the nozzle off in a pause, and pauses again at each resume until
  the fan turns: here a print is paused once for each stall, and a resume with a fan that still
  doesn't turn goes on with a message. No alarm while the head starts or its reports are old, with
  a cold nozzle, or in the self-tests. Tests: `stuck_filament_test.py` (the module, with the real
  print job of the tool changer), `sd_error_cancel_test.py` (the macro, with Mainsail's `PAUSE`
  and `RESUME`), `run_macro_cancel_test.py` `test_heatbreak_fan` (a simulated head whose fan has
  stopped). How the real head reports such a fan is read from its firmware's sources, and has not
  been seen on a printer. — 2026-12-25
- **Filament DB and telemetry: a spool that ran out is charged, a job number that comes again is another
  print, and a database that doesn't answer holds nothing up (host-side, macros and tooling, NO reflash;
  ⚠ NOT TRIED ON THE PRINTER; issues #555, #556, #576, #577).**
  - A spool that ran out in a print was left out of the print's record in Filament DB, with "its spool
    changed during the print": with a backup tool ("If T0 runs out", `M864`), and after a runout whose
    `M600` was canceled at its prompt. `[filaments]` counted a change (`filaments.slots[<n>].changes`)
    when the filament left the sensor. It now counts one when filament comes back to a sensor that it
    had left during a print or a load (pulled out and pushed in by hand), and none when it leaves. So a
    spool that ran out is charged for what its tool fed, and a tool whose filament was changed during
    the print is left out as before. `_PRINT_CHECK CHANGES=<n>` of a screen sees such a swap once the
    filament is back; while it is out, `SENSOR=` says so. `klippy/extras/filaments.py` (`_poll`).
    `M600` now notes the tool as out before it rams the old filament and pulls it back, not after
    (`_PRINT_CHANGE_UNLOAD` in `coreone/macros/filament.cfg`): that pull can bring the end of a spool
    that ran out back to its sensor, which would have counted as a swap by hand, and a print canceled at
    the prompt would still not have been charged. So from the ram on, and no longer only from the
    prompt on, a restart of Klipper finds the tool empty, and so does the end of the print if the unload
    stopped there with an error (`M600` again goes on with the change). Until now the tool was still
    recorded as loaded then, with its filament up to 55 mm back.
  - A print whose job number Moonraker had given to an earlier print was not recorded, and the status
    went on saying "waits for Filament DB". Moonraker counts on from the newest job of its history, so a
    number comes again after that job, or all of them, were deleted in Mainsail. The bridge now tells a
    print by its job number together with the time of its start: among the prints that are recorded,
    for a record that waits (the next print's replaced it), and in the mark that its record starts
    with in Filament DB (`... (Moonraker job 00002A, started 2025-12-19T12:00:00+00:00)`), by which a
    record whose answer was lost is looked up. The end of a print is matched with its start by the
    number alone, as before. What an older bridge kept is still read: a record that waits is looked up
    as it was sent, with the job alone, and the numbers that were kept as recorded stand for no print
    that comes now. `coreone/host/filament_db_bridge.py`.
  - Telemetry: with `--influx` and a server that takes the connection and doesn't answer (asleep, busy,
    behind a firewall that drops packets), each sample waited out the 5 seconds of its write, so 4 of 5
    samples were never taken, for `--udp` and `--stdout` as well. Each output is now written to by a
    thread of its own (`OutputThread` in `coreone/telemetry/klipper_telemetry.py`). The samples that it
    has not got yet, the last 600, go to it in one write when it is free. A name in `--udp` or
    `--prusa-metrics` that is slow to look up held the samples up the same way, and no longer does.
    `--once` still ends only when its sample is written.
  - Telemetry: `klipper-telemetry.service` and the README kept the user name and password of the
    database, or its token, in `~/printer_data/config/telemetry.env`. Moonraker lists that file on
    Mainsail's Machine page and gives it to every device that it trusts, by default the whole home
    network. They name `/etc/klipper-telemetry.env` now, a file of root with mode 600. **If you set the
    unit up before:** move the file, change `EnvironmentFile` in your copy of the unit, and change the
    password or the token. `coreone/telemetry/README.md` has the commands.

  Tests: `filament_spool_test.py` (`test_changes`, `test_removal_is_judged_later`),
  `print_change_test.py` (`test_charged`, `test_record`), `filament_db_bridge_test.py`
  (`test_a_job_number_used_again`, `test_a_job_number_used_again_while_its_record_waits`,
  `test_a_record_that_an_older_bridge_sent`), `telemetry_test.py` (`test_no_answer`,
  `test_unit_file`). — 2026-12-30
- **INDX: a macro's `CLEAR_PAUSE` keeps the pause of a print that is still there.** Typed, it was
  refused already. As a step of a macro it ended the pause: in a filament change `PAUSE` and `M600`
  then parked the head where a hand may be, and `M24` continued a paused file from where the pause had
  parked the head. The pause now stays until the print is gone (a cancel, `SDCARD_RESET_FILE`, the end
  that a host sends) and then ends by itself. The macro goes on, and `RESUME` still works. Without an
  INDX nothing changes. Tests: `sd_error_cancel_test.py` `test_clear_pause`. — 2026-12-26
- **INDX: three timers and buttons that got in the way of a question.** After a canceled print the bed
  stays where it is while the head is still in the dock that was calibrated by hand. The result of the
  heater test goes to the console if a question came meanwhile, and does not take its place. And the
  **Close** of the messages about stuck filament, a tool that feeds nothing and the fan of the heat
  break carries the number of its message, so that it closes no later question. All of these were
  found by `waiting_states_test.py`, whose list of open problems is empty now. Simulated only.
  — 2026-12-26
- **INDX: a host's pause of a print that Klipper has not seen.** `HOST_PRINT STATE=pause` or `resume`
  stopped Klipper with an internal error when a `PAUSE` at idle was still held and X and Y were not
  homed: the print that it noted was over again before the command was done. It is now the print of
  that pause. And `STATE=pause` for such a print is refused while a question waits (a filament load,
  a cold pull, the guided calibration, a dock calibrated by hand): it began a print there, so that
  `PAUSE` and `M600` parked the head where a hand may be, and the buttons of the question were
  refused. The host is told to stay paused (`action:paused`). A pause of a print that is known is
  taken as before. Found by `waiting_states_test.py`; also in `sd_error_cancel_test.py`
  `test_host_print_seen_in_its_pause` and `test_hands_on_sd_start`. Simulated only. — 2026-12-26
- **INDX: every command in every waiting state (tests only).** New `waiting_states_test.py`. The
  mistakes that reviews kept finding were commands that nobody had tried in one of the states in
  which the printer waits for somebody. This test finds the states by itself, by pressing every
  button of every prompt and by printing files that pause, change filament or stop in the waste
  bin, and tries each command of the modules, macros, buttons and timers in all of them, and again
  after what may happen meanwhile (a pause that is cleared, a print that its host ends, an idle
  timeout, a purge by hand; two of these with a print): 1000 states, 300,000 tries, about 20
  seconds. The verdict does not come from the table of `indx_gate.py`, but from what the hardware
  is sent: nothing moves or feeds where a hand may be, no straight way through the wall of the
  waste bin, a refused command has done nothing, nothing goes back to a print that is over, and
  nothing else moves the head of a print. A new command, question or macro is tried without being
  added anywhere; one that the test does not know how to judge makes it fail until it is told. With
  the code of the last rounds of review it finds all 16 issues of this kind that it was checked
  against (#349 to #443). What it found that is still open is listed in `KNOWN`, and an entry there
  that is no longer needed makes it fail. — 2026-12-26
- **INDX: M600 in a print that a host sends, and old buttons of its prompts (macros, NO reflash;
  ⚠ SIMULATED ONLY).** `M600` of `filament.cfg` took only `print_stats` for a print, which stays at
  `standby` while a host sends its g-code line by line: a color change of the slicer failed there,
  and a runout (`runout_gcode: M600` of the stock configuration) only paused the print, without
  the guided change; `M600` again in that pause failed too (#225). It takes
  `printer.indx_toolchanger.print_active` as well now (a print of the virtual SD card or of a
  host, running or paused), so the change starts and `M600` at the same pause shows its prompt
  again. A printer that prints nothing still refuses it. The buttons of the prompts (Continue,
  Purge more, Resume print) carry the pause of their change (`_PRINT_CHANGE_LOAD PAUSE=<n>` …), and
  `_PRINT_CHANGE_CHECK` refuses one of another change before it moves, heats or feeds anything: a
  screen that still showed the prompt of an earlier change could resume a later one, of another
  tool, once that one waited at the same step (#227). The checks of the step, the tool, the axes
  and the waste bin stay. New `print_change_test.py` (the real runout handler of
  `indx_filament_sensors.py` with the stock script and a host that sends, `M600` again at the
  pause, a printer that prints nothing, a print of the virtual SD card, old buttons of an earlier
  change at the same step of a later one); `run_macro_filament_test.py`,
  `run_macro_cancel_test.py` and `run_macro_autoload_test.py` press the buttons as the prompts
  have them. — 2026-12-21
- **INDX: filament in the simulated machine (tests only).** `machine_sim.py` has filament in a
  nozzle: it flows only from a hot one, what comes out is in the waste bin, on the print or
  spilled, a hot nozzle oozes unless the filament is pulled back, a blob stays on the nozzle
  that the brush takes off while it is soft, and a blob that has set is what the bed is probed
  with. New `coreone/test/indx/run_filament_test.py` (`run_tests.sh --sim`): purge, wipe, ooze,
  a spill, and Z homed with a dirty nozzle and with one that was cleaned for probing. No change
  to the port came out of it. — 2026-12-10

- **Filament DB: nothing is sent once the record of prints is off, and a print history that can
  not be read rules nothing out (host-side, NO reflash; issues #229, #230).**
  `coreone/host/filament_db_bridge.py`: the loop that sends the prints that wait checked
  `record` at its top only; a `record` switched off while it waited for Moonraker to keep a try,
  or for the print history, still sent that print. It looks again after each wait and right
  before the POST: the print waits, its try kept, and goes once when `record` is on again (it is
  looked up in the print history first). `_already_there` took an answer of the print history
  that is no list of records (`{}`, `null`, `{"error": ...}`, `[null]`, a dict with two lists)
  as an empty history and sent a print that Filament DB may have taken already a second time:
  such an answer is now read as no answer, and the print waits for the next look.
  `coreone/test/filament_db_bridge_test.py`: `test_record_off_while_its_try_is_kept`,
  `test_record_off_while_the_history_is_read`, `test_history_of_another_shape`. — 2026-12-21

- **Filament DB: a print that may be recorded is not dropped as "not recorded" after a week
  (host-side, NO reflash; issue #264).** `coreone/host/filament_db_bridge.py` dropped every print
  that waited for more than a week with "Filament DB did not answer for a week: not recorded",
  also one whose try had gone out (`attempts` above 0) and whose answer was lost: Filament DB may
  hold it, and its grams entered again by hand would be taken off twice. Such a print now ends
  as "unsure" ("... and it may have this print already: look at the weights of its spools"), as
  one does whose print history does not tell; only a print that never went out says "not
  recorded". `coreone/test/filament_db_bridge_test.py`: `test_a_week_after_a_try`. — 2026-12-21

- **Filament DB: a print started while recording was turned off is not counted, and only a real
  print history rules a print out (host-side, NO reflash; issues #281, #282).**
  `coreone/host/filament_db_bridge.py`: turning recording off while the bridge read Klipper at the
  start of a print cleared that print only until Klipper answered, and the late answer started
  counting it again; with recording turned back on before the print ended, its whole usage was
  sent. Each turn of the recording switch now counts up, and a start whose reading began before
  a turn is dropped, also after an off and on during the same reading. `_already_there` took the
  only list in any object as the print history and any object as a record, so `{"errors":[]}`,
  `[{"error":"busy"}]`, `[{}]`, `{"results":[],"error":"busy"}` or `{"data":[],"total":0}` read as
  "not recorded" and a print whose answer was lost went a second time. Only a bare list of
  records, each with a string `_id` and `startedAt` and a `usage` list, as Filament DB answers,
  is read now; anything else leaves the print waiting for the next look.
  `coreone/test/filament_db_bridge_test.py`: `test_record_off_while_a_start_is_read`, and more
  bodies in `test_history_of_another_shape`. — 2026-12-22

- **INDX: a paused print goes on with its own tool, or with an empty head if it had none (host-side
  and `client.cfg`, NO reflash).** Any tool may be picked in a pause (`INDX_PICK_TOOL`, the touchscreen
  after a lost nozzle), and `RESUME` went on with whatever was in the head: the rest of the print came
  out of another nozzle, in another filament and with another tool's retraction. `[pause_resume]` notes
  the tool at the pause now (`paused_tool` in its status; after a nozzle that the print has lost, that
  one), and `RESUME` is refused before it heats, moves or feeds anything while another one is in the
  head: "The print was paused with tool 5, and tool 2 is in the head. Pick tool 5 (INDX_PICK_TOOL
  TOOL=5), then resume." With no tool in the head it said to heat the nozzle, which an empty head
  refuses; it says which tool to pick now. Nothing is picked by itself. Right as well is the tool that a
  spool join, the mapping of its g-code tool, or a `T<n>` or `P0` of the print itself has given the
  print since the pause. And a print that was paused with an empty head, between its `P0` and the next
  `T<n>` or before its first tool, could not be resumed at all: Mainsail's `RESUME` waits for a hot
  nozzle, and `_RESUME_AT_BIN` refused a cold one. klippy's `RESUME` runs the new `_RESUME_EMPTY_HEAD`
  of `client.cfg` first, which lets it go on, and nothing is heated or fed. `M24` after `M25` and
  `HOST_PRINT STATE=resume` do not look at the tool. A macro of your own that parks the tool in a pause
  has to pick it again before `RESUME`, not in it. Tests: `sd_error_cancel_test.py` (a file, a pause
  after `M25` and the print of a host, with Mainsail's macros), `tool_mapping_test.py`;
  `run_toolchanger_test.py` and `run_macro_cancel_test.py` in the simulator. ⚠ SIMULATED ONLY.
  — 2026-12-25
- **Filament DB: a spool that is changed in a print is not charged for the new one (host-side and
  configuration, no reflash; issue #197).** `M600` (also a runout's) forgets the spool of the tool
  when the new filament goes in (`SET_FILAMENT_SPOOL TOOL=<n>`, the material stays), so the record
  of the print leaves that tool out, as `INSTALL.md` says, and the screen asks for the new spool.
  `[filaments]` counts per tool how often its spool was set or forgotten and its filament left the
  sensor (`changes` of `slots`, also in a print, where nothing is forgotten), and the bridge leaves
  out a tool whose count moved between the start and the end of the print: a spool changed and put
  back is not charged with what the other one fed. `filament_spool_test.py`: `test_changes`;
  `filament_db_bridge_test.py`: `test_spool_changed_and_back`; `run_macro_filament_test.py`:
  `test_m600`. — 2026-12-21

- **Host prints: a host's pause keeps its bed and motors at the idle timeout, and a run between
  two checks counts (host-side and macros, NO reflash; ⚠ SIMULATED ONLY).** Issue #277: in a pause
  that a host said (`HOST_PRINT STATE=pause`) neither `pause_resume` nor `print_stats` is paused,
  so after 10 minutes `idle_timeout.cfg` turned the heaters and the motors off, and the next check
  took the motors off for the end of the print: the part could come off the sheet, the position
  was lost, and the resume began a second print. The changer now reports `host_paused`, and the
  idle timeout keeps the bed and the motors in that pause and only switches the nozzle off, noting
  its target (`HOST_PRINT STATE=pause TEMP=<target>`); `HOST_PRINT STATE=resume` heats it to that
  again with `M109` before the host goes on. Issue #278: a host that sent all of its moves between
  two five-second checks was not seen, because the check found the printer Ready and dropped the
  run, so `PRINT_AFTER` could start during its pause or skip the clear-plate question. The changer
  now counts the moves since the last check when `idle_timeout` reports Ready. Idle polls and a
  single jog still don't count. `print_after_host_test.py`: `test_host_says` (through two idle
  timeouts, the resume and the end), `test_host_print_between_checks`. — 2026-12-22

- **Macros: a print that starts later sees a host's print that began or ended since the last
  check (host-side, NO reflash; ⚠ SIMULATED ONLY).** Issue #222: `PRINT_AFTER` started its file
  on a plate that a host's print could still be on: when the host began to stream its g-code to
  the pseudo-terminal after the last five-second check of `indx_toolchanger`, and when the host's
  print was over before the time came, since `print_stats` counts only prints of files.
  `printer.indx_toolchanger.print_active` now also looks at what came to the pseudo-terminal since
  that check, without taking it from the next one, and the new `host_prints` counts the prints of
  a host, each once. `PRINT_AFTER`, its time and "Clear, start" go by the prints of files and of a
  host together: after a host's print the delayed print asks whether the plate is clear, also
  when the answer was given before it. Commands sent to the API move the printer but stream
  nothing, and leave the delayed print alone. New `print_after_host_test.py` (the macros of
  `print_delay.cfg` with the real checks of the stream): `test_host_began_before_the_check`,
  `test_host_seen_by_the_check`, `test_host_print_over`, `test_answer_before_a_host_print`,
  `test_api_commands`, `test_counted_once`; `run_macro_autoload_test.py`: `test_stale_answers`
  counts both. — 2026-12-21

- **Chamber: the next print of the same source is a print of its own (host-side, NO
  reflash).** Issues #272 and #276: a host's print that ended and a new one that started
  between two one-second checks were taken for one. In a critical chamber the second one was
  not told to stop (`chamber_protection` kept only that a host had been sent `action:cancel`),
  and `M148` and `M141` of the first print stayed for the second (`chamber_filtration` and
  `chamber_cooling`; for cooling also with two files in a row). The three now tell prints
  apart by their number: `host_prints` of the tool changer for a host, `job_count` of
  `print_stats` for a file. Each print of a host is still told once, and an `M141` or `M148`
  given without a print is still for the next one. `chamber_protection_test.py`:
  `test_host_jobs`; `chamber_filtration_test.py`: `test_same_source`. — 2026-12-22

- **INDX: the filament sensors of the tools (MCU + host; ⚠ REFLASH of the xBuddy needed to read
  them during a print; SIMULATED AND EMULATED ONLY).** The eight sensors hang on the extension
  board, which reports them in a register of its status; the bus to that board is the one the
  micro-controller polls the head on. `src/indx_head.c` gets `indx_head_aux_request` /
  `indx_head_aux_response`: a Modbus request of the host to another device of the bus is sent
  between two requests to the head, and its answer (or that there was none) goes back to the
  host; it counts for nothing in the error handling of the head, and is dropped at a shutdown.
  `indx_head.py` offers that as `aux_request()` (and does without on a micro-controller whose
  firmware has no such command), `stock_extension.py` reads the status of the board through it
  (`STOCK_EXTENSION_STATUS` now reports the board as it is, and lists the sensors), and the new
  `klippy/extras/indx_filament_sensors.py` (`[indx_filament_sensors]`) makes a Klipper filament
  sensor of each (`filament_switch_sensor tool<n>`, for frontends and for `[filaments]`), learns
  their polarity (`INDX_FILAMENT_SENSOR_CALIBRATE`), and on a runout of the tool in the head
  during a print joins a spool or pauses. No request is made during a homing or probing move.
  With an older firmware on the xBuddy the sensors are read once, at the start of klippy. Tests:
  `run_filament_sensor_test.py` (`run_tests.sh --sim`, with `extension_sim.py` on the bus of the
  simulated machine) and `test_aux` in `run_emu_test.py` (`--emu`: the xBuddy firmware as built
  for the board, where the head waited at most 5.6ms for its turn, as it does for its own
  status). See "Filament sensors" in `coreone/docs/INDX.md`. — 2026-12-10

- **INDX: a spool join before the first layer, right after a pick, and one whose purge fails (host-side,
  NO reflash; ⚠ SIMULATED ONLY).** The new tool purged at the temperature that the print had just then. At
  the start of a print that is 120 °C: the purge was an error ("Extrude below minimum temp"), so a backup
  could never take over for a first tool that was empty. Right after a pick it is some 40 °C less than the
  filament prints at (175 °C for PLA). The new tool now purges at the temperature of its filament when the
  print is more than 15 °C below that, as `M600` does, and the print gets its own back. Before the first
  layer the nozzle is cleaned as for the probe. And a purge that failed left the nozzle in the waste bin,
  where the pause that follows took it for the place of the print: after `RESUME` the next line of the file
  could have led it through the wall of the bin. It now goes back over the print first, also when a nozzle
  wasn't parked or picked up: the pause kept the front of the dock, 2 mm too high, and the print went on
  from there. A `purge_gcode` that sets the temperature with `M104` no longer leaves the tool with that
  one as its stored target. The purge of a join
  is also looked at by `[indx_stuck_filament]`, where that is on. — 2026-12-26

- **INDX: a spool join holds the new tool against the nozzles of the file (host-side, NO
  reflash; ⚠ SIMULATED ONLY; issue #231).** `M862.1` checked the nozzles at the start of a file
  only, and a join (`do_join` of `indx_tool_mapping.py`) could then map a g-code tool to a tool
  with another diameter, a plain nozzle for a high flow file or a soft one for an abrasive
  filament, and print on with it. `indx_nozzles.py` now remembers what `M862.1 T<n>` asked of
  each g-code tool until the next file is loaded (`virtual_sdcard:reset_file`), and `do_join`
  holds the tool that would take over against it (`check_join`) before anything moves or a
  heater target changes, with the configured `check`: `error` declines the join and says why
  (the runout goes to `no_join_gcode`, or `INDX_SPOOL_JOIN` is an error and the runout pauses),
  `warn` goes on with a warning, `off` checks nothing. Each link of a chain is held against what
  the file asked of the g-code tool it takes over. `tool_mapping_test.py`: `test_join_nozzles`
  (with the fakes of `nozzles_test.py`: a 0.25 mm nozzle for a 0.40 mm file, high flow and
  hardened, `warn` and `off`, a compatible spare, a file that asked nothing or was replaced, an
  incompatible second link of a chain, a mapping that was there before). — 2026-12-21
- **INDX: a declined spool join no longer says that the new tool takes over (host-side, NO
  reflash; issue #283).** `check_join` in `klippy/extras/indx_nozzles.py` reported an outcome
  per check: with a nozzle that did not fit (`check: error`) and stale offsets
  (`stale_offsets: warn`) on the same tool, it declined the join and said "It can't take over
  for tool 0", then warned "It takes over for tool 0 anyway". It now decides first and reports
  after: an error still says the tool can't take over, and a warning on a declined join keeps
  its reason and its hint but says "takes over anyway" only when the join goes ahead.
  `tool_mapping_test.py`: a mismatch and stale offsets together in `test_join_stale_offsets`.
  — 2026-12-22
- **Filament DB: a print that starts with recording off is never charged, and a record whose
  answer was lost is looked up before its spools are (host-side, NO reflash).** Two faults of
  `coreone/host/filament_db_bridge.py`. The start of a print waits while Klipper is read for the
  print before it, and only then looked at the record switch: a print that began with recording
  off was counted, and its grams taken off its spool, if recording was switched on during that
  wait, and so was one with recording switched off and on again (issue #330). The switch is now
  looked at as the start comes, as the connected database is since #301, and a switch from then
  until Klipper was read leaves the print out. And a record that Filament DB had taken, but whose
  answer was lost, was dropped as "nothing" when its spool was retired before the bridge found it
  in the print history (issue #335); with two spools and one of them retired, only the other was
  reported. The print history is now asked first, with the record as it was sent: if it has the
  record, all of it is reported as recorded; if it does not tell, the record waits or ends as
  "unsure", as before; only if it is not there, or was never sent, are the retired spools left
  out. `filament_db_bridge_test.py`: `test_record_switched_while_a_start_waits`,
  `test_a_spool_retired_after_a_lost_answer`,
  `test_a_spool_retired_and_a_history_that_does_not_tell`,
  `test_a_spool_retired_and_nothing_taken`, `test_one_of_two_spools_retired_after_a_try`.
  — 2026-12-23
- **Filament DB: a print stays with the database that was connected when it started (host-side,
  NO reflash; issue #301).** `coreone/host/filament_db_bridge.py` looked up the connected
  database only after it had read Klipper at a print's start. Another connection string set
  during that reading made the print one of the new database, and its grams came off that one's
  spools. The database is now taken as the notification of the start comes, before anything is
  waited for; the record waits for that database, as after a change later in the print. A print
  that starts with no connection string is not recorded, and says so; it went to whichever
  database was connected by its end. Three smaller cases, all after a `filament-db.sh connect`
  that the bridge had not seen yet: a waiting print was worked out with the inventory of the
  database before (and dropped when its spool was not in it), so was one that ended just then,
  and a print history that did not tell ended a print as unsure although it was another
  database's. All three wait now. `filament_db_bridge_test.py`: the connection changed during
  the start reading, during the end reading, while a record waits and while its print history
  is read, and no connection at the start. — 2026-12-22
- **INDX: a spool join also holds the new tool against offsets of another nozzle (host-side,
  NO reflash; ⚠ SIMULATED ONLY; issue #263).** The check of #231 held the tool that takes over
  against the diameter, high flow and hardened nozzle that the file asked for, but not against
  the other half of `M862.1`: offsets that were measured with another nozzle than the tool has
  now. A runout joined to such a tool without a word, and the print went on with offsets of
  the old nozzle. `check_join` in `klippy/extras/indx_nozzles.py` now applies `stale_offsets`
  as well (`error`: declined before anything moves or heats, and says why; `warn`: goes on and
  says so; `off`: nothing), for a file that ran `M862.1` for that tool.
  `tool_mapping_test.py`: `test_join_stale_offsets`. — 2026-12-21

- **INDX: no home while a dock is calibrated by hand, no maintenance in a host's first moves, and
  a refused `HOST_PRINT` changes nothing (host-side, NO reflash).** While the head is pushed into
  a dock by hand, `G28` was refused, but `COREXY_HOME`, `COREXY_HOME_CALIBRATE` and
  `COREXY_HOME_MEASURE` turned the X and Y motors on and moved (issue #295). They now look first,
  as do the commands of `[precise_home]` and `[mscnt_home]`, which home with `G28.1`; the home of
  `INDX_DOCK_ACCEPT` itself is let through (`check_not_by_hand` of `indx_toolchanger.py`).
  `INDX_DOCK_CALIBRATE`, `INDX_CLEAN_TOOLS` and `INDX_HEATER_SELFTEST` took what the last
  five-second check knew of a host's print, so in the first seconds of one that its host had not
  announced they went on to park its tool (issue #299); they now count the moves up to then. (They
  did not because a `G28` typed in the host's terminal counted as a print, which it no longer does
  since only a run of 20 moves is one.) And `HOST_PRINT STATE=pause TEMP=nan` was refused, but had
  begun and marked a print by then, which blocked an idle printer (issue #305): the parameters are
  looked at first. `homing_override_test.py`: `test_calibrating_direct`; `print_job_test.py`:
  `test_dock_calibrate_between_checks`, `test_refused_host_print`; `tool_commands_test.py`,
  `heater_selftest_test.py`; the simulated dock calibration (`run_homing_test.py`). — 2026-12-22

- **INDX: an empty `runout_gcode` is none, and no dock calibration in a print (host-side, NO
  reflash; issues #209, #189).** `machine.cfg` sets `runout_gcode: M600`; a later section with an
  empty `runout_gcode:`, the way to take that away without editing the file, made a script that
  did nothing, and a runout let the print go on without filament, with neither the spool join nor
  the pause. Empty (or only blanks) is now no script (`load_runout_gcode` of
  `indx_filament_sensors.py`). And `INDX_DOCK_CALIBRATE` is refused while a print runs or is
  paused, of a file or of a host: it parks the tool and turns the X and Y motors off, and the
  knob menu still offered it in a pause, or from a list that was opened before the print began.
  "Save & restart" of that menu (`SAVE_CONFIG`, which restarts klippy) does nothing in a print or
  a pause either ("Save after print"), as the line is looked at when it is pressed.
  `runout_gcode_test.py`; `tool_commands_test.py`: `test_dock_calibrate_in_print`;
  `screen_ui_test.py`: `test_menu_docks`. — 2026-12-21
- **Homing and `SCREEN_HOME` move in machine X and Y after a `SET_GCODE_OFFSET` (host-side, NO
  reflash).** The homing override dropped a `G92` while its script ran but kept the X and Y of
  `SET_GCODE_OFFSET`, so the move to the probing point X10 Y10 went to X10 Y-20 (into the docks)
  after `SET_GCODE_OFFSET Y=-30`, and to X258 Y100 (the wall of the waste bin) after `X=248 Y=90`
  (issue #271). `suspend_names` of `gcode_move.py` now also sets the X and Y offset aside for the
  script, and `restore_names` gives it back; the Z offset applies to the moves of Z as before.
  The move of `SCREEN_HOME` to the middle of the bed after the home was in the caller's
  coordinates as well: `X=129 Y=-5` sent it to X254 Y100 (issue #284). `_SCREEN_ASIDE` now uses
  `_MACHINE_BEGIN` / `_MACHINE_END` (`_SCREEN_ASIDE_RUN`), with the Z50 clearance as before.
  `homing_override_test.py`: `test_names` (offsets of X and Y, also a home of Z alone after a
  pickup), `test_screen_home`; `run_macro_screen_test.py`: `test_home`. — 2026-12-22
- **One short beep when the printer asks something after it was busy (`indx_beeper.py`, NO
  reflash).** Somebody who looks away during a load, a filament change, a cold pull or a calibration
  did not hear that the printer waits for them. There is one rule for all prompts of macros, and no
  line in each macro: the beeper reads them as the printer's own screen does, and beeps when one
  came up while the printer worked for 3 to 4 seconds or longer (a command ran, or moves were
  left), once it is at rest. Pages that somebody clicks through, a prompt that is only shown again,
  and one of a print that stopped by itself, which has the three beeps, do not get it. In a print
  that goes on, a question beeps after 10 seconds. An unload and `INDX_DOCK_CALIBRATE` have no
  prompt and ask by themselves: new `BEEPER ASK=1` for macros, and the event `indx_beeper:asks`.
  `BEEPER ENABLE=0` switches it off with the others. New in `printer.indx_beeper`: `question`.
  Tests: `beeper_test.py` (with the real macros), `head_in_dock_test.py`, `run_print_test.py`
  `test_question`. ⚠ SIMULATED ONLY. — 2026-12-25

- **The beeper is louder (`indx_beeper.py`, NO reflash).** With the volume of Prusa's firmware
  (`volume: 0.35`) the beeps were not loud enough on the first printer. The default is the full volume
  now, `volume: 1`; the tone stays at 950 Hz, which was picked there over 2000 to 4000 Hz. A
  `printer.cfg` that sets `volume` keeps its own. `beeper_test.py`. — 2026-12-26

- **The printer beeps when it needs somebody (new module `indx_beeper.py`, NO reflash).** The buzzer
  of the xBuddy (PA0) was not used. Now three short beeps say that a print stopped by itself and
  waits: a `PAUSE` or `M600` in its file (after the unload), filament that ran out or is stuck, a
  tool that feeds nothing, a lost nozzle, a chamber that is too hot, an error, and the question
  whether the plate is clear for a print that was to start later. A long one says that a file is
  done. What somebody does at a screen does not beep. `BEEPER ENABLE=<0|1>` switches it, and the
  printer keeps that; `BEEPER TEST=1` lets it be heard. The beeps go to the board with their times,
  not through the queue of moves, so they do not hold up a print. After a shutdown the buzzer is
  off. For that `virtual_sdcard.py` now tells a pause that a line of the file asked for from one of
  somebody else. New section `[indx_beeper]` in `machine-common.cfg`; a `printer.cfg` that does not
  include that file needs it by hand. Tests: `beeper_test.py`, `stuck_filament_test.py`,
  `print_after_host_test.py`, `run_print_test.py`. ⚠ SIMULATED ONLY. — 2026-12-25

- **A home of Z whose two passes do not agree is made again (host-side, NO reflash).** On the first
  printer a print ended at its `G28 Z` with "No trigger on probe after full movement": the load cell
  had triggered in the air in the first pass, with the bed still 20 mm away, and the second met
  nothing. `_do_home_z_via_probe` of `homing.py` now homes again from there when the second pass
  meets nothing, or something more than 1 mm from where the first one triggered (a trigger in the
  air in the second pass was taken for the bed), up to three times: `home_retries` and
  `home_retry_tolerance` in `[load_cell_probe]`. Prusa's firmware does so up to ten times, from
  0.1 mm on (`HOMING_MAX_ATTEMPTS`). The distance between the passes is in the log. Every other
  error ends the home as before, and other probes home as they did. `probe_rest_test.py`:
  `test_passes_differ`. UNIT TESTS ONLY. — 2026-12-24
- **A home of Z waits for a load cell that is not at rest (host-side, NO reflash).** On the first
  printer a print ended at its `G28 Z` with "Probe triggered prior to movement": six seconds after
  the pickup, with the nozzle heating from 26 to 120 °C, the load cell was not at rest and
  triggered before Z had made a step. A touch from the side is made again in that case
  (`[load_cell_touch]`), a probe was not. `probing_move` of `load_cell_probe.py` now makes it
  again as well, after a rest of 4 s, with a new tare and from the same place, up to three times
  (`no_movement_rest`, `no_movement_retries` in `[load_cell_probe]`), and says so on the console:
  for both passes of a home of Z, `PROBE`, the points of a mesh and the tool offset calibration.
  Only while every motor of Z is at the step where it was: a trigger after a step, `RAW_RANGE`
  and any other error end it at once, as before. A shutdown and a soft abort end the rest. A probe
  that failed also no longer leaves its collector of samples running. Other probes are as they
  were. New `probe_rest_test.py`, with the real `homing.py`. UNIT TESTS ONLY. — 2026-12-23
- **The printer's messages are in plain American English (macros and host-side, NO reflash).** The
  prompts, buttons, console lines and errors of `coreone/macros`, of the port's own modules
  (`indx_*`, `filaments`, `ili9488_ui`, `chamber_*`, `corexy_home_refine`, `soft_cancel`,
  `stock_*`) and of the lines it added to `virtual_sdcard`, `pause_resume`, `homing`,
  `load_cell_probe` and `gcode.py`, and the menu of the small screen (about 680 texts) say what
  happened and then what to do, in short sentences. The message about stuck filament now also names
  a nozzle that is partly clogged, and how to tell that from a spool that does not turn. Only words
  changed: no command, parameter, limit or number, and nothing about when a message appears. Some
  buttons have new names: `Another` is `Another spool`, `Drop it` is `Cancel print`, `Clear, start`
  is `Start print`. What Dockside reads out of the console ("Tool 3 is loaded.", "Load aborted.
  Tool 3", "sees no filament" and the like) is as it was. A script of your own that looks for one
  of the old texts needs the new one. Tests: the texts that they quote. — 2026-12-25
- **The waste bin counts a purge that was over before its first look (macros, NO reflash).** The
  count of `coreone/macros/wastebin.cfg` took what the cleaner's `purge_clean` counter had at its
  first look after a start of klippy as old, so a purge in the first 15 seconds, or while the
  first look waited behind a command, was not counted (issue #228). That counter starts at 0
  with klippy, as the picks do: the count of what was seen starts at 0 as well.
  `WASTEBIN EMPTIED=1` still takes what the counters have then (#125). New
  `coreone/test/indx/wastebin_macros_test.py` (the real macros): a purge before the first look,
  a look with nothing new, a start with nothing done, a bin emptied. — 2026-12-21

- **INDX: a soft blob that is pressed onto the bed does not set below the nozzle (tests only).**
  `run_macro_filament_test.py` stopped now and then in `test_cold_pull_renamed` with the nozzle
  0.78mm in the bed at the Z probing point (issue #275). The home was not late: the head was never
  kept waiting for more than 2ms, and a probe that far in would have ended the home with
  `RAW_RANGE`. Tool 0 had just been unloaded at 215C (`CHANGE_ALL TOOLS=0` of `test_aborts`), and Z
  homed with it while it cooled, its blob still soft. When the nozzle cooled below the soft
  temperature of its filament while it was on the bed, `machine_sim.py` had the whole blob set
  below the tip: 0.75mm more (the largest blob), plus the depth of the probe. A soft blob is now
  squeezed away by a nozzle that is pressed onto the bed; a blob that sets in the air is still what
  the bed is probed with. The report of a nozzle in the bed now gives the load cell samples of the
  approach (the longest time between two by the real clock and by the micro-controller's, how late
  one was made) and the temperature and blob of the nozzle, and the test checks for violations
  after its first home and after each offset. New `coreone/test/indx/machine_sim_blob_test.py`.
  — 2026-12-22

- **Every pause parks at the `pause_park` of `[indx_model]`, and the check of the printer model
  takes a line checksum for what it is (host-side and macros, NO reflash).** With a `pause_park` of
  one's own the unloads and changes of filament parked there, but `PAUSE` and `M600` at X125 Y190,
  which `client.cfg` had as numbers, and so did an `M600` whose nozzle was in the waste bin (#309).
  `custom_park_x` and `custom_park_y` of `client.cfg` are empty now and are filled in from
  `[indx_model]` after the start; a value in the `_CLIENT_VARIABLE` of `printer.cfg` goes before it,
  as ever. A `pause_park` outside of `screen_area_x` or `screen_area_y` is an error at the start
  now, since every pause moves the head there. A numbered line of a host, `N12 M862.2 P360*69` or
  `N13 M862.3 PCOREONEINDX*52`, was warned about as a file for the printer `360*69` (#310): the
  checksum is cut off, as klippy does it for a numbered line. The unit tests render the moves of the
  pauses with places of their own, and send numbered lines that match and that do not. — 2026-12-22

- **The runout, the macro files and the commands of a sliced file as the stock configuration has
  them (documentation; issues #199, #202, #205).** `coreone/docs/INDX.md`: a runout runs the
  `runout_gcode: M600` of `machine.cfg` first, the guided change of the macros, and joins no
  spool; `[indx_tool_mapping]` is not in `machine.cfg`; a new "A spool join on a runout" has the
  sections for `printer.cfg` (`runout_gcode: INDX_SPOOL_JOIN` with `no_join_gcode: M600`, or an
  empty `runout_gcode`). The command table of "Printing from PrusaSlicer" tells stock sections,
  optional ones and the fallback of `[indx_gcode]` apart: `M862.2` and `M862.3` are
  `[indx_model]`'s, the ignored ones start at `M862.4`, `M600` is the guided change with the
  macros and `PAUSE` without them. `coreone/slicer/README.md`: `M555`, `M862.2`/`.3`, `M141` and
  `M191` are left out of the profile but handled; `M573 R` is `[indx_pressure_advance]`'s, not
  ignored. `coreone/macros/README.md`: the least set of files that works, what each file needs
  before it, and how to take away the cancel hook of `client.cfg` without `cancel.cfg`.
  — 2026-12-21

- **No other command picks or heats a tool while a prompt waits for a hand at it (host-side and
  macros, NO reflash).** `UNLOAD_FILAMENT`, `UNLOAD_ALL` and `PURGE_FILAMENT` picked and heated a
  tool while a cold pull asked for its PTFE tube to be removed, or a load or a change waited (issue
  #326). They are refused now, before anything moves or heats, with what waits and how to end it,
  and so are `INDX_CLEAN_TOOLS` and, outside of a print, `M870`; a change is refused while the
  calibration waits. The first prompt of a cold pull asks for the unload of
  its tool: that one still works. A second `COLD_PULL` took the place of one that was not finished,
  whose nozzle then stayed at 285 C after Stop (issue #327): it is refused too, and Abort ends a
  cold pull only after its heater is off, so that it can be pressed again if that failed. One that
  was left - its step ended with an error, the idle timeout turned the printer off, or a print has
  begun since - is ended by the next `COLD_PULL`, heater first. A material button of an autoload
  offer loaded without another look (issue #336): it now does nothing if the filament was pulled
  out again, the sensors do not answer, or the tool has filament by now. `coreone/docs/INDX.md`
  says so. `coreone/test/indx/maintenance_buttons_test.py` and `tool_commands_test.py`: each
  command at each prompt, the cold pulls that are open and those that were left, and offers that
  changed before the watch saw it.
  — 2026-12-23

- **Old Change Filament and Cold Pull buttons do nothing, and an autoload offer waits for the end of
  a host's print (macros, NO reflash).** A button of an earlier `CHANGE_FILAMENT`, `CHANGE_ALL` or
  `COLD_PULL` that another screen still showed acted on the one that waited now: it picked its tool
  while the prompt asked for a hand at it, or heated its nozzle to 285 C (issue #298). Each change
  and each cold pull now has a number, as a load has since #279, and every button carries it
  (`_CHANGE_FILAMENT_LOAD CHANGE=<n>`, `_CHANGE_ALL_LOAD CHANGE=<n>`, `_COLD_PULL_... PULL=<n>`, and
  so Abort and Finish). A button of an earlier one is refused before a prompt closes, anything is
  noted, moves or heats; the commands typed without the number answer the current one. The buttons
  of `INDX_RELEASE_NOZZLE` (`RELEASE=<n>`; an old one could take another nozzle to its dock), of a
  full waste bin (`WARNING=<n>`) and of an autoload offer (`OFFER=<n>`) do the same. The Abort of a
  load, change or cold pull that is over closes no prompt of something else, and a load, a change
  and a cold pull do not begin while another kind of them waits for an answer. Autoload offered
  filament in the pause of a host's print, and a button of the offer closed it before the load was
  refused, so the offer was lost (issue #307): it now offers after the print, once, and an offer
  that is answered in a print, or while something else waits, stays and works afterwards.
  `coreone/docs/INDX.md` says so. `coreone/test/indx/maintenance_buttons_test.py` and
  `wastebin_macros_test.py`: the old buttons at each prompt of a later run, with the same tool and
  another one, the current ones and the typed commands; offers in and after a print. — 2026-12-22

- **The last question of a load has an Abort, and a tool that was empty is empty after it (macros,
  NO reflash).** "Did filament come out of the nozzle in the right color?" had **Yes** and **Feed
  again** only. Who saw nothing come out either said Yes or left the prompt, and the tool counted
  as loaded: that is how a print can print air. **Abort** is the third button there
  (`_LOAD_FILAMENT_ABORT`, as in the question before). After it, and after a feed that ended with an
  error, a tool that had no filament before the load has none in `[filaments]`, whatever was fed,
  and the message says how to get filament out that is stuck in it. A tool that had filament before
  keeps the material, as it did. In a print nothing is changed. New variable of `LOAD_FILAMENT`:
  `empty`. Tests: `maintenance_buttons_test.py` `test_load_abort_at_the_question`,
  `test_load_notes_when_it_feeds`; `run_macro_filament_test.py` `test_aborts`. ⚠ SIMULATED ONLY.
  — 2026-12-25

- **A load that is aborted before it fed anything leaves the tool as it was (macros, NO reflash).**
  `LOAD_FILAMENT` noted the material in `[filaments]` before it asked for the filament, and its
  Abort left it there. An empty tool then counted as loaded: autoload offered nothing when
  filament was pushed into it, and a screen showed it with a material (seen on the first printer on
  2026-12-25; Dockside clears the tool itself after an Abort of its own). The material is now noted
  after **Continue**, when the filament is fed, so an Abort before that, a restart of Klipper while
  the prompt waits, and a Continue that is refused because X and Y are not homed any more leave the
  material, the spool and the "was removed" mark of the tool alone. The Abort says which of the two
  it was. A load that was typed while autoload asked about the same tool ends that offer at once; it
  ended because the tool had a material. New variables of `LOAD_FILAMENT`: `material`, `fed`.
  Tests: `maintenance_buttons_test.py` `test_load_notes_when_it_feeds`,
  `test_autoload_after_an_abort`; `run_macro_autoload_test.py`. ⚠ SIMULATED ONLY. — 2026-12-25

- **The Abort of a filament load docks the tool (macros, NO reflash).** An aborted load left the
  tool in the head, inside the waste bin, until somebody parked it (seen on the first printer on
  2026-12-23): after the idle timeout the head stood in the bin with its motors off.
  `_LOAD_FILAMENT_ABORT` now turns the nozzle off, wipes it if it is hot, leaves the bin and puts
  the tool into its dock, by the same moves as a load that is done. `DOCK=0` leaves the bin and
  keeps the tool in the head. Nothing is moved in a print, with another tool in the head, when X and
  Y are not homed any more, or when a step ended with an error and the nozzle is not in the bin; the
  message says how to dock the tool then. `coreone/docs/INDX.md` says so. Test:
  `maintenance_buttons_test.py` `test_load_abort_parks`; the simulator suites `macro_autoload`,
  `macro_filament` and `macro_screen` expect the tool in its dock. — 2026-12-23

- **Load buttons of an earlier load do nothing, and a refused change keeps its step (macros, NO
  reflash).** A Continue or Abort of a `LOAD_FILAMENT` prompt that a second screen still showed
  acted on a later load, also of another tool: it fed and heated that tool without its own
  prompt being answered (issue #279). `LOAD_FILAMENT` now numbers each load, also each load of a
  `LOAD_ALL` or `CHANGE_ALL` row, and every button of its prompts carries that number
  (`_LOAD_FILAMENT_RUN LOAD=<n>`, and so Abort, Yes and Feed again). A button of another load is
  refused before anything is done: no prompt closes, nothing heats or moves. The commands typed
  without `LOAD` answer the current load, as before. `_CHANGE_FILAMENT_LOAD` and
  `_CHANGE_ALL_LOAD` in the print of a host closed their prompt and let go of the change before
  the load refused, and `LOAD_ALL` looked only at `print_stats`, so it left the rest of its row
  queued, which held back a delayed print (issue #280). All three now look at the print first, as
  the other filament commands do, and a load of a row leaves the row only once it has begun: the
  same button works when the print is over. `coreone/docs/INDX.md` says so.
  `coreone/test/indx/maintenance_buttons_test.py`: the buttons of an earlier load of another tool
  and of the same tool, at each step, and of a row; each change refused in a host's print and
  retried at idle, with the whole row checked. — 2026-12-22

- **Old buttons of the calibration, the setup and the self-test do nothing (host-side, NO
  reflash).** Every dock of the calibration sent the same `_CAL_DOCK_MEASURE`, so a second press
  of **Measure** - a double tap, or another screen - started the motors at the question for the
  next dock, while somebody pushed the head into it by hand (issue #331). Every question of
  `calibration.cfg`, `selftest.cfg` and `setup.cfg` now has a number, and each of its buttons
  carries it (`ASK=<n>`); those of a dock name the dock as well (`DOCK=<n>`). An answer uses the
  number up. A button of an earlier question is refused before anything is done: the question that
  is up stays, and nothing moves, heats, saves, skips or restarts. The numbers are saved
  variables (`calibrate_asked`, and `selftest_asked` for the self-test and the setup), as Klipper
  restarts between two questions. Commands typed without the number answer the question that is up,
  as before, and the Stop of that question always works. **One step** is refused in a print, as the other buttons of the calibration are.
  **Bed and nozzle** of the self-test was confirmed for one tool and tested whichever was in the
  head by then, also while a load or a cold pull waited for hands-on work (issue #332): it now
  names its tool (`_ST_HEAT_RUN NOZZLE=1 TOOL=<n>`) and is refused for another one; **Bed only**
  works as before. The self-test, the setup and `INDX_HEATER_SELFTEST` are refused while something
  waits for a hand at a tool or at the head, and say how to end that. `coreone/docs/INDX.md` says
  so. Tests: `calibration_buttons_test.py` (a second press after the next dock, a skip, an error, a
  new start on the same dock and a restart of Klipper; every button of an earlier question at every
  step), `selftest_macros_test.py`, `setup_macros_test.py` (its buttons after its restart),
  `heater_selftest_test.py`; the simulator suite `calibration` presses an old Measure. — 2026-12-23

- **The self-test, the setup and the installer leave a host's print alone, and the setup keeps
  every printer.cfg (host-side, NO reflash).** A print that a host streams, and its pause, leave
  `print_stats` at `standby`, which was all that these looked at. `INDX_SELFTEST` ran the fans in
  such a print, and `INDX_SETUP_DETECT`, `INDX_SETUP_PART` and `INDX_SETUP_SENSOR_FIRMWARE` ran the
  fan of the filter, rewrote `printer.cfg` or wrote the firmware file of the sensor (issue #302).
  All four now ask the tool changer, as the heater self-test does, and are refused in a print or a
  pause of either kind; a pause with no print is refused as well, and the refusal says how to end
  it. Without a tool changer, `print_stats` is asked as before. `coreone/install.sh` stopped
  Klipper in a print of a host (issue #303): both of its checks now ask for the tool changer too,
  also with `--unchecked`. A Klipper without a tool changer, or with an older one, is updated as
  before. Two `INDX_SETUP_PART` in one second gave their copies of `printer.cfg` the same name,
  and the first copy, the original, was lost (issue #306): a name that is taken gets a number, and
  the command says it. `coreone/docs/INDX.md`, `coreone/docs/INSTALL_SSH.md` and
  `coreone/config/README.md` say so. Tests: `selftest_test.py` and `setup_parts_test.py` with the
  real tool changer and a clock that stands still, `coreone/test/install_update_test.sh` with what
  each Klipper answers and with whole runs of the installer in a host's print. — 2026-12-22

- **Docs: what the cold pull and a delayed print need, and the retraction of a load and an unload
  (documentation and a test; issues #233, #234).** `coreone/macros/README.md`: `cold_pull.cfg`
  needs `filament.cfg` before it (`_MACHINE_BEGIN`, `_MACHINE_END`), `print_delay.cfg` reads
  `[indx_toolchanger]`, and the calibration asks which bin there is with `wastebin.cfg`; the
  headers of `cold_pull.cfg` and `print_delay.cfg` say the same. `coreone/docs/INDX.md`: the
  load and unload of the macros retract as the firmware does (the purge of a load pulls back
  with `M1705 N`; an unload takes what is pulled back into account, then marks it not known),
  and a printer with `[indx_auto_retract]` alone has no load or unload of its own. New
  `coreone/test/indx/macro_deps_test.py`: each macro that a file runs is of a file that the
  table has before it. — 2026-12-21

- **A model or an image that is not whole is refused, the telemetry keeps what a server did not
  take in time, and a test sees that its print has failed (host-side, NO reflash).** Four faults of the
  tools on the computer and of the tests, and more of their kinds:
  - The check of a firmware image (`firmware_image.py`) took a handler whose address had lost its
    lowest bit, the Thumb bit: the processor stops at the first use of such an address. Reset and
    every other vector that the processor reads must have it now, in all four tools;
    the reserved ones are left alone. `swd-image-check.py` had a check of its own for the combined
    image of the H503, which took such an address as well: it asks the same function now (#405).
  - The telemetry collector dropped its samples when InfluxDB answered 408, a time-out of the
    server. It now drops only what the server can not read or finds too large (400, 413, 422), and
    sends all else again, in order and with the old time stamps: also after 401, 403, 404 and 425.
    A redirect counted as a success although the samples were lost; it is an error now, and is not
    followed (#406).
  - `make_multicolor_3mf.py --stl` left out a triangle, or made others of the wrong corners, when a
    line of a text file was missing. Each triangle must be whole now, from "solid" to "endsolid",
    and the error names the line; a binary file must have the size that its count of triangles
    gives, and every coordinate must be a finite number. `make_profile.py` refuses a configuration
    that ends in the middle of a line. The file that was there stays as it was (#407).
  - A simulator suite waited minutes for something in a print that had failed long before, and
    reported a time-out in place of the error. `wait_for()` now looks at the print, and fails at
    once with its state, its line and its last errors. All 73 waits in a print, or for its end, use
    that (#403).
  Tests: `print_wait_test.py` (new, it also finds every such wait in the source of the suites),
  `bbf_tools_test.py`, `swd_image_check_test.py`, `telemetry_test.py`, `checker_model_test.py`,
  `make_profile_test.py`. — 2026-12-24

- **An image that was cut short does not become a `.bbf`, and the tools write their files whole or
  not at all (host-side, NO reflash).** Two faults of the tools on the computer, and more of their
  kinds:
  - `pack-bbf.sh`, `verify-bbf.py` and `bbf-to-swd.py` looked at the stack pointer, and at whether
    the reset vector was an address of the flash. An image that was cut to its first 128 bytes
    passed both. All of them now use the check of `swd-image-check.py`, in the new
    `firmware_image.py`: the vector table is there, and the reset vector and every other vector that
    is not zero point into the bytes that are there. `pack-bbf.sh` also holds an image against the
    `.layout` file of `build.sh`, and replaces a `.bbf` that is there only by one that was verified.
    `bbf-to-swd.py` refuses a `.bbf` that is cut short, or the `.bbf` itself as its output (#382).
  - `make_multicolor_3mf.py --center` took a "nan", or one number or three. The file then had a
    place that no slicer can read, or the script ended with a Python error. It takes two finite
    numbers now, a size is three, and a model with a point that is no number, or without triangles,
    is refused; the file that was there stays as it was (#388).
  - A full disk could leave half a file in place of a whole one: the web server's file
    (`dockside-web.sh`), `moonraker.conf`, Moonraker's list of services and the firmware of the tool
    offset sensor (`install.sh`, `filament-db.sh`), and what `bbf-puppies.py`, `build.sh` and
    `build-release.sh` write. All of them are moved to their place when they are done now.
    `bbf-puppies.py` checks `-c` before it writes, and refuses a `.bbf` that is cut short.
    `image/build.sh` says that there is no such release before it changes the image.
  Tests: `bbf_tools_test.py` and `tool_files_test.py` (new), `swd_image_check_test.py`,
  `checker_model_test.py`, `install_dockside_test.sh`, `install_update_test.sh`,
  `filament_db_test.sh`. — 2026-12-24

- **The model maker for several tools leaves its input alone and refuses numbers it can not use
  (host-side, NO reflash).** `coreone/slicer/make_multicolor_3mf.py` opened its output at once: one
  that was the `--stl` file as well, also through a symlink or a hard link, turned the model into a
  3MF file and was reported as done. That is refused now, before anything is opened, and the output
  is written next to its place and put there once it is whole, so a failure leaves a file that was
  there as it was (#364). Tool 0 was taken, and `--checker 2.9,1,1` made 2 cells: tools and cells
  are whole numbers from 1 up, sizes are over 0, and the error names the option (#365).
  `checker_model_test.py`. — 2026-12-23

- **A cancel or a pause is for the print that is there when it has its turn, and leaves nothing on
  (host-side, NO reflash; ⚠ SIMULATED ONLY).** A Cancel that came while a print read the end of its
  file, or closed it, shut Klipper down, and a Pause at that moment was held for a print that was over:
  it kept the next file from starting. Such a print is complete now and stays that, no pause is held,
  and `PAUSE` and `CANCEL_PRINT` say that it is already over, also where a client's macro waits for
  something before it gets to them. The same for `SDCARD_RESET_FILE`, for the pause of a filament
  sensor (with an INDX also just after the end), of stuck filament and of a heat break fan that stopped,
  and for a pause after a failed line or after a cancel in the same macro. A file whose start is refused
  because a pause begins while it is opened isn't selected any more (#480). `CANCEL_PRINT JOB=7 ;a
  comment`, and a `JOB=` with a second parameter or without its number, ran for any print. The number
  holds now however the line is written, and one that is no number is an error. `EXCLUDE_OBJECT
  CURRENT=1 JOB=` ignored it, the menu didn't know `SOFT_ABORT ;x` or Klipper `M112*22` while it waited,
  and `M865` took letters of a comment for its parameters (#477). A `CANCEL_PRINT` macro that failed
  left the nozzle hot, and before its cancel also the print and its pause. Whoever sends it (a screen, a
  terminal, a file, another macro, a soft abort, a critical chamber), the print and its pause end now and
  the heaters go off, unless the macro has begun the next print; they also go off when an
  `on_error_gcode` fails (#479). More cases in `sdcard_thread_test.py` and `heat_cancel_test.py`.
  — 2026-12-27

- **INDX: a refused command changes nothing, and what is kept for a print goes by the print that
  there is, of a file or of a host (host-side, NO reflash).** `M862.1` noted what it asked before
  its checks: one that was refused for the nozzle or for offsets that were not measured still held
  a spool join of the running print against it. It is noted after the checks now (#378). The same
  order was wrong in five more places: `FILAMENT_CHECK` took the flow (`MVS=`) of a file that it
  refused, so a flexible filament was purged at the rate of PLA; `M865` with an `L` that is no tool
  had changed the parameters, and a number in it that is none (`THOT`, `Tnan`, `LX`) shut Klipper
  down, where it is an error now, as is one below 0 or above 500; `SET_INDX_HEAD_LED` kept the half
  that came before a value out of range; `INDX_CLEANER_CALIBRATE` moved to the bin before it read
  `SAMPLES`; `CHAMBER_VENT PRINT=` kept its `CONTROL` and `STATE` when somebody could have a hand at
  a tool and it was refused. `HOST_PRINT
  STATE=start` while a file printed or was paused cleared what that file asked of the nozzles; it
  stays now, and a host that hands its print to a file still starts with nothing (#379).
  `[filaments]` asked `print_stats` alone whether there is a print: filament that left its sensor
  in a print that a host streams, or in the pause of one, cost the tool its material and spool. The
  print job of the tool changer decides now, and a pause without a print is none (#376). Three more
  went by files alone: the dock fan (`M106 P6`) stayed on after a host's print; and
  `[indx_auto_retract]` and `[indx_pressure_advance]` did not know a host's next print, so filament
  that the last one left pulled back was missing at its start, and `M573 R` used the last one's
  results. They take a host's print from `HOST_PRINT STATE=start` and from its end, and a file that
  is loaded while a host prints no longer resets them. `coreone/docs/INDX.md` says so. New
  `new_print_test.py`, and `print_state_rules_test.py`, which searches the source of the modules
  for both kinds of mistake; more cases in `nozzles_test.py`, `filament_spool_test.py` and
  `tool_commands_test.py`. Not tried on a printer. — 2026-12-24

- **INDX: what a file asks of the nozzles is not asked of the print after it (host-side, NO
  reflash).** `[indx_nozzles]` kept what `M862.1` asked until the next file was loaded or a host's
  print ended. A print that a host streamed after a file, without `HOST_PRINT STATE=start`, had
  the file's: a spool join to a plain nozzle was declined for an abrasive filament that only the
  finished file had (issue #308). What was asked now goes when the print job of the file is over
  (`indx_toolchanger:job`). `M862.1` has the tool changer look at the print job before it notes
  anything, so the end of the print before, seen late, does not take the start g-code of the
  next one along. `HOST_PRINT STATE=pause` or `resume` as the first word of a host on its print
  keeps what that print asked, and the end of a host's print leaves what is asked of a file that
  still prints after a hand-off. A file that a host hands its print to (`HOST_PRINT STATE=start`,
  `M23`, `M24`) has what the host asked before, as it did. `coreone/docs/INDX.md` says so.
  `nozzles_test.py`, with the real print job: a file then a host's print (announced or not, with
  and without its own `M862.1`), a host's print then a file, two files, two prints of a host, the
  hand-off, and `M862.1` before a host's print is seen. — 2026-12-22

- **A backup spool that is empty or has another material doesn't take over (host-side, NO reflash;
  ⚠ SIMULATED ONLY).** A runout went on with the joined tool whatever was in it: an empty one was
  picked, heated and purged for nothing, and another material was printed at the temperature of the first.
  `INDX_SPOOL_JOIN` now declines a tool whose sensor sees no filament, and one that is loaded with another
  material than the tool that ran out, before anything moves. The console says why (`Tool 2 can't take over
  for tool 0: it has PETG, and tool 0 had PLA`), and `no_join_gcode` follows as for a nozzle that doesn't
  fit: `M600` in the stock configuration. A sensor that isn't read and a material that isn't known decline
  nothing. `TPU` and `FLEX` count as one material if their temperatures are the same.
  `_SCREEN_CHECK.covers` lists it as `join_material`. — 2026-12-27
- **Tool mapping and backup spools work as the printer is installed (configuration only, NO reflash;
  ⚠ SIMULATED ONLY).** `machine.cfg` had no `[indx_tool_mapping]`, so a new printer had no `M863` and
  `M864`, Dockside offered neither, and a runout was always a filament change. It now has the section, and
  its `runout_gcode` goes on with the joined spool where there is one. Without a join a runout is `M600`,
  as before, and so is one whose join is declined because of the nozzle. Nothing is mapped or joined until
  somebody does it, for one print. A `printer.cfg` with sections of its own keeps them, if they come after
  the includes. Two that have to be changed: a `[gcode_macro M863]`, `M864` or `INDX_SPOOL_JOIN` of one's
  own (Klipper does not start: "already registered"), and a `[indx_tool_mapping]` before the includes,
  whose `no_join_gcode` the one of `machine.cfg` replaces. — 2026-12-26

- **Docs: tool mapping, spool joins and a runout have run on the printer (no code).** `INDX.md`
  said that they had not. It now has the runs of 2026-12-15 and 2026-12-23, and that a join leaves
  the rest of the old filament in the tool. — 2026-12-23

- **INDX: the tool mapping, the spool joins and a runout belong to their print (host-side and macros,
  NO reflash; ⚠ SIMULATED ONLY).** A mapping (`M863`) and joins (`M864`) stayed until somebody reset
  them, so a screen sent the resets after each print, and one that came late took the mapping of the
  next print along (Dockside #233, #251). `indx_tool_mapping` now resets both by itself when
  their print is over, of a file or of a host, on the event of the print job; what is mapped before
  that end was noticed is the next print's, and a host that hands its print to the SD card goes on
  with the same one. `printer.indx_tool_mapping.job` is the number of the print that uses them. While
  a print runs or is paused, only the print itself changes its mapping, turns its motors off (`M84`,
  `M18`, `SET_STEPPER_ENABLE`; not the extruder's) or unloads its file (`SDCARD_RESET_FILE`): a new
  rule of `indx_gate.py`. The
  idle timeout may still turn the motors off (`idle_timeout.py` tells when its g-code runs).
  `PRINT_AFTER` puts the mapping away with its print instead of leaving it for a print that starts
  before (`INDX_TOOL_MAPPING KEEP=1`, and the new `DROP=1` when the print does not come; `kept_id`,
  `kept_tools` and `kept_joins` tell a screen what is put away, #246), says when it
  takes the place of one that waits, and with `AFTER=<id>` refuses that (#251).
  `printer.indx_filament_sensors.runout_tool` is the runout of the print that runs, no longer the last
  one there ever was, and `runout_job` its number (#236). New unit test `print_bound_test.py`; not
  tried on a printer. — 2026-12-24
- **What was refused, or belongs to the print before, leaves nothing behind (host-side and macros,
  NO reflash; ⚠ SIMULATED ONLY).** An old "Try again" button could move the head after a full disk:
  its number was given twice. These numbers count from a random start in memory now, and every macro
  saves the number of its question before it shows it. A write of the variables that fails leaves the
  old ones whole; a file that is a link stays one, with its mode. And the looks at the waste bin and
  at filament to load go on after an error (#478). `SET_GCODE_OFFSET Z=.. MOVE=1` kept its new offset
  when the move was refused ("Move out of range"), and the next line of the print went there. The
  move comes first now, and `[exclude_object]` and the `G10` of `[firmware_retraction]` leave nothing
  of a refused move behind either (#484). A runout that was seen in the last command of one print ran
  the filament change in the next one. It now has the number of its print, and so has a heat break
  fan that has stopped; a print that is over by then gets no pause; and the look for filament and the
  one after a refused `RESUME` decide only when it is their turn (#486). An `M104` in the
  `purge_gcode` of a spool join, or in the `unload_gcode` of one that fails, stayed as the
  temperature of the print. The heater and the tool now get the print's again, unless the heater was
  turned off, and the print waits for a nozzle that was left colder (#487). Not tried on a
  printer. — 2026-12-27
- **INDX: a spool join that fails leaves the tool mapping alone, and a cancel sets the purge
  current back (host-side, NO reflash; issues #196, #203).** `do_join` of `indx_tool_mapping.py`
  switched the mapping on, mapped the g-code tool of the old tool to the new one and copied the
  target before it lifted, unloaded and changed the tool; when one of those failed, the old tool
  was still in the head (or in its dock), the pause that followed left T0 meaning the new tool,
  and a mapping that had been switched off was gone. The mapping of the join is now put together
  aside and used once the new tool is in the head, also when what follows that fails (purge, the
  way back); before that the mapping, whether it was on, and the targets of both tools stay as
  they were, and a head whose nozzle is not known is looked at by the next tool change as before.
  And `M906 P1` (the purge current of the start and tool change g-code) stayed until the next
  `M906 P0` when the print was cancelled, or stopped with an error (`on_error_gcode` of
  `cancel.cfg` runs `CANCEL_PRINT`), in between: later feeds and loads had it. `[indx_gcode]` now
  wraps `CANCEL_PRINT` and sets the configured current back first, at once and only after a
  profile was set; a driver that does not answer is logged and reported, and the cancel goes on.
  `tool_mapping_test.py`: `test_join_failures`, `test_join_exchanged`;
  `purge_current_cancel_test.py`. — 2026-12-21

- **`RESUME` is refused before it heats when there is nothing to resume, or while an `M600` waits
  (host-side, NO reflash).** A client's macro in place of `RESUME` (Mainsail's) heats the nozzle,
  takes it back into the waste bin and feeds filament before it comes to Klipper's own command,
  which was the first to say that nothing is paused: after `CLEAR_PAUSE` or a cancel, or when
  `RESUME` came twice (#325). And in the pause of an `M600` whose filament was still in somebody's
  hands it heated before `_RESUME_AT_BIN` refused it, or, with the nozzle out of the bin, went on
  with the print without its filament (#328). `pause_resume.py` now looks at both before the macro
  begins. Without a pause it says "Print is not paused", as before, and that is all. For the change
  it asks `get_pause_waits()` of `indx_toolchanger.py`: the step, the pause and the print job of
  `M600`, wherever the nozzle is. The last button of the change resumes the print as it did; if the
  moves after it are interrupted, `RESUME` says to take the nozzle out with `G12 S91` first, and
  goes on then. A change whose host ended its print is refused too, with `CLEAR_PAUSE` as the way
  out. The knob menu and the resume of the web interfaces run the same command. SIMULATED ONLY.
  `sd_error_cancel_test.py`: `test_resume_without_a_pause`, `test_resume_in_a_filament_change`,
  `test_resume_after_interrupted_last_moves`, `test_resume_after_the_print_of_a_change`.
  — 2026-12-23

- **A pause belongs to its print (host-side and macros, NO reflash; ⚠ SIMULATED ONLY).** What a pause
  or an idle timeout keeps was used for whatever print there was. `M24` heated the nozzle again before
  it was known whether the print may go on, and forgot the temperature even if not (#397): the macro
  asks `_SDCARD_CHECK_RESUME` first, and forgets once the print goes on. `M600` in the next print of a
  host, while Klipper still held the pause of the one before, unloaded at that print's temperature and
  could not end (#408): it is refused before anything moves, and says that `CLEAR_PAUSE` ends that
  pause. And a runout started a filament change in a file that `M25` had paused, if a host had handed
  it over and the printer still moved (#404). New: `printer.pause_resume.print_gone`. Also fixed: in
  such an old pause the next print counted as paused, so that `PAUSE` did not stop it ("already
  paused"), its runout was not looked at, and the idle timeout noted its temperature for the wrong
  resume; `PAUSE` now pauses the print that runs. — 2026-12-24

- **Macros: no filament change for an SD print that is gone, also while its host has not ended it
  (macros, NO reflash; ⚠ SIMULATED ONLY; issue #300).** After a host handed its print to the SD
  card (OctoPrint's Print from SD) and that SD print was reset in the pause of an `M600`, the
  buttons of the prompt still heated, purged and called `RESUME`, and `M600` started another
  change, until the host sent `HOST_PRINT STATE=end`: both looked at `print_active`, which counts
  the host's open print. `M600` and `_PRINT_CHANGE_CHECK` in `coreone/macros/filament.cfg` now
  read the print job of `[indx_toolchanger]`: there has to be one (`job_state`), and it has to be
  the one of the change (`job`, which is what `JOB=<j>` of the buttons is now). SD prints, also
  handed over by a host, and a host's own print keep a working prompt, in a pause of the host or
  of Klipper. `print_active` and the commands that wait for a print to end are unchanged.
  `print_change_test.py`: `test_handoff`, `test_handoff_over` (after the reset, after the host's
  end, and in the next file, at both prompts). — 2026-12-22

- **Macros: the buttons of an M600 prompt are refused once its print is over (macros, NO
  reflash; ⚠ SIMULATED ONLY; issue #274).** `_PRINT_CHANGE_CHECK` in
  `coreone/macros/filament.cfg` checked the step, the pause number, the tool, the homing and the
  cleaner, but not the print: after a host ended or canceled its print with Klipper still paused
  and homed, a saved Continue, Purge more or Resume print button reheated the nozzle, fed and
  purged filament, and Resume print drove out of the cleaner and called `RESUME`. The check now
  refuses without a print, by the same test as `M600`, and a change stores its print
  (`print_stats.job_count` plus `indx_toolchanger.host_prints`), which its buttons carry
  (`JOB=<j>` beside `PAUSE=<n>`): a button, and `M600`'s "same change" test, of another print do
  nothing, also after `M600` has started a change of a print that a host began in the same pause.
  A pause the host announced keeps the prompt working. `print_change_test.py`: `test_job_over`
  (end, cancel and a new start, at both prompts), `test_new_print_in_pause`, `test_host_pause`,
  and the buttons of an SD print's change in `test_sd_print`. — 2026-12-22

- **INDX: a print is a print from its start to its end: four gaps that let the head move at the wrong
  time (host-side, NO reflash; ⚠ SIMULATED ONLY; issues #372, #373, #374, #375).** (1) A file that was
  told to print counted as one only when its first line was read, so that a load or a calibration sent
  in the same request was let in, and shared the head with the print. `virtual_sdcard.py` notes the
  start at once. (2) `CLEAR_PAUSE` was taken in the middle of `M600`, and `M24` then drove the nozzle
  out through the wall of the waste bin, past the hand that changes the filament. `CLEAR_PAUSE` is
  refused while the paused file is loaded or the change is not done, and `M24` refuses such a file if a
  macro has cleared its pause. (3) `RESUME` after a host had ended its print, or begun the next one,
  heated, fed and moved for the old pause: `pause_resume.py` now remembers which print of a host was
  paused. (4) `CHAMBER_VENT PRINT=` and `PRINT_END=1` picked a tool while somebody had a hand at one, and
  `M870` did in a pause with no print and in the `M600` of a print. The table of `indx_gate.py` has
  a rule for each, and the vent looks itself when it is a step of a macro. `CHAMBER_VENT` with a wrong
  value changes nothing. `command_gate_test.py` now also runs each macro that is always let in, behind
  every question and in every state of a print (96 places), and fails if one of them moves the head
  that is not written down there with its reason; `sd_error_cancel_test.py`
  (`test_start_is_a_print_at_once`, `test_clear_pause`, `test_resume_after_a_host_print`),
  `tool_commands_test.py` (`test_vent_and_hands`). — 2026-12-24

- **INDX: one answer to "may somebody have a hand at a tool?" (host-side, NO reflash; ⚠ SIMULATED
  ONLY).** The check of the commands, `RESUME`, the vent, the spool join and the start of a print each
  had their own exceptions for a print, a pause or a host, and a command came through where two of
  them did not agree. Now `get_hands_on()` of the tool changer says what waits, the filament change of
  a print (`M600`) included, and all of them go by that alone. Fixed: `RESUME_BASE` typed in a console
  in an unfinished filament change went on with the print, and so did a command under any name that a
  macro gave it (#395); `HOST_PRINT STATE=start` made the printer forget a load or a cold pull that
  waited, for everybody (#396): it is refused now, and the host is told to cancel; in the filament
  change of a file, a command from the serial port was taken for a late line of the print (#401); and
  a `CLEAR_PAUSE` in a macro made commands possible in the middle of a filament change (#402).
  `HOST_PRINT STATE=resume` is refused while the filament change is not done. New: `hands_on_test.py`,
  which also fails when another module answers the question for itself, and `command_gate_test.py`
  looks at renamed commands. — 2026-12-24

- **INDX: a head that was put into a dock by hand stays noted until it is out (host-side, NO reflash;
  ⚠ SIMULATED ONLY; Dockside #232, #242, #251).** `INDX_DOCK_ABORT`, an error on the way out of
  the dock, a shutdown and a restart ended the calibration of a dock, and with it all that klippy knew
  of a head that still stood in it: the next command that homes or fetches a tool started from there.
  Only the guided calibration kept a note of its own. The tool changer notes the dock before the
  motors go off now, in its state file (`printer.indx_toolchanger.head_in_dock`), and homes, tools and
  the start of a print are refused until the motors have taken the head out or somebody says so: new
  `INDX_DOCK_ASIDE`, "Head out of dock" in the menu of the screen, and a button of the question that
  closes a stopped calibration. `INDX_DOCK_ACCEPT`, `INDX_DOCK_ABORT` and `INDX_DOCK_ASIDE` take
  `DOCK=<n>` and are refused when it is another dock that waits, and a dock is not measured with a
  head that the motors held. The saved variable `calibrate_aside` is gone. New: `head_in_dock_test.py`.
  — 2026-12-24

- **What a touchscreen sends goes by the plate and by the tool that somebody saw (host-side and macros, NO
  reflash; ⚠ SIMULATED ONLY).** Two more things that `_PRINT_CHECK` looks at before the rest of a script runs.
  `JOBS=<n>`, the number of prints since klippy started: a print that was started and canceled while a start
  waited may have left something on the plate (Dockside #327). And `TOOL=<n>` with `TYPE=`, `CHANGES=` and
  `SENSOR=`: if another filament has been entered for the tool since, or is being loaded or changed by an
  `M600`, "Mark as empty" and the like no longer erase it (Dockside #330). For that,
  `filaments.slots[<n>].changes` also counts a material that is entered again where no spool is named. (So
  the filament that an `M600` put in is no longer charged to the spool before it if the tool was emptied
  after the print and nobody named a new one.)
  `_SCREEN_CHECK.covers` has `jobs` and `tool_record` for them. `print_check_test.py`,
  `filament_spool_test.py`, `print_change_test.py`. — 2026-12-28

- **What a touchscreen sends for one print is refused if the print is another one by then (macros and
  host-side, NO reflash; ⚠ SIMULATED ONLY).** A tap may wait for its turn behind a long move, and the print
  that it was for may be over, paused or canceled when it runs. New `_PRINT_CHECK JOB=<n>|none
  [STATE=PRINTING,PAUSE,M25] [FAN=0]` in `screen.cfg`: the first line of a script whose other line has no
  `JOB` of its own (speed, flow, fans, temperatures, `M24`). If the print or its state isn't the one that is
  named, the script ends there. It also refuses a print whose cancel waits (`cancel_job` of
  `printer.pause_resume` is that of the running print if cancels for two prints wait), and with `FAN=0` a heat break
  fan that is known to stand still. `SCREEN_LIVE_Z` has `FROM=<mm>`, the height that the screen showed, and
  `SCREEN_FEED` has `MAX_BACK=<mm>`, how far a pull may leave the filament of a loaded tool back from the
  nozzle: both are for two screens that are used at the same time. `_SCREEN_CHECK.covers` lists them as
  `print_check`, `live_z_from` and `feed_max_back`. `print_check_test.py` (new) tries the check in every
  state that `waiting_states_test.py` finds. — 2026-12-27
- **The nozzle height of a running print can be set from a touchscreen, and the Z offset is back at 0 for
  the next print (macros and host-side, NO reflash; ⚠ SIMULATED ONLY).** New `SCREEN_LIVE_Z Z=<mm>
  [JOB=<n>]` in `screen.cfg`, for the "Live Z" of Dockside: "Live adjust Z" of Prusa's menu. `Z` is the
  whole offset and not a step, at most 0.5 mm closer to the bed and 1 mm away from it, and the nozzle
  moves at once. It is refused without a print, in a pause (`RESUME` would take it back) and for another
  print than the one that the screen shows. A Z offset of `SET_GCODE_OFFSET`, from wherever it came,
  stayed for the next print; `[indx_gcode]` now sets it back to 0 where it sets speed and flow back to
  100 %, and says so: when a print ends, and when the next one is loaded or announced by its host, before
  its first line. Prusa's firmware does the same on printers with a load cell. An offset that a file sets
  itself stays, and one for every print belongs in the start g-code. A printer with `[sheets]` goes back
  to the offset of its active sheet instead, and `SHEET_SAVE_Z` has to come while the print runs. New: `live_z_test.py`. — 2026-12-26

- **Klipper's own menu with a tool changer, the bed in a pause, speed and flow of the last print, and a
  delayed print that nobody is there for (host-side, macros and slicer profile, NO reflash; ⚠ SIMULATED
  ONLY).** From a review of the flow of a print.
  - **Menu.** The stock lines asked `idle_timeout` whether a print runs, which says no in every pause.
    So the knob could move the nozzle into the part, push 50 mm of filament onto it, or restart Klipper
    in a paused print, and its moves knew nothing of the docks and the waste bin. `menu_indx.cfg` now
    replaces those lines: homes, moves and feeds are `SCREEN_HOME`, `SCREEN_MOVE` and `SCREEN_FEED`,
    `Unload` is `UNLOAD_FILAMENT`, and all of them, the restarts, `Save config` and the bed's PID tuning
    are left out of a print and its pause, of a file or of a host. `Resume printing` works after `M25`
    (it sent `RESUME`, which declines that), a failed print that is still loaded can be closed, `Offset
    Z` goes 2 mm at most, and Home Z, the 50 mm loads, the PID tuning of the hotend and the calibration
    of a delta printer are hidden. `menu.cfg` is as it was.
  - **Bed.** In the pause of a print `G28`, `G28 Z`, `BED_MESH_CALIBRATE`, `PROBE` and whatever else goes
    down to the bed drove the nozzle into the part. They are refused with the reason, also as a step of
    a macro (`indx_gate.py`). X and Y alone can still be homed, but not after `M25`, which leaves the
    head at the part. `SAVE_CONFIG` from outside is refused in a print and its pause.
  - **Speed.** `M220` stayed for the next print; only the flow was reset, and only by the slicer profile.
    `[indx_gcode]` sets both back to 100 % when a print ends and when the next one is loaded, or is
    announced by its host, before its first line. The start and end g-code of `coreone/slicer` have
    `M220 S100` as well.
  - **Delayed print.** `PRINT_AFTER` took a file that does not exist, and a start that is refused only
    showed hours later. What would refuse it now is said right away (`_SDCARD_CHECK_START`). A failed
    print that is still loaded no longer stops the delayed one: it is closed right before the start.
    (With the shipped configuration a print that fails is canceled and closed by itself. It stays
    loaded when that cancel fails, or with another `on_error_gcode`.)
  - **Filament change.** When the last step of `M600` failed, the only way on was to type `G12 S91` and
    `RESUME`. `M600` now takes the nozzle back into the bin and asks the last question again, and what
    the failed step had pulled back is pushed forth before the purge.
  - **Smaller ones.** The first question of `COLD_PULL` says to take a print off the bed, which may move
    up to the nozzle. `INDX_CLEANER_CALIBRATE` tightens the lock of a nozzle that was just picked. Text
    that a failed load or a canceled print left on the display is gone when the next print is loaded.

  Tests: the new `stock_menu_test.py`, and `command_gate_test.py`, `new_print_test.py`,
  `print_change_test.py`, `tool_commands_test.py` and `sd_error_cancel_test.py`. — 2026-12-25

- **What a host has sent ahead no longer runs after its print was stopped or in a pause that isn't its own,
  and no longer loses the pause for a full waste bin (host-side `gcode.py`, `pause_resume.py`,
  `indx_toolchanger.py`, `indx_waste_bin.py`, and macros, NO reflash; ⚠ SIMULATED ONLY).** The next line of
  a host is on its way as soon as it reads an `ok`, and some send more ahead. **Stop:** a line of which
  only the start had arrived when the print was canceled still ran once its end came, and could turn a
  heater on again, and so did what Klipper had not read yet of a file that a script writes: all of it is
  now read before the host is told, answered with `ok` and left out (#476). When a tool change failed and
  nobody could be asked about it, the host's next lines ran from the dock, with the wrong tool. Klipper now
  stops that print: the heaters go off, the host gets `action:cancel`, and of what it had sent only its own
  `CANCEL_PRINT` runs, with what comes after it. The same goes for every line that fails and leaves the head
  somewhere else or not homed. After a `RESUME` or a `HOST_PRINT` that is refused the lines behind it are
  left out, too. `CANCEL_PRINT` ends the print of a host by itself, also without the macros (#481).
  **Pause:** when a screen, a runout, stuck filament, the fan, a lost nozzle or the waste bin paused the
  print, the host's next line still ran, from where the head was parked, and was missing in the print.
  `PAUSE` now tells the host, runs what it had sent by then, and only then notes the place. The look at the
  waste bin was dropped if a tool had changed or the next purge had begun by then: it now stays due until
  the nozzle is out of the bin and the same print is printing, also after another pause (#485). **Resume:**
  Resume pressed in OctoPrint (`HOST_PRINT STATE=resume`) after a pause that the printer had made let the
  print go on from where the head was parked, and Klipper held its pause for the rest of it, so a runout
  paused nothing. It runs `RESUME` now, and `RESUME` at the printer lets a host go on that has paused the
  print as well. **Errors:** OctoPrint ends its print for every line with `!!`, so a refused `RESUME`, a
  lost nozzle or a refused button on a screen canceled it. Only an error of its own lines gets there as
  `!!` now, and not one that leaves the print paused: the others are messages (`//`). A nozzle that is lost
  while such a host has nothing to send pauses the print.
  **Temperature:** a `PAUSE` or `M600` after the idle timeout in a host's pause goes on at the print's
  temperature (`host_pause_temp`), and `RESUME` no longer turns off a nozzle that somebody heated after it
  was lost and the idle timeout had run. New `host_lines_test.py`; `change_retry_test.py`,
  `waste_bin_pause_test.py`, `wait_end_test.py`, `sd_error_cancel_test.py`. — 2026-12-27

- **The print of a host stops where it can't go on, and an emergency stop is seen at once (host-side
  `gcode.py`, `gcode_move.py`, `indx_toolchanger.py`, `virtual_sdcard.py`, NO reflash; ⚠ SIMULATED ONLY).**
  Faults with hosts that send their print line by line (OctoPrint):
  - A pause of a screen that came when only the start of a line had arrived parked the head, and the rest
    of that line then ran from the park position, and in a relative print the next ones were off by it. The
    pause now waits for the end of such a line (3 s at most), and one that ends only in the pause is refused
    and stops the print (#497).
  - An arc (`G2`, `G3`) or a move split by the mesh that was refused when a part of it was made counted as a
    line that changed nothing, and the next lines went on from the wrong place. The print stops now, as after
    any other line that leaves the head somewhere else (#498). The same for a line that fails and leaves
    another mode or zero (`G91`, `M83`, `G92`, an offset). A jog (`G91`) that leads too far stops nothing.
  - While the question of a failed tool change was open, the moves behind a `RESUME_BASE`, a `RESUME X` or a
    `HOST_PRINT` with a `TEMP` that can't be read did run. Now nothing runs behind a line that fails in a
    pause, also of a file, or while somebody may have a hand at the tools, nor behind an `INDX_RETRY_CHANGE`
    that didn't help (#500). If the print goes on all the same, as with a harmless error in the script that
    the host has for that, the host is told so.
  - An `M112` was only seen at once if it was spelled in one of a few ways and fewer than 20 lines waited. It
    now goes by the name that the line has when it runs, and up to 1000 lines are read while others wait
    (#503).
  - Of the lines behind one that has stopped the print, `M104 S0` and `M140 S0` run. And a line runs also
    if its comment is not UTF-8 text.

  New `host_moves_test.py`; `gcode_input_test.py`, `change_retry_test.py`, `host_lines_test.py`. — 2026-12-28

- **INDX: one check of which command may run now (host-side, NO reflash; ⚠ SIMULATED ONLY).** Each macro
  and module looked for itself whether a print runs or somebody has a hand at a tool, and each new one
  had to know of all the others: most faults that the reviews of this month found were a command, a
  button or a late reply that was taken in a state that had to refuse it. New `klippy/extras/indx_gate.py`,
  loaded by `[indx_toolchanger]`, has one table with a rule for each command of the port, and looks at
  the printer when the turn of a command comes. Only what is sent is checked, not what a command runs
  itself; moves are not looked at (`gcode.py` counts how deep a script runs, and has
  `run_script_in_mutex` for a `[delayed_gcode]` and the buttons of the printer's own screen). The macros keep their own,
  finer checks. New refusals: `T<n>`, `P0`, `G27`, `G28`, `G12`, `INDX_PICK_TOOL`, `INDX_PARK_NOZZLE`, the bed
  mesh, the tool offset, pressure advance and other measurements while a load, a change, a cold pull,
  the calibration or the filament change of a print waits for an answer, and from outside of a file
  while that file prints; the calibrations of the cleaner, a dock, the filament sensors and the homing
  in a print and while something waits. `command_gate_test.py` sends every command in 26 states of the
  printer, presses every button of every question, and fails for a command that has no rule; what a
  console may send is in `run_macro_screen_test.py`. — 2026-12-23

- **A button from before a restart of Klipper answers nothing (macros, NO reflash; ⚠ SIMULATED
  ONLY; issues #351, #354, #363).** The buttons of a load, a change, a cold pull, a delayed print and the
  filament change of a print carry a number, so that a screen that still shows an earlier question does
  not answer a later one. Those numbers were counted in Klipper's memory and began at 1 again with
  each start: the **Continue** of a first load, kept by a browser over a restart, fed and heated the tool
  of the first load after it, a **Clear, start** began another delayed print over a plate that nobody
  had looked at, and the buttons of an `M600` finished the change of another print. The number is now
  taken from one count in `[save_variables]` (`question_asked`), for all questions of these macros, so
  also for an autoload offer, `INDX_RELEASE_NOZZLE` and the full waste bin. The buttons of `M600` have it
  beside `PAUSE` and `JOB` (`CHANGE=<n>`). Commands that are typed without a number answer what waits,
  as before. `filament.cfg`, `cold_pull.cfg`, `autoload.cfg`, `print_delay.cfg` and `screen.cfg` need a
  `[save_variables]` section for it, which the stock configuration has. `maintenance_buttons_test.py`
  and `print_change_test.py` (`test_buttons_after_a_restart`), `print_after_host_test.py`
  (`test_answer_before_a_restart`), `wastebin_macros_test.py`. — 2026-12-23

- **A print that is paused before its first layer goes on, with the nozzle as cold as it was, and
  clean (macros, `indx_nozzle_cleaner.py`, NO reflash).** While the bed heats up and while it is
  measured the nozzle is at 100 to 150 °C, below `min_extrude_temp`. `RESUME` of a pause in there
  (somebody's, a tool that feeds nothing) was refused, because the nozzle was "too cold to extrude"
  (#258), also after an idle timeout. And after a filament change (`M600`, **Load again**) the print
  went on at the temperature of the filament, so that the bed would have been measured with a hot
  nozzle that nobody had wiped (found by reading, when the first printer paused there on 2026-12-25).
  `RESUME` now goes on at the temperature that the print had. After a change the nozzle is made
  ready for probing again as in the start of the print (`INDX_CLEAN_NOZZLE FOR_PROBING=1`), and cold
  before the print goes on. A nozzle that is off, or that was set too cold after the first layer
  has begun, is refused as before. A `RESUME` that Mainsail's `runout_sensor` refused (none is set
  here) leaves the next one as it was. New: `probing_temp` of `printer.indx_nozzle_cleaner`, `low` of
  `_PAUSE_AT_BIN`, `_PAUSE_LOW_WATCH`. Tests: `sd_error_cancel_test.py`
  `test_pause_before_first_layer`, `test_pause_before_first_layer_runout`, `test_pause_too_cold`; `run_macro_filament_test.py` `test_m600_before_mesh`. ⚠ SIMULATED ONLY.
  — 2026-12-25

- **A tool that feeds nothing pauses the print before it prints, where that is switched on
  (`indx_stuck_filament.py` and a macro, NO reflash).** On 2026-12-25 a tool of the first printer
  printed air for a quarter of an hour: its filament had been tangled in the print before, and did
  not reach the gears any more. The sensor at the inlet still saw it. At each purge into the waste
  bin the pull of the extruder is now compared with the one at rest, by the load cell: it went up
  by 2.1 to 6.7 kg in 92 purges of the tools that fed, and by 0.5 kg at most in 8 of the one that
  did not. Less than `min_pull` (1 kg) pauses the print, and the new macro `_FILAMENT_EMPTY` offers
  to load the tool again (`M600`). Filament that was pulled back and only comes forth to the tip of
  the nozzle again is not judged; how far that is `[indx_auto_retract]` knows, and where it does
  not, the purge is not judged at all. It is switched on with `[indx_stuck_filament] enable`, and is
  **off by default** as that is. Nozzles wider than 0.4 mm are not checked. New in
  `printer.indx_stuck_filament`: `min_pull`, `cause`, `purge_pull`.
  Tests: `stuck_filament_test.py` (with the record), `run_print_test.py` `test_empty`.
  ⚠ THE PAUSE IS SIMULATED ONLY. — 2026-12-25

- **A tangled spool pauses the print, where that is switched on (new `indx_stuck_filament.py` and a
  macro, NO reflash).** On 2026-12-25 a print on the first printer had to be given up because the
  filament of a tool was tangled on its spool: the sensor at the inlet still sees filament then.
  `[indx_stuck_filament]` watches the pull of the extruder with the load cell of the head. A
  filament that was held by hand went from 3 to 7 kg up to 13 to 18 kg. Three tools with a PLA each
  took 9.3 kg at most in 79 minutes of another print. A mean pull over 12 kg in a quarter of a
  second, with the extruder pushing, now counts as stuck. The print is paused
  (`stuck_gcode`; the stock configuration has the new macro `_FILAMENT_STUCK`, which names the
  tool). `M591 S1`, `S0` and `R` switch it as in Prusa's firmware, and `M591` alone reports; it was
  ignored before. The filter of Prusa's firmware, a jerk from one sample to the next, comes to half
  of its limit in the same record, so it is not used (`[estall_detect]` has it, for the head without
  INDX). **Off by default** (`enable: False`), with the highest pull of each tool noted all the
  same, for the limit to be checked with more filaments. New: `printer.indx_stuck_filament`.
  Tests: `stuck_filament_test.py` (with the record), `run_filament_sensor_test.py` `test_stuck`.
  ⚠ THE PAUSE IS SIMULATED ONLY. — 2026-12-25

- **Several tools can be loaded in one go with a filament of its own for each (macros, NO reflash;
  ⚠ SIMULATED ONLY).** `LOAD_ALL` and `CHANGE_ALL` gave all of their tools the same material, and noted no
  spool. They now also take `FILAMENTS=<material,...>` and `SPOOLS=<spool_id,...>` with one entry for each
  tool of `TOOLS`, in its order. An empty entry is a tool without one: it gets `FILAMENT`, else what its
  spool is, else what it had (`CHANGE_ALL`) or PLA. A list of the wrong length, a material that can't be
  loaded, a spool that is not in the inventory, is of another material or is there twice are refused
  before anything is picked, unloaded or noted. A spool that leaves the inventory while the row waits is
  left out, with a message, and its tool is loaded all the same. — 2026-12-26

- **A load on the printer's own screen asks for the vendor and the color (host-side and macros, NO
  reflash).** After the material of an autoload offer the load began at once, and the tool had a
  material and no name, color or spool (seen on the first printer on 2026-12-25; Dockside asks for
  them). With an inventory the printer now asks who makes the filament and which one it is, with
  **Not listed**, **Back** and **Not now**, and the tool gets the vendor, name, color and spool when
  the load feeds. The inventory is a new object, `printer.filament_stock`
  (`klippy/extras/filament_stock.py`), which `[filaments]` loads and which the bridge of Filament DB
  (`coreone/host/filament_db_bridge.py`) fills over Moonraker after each change and each start of
  Klipper, again if it was not taken; an older Klipper without it is left alone. `LOAD_FILAMENT` has a new parameter
  `SPOOL=<spool_id>`. On the ILI9488 screen a prompt with more buttons than there is room for keeps
  its footer in view and says "3 of 29", and long labels get fewer buttons in a row. Dockside asks
  for the filament itself and is not asked again (`CHOOSE=1` is only in the printer's own buttons).
  The bridge has to be restarted once for it, as the Raspberry Pi does at its next start. Tests:
  `filament_stock_test.py`; `maintenance_buttons_test.py` `test_offer_asks_which`,
  `test_load_spool`; `screen_ui_test.py` `test_prompt_many`; `prompt_fit_test.py`;
  `filament_db_bridge_test.py` `test_klipper_gets_the_spools`, `test_a_klipper_without_the_list`;
  `run_macro_autoload_test.py` `test_which_filament`. ⚠ SIMULATED ONLY. — 2026-12-25

- **Filament: six cases in which something of one print, tool or spool counted for another (host-side
  and macros, NO reflash; ⚠ SIMULATED ONLY).** Found in a review.
  (1) *An alarm of the stuck filament check that came late* (#437) paused the next print if that had the
  same tool. It carries the number of its print now.
  (2) *A pull from before `M591 S1`, or of the print before* (#446) could stop a print. The samples of the
  load cell are divided at the switch, also within a batch, and count for a print only after the moves
  that were queued when it began (`indx_stuck_filament.py`).
  (3) *A delayed print whose file was gone* (#439) left its tool mapping and spool joins to the next
  print. `INDX_TOOL_MAPPING RESTORE=1 FILENAME="<name>"` puts them back and starts the file, or leaves
  everything as it was (`indx_tool_mapping.py`, `print_delay.cfg`).
  (4) *A scan that the bridge had to look up* (#440) went to whichever tool was asked about by then.
  Klipper numbers a tag when it is read (`filament_stock/scanning`), and an offer takes only what was
  read after it came up. An older bridge or Klipper works as before.
  (5) *A tag number that two spools have* (#447) chose the first of them, and its weight went down with
  each print. None is chosen now.
  (6) *A test of the bridge* (#441) did not wait for the event that it checks, nor did two others for the
  end of the first read; `run_sim_test.py` took two reports of the bus right after one another for an
  error. `stuck_filament_test.py`, `print_bound_test.py`, `filament_stock_test.py`,
  `maintenance_buttons_test.py`, `filament_db_bridge_test.py`. — 2026-12-26

- **A load takes the spool that was held to an NFC reader (host-side and macros, NO reflash).** While
  the printer asks what was pushed into an empty tool, it can now be told which spool somebody holds
  to a reader. The question then names that filament, and **Load** loads it with its type, vendor,
  name, color and spool; a scan alone moves and heats nothing. A spool that is not in the inventory
  gives the tool its type, vendor, name and color and no spool. A material that `[filaments]` does not
  know is asked for. A scan without an offer, or after the load has begun, changes nothing, and the
  **Load** of an earlier scan is refused. New in `printer.filament_stock`: `reader` and `scan`, with the
  requests `filament_stock/reader` and `filament_stock/scan`, which the bridge of Filament DB sends;
  and `LOAD_FILAMENT SCAN=<number>`. Without them all is as before. Tests: `filament_stock_test.py`
  `test_scan`, `maintenance_buttons_test.py` (`test_scan_…`, `test_load_scan`), `prompt_fit_test.py`,
  `command_gate_test.py`, `number_params_test.py`, `run_macro_autoload_test.py` `test_scan`.
  ⚠ SIMULATED ONLY. — 2026-12-25

- **Macros: TPU is loaded and unloaded gently (macros, NO reflash; ⚠ SIMULATED ONLY).** `LOAD_FILAMENT`,
  `UNLOAD_FILAMENT` and the filament change of a print (`M600`) moved a flexible filament as they move
  PLA: pushed in at 15 mm/s, and rammed at up to 35 mm/s before it was pulled out. Between the drive
  gears and the nozzle a soft filament buckles, or is ground, when it is pushed that fast. As in Prusa's
  firmware (`standard_ramming_sequence_indx.cpp`, `standard_feedrates_indx.cpp`) a filament that
  `[filaments]` has as flexible (`FLEX`, `TPU`, `TPE`) is now fed at half these speeds, and is unloaded
  without a ram: 2 mm out at 1.5 mm/s, 50 mm back at 10 mm/s, and the last 5 mm at 7.5 mm/s, so that
  the tip ends 55 mm back as for any other. The waste bin counts 2 mm for such an unload, not 19. Other
  filaments move as before. The unload and `M600` share one macro for it (`_FILAMENT_OUT`). A
  configuration of one's own needs `max_extrude_only_distance` above 50 for it (the shipped one has
  100). Tests: `soft_filament_test.py`; a load and an unload of TPU in `run_macro_filament_test.py`.
  — 2026-12-23

- **A spool that is lost for a moment at the NFC reader is still read (host-side and macros, NO
  reflash).** The first scans with a real reader: twice "could not be read" at once, then two that
  worked. When one command does not reach the tag, `pcscd` says that the reader is empty, before it has
  looked again (`SCardTransmit` in its `winscard.c`), and `nfc_reader.py` gave up on that: of its six
  tries only the first was ever made. It now waits up to 1.5 s for the tag to be back, and says
  "unreadable" only then. A tag that took the place of another between two looks is seen too (by the
  count that `pcscd` keeps). `nfc-reader.sh test` begins 1.5 s after a tag is there: beside the bridge
  the commands of both took turns, and each read took about twice as long. The prompt says to take the
  spool away and hold it there again, since a tag that stays there is not tried once more.
- **An NFC reader on the Raspberry Pi says which spool is held to it (host-side, NO reflash).** The
  bridge of Filament DB reads the OpenPrintTag of a spool with an ACS ACR1552U (new
  `coreone/host/nfc_reader.py`, over `pcscd`), looks for the spool in the inventory by the number on
  the tag, and gives it to Klipper for the load that asks (`printer.filament_stock.scan`). For one that
  is not there, or without Filament DB, it gives what the tag says and no spool. Nothing is added to
  Filament DB or written to a tag, and no number of a tag is in a log. The reader can be plugged in and
  pulled out at any time; the status of the bridge has it as `nfc`. New: `coreone/host/nfc-reader.sh`,
  which installs `pcscd` and gives the user of Klipper the right to use the reader. A Klipper that does
  not know these requests is left alone, and without a reader all is as before. The bridge has to be
  restarted once for it (the install does). Tests: `nfc_reader_test.py`, `nfc_reader_install_test.sh`,
  `filament_db_bridge_test.py` (`MatchTest`, `NfcTest`). ⚠ NOT RUN WITH A REAL READER YET. —
  2026-12-25

- **Nothing moves the head while somebody has a hand at a tool: four gaps in the check of commands
  (macros and host-side, NO reflash; ⚠ SIMULATED ONLY; issues #349, #350, #352, #353).** The rules of
  `klippy/extras/indx_gate.py` were too loose in four places. (1) `LOAD_FILAMENT`, `LOAD_ALL`,
  `CHANGE_FILAMENT` and `CHANGE_ALL` took the place of a load or a change that still waited: the head
  went to fetch the second tool while somebody pushed filament into the first. They are refused until
  the first one is answered or aborted, by the check and by the macros themselves. (2) A load or a cold
  pull was taken at every question of the calibration, also while somebody tightens or loosens the screws
  of the docks. Now only at the two that ask for filament (filament sensors, nozzle offsets, and "That did
  not work" of these): the question says so itself (`LOADS=1` of `_CAL_BEGIN`, `takes_loads` of
  `CALIBRATE_PRINTER`). (3) `PAUSE` at idle parked the head out of the hands of who was loading, and in
  that pause with no print the questions counted no more, so that `T<n>` was taken: `PAUSE`, `RESUME` and
  `M601` are refused while something waits and there is no print, and a pause with no print is no print
  for the check. (4) `INDX_SPOOL_JOIN` looked for nobody: it is refused from outside into a file that
  prints, and looks itself for a question that waits and for the `M600` of its print, before anything
  is lifted. The join on a runout is as it was; the runout of a plain `[filament_switch_sensor]` in a
  print counts as a step of that print. `command_gate_test.py` (three more states, a load behind each
  question of the calibration, the plain sensor), `maintenance_buttons_test.py`
  (`test_one_waits`, `test_loads_in_the_calibration`), `tool_mapping_test.py`. — 2026-12-23

- **Macros: an unload, a change and a purge wait for the print of a host as well (macros, NO
  reflash; ⚠ SIMULATED ONLY; issue #256).** The guard of #224 covered `LOAD_FILAMENT` (and
  through it `LOAD_ALL` and the loads of a change), but `UNLOAD_FILAMENT`, `CHANGE_FILAMENT`,
  `PURGE_FILAMENT`, `UNLOAD_ALL` and `CHANGE_ALL` in `coreone/macros/filament.cfg` looked at
  `print_stats` alone: during a print that a host streams, or has paused, they picked a tool,
  heated it, unloaded and parked it, and the changes then lowered the bed and parked the head.
  They now take `indx_toolchanger.print_active` for a print too, before anything is picked,
  heated or moved. `maintenance_buttons_test.py`: `test_other_filament_commands` (each of the
  five refused in a host's print and in its pause, and run without a print). — 2026-12-21

- **A number that no command can mean is refused before anything runs (macros and host-side, NO
  reflash; ⚠ SIMULATED ONLY; issues #385, #386, #387).**
  - `HARDENED` of `LOAD_FILAMENT` and `CHANGE_FILAMENT` went through Jinja's `int` first: `1.5` was
    taken for 1 and `yes` for 0, and a 2 was refused only after the old filament had been unloaded.
    It is `0` or `1` now, looked at as it was given. So are `DOCK` and `QUEUED` of the filament
    macros, `AUTOLOAD ENABLE` (`yes` turned it off), `WASTEBIN EMPTIED`, `PRINT_AFTER CANCEL` and the
    0 or 1 of the buttons of the calibration and the self-test, and the number of a button is
    compared as text: `1.5` is no button of question 1 (also of the `M600` of a print). The dock of a released nozzle has to be one
    of the docks before the prompt closes and the heater goes off (#385).
  - `SCREEN_FEED LENGTH=0.00001` was written as `G1 E1e-05`, which klippy's parser reads as 5 mm
    back. The length is rounded to 0.001 mm, and less than that is refused. The moves of
    `SCREEN_MOVE`, of the calibration and after a cancel are rounded to 4 places as well: what a `G92`
    left of a place could be `X5.8e-15` (#386).
  - `PURGE_FILAMENT LENGTH=nan` passed both limits and stopped with the nozzle in the waste bin;
    `WASTEBIN CAPACITY=nan` got as far as the saved variables (#387).
  - `get_float()` of `klippy/gcode.py` refuses `nan` and `inf`, which every limit of a command let
    through (a NaN is neither below nor above anything). A default may still be infinite.
  - Text that is no number shut klippy down in `PA_LIST` of `LOADCELL_PA_PROBE`, `HARMONICS` of
    `CALIBRATE_PHASE_COGGING` and `DATA` of the `PUPPY_*` commands: it is an error of the command.
    `INDX_CLEANER_CALIBRATE SAMPLES=` and `PHASE_EXEC_START PAUSE_LOADCELL=` are read before the head
    moves and before the motors are taken over.
  - `inf|int` in a macro stopped with an error of Python in the Jinja version that Klipper asks for
    (2.11), before the macro could say what is wrong. It gives the default now, as `nan` does and as
    newer versions do (`gcode_macro.py`). The tests take their templates from there too.

  The new `number_params_test.py` finds every numeric parameter of every macro and button in the
  macros, sends it `nan`, `inf`, `1e999`, `1.5`, `yes`, nothing at all and values just out of range,
  and reads what comes out with klippy's own parser. A new parameter without a check fails there by
  itself. — 2026-12-24

- **INDX: names such as PETG-CF can be loaded, a wrong material or TEMP is refused before anything
  is done, and a pause is gentle to a flexible filament (host-side, NO reflash; ⚠ SIMULATED ONLY).**
  Four faults around the material of a tool:
  - `SET_FILAMENT` knew `PETG-CF` or `FLEX-85A` by how they begin, but a load refused them, a
    `CHANGE_FILAMENT` without `FILAMENT=` quietly loaded PLA in their place, and `CHANGE_ALL`
    unloaded the tool first and then refused its load. A name can be loaded now if it is in the list
    of `[filaments]`, or if it begins with a preset or an alias and no letter follows (`PETG-CF`,
    `PLA+`, `TPU-95A`, which also has the parameters of `FLEX` now). `PCTG` or `PAHT` is refused, with
    a message that says what to do. The new `_FILAMENT_MATERIAL_CHECK` of `filaments.py` decides it,
    first of all in each load and change, and for the whole row of `LOAD_ALL` and `CHANGE_ALL`. A
    change without `FILAMENT=` keeps the material that the tool has (#357).
  - `TEMP=` was looked at only with the tool in the waste bin, or after the load was noted, and
    `TEMP=nan` or one above `max_temp` got as far as the heating. It must be a number from
    `min_extrude_temp` to `max_temp`, before a tool is picked or anything is noted (#358).
  - Mainsail's macros pull the filament 1 mm back in a pause and push it forth again at 35 mm/s,
    also a flexible one. `client.cfg` sets both speeds in each pause and each resume: the configured
    ones, with a flexible filament 17.5 mm/s at most (#361).
  - `SET_FILAMENT` told the user to add a `[filament NAME]` section, which Klipper does not start
    with. It says `[filaments NAME]` (#362).

  Tests in `filament_spool_test.py`, `maintenance_buttons_test.py`, `soft_filament_test.py`,
  `sd_error_cancel_test.py` (a print through `PAUSE`, `M600`, the load and the resume) and
  `command_gate_test.py`. — 2026-12-23

- **INDX: a sweep of the tool offset sensor of which no sample arrived is made again (host-side, NO
  reflash; ⚠ SIMULATED ONLY).** On a computer that stood still for longer than klippy waits for the
  samples, `INDX_TOOL_OFFSET_MEASURE` and the calibration ended with "list index out of range"
  (`tool_offset_sensor.py`, the sensor on a CAN bus of its own; the one behind the stock extension
  board had the check). It is an error like lost samples now, for which the sweep is repeated. New:
  `tool_offset_capture_test.py`. — 2026-12-24

- **INDX: the heights of the nozzles can be measured without the tool offset sensor (host-side,
  NO reflash; ⚠ SIMULATED ONLY).** `INDX_TOOL_OFFSET_CALIBRATE XY=0` in `indx_tool_offset.py`
  probes the bed with each tool, as the full calibration does for Z, and leaves X and Y as they
  are; `[indx_tool_offset]` no longer needs a `[tool_offset_sensor]` section, and measures Z
  alone without one. For a printer whose extension board runs Prusa's firmware, where the sensor
  is out of reach and a first layer printed with several tools still needs their heights.
  `test_z_only` in `run_tool_offset_test.py`. — 2026-12-10

## Host timing
- **Eleven fixes of upstream Klipper taken over (host-side, NO reflash; ⚠ SIMULATED ONLY).** The port stays on
  its base. These are single commits of upstream from between that base and v0.14.0 that matter to this
  printer, each with its author and the hash of the original in its message.
  - **Steps.** A motor that stood still for more than about four seconds could make `stepcompress.c` write
    past the end of its queue, when that queue was full just then (56a9c605).
  - **Print files** are read by a thread of their own, so a slow disk or SD card no longer holds up the
    moves (a5572347, d8659974, df1a8cd8, cb020566, e7592888). An error of the disk, a pause and a cancel
    during a read work as before.
  - **Smaller ones.** Each change of the pressure advance left a little memory behind (af81d23f). A homing
    timeout could be set to an earlier time than it had (29d4ec2d). The end of a resonance test stopped with
    a move the wrong way and too far (a2b78ef9). The limits of the numbers for the load cell's trigger were
    off by one, and the check of their rounding never ran (e5cc783d, e2787905).

  Not taken over: `[save_variables]` through a thread (332fbf23). The port saves what a tool has loaded from
  a timer too, and two saves at once could lose one of them. That a lost board no longer keeps a command
  waiting (530a3560) was in the port already.

  Tests: the new `sdcard_thread_test.py`. — 2026-12-26

- **No garbage collection by command in a print of a host, no load cell left collecting, and a spool
  join purges once (host-side, NO reflash; not yet tried on the printer).** Three faults in the
  extras that a review found:
  - `GC_RECLAIM` refused during a print of a file only: a print that a host streams (OctoPrint)
    leaves `print_stats` at "standby", and a paused print, whose heaters are on, was let through as
    well. It asks the INDX tool changer now, and `FORCE=1` still overrides it (#329).
  - A probe whose `TARE_TIME` was refused had begun to collect samples of the load cell, and nothing
    ended that: every batch was kept until klippy restarted (#334).
  - A spool join with a `purge_gcode` of its own ran the template twice, once before the new tool was
    warm to see whether there was anything to do. One that looks at the temperature was skipped for
    the waste bin, and one that calls an action did it twice. It is run once now, at its temperature,
    and one that is configured always takes the place of the waste bin (#339).
  Tests: `gc_refreeze_test.py`, `print_after_host_test.py` (`test_reclaim_in_a_host_print`),
  `probe_rest_test.py` (`test_refused_tare`), `tool_mapping_test.py`. — 2026-12-23

- **Filament DB: another connection string counts only once Filament DB runs with it, and the
  telemetry outlives an answer that is cut short (host-side, NO reflash).** Three faults in
  `coreone/host/filament_db_bridge.py` and `coreone/telemetry/klipper_telemetry.py`, and more of
  their kinds:
  - The bridge took Filament DB for started with a new connection string when its start time was not
    known, or fell into the same second. The filaments of the old database were then given out as
    those of the new one, and a print could be recorded there. It needs proof now: another instance
    of the service (systemd's `InvocationID`) than the one that ran before, or a start after the
    file was written, to the microsecond. While systemd does not say, it waits and asks again. What
    is proven is kept with the inventory, so a start of the bridge with the same file does not wait.
    Where Filament DB is not this service, the string that is there when the bridge starts counts
    (`coreone/docs/INSTALL.md`) (#380).
  - An answer of InfluxDB that was cut short ended the collector, with all that waited to be
    written. It counts as a write that failed and is sent again, also when the answer to an error is
    cut short. An output that fails in any way no longer stops the others (#381).
  - The UDP datagrams of both formats were counted in characters: with a name that is not ASCII they
    grew over 1200 bytes, and an end was cut off or the datagram was lost. They are counted in bytes
    now, with the separators, the line end and the header for Prusa's handler. A field that does not
    fit into a datagram by itself is left out, and said once (#383).
  - Of the same kinds: a message of Moonraker that was too long or was no object, a connection to it
    that ended in another way than by being closed, and an answer of Filament DB in another shape
    ended the bridge or its loop. The name of a print is cut to the 200 that Filament DB takes, as
    it counts them. A name on the SD card that is not UTF-8, and a Klipper that answers with
    anything but an object, ended the collector. `--interval` and `--influx` are checked at the
    start.
  Tests: `filament_db_bridge_test.py`, `telemetry_test.py`. — 2026-12-24

- **Filament DB: the switch of the record is saved until it is kept, and a request that gets no
  answer is forgotten (host-side, NO reflash).** Two faults in `coreone/host/filament_db_bridge.py`:
  - The record of prints switched off, and Moonraker did not save that: the answer said "off", and a
    restart of the bridge brought back "on" and the interrupted print. The switch still counts at
    once. The record part of the status has a new field `saved`, which is false while Moonraker has
    not kept it, the bridge saves the newest record again every 10 s and after a reconnect until
    Moonraker takes it, and the event `state` then says so (#356).
  - A request to Moonraker that timed out, was cancelled or could not be sent stayed in the list of
    open requests until the connection ended (#360).
  Tests: `filament_db_bridge_test.py`. — 2026-12-23

- **INDX: `[gc_tune]` is in the configuration of the machine (host-side, NO reflash).** A print on
  the printer stopped with "Timer too close" in its bed mesh, on a host with nothing else to do.
  klippy runs Python's garbage collection itself when it looks idle, and it also looks idle between
  the steps of a homing or probing move, which are sent only 0.1 s ahead. A full collection looked
  at everything there is: 55 to 86 ms for this configuration on a Raspberry Pi 5, and about 240 ms
  that time, with the samples that a failed probe had left collecting for 36 minutes (a fix of
  their own). `gc_tune.py` has kept such a collection short on this fork's other prints, but
  `coreone/config/machine-common.cfg` did not load it. A printer with a configuration of its own
  adds the section itself. `printer_config_test.py`. NOT YET RUN WITH INDX. — 2026-12-23

## Printing / SD card
- **One question for all that waits in a print that is to stop (host-side, NO reflash).** A soft
  abort and a chamber that is too hot each reached only a part of what runs. A `SOAK_WAIT` and a
  wait for something to cool down did not know of the chamber (#400), and a long `G4` of neither.
  A command that took no notice of a soft abort let the file go on: its next lines ran, heaters
  included, and a short file ended as "complete" (#398; with a critical chamber as well). The
  cleanup of a soft abort took whatever print there was by then, and cancelled one that was
  started since (#399). `get_stop_reason()` of `soft_cancel.py` now says whether what runs is
  being stopped, and why, with or without a `[soft_cancel]` section. Every loop that waits asks
  it, also one that waits for something to cool down, and so does the virtual SD card before each
  line of a file. No file can be selected, started or resumed while a stop is not done; the
  message says so. What a stop runs itself (`CANCEL_PRINT`, `on_error_gcode`) may wait. Found on
  the way: a chamber that was critical while g-code was busy, without a print, cancelled a print
  started since even if it had cooled down; a soft abort without a `CANCEL_PRINT` that works left
  the file loaded; `SOFT_ABORT_RESET` could call off half an abort, and does not any more.
  `wait_end_test.py` fails for a new loop that does not ask. NOT YET RUN ON THE PRINTER.
  — 2026-12-24
- **One print-job record for files and hosts (host-side, NO reflash).** Each fix for prints of a
  host (#222 to #284: #272, #273, #274, #276, #277, #278 among them) added a flag or a counter
  to `indx_toolchanger.py`, and each section sampled them in its own way, so two prints back to
  back between two checks, or a change that nobody sampled, were missed. The tool changer now
  keeps one record of the print job (`PrintJob`): a number for every print of a file or of a
  host, its source and its state (`printing`, `paused`, `none`). It sends
  `indx_toolchanger:job` once for each change, as it sees it (at its check, a status read, the
  end of a busy spell, `HOST_PRINT`), and an end before the next start. A file that began and
  ended between two looks is counted. A host that hands its print to the SD card (OctoPrint's
  Print from SD) ends its job, the file is the next one, and what is left of the host's print
  after the file is no new job. The status has `job`, `job_source` and `job_state`;
  `print_active`, `pause_without_print`, `pause_hint`, `host_print`, `host_prints` and
  `host_paused` are kept, made from the record. The host's own print is one object instead of
  six flags; the rules that find it are unchanged. Chamber cooling, filtration and protection
  and the soft abort key on the job number. Macros still read the old fields.
  `print_job_test.py` (new) has the edge cases with the exact events. — 2026-12-22

- **A resume is only for the pause that somebody saw (host-side and macros, NO reflash; ⚠ SIMULATED
  ONLY).** If a print went on and was paused again while the resume of another screen waited for its turn,
  that resume ended the newer pause (Dockside #323). Each pause has a number now, whatever paused the print:
  `printer.indx_toolchanger.pause`, and `print_stats.pause_count` for files. `RESUME JOB=<n> PAUSE=<m>` and
  `_PRINT_CHECK PAUSE=<m>` (in front of `M24` and of what picks or parks a tool in a pause) are refused in
  any other one. A `RESUME` that names none is for the pause that there was when it came, if there was one.
  `_SCREEN_CHECK.covers` has `pause` for it. `print_check_test.py`, `heat_cancel_test.py`,
  `print_job_test.py`. — 2026-12-28

- **No SD print on top of a host's print (host-side, NO reflash).** A print that a host streams to
  the pseudo-terminal (OctoPrint) leaves the SD worker and `print_stats` idle, so
  `SDCARD_PRINT_FILE`, and `M24` of a file selected with `M23`, started a second job during it, also
  in its filament-change pause, with the head possibly in somebody's hands (#273).
  `virtual_sdcard.py` now asks the INDX tool changer (`host_job()` in `indx_toolchanger.py`, when
  one is loaded) before anything is reset or moved, and refuses while such a print runs or is
  paused. A host that announced its print with `HOST_PRINT` and sends `M24` itself before any move
  of its own hands that print to the SD card (OctoPrint's Print from SD with the scripts of
  INDX.md), and goes on with it after its resume. For that check `klippy/gcode.py` counts the moves
  of the pseudo-terminal as they run (`moves_run`, not as they are read) and notes while one of its
  lines runs (`is_dispatching`, under the g-code mutex), so a move read in the same block as the
  `M24`, or an `M24` of the API while the host's input waits, is no hand-off. A resume of an SD
  print that `M25` paused, and printers without INDX, are unchanged. `sd_error_cancel_test.py`:
  `test_host_print_sd_start`, `test_host_print_m24`, `test_host_hands_print_to_sd`,
  `test_host_hands_print_on_pty`, `test_no_changer_sd_start`. — 2026-12-22

- **An alarm of a sensor pauses its own print, and a delayed print that isn't started takes its tools along
  (host-side `indx_filament_sensors.py`, `indx_stuck_filament.py`, `indx_heatbreak_fan.py`,
  `indx_tool_mapping.py`, `filament_switch_sensor.py`, `estall_detect.py`, `indx_waste_bin.py`, NO reflash;
  ⚠ SIMULATED ONLY).** The `PAUSE` of a runout, of stuck filament or of the fan of the heat break first runs
  what a host has sent by then. If the print ended with that and the next one began, that one was paused, and
  the fan turned its nozzle off: it is left alone now (#502). So it is by a `[filament_switch_sensor]` whose
  `runout_gcode` pauses by itself and by the watch for a clog; a spool join that is still at work when its
  file ends leaves its mapping to nobody; and a runout does nothing more in a file with a line that has just
  failed. A `SDCARD_PRINT_FILE` macro of your own that starts no print, and only says so in a message, left
  the tool mapping and the spool joins of the delayed print for the next print: they are forgotten now, as
  after an error (#504). `host_lines_test.py`, `sd_error_cancel_test.py`, `tool_mapping_test.py`. — 2026-12-28

- **The end of a print file, and what it leaves behind (host-side and macros, NO reflash; ⚠ SIMULATED
  ONLY).**
  - An error of the SD card as a file was closed shut Klipper down, also after its last line (#513). It is
    noted in the log now. A file that was read and run to its end is complete all the same.
  - A pause ran up to 100 lines that a host had sent ahead before it parked the head, and any more after
    that: they printed where the head was parked (#517). It is all that were read now, up to 1000.
  - A delayed print whose macro in place of `SDCARD_PRINT_FILE` loaded another file first could print a file
    with a similar name (#515). The start itself says that it is one of a delayed print now
    (`SDCARD_PRINT_FILE DUE=1`), and its exact name holds as long as that runs.
  - `EXCLUDE_OBJECT CURRENT=1 JOB=<n>` skipped the last object of a print, which `NAME` refuses (#520).
  - What a file leaves is gone with its end: its objects and the skipped ones, a pressure advance
    calibration that it asked for and didn't get to (`M574`), the area that `G29` probes (`M555`). A print
    of a host that followed and didn't say so had them, and left out its objects of the same names.
  - `RESUME FAN=0` of a screen is refused if the heat break fan stands still by the time that it runs
    (Dockside #344). `_SCREEN_CHECK.covers` has `resume_fan` for it. And `_PRINT_CHECK TOOL=<n> NOZZLE=<mm>`
    refuses what a screen sends for a tool that has another nozzle by then (`tool_nozzle`).

  Tests: `sdcard_thread_test.py`, `host_lines_test.py`, `file_version_test.py`, `exclude_object_test.py`,
  `new_print_test.py`, `heat_cancel_test.py`, `print_check_test.py` and others. — 2026-12-28

- **A print starts only with the version of the file that somebody has seen (host-side and macros, NO
  reflash; ⚠ SIMULATED ONLY).** A file could be replaced after somebody had looked at it on a screen, and
  the new version was printed, with other tools or temperatures perhaps (Dockside #328). `SDCARD_PRINT_FILE`
  and `PRINT_AFTER` take `SIZE=<bytes>`, `MODIFIED=<time>` and `SEEN=<time>` now, each of them only if it is
  sent. Another version is refused and nothing is printed. It is the opened file that is looked at, so none
  can come in between, and `SEEN` (against `st_ctime`) finds one of the same size and with the same time.
  A step in front of `SDCARD_PRINT_FILE` keeps the values while a macro in its place waits, or loads the
  file with `M23`. `PRINT_AFTER` keeps them as well and looks when it is set, when its time has come, and
  right before the start. `_SCREEN_CHECK.covers` has `file` for it. New: `file_version_test.py`.
  — 2026-12-28

- **A delayed print starts with its own tools and its own file, or not at all (host-side and macros, NO
  reflash; ⚠ SIMULATED ONLY).** `PRINT_AFTER` starts a print with nobody there, and two things could
  change under it without a word:
  - The tool mapping that was put away for it was put back without a look at its number. If somebody had
    put another one in its place (`INDX_TOOL_MAPPING KEEP=1 ID=<n>`), the print took that one, and if it
    was dropped, the print used the tools as they were. `RESTORE=1` and `DROP=1` take `ID=<n>` now and
    leave what has another number alone. A delayed print whose tools are gone does not start and says so
    (#482). `KEEP=1` without an `ID` still gives the print that waits other tools, as Dockside does right
    after `PRINT_AFTER`, and no longer takes its number away.
  - If its file was deleted, another file whose name differs only in upper and lower case was printed
    under the old name. Now `PRINT_AFTER` takes the exact name only (and none with a backslash, which
    would change it), looks for it again when its time comes and right before the start, and names a
    similar file. If a macro in place of `SDCARD_PRINT_FILE` waits before it starts the file, that name
    still means that file and no other (#483).
  - What keeps it from starting, a file that is gone say, is now known before anybody is asked to clear
    the plate and before a failed print is closed. The error says that it was not started, and why.
  - `M23` and `SDCARD_PRINT_FILE` still take a name in other capitals, but only if one file matches: with
    several they are refused and list them. `File opened:` and `print_stats.filename` have the name of
    the file that was really opened (#483).
  Tests: `sd_error_cancel_test.py` (`test_delayed_print_*`, `test_set_by_a_screen`, `test_checked_name`,
  `test_name_in_capitals`), `print_bound_test.py` (`test_put_away_for_another`). — 2026-12-27

- **A mesh for a narrow part, and a status that can always be sent (host-side, NO reflash; ⚠ SIMULATED
  ONLY).**
  - `BED_MESH_CALIBRATE ADAPTIVE=1` ended with "min/max points too close together" for a part that is
    narrower than about 2 mm, or of which only that much is in the area of the mesh (#518). Klipper worked
    out how wide the mesh has to be and then didn't use it. The mesh is that wide now, around the part, or
    moved inwards at an edge, and the bounds that are printed are those that are used. `G29 P1` after an
    `M555` had the same fault, up to 6 mm.
  - `EXCLUDE_OBJECT_DEFINE` took a text that no client can be sent (`"\ud800"`), and the next status shut
    Klipper down (#521). It is an error of the command now. And as this was the third value of that kind,
    after those of #499 and #501, no value can do that any more: a client gets a message without the part
    that can't be sent, and the log has what it was. On a host without the Python module `msgspec` such a
    text was sent in a form that Moonraker can't read; it is treated the same there now.

  Tests: `bad_values_test.py`. — 2026-12-29

- **A value that a command can't use is an error of that command, and stops Klipper no more (host-side, NO
  reflash; ⚠ SIMULATED ONLY).** `SAVE_VARIABLE` with `VALUE=1e999` replaced the variables file by one that
  Klipper could not load at its next start, so it didn't start (#499). A percent sign in a text (`"50%"`) and
  a value such as `[1,` shut Klipper down (#501). The new file is now read back and compared before it takes
  the place of the old one, a percent sign is saved as `%%` (which older versions read as well), and all else
  is an error of the command that changes nothing. A look at every other command found the same causes in
  stock Klipper, which are gone as well:
  - Shut Klipper down: a value that can't be sent to a client (`{None: 1}`, `2+3j`), in `SAVE_VARIABLE` and
    `SET_GCODE_VARIABLE`; a parameter of a display template; a `CENTER` or `POLYGON` that can't be read; a
    mesh with `ADAPTIVE=1` and an object without an outline (it is a full mesh now); `MESH_MIN=nan,1`; a
    resonance test with the axis `0,0` or without a frequency; a load cell that reads the same with a weight;
    a percent sign in `TUNING_TOWER`; `TOOL=²`; a file name on the SD card that is no text, with `M20`.
    Three lengths that are no triangle, in `SET_SKEW` and `CALC_MEASURED_SKEW`.
  - Klipper didn't start any more: a mesh or skew profile with a `#` in its name, or a skew profile without
    a name, after `SAVE_CONFIG`.

  New `save_variables_test.py` and `bad_values_test.py`. — 2026-12-28

- **What a command saves is saved whole, or the command changes nothing (host-side, NO reflash; ⚠ SIMULATED
  ONLY).** On a full disk `SET_FILAMENT` failed and the printer went on with the new spool all the same. The
  same command again then did nothing, as nothing seemed to change, and after a restart the old spool was
  back, or the new material with the old spool (#519). Every command that saves something writes it first now,
  in one go (`save()` of `save_variables.py`), and only then changes what is shown: `filaments.py`,
  `sheets.py`, `indx_nozzles.py`, `indx_beeper.py`, `chamber_filtration.py`. A look at every other file that
  the printer writes found more of this kind:
  - A file that is there and can't be read counted as a first start, and the next save wrote over it:
    `variables.cfg` (#514), and the files that say which tool is in the head and how far its filament is
    pulled back. It is an error of the start now, or of the command.
  - `SAVE_VARIABLE` and `INDX_SETUP_PART` wrote over a file of the owner beside theirs if it had the name of
    their temporary file, and left half a file there on a full disk (#516). The temporary file has a name of
    its own and is removed. So with the firmware file of the tool offset sensor and the backup of
    `printer.cfg`; and a connection string of Filament DB that couldn't be written isn't left in a second
    file.
  - A tool change that couldn't write its beginning forgot which tool is in the head, though nothing had
    moved. One that couldn't write its end left the new tool without heat. One that had failed didn't ask
    what to do.
  - A filament change stopped after it had pulled the filament out. It goes on to its question, and the empty
    tool is saved later. (Feeding the new filament needs room on the disk again: `M600` shows the question
    once more.) So are the hours of the filter, and filament that was pulled out by hand.
  - The tool offset calibration left the head in front of the sensor.
  - The guided calibration took a step as done although `SAVE_CONFIG` had failed. (What tells the two apart:
    `configfile.save_config_pending` is false once the settings are in `printer.cfg`, and not only after the
    restart that follows.)

  And a `printer.cfg` or the name of a `.bbf` file that is no UTF-8 stopped Klipper. Tests:
  `save_variables_test.py`, `filament_spool_test.py`, `nozzles_test.py`, `head_in_dock_test.py`,
  `change_retry_test.py`, `setup_parts_test.py`, `calibration_buttons_test.py`, and others. — 2026-12-28

- **One bad entry on the SD card does not stop Klipper, `.GCODE` prints, and a delayed print needs a
  name (host-side, NO reflash; not yet tried on the printer).** Three faults that a review found:
  - `SDCARD_PRINT_FILE` looks at every file below the SD folder first. A link to a deleted file, or
    one that went away meanwhile, was an error that nothing caught, and Klipper shut down although
    the file to print was there. Such an entry is left out of the list now (#333).
  - The same command refused a file named `.GCODE`, which `M23` prints. The case of the extension
    does not matter any more (#338).
  - `PRINT_AFTER FILE=""` replaced the print that waited, and only failed when its time came. An
    empty name, and a time that is no number, are refused before anything changes (#337).
  Tests: `sd_error_cancel_test.py` (`test_sd_file_list`), `print_after_host_test.py`
  (`test_empty_name`). — 2026-12-23

- **A print file that was cut short is an error, and a delayed print needs a time that is one
  (host-side and macros, NO reflash).**
  - A file that ended before the size it had when it was selected (cut short in a pause, or while it
    printed) was a finished print: its last moves and its end g-code were missing, the heaters stayed
    on, and nothing said so. It is an error of the print now, as a file that can not be read is: the
    message has both numbers of bytes, and `on_error_gcode` runs, once. Half a line that is left at
    the cut is not run (#355, `virtual_sdcard.py`).
  - `PRINT_AFTER FILE=... HOURS=1h MINUTES=1` started the print after one minute: what was no number
    counted as 0. `HOURS`, `MINUTES` and `SECONDS` are looked at one by one now. One that is no number,
    not finite or below 0 is refused by its name, and the print that waited before still does (#359,
    `coreone/macros/print_delay.cfg`).
  Tests: `sd_error_cancel_test.py` (`test_cut_short`), `print_after_host_test.py`
  (`test_empty_name`, `test_times`). — 2026-12-23

- **No SD print into a held pause or into somebody's hands, and none without a name (host-side, NO
  reflash).** `SDCARD_PRINT_FILE`, and `M24` of a file selected with `M23`, looked at the last file
  and at a host's print only. They started while Klipper still held a pause (a host's print that was
  over, an SD print unloaded with `SDCARD_RESET_FILE`, `PAUSE` at idle), and the new print moved
  the head away from the place that `RESUME` goes back to (#296). They also started while a filament
  load or change, a cold pull, the calibration or a dock calibrated by hand waited, which only
  `PRINT_AFTER` looked at (#297). One check in `virtual_sdcard.py` (`_check_can_start`) now comes
  before anything is reset or moved: the host's print, a held pause (`is_pause_held()` of
  `pause_resume.py`), and `get_hands_on()` of `indx_toolchanger.py`, which has the one list of the
  macros that wait and says how to end each. `PRINT_AFTER` reads the same as
  `printer.indx_toolchanger.hands_on`, and names what waits. `RESUME` was another way into the same
  fault: after `PAUSE`, `SDCARD_RESET_FILE` and `M23` it moved the head back to the place of the
  print that was gone and started the file selected since. `pause_resume.py` now keeps which file it
  paused, and refuses `RESUME` once that one was unloaded: before anything moves, and before a
  client's macro in place of `RESUME` (Mainsail's) heats the nozzle or feeds filament. `RESUME` of a
  print that is still there, `M24` after `M25`, a host's print and its resume, OctoPrint's Print
  from SD, and printers without INDX or these macros start and go on as before.
  And `SDCARD_PRINT_FILE` with an empty `FILENAME` shut Klipper down, and with a missing one cleared
  the selected file (#304): both are plain errors now, and the selection stays.
  `sd_error_cancel_test.py`: `test_pause_sd_start`, `test_resume_of_a_print_that_is_gone`,
  `test_resume_macro`, `test_hands_on_sd_start`, `test_no_filename`; `print_after_host_test.py`:
  `test_hands_on`. The simulator suites of the calibration and of the
  cancel, which started a file in the middle of a procedure, expect the refusal. — 2026-12-22

- **Pauses, stops and canceled objects: six cases in which the head or the heaters did something else
  than asked (host-side, NO reflash; ⚠ SIMULATED ONLY).** Found in a review.
  (1) *`M25`, then the bin or another tool, then `M24`* (#438): the print went on from the waste bin,
  through its wall, or with the wrong filament. `M25` notes the tool now, and whether the nozzle is in
  the bin (`note_pause_place()`, `virtual_sdcard.py`). `M24` is refused when that has changed. And
  what moves the head is refused in such a pause, with a hint to `PAUSE`, unless it is what makes
  `M24` possible again (`indx_gate.py`).
  (2) *Klipper's own `RESUME` with the nozzle in the bin* (#443), which clients call by its other name,
  led straight through the wall. It is refused and names `G12 S91` or `G12 S90`. Whether a print was
  paused in the bin is a field of Klipper's (`pause_resume.paused_in_bin`) and no longer a variable of
  the macro `_PAUSE_AT_BIN`, which a `RESUME` that was refused later on had used up.
  (3) *`M23` in the print of a host* (#444) brought back the objects that were canceled in it. They are
  forgotten with the print, or once the selected file does print.
  (4) *A soft abort of a host's print* (#445): the lines that the host had sent by then ran after the
  cancel, heaters included. They are answered and left out, also those that are read while the last
  command still ends (`is_line_stopped()`, `gcode.py`), apart from questions for the state and what
  ends something.
  (5) *A jog inside a canceled object* (#448) went to where the file had got to, across the bed and
  down to the layer: with one axis asked for, all three moved. It starts from where the head is. One
  that is refused (a slip of the pen, or out of range) leaves the height of the file as it was.
  (6) *A jog from the terminal of a host in a pause* (#449) was taken for a line of the print and left
  out. `command_gate_test.py`, `exclude_object_test.py`, `sd_error_cancel_test.py`,
  `wait_end_test.py`, `run_macro_cancel_test.py`. — 2026-12-26
- **INDX: tool changes, pauses and cancels with a canceled object in the print (host-side, NO
  reflash; ⚠ SIMULATED ONLY).** `[exclude_object]` leaves out the moves of an object that was
  canceled and makes up for the way later. It took every move for one of the file. When the
  canceled object was the last one of its tool in a layer, the head changed the tool and went to
  the waste bin, and the first `G0 Z` there made up for the way to that object: with an object
  in front of the last printed one the nozzle went through the wall of the bin at travel speed,
  and with one to the right of it the print stopped with "Move out of range". And while the file
  was inside of a canceled object, the steps of `PAUSE` and `M600` were left out too: no lift, no
  park, no unload and no load; after a cancel there the bed did not go down and the next jog
  jumped. Now only lines of the file are left out (from the virtual SD card, or from a host that
  is not paused): macros, buttons, a home and the purge in the waste bin are carried out, and the
  rest of the object is still left out after a `RESUME`. Once the printer has moved the head by
  itself, nothing is made up for in X and Y, and nothing in Z after a home. How far the filament
  is pulled back is followed through all of that, so that the next object begins with a full
  nozzle. `CANCEL_PRINT` and the end of a host's print empty the list of objects: the next
  print of a host left out an object of the same name. The `G10` and `G11` of
  `[firmware_retraction]` in a canceled object are left out as before. New
  `exclude_object_test.py`; `run_macro_cancel_test.py` prints with two tools and a canceled object,
  pauses inside of it and cancels. — 2026-12-25
- **`FIRMWARE_RESTART` works after the micro-controller was lost in a home (host-side, NO reflash).**
  The USB link of a printer dropped while X homed. Klipper went to "shutdown" and took every
  `FIRMWARE_RESTART` without running one; only a restart of the Klipper service helped. The cause is
  in upstream's own code: a query waits for the micro-controller to acknowledge it, without a limit,
  and that wait only ended when the port was closed, which comes with a restart. The home waited
  that way for the state of its trigger, and held the g-code mutex that `FIRMWARE_RESTART` needs.
  "Lost communication with MCU" now ends all such waits with an error, and the ones made after it
  (`serialhdl.py`, `mcu.py`). A second wait had no end either, with a micro-controller that was still
  there: a home that a shutdown (`M112`, STOP) met between two of its moves went on to the next one
  and waited for a trigger that could not come. It ends at once now. The timers that read a CAN bus
  state (`canbus_stats.py`) and the touch controller (`gt911_touch.py`) stop when the
  micro-controller is lost under them. New `lost_mcu_test.py`. — 2026-12-23
  - **One `FIRMWARE_RESTART` is enough once the link is back.** On the printer, with the USB cable
    pulled and plugged in again, the first one ended in "Failed automated reset of MCU 'mcu'" and
    only a second one worked: the reset can not be sent over the link that was lost, and the Klipper
    that starts next finds the micro-controller as it was. That Klipper now knows that the reset is
    still to be sent (`mcu.py`), sends it as soon as it is connected, and starts once more. It does
    so once: if the reset can not be sent then either, or does nothing, the error is as before. A
    micro-controller that lost its power too is not reset again. `lost_mcu_test.py`:
    `test_missed_reset`, `test_missed_reset_of_fresh_board`, `test_missed_reset_ends`. — 2026-12-23

- **A file that was sliced for another filament than its tool has ends before anything heats (host-side
  and slicer profile, no reflash; ⚠ SIMULATED ONLY).** A file for PCTG that was sent with PrusaSlicer's
  "Upload and Print" printed with PLA in its tool: `FILAMENT_CHECK` was there, and nothing sent it. The
  start g-code of `coreone/slicer` sends it now for every tool of a print, behind the `M862.1` lines
  (`klipper_start.gcode`, and with it `coreone-indx-klipper.ini`: ⚠ import the profile again and slice
  again, older files are not checked). `filaments.py`: `TOOL=` of `FILAMENT_CHECK` is the tool of the
  file now and goes through the tool mapping, as in `M862.1`; a material that was taken from a file for a
  tool with none recorded is cleared again when the same file is refused for another tool; the messages
  name the tool in the `SET_FILAMENT` that they ask for (without it, that command was for the tool in the
  head). New `INDX_ALLOW_FILAMENT TOOL= MATERIAL=` (`indx_tool_mapping.py`), for a screen that has asked
  "Print anyway": for the next print only, for that material of the file and that filament in the tool,
  and put away with the tool mapping for a print that starts later. ⚠ Dockside has to send it: until
  then its "Print anyway" is refused for a newly sliced file. New `start_filament_test.py`, and
  `test_wrong_filament` in `run_print_test.py`. — 2027-01-01

- **PCTG is a material of the printer (host-side, no reflash; ⚠ SIMULATED ONLY).** `LOAD_FILAMENT`
  refused it without a `[filaments PCTG]` section, so it was loaded as PETG, and a file that was sliced
  for PCTG is refused on such a tool now that the start g-code asks. And a tool that was recorded as PCTG
  had no temperatures: its nozzle was cleaned at `default_cleaning_temp`. It is in the table of
  `filaments.py`: nozzle 260, probing 170, bed 85, chamber 40, `mvs` 10. Prusa's firmware has no PCTG, so
  these are from Prusa's PrusaSlicer profiles for it (PrusaResearch 2.5.20, `@COREONE`), and the heat
  break and the limits of the chamber, which no profile has, are those of PETG; the comment at the table
  says which is which. The printer's own screen offers it, when filament is pushed in and when a scanned
  material has no settings (`autoload.cfg`). A print with PCTG opens the chamber vent, where it left it as
  it was. The thermal model of the hotend took PCTG for PC by its first two letters, and PPS for PP
  (`indx_hotend_model.py`): a name that goes on with a letter is another material there too, with the
  value that Prusa's firmware has for a filament that it does not know. ⚠ A `[filaments PCTG]` section of
  your own still goes first, but what it leaves out now comes from the table and not from the defaults
  (chamber 40 instead of none, for example). ⚠ A tool with PCTG that is recorded as PETG stays so: run
  `SET_FILAMENT TOOL=<n> TYPE=PCTG`. `filament_spool_test.py`: `test_pctg`. — 2027-01-01

- **Paused-job SD guard** — loading a new print file over a **paused** job is now refused on both
  klippy load paths (`SDCARD_PRINT_FILE` and `M23`) through a shared `_check_can_load`, which
  allowlists `standby | complete | cancelled` (fails *closed* on an unknown or future state). Upstream
  guards only `work_timer is not None`, true solely while a print is actively RUNNING; pausing clears
  it, so a paused job passed the check and the next line's `_reset_file()` discarded it silently — no
  error, nothing in the log naming what was lost. On this machine that is the **routine** interrupted
  state, since both filament sensors drive `_FILAMENT_RUNOUT → M600`. Moonraker's API path gained its
  own guard upstream (`f3fe0a6`); this covers the console / macro path, which no server-side guard can
  reach. Host-side (klippy); gated by `coreone/test/shaper_golden/sdcard_paused_guard_test.py`. The
  matching `RESUME_PRINT_GO` ordering (`SDCARD_RESET_FILE` before `M23`, so power-loss recovery from an
  `error` state still works) lives host-side in `printer.cfg`, not in this config-free fork. — 2026-11-14

## Build / tooling
- `coreone/` reproducible build + flash tooling (SWD / DFU / BBF / RS-485); Kconfig/Makefile wiring. — 2026-06
- `coreone/build.sh` — **pin & verify the compiler; fix the hard-float guard's early-exit abort**
  (reproducible-build fixes). The script referenced a vendored `.dependencies/gcc-arm-none-eabi-13.3.1`
  the fork does not carry, so it **silently fell back** to the system `arm-none-eabi-gcc` — and the gcc
  version is a real build input (coexist is 59564 B under 13.3.1 vs 60244 B under 14.2.1). It now resolves
  the compiler explicitly, **aborts loudly** if it is not the pinned `14.2.1` (override with `WANT_GCC=`),
  and names the gcc in the build banner. Separately, the hard-float ordering guard piped `grep | head -1`;
  `head` closing the pipe gave `grep` SIGPIPE and, under `pipefail`+`set -e`, killed the script **141 before
  it verified FP ordering** (the guard's entire purpose) — now `sed -n '1p'`, which never closes the pipe
  early. Firmware-inert (build-script only); the published `v0.13.0-core-one.1` assets are the 14.2.1 build. — 2026-10-11
- `coreone/build-release.sh`, `coreone/build.sh indx`, `.github/workflows/coreone-release.yaml` — **the firmware
  file of a release.** `build.sh indx` is the coexist image with the pins that INDX needs from power-on (`!PE9`: the
  head is held in reset, `!PE11`: the fan of the docks is off), which had to be added to the config by hand until now;
  the build checks them in the image. `pack-bbf.sh` packs that image for the printer version of INDX (10), and
  `verify-bbf.py` checks the printer version that was asked for. `build-release.sh` does both and names the `.bbf`
  after `git describe`; a tag `v*-indx.*` makes GitHub build it and put it into a draft of a release. Build tooling
  only: the other images are unchanged. — 2026-12-16
- `.github/workflows/coreone-release.yaml`, `coreone/image/check.sh` — **ready for a first release.** A second run of
  the job that makes the draft stops when there is a draft already, and so does one that lacks a file. The check of
  the card image says which Moonraker and Mainsail are in it. `coreone/slicer/LICENSE.AGPL-3.0` is the licence of the
  slicer's g-code, `utils/pack_fw.py` says where it comes from, and `converge-release.sh`, which moved a published tag
  by force, is gone. The installer and the card image take Dockside v0.2.0 (`dcad359`). The guides speak of a first test release. No board needs a reflash. — 2026-12-31
- `coreone/h5/build-h5.sh` — **pin the H503 compiler, matching `build.sh`.** It had the same silent-fallback bug
  `build.sh` once did (`TOOLCHAIN=.dependencies/gcc-arm-none-eabi-13.3.1` exists only in the overlay, PATH'd in by a
  bare `[ -d ] &&`), so a fork H503 build quietly used the system gcc. Now pins `WANT_GCC=14.2.1`, verifies it, and
  **aborts loudly** otherwise (override `WANT_GCC=`); `build-autoboot.sh` inherits it by delegation. ⚠ Note: the
  published `v0.13.0-core-one.1` H503 images are **13.3.1** builds (unlike the 14.2.1 F427), and are not reproducible
  from current source under either compiler (the tag was frozen while `main` advanced + a small layout drift) — so
  nothing is preserved by pinning 13.3.1; 14.2.1 wins for consistency and applies to the next release that builds H503
  artifacts. Firmware-inert (build-script only). — 2026-11-14
- `coreone/tools/fwdict.py` — new **firmware-provenance tool**: inflates Klipper's embedded data dictionary straight
  out of a raw `.bin` (it is zlib-compressed, so `strings` finds nothing) and prints the `version` string and the exact
  `build_versions` (gcc / binutils) a binary was built with — no surviving ELF, map or build log needed. Written after a
  week of "which compiler built this asset" questions; it reads the answer directly from the artifact. Also prints a
  dirty-build warning, since two dirty builds differ by a baked-in wall-clock timestamp and a hash difference between
  them looks exactly like a finding. Tools-only, touches no build or firmware. — 2026-11-12
- `coreone/swd-flash.sh` — new **`f427-katapult`** mode: SWD-write a Klipper app to `0x08008000` behind the
  Katapult bootloader (sectors 2-4 only; Katapult at `0x08000000` untouched). The SWD equivalent of
  `flash.sh f427-katapult-usb`, for a board reachable by probe but not by the katapult flashtool (e.g.
  flashing from the Pi, which has no katapult checkout). — 2026-09-28
- `coreone/katapult-preflight.sh` — new **bootloader-presence pre-flight** for the Katapult USB flash path,
  and it exists because the check that decides the flash variant was failing **unsafe**. Which bootloader sits
  at `0x08000000` is the single fact that decides whether a `0x08008000` image is correct or whether it erases
  an open bootloader — so the script looks rather than assumes. The prior logic ran the katapult flashtool under
  a bare `python3`; on a printer host the *system* python has no pyserial, so flashtool died, a `|| true`
  swallowed it, no Katapult device appeared, and the script concluded "this board has **no** Katapult → use the
  SWD/coexist path" — which is exactly what **erases the open bootloader**. A failure to *ask* the question had
  become a confident wrong "no." Now it resolves an interpreter that can `import serial` (klippy's venv;
  `$PYTHON` override), **checks the flashtool exit code instead of discarding it**, and returns a distinct
  **exit 4 = tooling failure, explicitly NOT a verdict about the board** (exit 1 stays a genuine no-Katapult).
  Prints the resolved device path on stdout, everything else on stderr. Protects anyone on the katapult/dev-flash
  flow from a bricked bootloader. Host/tooling only, firmware-inert, NO reflash. — 2026-10-18
- `coreone/docs/OWNERS_GUIDE.md` — new **machine-variant warnings** section (external-user safety, docs only).
  (a) **Belt pitch → XY scale:** Prusa ships 2GT (this port's `rotation_distance 32`) and 1.5GT (`31.5`, on Gen2 /
  INDX / kit-converts); a 1.5GT machine left at 32 prints **1.587 % oversized** in both axes (~3.2 mm on 200 mm),
  consistent and linear so it masquerades as shrinkage. (b) **Gen2 nozzle-cleaner pad:** ~0.5 mm Y clearance
  against the `-19` endstop during **Y homing with X parked over the pad (~166.5-196.5)**; our `G28` Y+15 jog
  protects the X sweep only by coincidence (it predates cleaners) and does nothing for the Y move — so Gen2 is
  **UNVALIDATED** and needs a slow by-hand homing check on a Gen2 base machine. `rotation_distance` stays 32
  (this is a Gen1/2GT port). — 2026-10-18
- `coreone/soft-abort.sh` — out-of-band **soft abort**: calls `soft_cancel.py`'s `soft_cancel/abort` webhook
  directly over klippy's UDS. It's the only way to interrupt a macro that holds the gcode mutex — the
  `SOFT_ABORT` gcode *command* itself queues behind the running macro and never fires. `soft_cancel` registered
  and documented that webhook but nothing in-tree ever called it, so the out-of-band path did not exist for
  any user. Trigger tested end-to-end (`{"status":"aborting"}`); the per-module bail-out (`_check_abort`) has
  not yet been fired in anger. — 2026-09-26
- `soft_cancel.py` — **LCD `SOFT_ABORT` routed out-of-band** (`_install_menu_hook`). An LCD menu `Soft Abort`
  item dispatches through `MenuManager.queue_gcode` → `run_script`, which acquires the gcode mutex — and the
  waits `soft_cancel` overrides (M190/M109/TEMPERATURE_WAIT/SOAK_WAIT) *hold* that mutex while polling, so the
  button would have queued behind the soak it was meant to interrupt (a fake e-stop, worse than none). The
  hook patches `queue_gcode` so a `SOFT_ABORT` script calls `_do_abort()` directly (mutex-free: sets the flag,
  drops heater targets, defers `CANCEL_PRINT` to a reactor callback); `SOFT_ABORT_RESET` keeps the normal path.
  ⚠ Confirmed to install (startup log) and the out-of-band path was validated via the webhook, but the menu
  item has **not** been pressed during a real heat soak — deployed, not proven. — 2026-10-09

## Deliberately NOT included
Printer *configuration* (`printer.cfg`, `boards/xbuddy.cfg`, `h5/extension.cfg`) — it carries real
device serials and lives host-side (`coreone-host`), so this repository stays secret-free.
(What every Core One with INDX has in common is in `coreone/config` and `coreone/macros`.)
- **The image and `dockside-web.sh` get Dockside as it is on 2026-12-29 (host-side, no
  reflash).** `DOCKSIDE_COMMIT` in `coreone/host/dockside-web.sh` names `b99f2b5` of
  Dockside (was `ccab0dc`). The page knows what the port has learned since: whose tool
  assignments it has, a start and a `RESUME` that are meant for one print only, a change of a
  tool that asks what to do, a full waste bin, a skipped object, a backup spool. The advice of
  `install.sh --check` can be followed for an installation from `main` now (see above), and with
  the old version named here it put a newer Dockside back to 2026-12-21. The options of
  Dockside's own installer for the display are the same. It now also stops while a computer
  streams a print. The image, `install.sh` and `check-install.sh` read the version from that one
  line. — 2026-12-30
- **The image and `dockside-web.sh` get Dockside as it is on 2026-12-21 (host-side, no
  reflash).** `DOCKSIDE_COMMIT` in `coreone/host/dockside-web.sh` names `ccab0dc` of
  Dockside (was `1c3b32b`), its pull requests 89 to 101: a temperature to the
  degree, a layout for a phone, the spools of Filament DB through the printer's bridge, your own
  filaments from the OpenPrintTag catalogue, the printer's own text in plain American English,
  a tour with pictures, the vendor and color of a spool from the printer's offer to load it, and
  the live camera. The image, `install.sh` and `check-install.sh` read the version from that one
  line. Nothing under `pi/` of Dockside changed but a kiosk test, so the display's installer and
  service are what the image build already ran. Two of these need what this port does not
  install by itself: the live camera needs go2rtc (without it Dockside shows still pictures), and
  the spools need Filament DB and its bridge (without them Dockside shows none). The first
  printer's Dockside checkout is at this version since 2026-12-21, put there by hand. — 2026-12-21
