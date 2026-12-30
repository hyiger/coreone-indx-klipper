// A GPIO chip and a little machine for the Klipper "linux process"
// micro-controller, for tests without hardware
//
// Loaded with LD_PRELOAD, this stands in for /dev/gpiochip0.  The
// lines are the motors and end stops of a CoreXY printer:
//
//   1/2  step/dir of motor A (stepper_x)   9   stall of motor A
//   3/4  step/dir of motor B (stepper_y)   10  stall of motor B
//   5/6  step/dir of Z                     11-14 enable of A, B, Z, extruder
//   7/8  step/dir of the extruder          15+ outputs without function
//   40   an output that is high while klippy measures with one motor:
//        a test may have that blind the stall lines, or move the stops
//        (below); a head that the home of X moves is not moved then
//
// The steps move a head that can not leave its frame.  A motor that is
// held up by a stop falls behind what it was asked for, the way a rotor
// falls behind the field, and pulls on the head with a force that grows
// with that distance.  (So a motor that pushes the head against a stop
// alone moves it along that stop until the other one holds as much, and
// a head that was left pressed against a stop still runs along it.)
// The stall line of a motor rises when the distance has grown by
// "stall_load" steps within its last few steps - the way the driver of
// a stalled motor signals with sensorless homing; the line of a motor
// that stands is low.  A motor that is behind by more than half an
// electrical cycle gives way: it is then in step again a whole cycle
// back, and the head jumps back with it.  So steps are only ever lost
// by the cycle, and a motor that stands on a given phase is on a grid
// of places that does not move.  A head that was moved while the motors
// were off is pulled to the nearest of those places when they are
// switched on.
//
// Everything is kept in a file that the test maps as well (see
// machine_sim.py) - named by GPIO_SIM_STATE.
//
// The micro-controller makes its steps in real time and gives up when
// it is late by more than a millisecond ("Stepper too far in past").  A
// process on a busy machine is easily kept waiting for longer, so the
// clock of the micro-controller is taken over as well: time that it
// spent waiting for the processor is not counted at first, and made up
// for by a clock that runs a little fast afterwards.  That is only
// done while a motor is enabled: a clock that stood still while the
// host measured its pace (when it connects) leaves the host with a
// wrong pace, and with commands that arrive late ("Timer too close").
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#define _GNU_SOURCE
#include <dlfcn.h> // dlsym
#include <fcntl.h> // open
#include <poll.h> // ppoll
#include <signal.h> // sigset_t
#include <time.h> // clock_gettime
#include <stdarg.h> // va_arg
#include <stdint.h> // int32_t
#include <stdio.h> // fprintf
#include <stdlib.h> // getenv
#include <string.h> // strcmp
#include <sys/mman.h> // mmap
#include <unistd.h> // ftruncate
#include <linux/gpio.h> // GPIO_GET_LINEHANDLE_IOCTL

#define CHIP_NAME "/dev/gpiochip0"
#define MAX_LINES 64
#define MAX_FDS 1024
#define MAX_DOCKS 8
#define MAX_BLOCKS 4
#define SIM_MAGIC 0x494e4458

enum { LINE_A_STEP=1, LINE_A_DIR, LINE_B_STEP, LINE_B_DIR, LINE_Z_STEP,
       LINE_Z_DIR, LINE_E_STEP, LINE_E_DIR, LINE_A_STALL, LINE_B_STALL,
       LINE_A_ENABLE, LINE_B_ENABLE, LINE_Z_ENABLE, LINE_E_ENABLE,
       LINE_BLIND=40 };
// Steps of an electrical cycle, if the test does not give them
#define DEFAULT_CYCLE_STEPS 16

// The layout is known to machine_sim.py
#define CLOCK_TRACE_SIZE 256
#define STEP_LOG_SIZE 8192
// A look at the clock: the first one after the timer was due, one
// before it was due, one with no timer set and no sleep since the look
// before, and one with no timer set after a sleep (the only one of
// which no time is taken for lost).  And whether there was a sleep.
enum { CT_WAKE = 1, CT_EARLY, CT_RUN, CT_SLEPT, CT_DID_SLEEP = 16 };

