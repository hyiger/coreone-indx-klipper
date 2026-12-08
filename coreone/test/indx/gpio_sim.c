// A GPIO chip and a little machine for the Klipper "linux process"
// micro-controller, for tests without hardware
//
// Loaded with LD_PRELOAD, this stands in for /dev/gpiochip0.  The
// lines are the motors and end stops of a CoreXY printer:
//
//   1/2  step/dir of motor A (stepper_x)   9   X stop
//   3/4  step/dir of motor B (stepper_y)   10  Y stop
//   5/6  step/dir of Z                     11-14 enable of A, B, Z, extruder
//   7/8  step/dir of the extruder          15+ outputs without function
//
// The steps move a head that can not leave its frame: a step against a
// stop is lost and raises that axis' stop line, the way a stalled motor
// does with sensorless homing.  Everything is kept in a file that the
// test maps as well (see machine_sim.py) - named by GPIO_SIM_STATE.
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
#define SIM_MAGIC 0x494e4458

enum { LINE_A_STEP=1, LINE_A_DIR, LINE_B_STEP, LINE_B_DIR, LINE_Z_STEP,
       LINE_Z_DIR, LINE_E_STEP, LINE_E_DIR, LINE_X_STOP, LINE_Y_STOP,
       LINE_A_ENABLE, LINE_B_ENABLE, LINE_Z_ENABLE, LINE_E_ENABLE };

// The layout is known to machine_sim.py
struct sim_state {
    int32_t magic;
    int32_t out_level[MAX_LINES];
    int32_t in_level[MAX_LINES];
    // Steps that were asked for
    int32_t steps_a, steps_b, steps_z, steps_e;
    // Where the motors are - these two give the place of the head, in
    // half steps: x2 = pos_a + pos_b, y2 = pos_a - pos_b
    int32_t pos_a, pos_b;
    int32_t lost_steps;
    int32_t stall_x, stall_y;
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
};

static struct sim_state *state;
static struct sim_state no_state;
static int chip_fd = -1;
// The line of a file descriptor, plus one
static int8_t fd_line[MAX_FDS];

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
}

// One step of motor A or B
static void
move_head(int32_t step_a, int32_t step_b)
{
    struct sim_state *s = state;
    int32_t a = s->pos_a + step_a, b = s->pos_b + step_b;
    int32_t old_x2 = s->pos_a + s->pos_b, old_y2 = s->pos_a - s->pos_b;
    int32_t x2 = a + b, y2 = a - b, y2_min = s->y2_min, i;
    for (i = 0; i < s->dock_count && i < MAX_DOCKS; i++) {
        int32_t d = x2 - s->dock_x2[i];
        if (d >= -s->dock_window2 && d <= s->dock_window2)
            y2_min = s->dock_y2[i];
    }
    // A motor step moves the head diagonally, so a head that runs along
    // a stop needs half a step of room
    if ((x2 < s->x2_min - 1 && x2 < old_x2)
        || (x2 > s->x2_max + 1 && x2 > old_x2)) {
        s->stall_x = 1;
        s->lost_steps++;
        return;
    }
    if ((y2 < y2_min - 1 && y2 < old_y2)
        || (y2 > s->y2_max + 1 && y2 > old_y2)) {
        s->stall_y = 1;
        s->lost_steps++;
        return;
    }
    s->pos_a = a;
    s->pos_b = b;
    s->stall_x = s->stall_y = 0;
}

static void
set_line(int line, int value)
{
    struct sim_state *s = state;
    int rising = value && !s->out_level[line];
    s->out_level[line] = value;
    if (!rising)
        return;
    switch (line) {
    case LINE_A_STEP: {
        int32_t dir = s->out_level[LINE_A_DIR] ? 1 : -1;
        s->steps_a += dir;
        move_head(dir, 0);
        break;
    }
    case LINE_B_STEP: {
        int32_t dir = s->out_level[LINE_B_DIR] ? 1 : -1;
        s->steps_b += dir;
        move_head(0, dir);
        break;
    }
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
    if (line == LINE_X_STOP)
        return state->stall_x;
    if (line == LINE_Y_STOP)
        return state->stall_y;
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
            set_line(fd_line[fd] - 1, data->values[0]);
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


/****************************************************************
 * A clock that does not count the time the process was kept waiting
 ****************************************************************/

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

static int64_t lost_ns, last_real_ns, last_read_ns, wake_ns;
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
    if (have_wake) {
        // The first look at the clock after the timer was due
        if (now >= wake_ns) {
            late = now - wake_ns - WAKE_SLACK_NS;
            have_wake = 0;
        }
    } else if (!did_sleep) {
        late = now - last_read_ns - RUN_SLACK_NS;
    }
    if (late > now - last_read_ns)
        late = now - last_read_ns;
    if (late > 0 && motors_enabled()) {
        lost_ns += late;
        now -= late;
        if (state) {
            state->clock_lost_us += late / 1000;
            state->clock_lost_count++;
        }
    }
    if (state) {
        state->clock_lag_us = lost_ns / 1000;
        state->clock_read_us = (uint32_t)(real / 1000);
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
        real_settime = dlsym(RTLD_NEXT, "timer_settime");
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
