// RS-485 "puppy" bus access on linux via a serial (or pseudo-tty) device
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// The device is expected to handle the RS-485 driver enable signal on
// its own (as usb adapters do).  It is named by the PUPPYBUS_DEVICE
// environment variable, which makes it possible to run the bus code
// against a simulated device attached to a pseudo-tty.

#define _GNU_SOURCE
#include <fcntl.h> // open
#include <poll.h> // poll
#include <stdlib.h> // getenv
#include <string.h> // memset
#include <termios.h> // tcsetattr
#include <unistd.h> // write
#include "board/misc.h" // timer_read_time
#include "board/puppybus.h" // puppybus_xfer_start
#include "command.h" // DECL_COMMAND
#include "internal.h" // report_errno
#include "sched.h" // shutdown

#define PB_DEFAULT_DEVICE "/tmp/klipper_puppybus"
#define PB_BUFSIZE 52

static int pb_fd = -1;
static uint32_t pb_byte_us;
static uint8_t px_active, px_count;
static uint32_t px_end_time;
static uint8_t px_rx[PUPPYBUS_RESP_MAX];

static speed_t
pb_lookup_speed(uint32_t baud)
{
    switch (baud) {
    case 9600: return B9600;
    case 19200: return B19200;
    case 38400: return B38400;
    case 57600: return B57600;
    case 115200: return B115200;
    case 230400: return B230400;
    }
    shutdown("Unsupported puppybus baud");
}

void
command_config_puppybus_bus(uint32_t *args)
{
    uint32_t baud = args[1];
    if (pb_fd >= 0)
        shutdown("puppybus already configured");
    speed_t speed = pb_lookup_speed(baud);
    char *name = getenv("PUPPYBUS_DEVICE");
    if (!name)
        name = PB_DEFAULT_DEVICE;
    int fd = open(name, O_RDWR | O_NOCTTY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) {
        report_errno("puppybus open", fd);
        shutdown("Unable to open puppybus device");
    }
    struct termios ti;
    memset(&ti, 0, sizeof(ti));
    int ret = tcgetattr(fd, &ti);
    if (!ret) {
        cfmakeraw(&ti);
        ti.c_cflag |= CLOCAL | CREAD;
        cfsetispeed(&ti, speed);
        cfsetospeed(&ti, speed);
        ret = tcsetattr(fd, TCSANOW, &ti);
    }
    if (ret < 0) {
        report_errno("puppybus termios", ret);
        close(fd);
        shutdown("Unable to setup puppybus device");
    }
    pb_byte_us = 10 * 1000000 / baud;
    pb_fd = fd;
}
DECL_COMMAND(command_config_puppybus_bus,
             "config_puppybus_bus de_pin=%u baud=%u de_tx_level=%u");

// Discard any stale input
static void
pb_drain(void)
{
    uint8_t buf[64];
    while (read(pb_fd, buf, sizeof(buf)) > 0)
        ;
}

// Send a request - returns the time at which it will have left the wire
static uint32_t
pb_send(const uint8_t *tx, uint_fast8_t len)
{
    pb_drain();
    int ret = write(pb_fd, tx, len);
    if (ret != len) {
        report_errno("puppybus write", ret);
        try_shutdown("Unable to write to puppybus device");
    }
    return timer_read_time() + timer_from_us(len * pb_byte_us);
}


/****************************************************************
 * Non-blocking transfers
 ****************************************************************/

void
puppybus_xfer_end(void)
{
    px_active = 0;
}

int
puppybus_xfer_start(const uint8_t *tx, uint_fast8_t len
                    , struct task_wake *wake)
{
    if (pb_fd < 0 || !len || len > PUPPYBUS_XFER_MAX)
        return -1;
    px_count = 0;
    px_end_time = pb_send(tx, len);
    px_active = 1;
    return 0;
}

int
puppybus_xfer_sent(uint32_t *end_time)
{
    *end_time = px_end_time;
    return px_active && !timer_is_before(timer_read_time(), px_end_time);
}

uint_fast8_t
puppybus_xfer_read(const uint8_t **rx)
{
    *rx = px_rx;
    if (!px_active)
        return 0;
    if (px_count < sizeof(px_rx)) {
        int ret = read(pb_fd, &px_rx[px_count], sizeof(px_rx) - px_count);
        if (ret > 0)
            px_count += ret;
    }
    return px_count;
}


/****************************************************************
 * Blocking transfers
 ****************************************************************/

// Wait up to 'us' microseconds for input
static int
pb_wait(uint32_t us)
{
    uint32_t end = timer_read_time() + timer_from_us(us);
    for (;;) {
        uint32_t cur = timer_read_time();
        if (!timer_is_before(cur, end))
            return 0;
        uint64_t ns = (uint64_t)(end - cur) * NSECS_PER_TICK;
        struct timespec ts = { .tv_sec = ns / NSECS, .tv_nsec = ns % NSECS };
        struct pollfd pfd = { .fd = pb_fd, .events = POLLIN };
        // The timer signal may interrupt the wait - if so, just retry
        if (ppoll(&pfd, 1, &ts, NULL) > 0)
            return 1;
    }
}

void
command_puppybus_txrx(uint32_t *args)
{
    uint8_t write_len = args[0];
    uint8_t *write = command_decode_ptr(args[1]);
    uint32_t read_timeout_us = args[2], gap_us = args[3];
    if (pb_fd < 0)
        shutdown("puppybus not configured");
    if (write_len > PB_BUFSIZE)
        shutdown("puppybus write too large");
    puppybus_xfer_end();
    pb_send(write, write_len);

    uint8_t buf[PB_BUFSIZE], count = 0;
    uint32_t timeout_us = read_timeout_us + write_len * pb_byte_us;
    while (count < sizeof(buf) && pb_wait(timeout_us)) {
        int ret = read(pb_fd, &buf[count], sizeof(buf) - count);
        if (ret <= 0)
            break;
        count += ret;
        timeout_us = gap_us;
    }
    sendf("puppybus_response read=%*s", count, buf);
}
DECL_COMMAND(command_puppybus_txrx,
             "puppybus_txrx write=%*s read_timeout=%u gap=%u");
DECL_CONSTANT("PUPPYBUS_TXRX_MAX", PB_BUFSIZE);

void
puppybus_shutdown(void)
{
    puppybus_xfer_end();
}
DECL_SHUTDOWN(puppybus_shutdown);