struct sim_state {
    int32_t magic;
    int32_t out_level[MAX_LINES];
    int32_t in_level[MAX_LINES];
    // Steps that were asked for
    int32_t steps_a, steps_b, steps_z, steps_e;
    // Where the motors are - these two give the place of the head, in
    // half steps: x2 = pos_a + pos_b, y2 = pos_a - pos_b
    int32_t pos_a, pos_b;
    // Steps of a motor that a stop held up
    int32_t lost_steps;
    int32_t stall_a, stall_b;
    // The frame, and the docks: within dock_window2 of dock_x2 the
    // head only gets as far as dock_y2
    int32_t x2_min, x2_max, y2_min, y2_max;
    int32_t dock_count, dock_window2;
    int32_t dock_x2[MAX_DOCKS], dock_y2[MAX_DOCKS];
    // The clock: time that was not counted, and how often
    int32_t clock_lost_us, clock_lost_count;
    // ... and how far it was behind when it was last read (the real
    // time of that in microseconds, the lower 32 bits)
    int32_t clock_lag_us, clock_read_us;
    // A motor that nothing holds up is at steps_a + off_a (off_a changes
    // by a cycle when it gives way)
    int32_t off_a, off_b;
    // Steps of an electrical cycle, how much the load of a motor has to
    // grow for its stall line to rise, and how much later than that it
    // may be (the line then rises up to this many steps late, at random)
    int32_t cycle_steps, stall_load, stall_jitter;
    // Not zero: the drivers start anew with the micro-controller, on the
    // phase that it counts as zero (and their motors go to the nearest
    // place for that) - what drivers without a phase register do when
    // they are powered up.  Zero: they stay as they are.
    int32_t drivers_restart;
    // Not zero: the next time that line 40 rises the stall lines stay
    // low for as long as it is high (and this is zero again)
    int32_t blind_once;
    // While line 40 is high the low stop of X and the high stop of Y
    // are further out by this much (nearer, if negative): one motor
    // does not find the stops of a printer where two do
    int32_t single_x2, single_y2;
    // Not zero: the home of X moves the head along the low stop of X,
    // towards the high stop of Y, by up to this many cycles at random
    // (see slide_along_stop() below).  And the cycles that it has
    // moved it by, in all.
    int32_t home_slide, home_slid;
    // The last looks at the clock that were taken with a motor on (how
    // many there were in all, and of each: by how many microseconds
    // the clock had gone on since the look before, how many were not
    // counted, and what was known, CT_*) - for a test to tell why the
    // micro-controller found itself late
    int32_t clock_trace_count;
    int32_t clock_trace[CLOCK_TRACE_SIZE][3];
    // What stands in the frame and stops the head as the frame does
    // (the walls of the waste bin, for a head with a nozzle): the head
    // does not get into x2_min..x2_max, y2_min..y2_max of a block
    int32_t block_count;
    int32_t block[MAX_BLOCKS][4];
    // Not zero: the stall lines are high whatever the motors do (stall
    // outputs that are not set up)
    int32_t stall_stuck;
    // The Linux MCU execs a fresh process image on FIRMWARE_RESTART.
    int32_t mcu_starts;
    // The live simulator (COREONE_SIMULATOR) makes late steps in a burst.
    // Until when all steps that were due are made (CLOCK_MONOTONIC, the
    // lower 32 bits of the microseconds), how many steps there were in
    // all, and of the last ones: when each was due (seconds, and
    // microseconds), and pos_a, pos_b, steps_z and steps_e before it
    int32_t steps_until_us, step_count;
    int32_t step_log[STEP_LOG_SIZE][6];
};

static struct sim_state *state;
static struct sim_state no_state;
static int chip_fd = -1;
// The line of a file descriptor, plus one
static int8_t fd_line[MAX_FDS];

// The multiple of a cycle that is nearest to a place
static int32_t
nearest_cycle(int32_t pos, int32_t cycle)
{
    int32_t rem = pos % cycle;
    if (rem < 0)
        rem += cycle;
    return pos - rem + (rem * 2 >= cycle ? cycle : 0);
}

