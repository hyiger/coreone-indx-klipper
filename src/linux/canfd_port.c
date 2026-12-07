// Raw CAN FD port on linux via a (pseudo-tty) device
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// This makes it possible to run the CAN FD port code against simulated
// devices.  The device is named by the CANFD_PORT_DEVICE environment
// variable.  Each frame is transferred (in both directions) as a four
// byte identifier (least significant byte first), a one byte data
// length, and the data.

#define _GNU_SOURCE
#include <fcntl.h> // open
#include <stdlib.h> // getenv
#include <string.h> // memcpy
#include <termios.h> // tcsetattr
#include <unistd.h> // write
#include "board/canfd_port.h" // canfd_port_note_rx
#include "board/misc.h" // timer_read_time
#include "command.h" // shutdown
#include "internal.h" // report_errno
#include "sched.h" // DECL_TASK

#define CP_DEFAULT_DEVICE "/tmp/klipper_canfd"
#define CP_HEADER 5
#define CP_POLL_US 500

static int cp_fd = -1;
static struct timer cp_timer;
static struct task_wake cp_wake;
static uint8_t cp_buf[2 * (CP_HEADER + CANFD_PORT_DATA_MAX)];
static uint16_t cp_count;

// The linux mcu has no event for incoming data - check for it regularly
static uint_fast8_t
cp_poll_event(struct timer *t)
{
    sched_wake_task(&cp_wake);
    cp_timer.waketime += timer_from_us(CP_POLL_US);
    return SF_RESCHEDULE;
}

void
canfd_port_hw_setup(uint32_t bitrate)
{
    if (cp_fd >= 0)
        return;
    char *name = getenv("CANFD_PORT_DEVICE");
    if (!name)
        name = CP_DEFAULT_DEVICE;
    int fd = open(name, O_RDWR | O_NOCTTY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) {
        report_errno("canfd_port open", fd);
        shutdown("Unable to open canfd_port device");
    }
    struct termios ti;
    memset(&ti, 0, sizeof(ti));
    if (!tcgetattr(fd, &ti)) {
        cfmakeraw(&ti);
        tcsetattr(fd, TCSANOW, &ti);
    }
    cp_fd = fd;
    cp_count = 0;
    cp_timer.func = cp_poll_event;
    cp_timer.waketime = timer_read_time() + timer_from_us(CP_POLL_US);
    sched_add_timer(&cp_timer);
}

int
canfd_port_hw_send(uint32_t id, const uint8_t *data, uint_fast8_t len)
{
    if (cp_fd < 0 || len > CANFD_PORT_DATA_MAX)
        return -1;
    uint8_t buf[CP_HEADER + CANFD_PORT_DATA_MAX];
    buf[0] = id;
    buf[1] = id >> 8;
    buf[2] = id >> 16;
    buf[3] = id >> 24;
    buf[4] = len;
    memcpy(&buf[CP_HEADER], data, len);
    int ret = write(cp_fd, buf, CP_HEADER + len);
    return ret == CP_HEADER + len ? 0 : -1;
}

uint32_t
canfd_port_hw_status(void)
{
    return 0;
}

void
canfd_port_hw_task(void)
{
    if (!sched_check_wake(&cp_wake) || cp_fd < 0)
        return;
    int ret = read(cp_fd, &cp_buf[cp_count], sizeof(cp_buf) - cp_count);
    if (ret <= 0)
        return;
    cp_count += ret;
    uint_fast16_t pos = 0;
    while (cp_count - pos >= CP_HEADER) {
        uint8_t *p = &cp_buf[pos];
        uint_fast8_t len = p[4];
        if (len > CANFD_PORT_DATA_MAX) {
            // Framing is lost - there is no way to find it again
            canfd_port_note_lost();
            pos = cp_count;
            break;
        }
        if (cp_count - pos < CP_HEADER + len)
            break;
        uint32_t id = p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24);
        canfd_port_note_rx(id, &p[CP_HEADER], len);
        pos += CP_HEADER + len;
    }
    cp_count -= pos;
    if (cp_count)
        memmove(cp_buf, &cp_buf[pos], cp_count);
}
DECL_TASK(canfd_port_hw_task);

void
canfd_port_hw_shutdown(void)
{
    // The timer list is cleared on shutdown - the port is setup again
    // when it is next configured
    if (cp_fd >= 0)
        close(cp_fd);
    cp_fd = -1;
}
DECL_SHUTDOWN(canfd_port_hw_shutdown);