static void
sim_init(void)
{
    if (state)
        return;
    state = &no_state;
    char *name = getenv("GPIO_SIM_STATE");
    if (!name)
        return;
    int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
    int fd = real_open(name, O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "gpio_sim: unable to open %s\n", name);
        return;
    }
    void *p = mmap(NULL, sizeof(*state), PROT_READ | PROT_WRITE, MAP_SHARED
                   , fd, 0);
    if (p == MAP_FAILED) {
        fprintf(stderr, "gpio_sim: unable to map %s\n", name);
        return;
    }
    state = p;
    state->mcu_starts++;
    if (state->drivers_restart) {
        // The steps that the micro-controller counts start at zero
        int32_t cycle = (state->cycle_steps > 0 ? state->cycle_steps
                         : DEFAULT_CYCLE_STEPS);
        state->off_a = nearest_cycle(state->pos_a, cycle) - state->steps_a;
        state->off_b = nearest_cycle(state->pos_b, cycle) - state->steps_b;
    }
}

// A restarted Linux MCU reconnects to the extension before it opens
// its first GPIO. Signal the virtual power cycle at exec time, before
// the board starts talking on the bus. Keep the test suites lazy.
static void __attribute__((constructor))
sim_power_on(void)
{
    if (getenv("INDX_SIM_POWER_ON"))
        sim_init();
}

// Move the head by a step of motor A, of motor B or of both, if the
// frame lets it
static int
try_move(int32_t step_a, int32_t step_b)
{
    struct sim_state *s = state;
    int32_t a = s->pos_a + step_a, b = s->pos_b + step_b;
    int32_t old_x2 = s->pos_a + s->pos_b, old_y2 = s->pos_a - s->pos_b;
    int32_t x2 = a + b, y2 = a - b, y2_min = s->y2_min, i;
    int32_t x2_min = s->x2_min, y2_max = s->y2_max;
    if (s->out_level[LINE_BLIND]) {
        x2_min -= s->single_x2;
        y2_max += s->single_y2;
    }
    for (i = 0; i < s->dock_count && i < MAX_DOCKS; i++) {
        int32_t d = x2 - s->dock_x2[i];
        if (d >= -s->dock_window2 && d <= s->dock_window2)
            y2_min = s->dock_y2[i];
    }
    // A motor step moves the head diagonally, so a head that runs along
    // a stop needs half a step of room
    if ((x2 < x2_min - 1 && x2 < old_x2)
        || (x2 > s->x2_max + 1 && x2 > old_x2))
        return 0;
    if ((y2 < y2_min - 1 && y2 < old_y2)
        || (y2 > y2_max + 1 && y2 > old_y2))
        return 0;
    for (i = 0; i < s->block_count && i < MAX_BLOCKS; i++) {
        int32_t *bl = s->block[i];
        // (a head that is in a block - a test put it there - gets out)
        if (x2 > bl[0] && x2 < bl[1] && y2 > bl[2] && y2 < bl[3]
            && !(old_x2 > bl[0] && old_x2 < bl[1]
                 && old_y2 > bl[2] && old_y2 < bl[3]))
            return 0;
    }
    s->pos_a = a;
    s->pos_b = b;
    return 1;
}

// How far motor A (0) or B (1) is behind what it was asked for
static int32_t
motor_lag(int motor)
{
    struct sim_state *s = state;
    if (motor)
        return s->steps_b + s->off_b - s->pos_b;
    return s->steps_a + s->off_a - s->pos_a;
}

// The head goes where the two motors pull it: as long as there is a
// move the frame allows that brings them closer to what they were
// asked for (by the sum of the squares), it makes the best such move
static void
settle(void)
{
    static const int8_t moves[8][2] = {
        { 1, 0 }, { -1, 0 }, { 0, 1 }, { 0, -1 },
        { 1, 1 }, { -1, -1 }, { 1, -1 }, { -1, 1 } };
    struct sim_state *s = state;
    for (;;) {
        int32_t lag_a = motor_lag(0), lag_b = motor_lag(1);
        int32_t best = -1, best_gain = 0, i;
        if (!lag_a && !lag_b)
            return;
        for (i = 0; i < 8; i++) {
            int32_t da = moves[i][0], db = moves[i][1];
            int32_t gain = 2 * (lag_a * da + lag_b * db) - da * da - db * db;
            if (gain <= best_gain)
                continue;
            // (try_move changes the place only if it may)
            int32_t pos_a = s->pos_a, pos_b = s->pos_b;
            if (!try_move(da, db))
                continue;
            s->pos_a = pos_a;
            s->pos_b = pos_b;
            best = i;
            best_gain = gain;
        }
        if (best < 0)
            return;
        try_move(moves[best][0], moves[best][1]);
    }
}

// A motor counts as turning if its last step was within this time
#define STALL_HOLD_NS 50000000LL
// The steps of a motor over which its load is compared
#define STALL_WINDOW 4
#define DEFAULT_STALL_LOAD 2
#ifdef COREONE_SIMULATOR
// The long-running simulator replays late GPIO pulses in scheduled order.
// Keep it on the same monotonic clock as Klippy, including across VM stalls.
static int64_t
motor_time(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000000000LL + ts.tv_nsec;
}
#else
static int64_t last_read_ns;
static int64_t
motor_time(void)
{
    return last_read_ns ? last_read_ns : 1;
}
#endif
static int64_t step_ns[2];
// How far behind each motor was after its last steps (in the direction
// it goes), and how many more steps a new stall is noted late (if the
// test asks for that; -1 without a stall)
static int32_t load_hist[2][STALL_WINDOW], load_dir[2], stall_wait[2];
static uint32_t stall_rnd = 12345;

static int
motor_turns(int motor)
{
    return step_ns[motor] && motor_time() - step_ns[motor] <= STALL_HOLD_NS;
}

// When an axis homes a printer looks at the stall of one motor only,
// and until that is noted the two motors can move the head along the
// stop that it stands at: on a first printer the home of X left the
// head up to 3.4mm nearer to the stop of Y.  So, if the test asks for
// it: when the stall line of motor A rises with the head run into the
// low stop of X by both motors, each of them is in step again some
// cycles further along that stop (as far as the frame lets it).
static void
slide_along_stop(int motor)
{
    struct sim_state *s = state;
    int32_t cycle = s->cycle_steps > 0 ? s->cycle_steps : DEFAULT_CYCLE_STEPS;
    if (motor || s->home_slide <= 0 || s->out_level[LINE_BLIND]
        || !motor_turns(1) || s->pos_a + s->pos_b > s->x2_min + 1)
        return;
    stall_rnd = stall_rnd * 1103515245 + 12345;
    int32_t cycles = (stall_rnd >> 16) % (s->home_slide + 1);
    while (cycles > 0
           && s->pos_a - s->pos_b + 2 * cycles * cycle > s->y2_max)
        cycles--;
    s->pos_a += cycles * cycle;
    s->off_a += cycles * cycle;
    s->pos_b -= cycles * cycle;
    s->off_b -= cycles * cycle;
    s->home_slid += cycles;
}

// One step of motor A (0) or B (1)
static void
motor_step(int motor, int32_t dir)
{
    struct sim_state *s = state;
    int32_t cycle = s->cycle_steps > 0 ? s->cycle_steps : DEFAULT_CYCLE_STEPS;
    int32_t need = s->stall_load > 0 ? s->stall_load : DEFAULT_STALL_LOAD;
    int32_t *hist = load_hist[motor], i;
    if (!s->out_level[motor ? LINE_B_ENABLE : LINE_A_ENABLE]) {
        // The driver counts it, but the motor has no current.  (The first
        // step of a move may come a moment before the motor is switched
        // on.)
        if (motor)
            s->steps_b += dir;
        else
            s->steps_a += dir;
        return;
    }
    if (dir != load_dir[motor] || !motor_turns(motor)) {
        // It sets off
        for (i = 0; i < STALL_WINDOW; i++)
            hist[i] = abs(motor_lag(motor));
        load_dir[motor] = dir;
        stall_wait[motor] = -1;
    }
    step_ns[motor] = motor_time();
    if (motor)
        s->steps_b += dir;
    else
        s->steps_a += dir;
    settle();
    int32_t lag = motor_lag(motor), load = abs(lag), low = load;
    for (i = 0; i < STALL_WINDOW; i++)
        if (hist[i] < low)
            low = hist[i];
    for (i = 0; i < STALL_WINDOW - 1; i++)
        hist[i] = hist[i + 1];
    hist[STALL_WINDOW - 1] = load;
    int32_t *stall = motor ? &s->stall_b : &s->stall_a;
    if (load - low >= need) {
        s->lost_steps++;
        if (stall_wait[motor] < 0) {
            stall_rnd = stall_rnd * 1103515245 + 12345;
            stall_wait[motor] = 0;
            if (s->stall_jitter > 0)
                stall_wait[motor] = (stall_rnd >> 16) % (s->stall_jitter + 1);
        } else if (stall_wait[motor] > 0) {
            stall_wait[motor]--;
        }
        int32_t was_stalled = *stall;
        *stall = !stall_wait[motor];
        if (*stall && !was_stalled)
            slide_along_stop(motor);
    } else {
        stall_wait[motor] = -1;
        *stall = 0;
    }
    if (load > cycle / 2) {
        // It gives way, and falls back to where it is in step again
        int32_t *off = motor ? &s->off_b : &s->off_a;
        *off -= lag > 0 ? cycle : -cycle;
        settle();
        for (i = 0; i < STALL_WINDOW; i++)
            hist[i] = abs(motor_lag(motor));
    }
}

// Motors that are switched on: each rotor goes to the nearest place
// that fits the phase of its driver.  (The head may have been moved by
// hand meanwhile, to anywhere.)
static void
motors_switched_on(void)
{
    struct sim_state *s = state;
    int32_t cycle = s->cycle_steps > 0 ? s->cycle_steps : DEFAULT_CYCLE_STEPS;
    s->off_a -= nearest_cycle(motor_lag(0), cycle);
    s->off_b -= nearest_cycle(motor_lag(1), cycle);
    settle();
    step_ns[0] = step_ns[1] = 0;
}

#ifdef COREONE_SIMULATOR
static void
log_step(uint32_t due)
{
    struct sim_state *s = state;
    uint32_t count = s->step_count;
    int32_t *e = s->step_log[count % STEP_LOG_SIZE];
    int64_t now_us = motor_time() / 1000;
    int64_t due_us = now_us - (int32_t)((uint32_t)now_us - due);
    e[0] = due_us / 1000000;
    e[1] = due_us % 1000000;
    e[2] = s->pos_a;
    e[3] = s->pos_b;
    e[4] = s->steps_z;
    e[5] = s->steps_e;
    s->step_count = count + 1;
}
#endif

// The stall lines are kept low (see "blind_once")
static int stall_blind;

static void
set_line(int line, int value)
{
    struct sim_state *s = state;
    int rising = value && !s->out_level[line];
    s->out_level[line] = value;
    if (line == LINE_BLIND) {
        stall_blind = rising && s->blind_once;
        if (rising)
            s->blind_once = 0;
    }
    if (!rising)
        return;
    switch (line) {
    case LINE_A_STEP: {
        motor_step(0, s->out_level[LINE_A_DIR] ? 1 : -1);
        break;
    }
    case LINE_B_STEP: {
        motor_step(1, s->out_level[LINE_B_DIR] ? 1 : -1);
        break;
    }
    case LINE_A_ENABLE:
    case LINE_B_ENABLE:
        motors_switched_on();
        break;
    case LINE_Z_STEP:
        s->steps_z += s->out_level[LINE_Z_DIR] ? 1 : -1;
        break;
    case LINE_E_STEP:
        s->steps_e += s->out_level[LINE_E_DIR] ? 1 : -1;
        break;
    }
}

static int
get_line(int line)
{
    if (line == LINE_A_STALL)
        return state->stall_stuck
            || (state->stall_a && motor_turns(0) && !stall_blind);
    if (line == LINE_B_STALL)
        return state->stall_stuck
            || (state->stall_b && motor_turns(1) && !stall_blind);
    return state->in_level[line];
}

int
access(const char *path, int mode)
{
    if (!strcmp(path, CHIP_NAME))
        return 0;
    int (*real_access)(const char *, int) = dlsym(RTLD_NEXT, "access");
    return real_access(path, mode);
}

int
open(const char *path, int flags, ...)
{
    va_list args;
    va_start(args, flags);
    mode_t mode = va_arg(args, mode_t);
    va_end(args);
    int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
    if (strcmp(path, CHIP_NAME))
        return real_open(path, flags, mode);
    sim_init();
    chip_fd = real_open("/dev/null", O_RDWR | O_CLOEXEC);
    return chip_fd;
}

int
close(int fd)
{
    if (fd >= 0 && fd < MAX_FDS)
        fd_line[fd] = 0;
    if (fd == chip_fd)
        chip_fd = -1;
    int (*real_close)(int) = dlsym(RTLD_NEXT, "close");
    return real_close(fd);
}

int
ioctl(int fd, unsigned long request, ...)
{
    va_list args;
    va_start(args, request);
    void *arg = va_arg(args, void *);
    va_end(args);
    if (fd >= 0 && fd == chip_fd && request == GPIO_GET_LINEHANDLE_IOCTL) {
        struct gpiohandle_request *req = arg;
        int line = req->lineoffsets[0];
        int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
        int line_fd = real_open("/dev/null", O_RDWR | O_CLOEXEC);
        if (line_fd < 0 || line_fd >= MAX_FDS || line >= MAX_LINES)
            return -1;
        fd_line[line_fd] = line + 1;
        if (req->flags & GPIOHANDLE_REQUEST_OUTPUT)
            set_line(line, req->default_values[0]);
        req->fd = line_fd;
        return 0;
    }
    if (fd >= 0 && fd < MAX_FDS && fd_line[fd]) {
        struct gpiohandle_data *data = arg;
        if (request == GPIOHANDLE_SET_LINE_VALUES_IOCTL) {
            int line = fd_line[fd] - 1;
#ifdef COREONE_SIMULATOR
            // (src/linux/gpio.c says when the step was due)
            if (data->values[0] && !state->out_level[line]
                && (line == LINE_A_STEP || line == LINE_B_STEP
                    || line == LINE_Z_STEP || line == LINE_E_STEP)) {
                uint32_t due;
                memcpy(&due, &data->values[4], sizeof(due));
                log_step(due);
            }
#endif
            set_line(line, data->values[0]);
            return 0;
        }
        if (request == GPIOHANDLE_GET_LINE_VALUES_IOCTL) {
            data->values[0] = get_line(fd_line[fd] - 1);
            return 0;
        }
    }
    int (*real_ioctl)(int, unsigned long, ...) = dlsym(RTLD_NEXT, "ioctl");
    return real_ioctl(fd, request, arg);
}


// The function of the C library that this file stands in front of.  A
// library may have several versions of one: dlsym() hands out one
// without saying which, and for timer_settime() on x86-64 that is the
// one from before glibc 2.3.3, to which a timer is a small number.  It
// sets the first timer of a process (number 0) and takes every other for
// none at all (EINVAL) - and the timer of a micro-controller that has
// restarted itself (FIRMWARE_RESTART: it runs its program anew in the
// same process) is the second.  So: the newest version first.
static void *
next_function(const char *name)
{
    static const char *const versions[] = {
        "GLIBC_2.34", "GLIBC_2.17", "GLIBC_2.3.3" };
    for (unsigned i = 0; i < sizeof(versions) / sizeof(versions[0]); i++) {
        void *func = dlvsym(RTLD_NEXT, name, versions[i]);
        if (func)
            return func;
    }
    return dlsym(RTLD_NEXT, name);
}


/****************************************************************
 * A clock that does not count the time the process was kept waiting
 ****************************************************************/

#ifndef COREONE_SIMULATOR
#define NSECS 1000000000LL
// How late a wake up may be, and how long the process may go without
// looking at the clock, before the time is taken for lost
#define WAKE_SLACK_NS 100000LL
#define RUN_SLACK_NS 500000LL
// Lost time is made up for afterwards, by a clock that is fast by one
// part in this many.  (Soon enough for the host not to take the clock
// for a slow one: it follows a clock that stays behind, and is then
// behind itself when the time is made up for.)
#define RECOVER_DIV 4

static int64_t lost_ns, last_real_ns, wake_ns;
static int have_wake, did_sleep;

static int
motors_enabled(void)
{
    struct sim_state *s = state;
    return s && (s->out_level[LINE_A_ENABLE] || s->out_level[LINE_B_ENABLE]
                 || s->out_level[LINE_Z_ENABLE]
                 || s->out_level[LINE_E_ENABLE]);
}

static int64_t
to_ns(const struct timespec *ts)
{
    return ts->tv_sec * NSECS + ts->tv_nsec;
}

static struct timespec
from_ns(int64_t ns)
{
    return (struct timespec){ .tv_sec = ns / NSECS, .tv_nsec = ns % NSECS };
}

int
clock_gettime(clockid_t clk, struct timespec *ts)
{
    static int (*real_gettime)(clockid_t, struct timespec *);
    if (!real_gettime)
        real_gettime = dlsym(RTLD_NEXT, "clock_gettime");
    int ret = real_gettime(clk, ts);
    if (ret || clk != CLOCK_MONOTONIC)
        return ret;
    int64_t real = to_ns(ts);
    if (!last_real_ns)
        last_read_ns = last_real_ns = real;
    int64_t gain = (real - last_real_ns) / RECOVER_DIV;
    lost_ns = gain >= lost_ns ? 0 : lost_ns - gain;
    last_real_ns = real;
    int64_t now = real - lost_ns, late = 0;
    int kind = did_sleep ? CT_SLEPT : CT_RUN, motors = motors_enabled();
    if (have_wake) {
        kind = CT_EARLY;
        // The first look at the clock after the timer was due
        if (now >= wake_ns) {
            late = now - wake_ns - WAKE_SLACK_NS;
            have_wake = 0;
            kind = CT_WAKE;
        }
    } else if (!did_sleep) {
        late = now - last_read_ns - RUN_SLACK_NS;
    }
    if (late > now - last_read_ns)
        late = now - last_read_ns;
    if (late <= 0 || !motors)
        late = 0;
    lost_ns += late;
    now -= late;
    if (state) {
        if (late) {
            state->clock_lost_us += late / 1000;
            state->clock_lost_count++;
        }
        state->clock_lag_us = lost_ns / 1000;
        state->clock_read_us = (uint32_t)(real / 1000);
    }
    if (state && motors) {
        int32_t *t = state->clock_trace[(uint32_t)state->clock_trace_count
                                        % CLOCK_TRACE_SIZE];
        t[0] = (now - last_read_ns) / 1000;
        t[1] = late / 1000;
        t[2] = kind | (did_sleep ? CT_DID_SLEEP : 0);
        state->clock_trace_count++;
    }
    did_sleep = 0;
    last_read_ns = now;
    *ts = from_ns(now);
    return 0;
}

int
timer_settime(timer_t timer, int flags, const struct itimerspec *new_value
              , struct itimerspec *old_value)
{
    static int (*real_settime)(timer_t, int, const struct itimerspec *
                               , struct itimerspec *);
    if (!real_settime)
        real_settime = next_function("timer_settime");
    struct itimerspec it = *new_value;
    int64_t wake = to_ns(&it.it_value);
    have_wake = 0;
    // A time far in the past stands for "at once"
    if (flags & TIMER_ABSTIME && last_real_ns
        && wake > last_read_ns - NSECS) {
        wake_ns = wake;
        have_wake = 1;
        // The real time at which the clock will show the wake time
        int64_t real = ((RECOVER_DIV * (wake + lost_ns) + last_real_ns)
                        / (RECOVER_DIV + 1));
        if ((real - last_real_ns) / RECOVER_DIV >= lost_ns)
            real = wake;
        it.it_value = from_ns(real);
    }
    return real_settime(timer, flags, &it, old_value);
}

// Waiting for input is not time that was lost
int
ppoll(struct pollfd *fds, nfds_t nfds, const struct timespec *timeout
      , const sigset_t *sigmask)
{
    static int (*real_ppoll)(struct pollfd *, nfds_t, const struct timespec *
                             , const sigset_t *);
    if (!real_ppoll)
        real_ppoll = dlsym(RTLD_NEXT, "ppoll");
    did_sleep = 1;
    return real_ppoll(fds, nfds, timeout, sigmask);
}
#else
// The micro-controller sets its timer when it has done all that was due,
// for what is due next.  A time in the far past stands for "at once":
// something new is due sooner than that.
int
timer_settime(timer_t timer, int flags, const struct itimerspec *new_value
              , struct itimerspec *old_value)
{
    static int (*real_settime)(timer_t, int, const struct itimerspec *
                               , struct itimerspec *);
    if (!real_settime)
        real_settime = next_function("timer_settime");
    const struct timespec *ts = &new_value->it_value;
    if (state) {
        uint32_t until = ts->tv_sec * 1000000LL + ts->tv_nsec / 1000;
        if (!ts->tv_sec) {
            uint32_t now = motor_time() / 1000;
            until = state->steps_until_us;
            if ((int32_t)(until - now) > 0)
                until = now;
        }
        state->steps_until_us = until;
    }
    return real_settime(timer, flags, new_value, old_value);
}
#endif
