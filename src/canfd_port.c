// Raw CAN FD port - forwards frames between the host and a CAN FD bus
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// The xBuddy extension board of the Prusa Core One connects a CAN FD
// bus ("PUB CAN") with devices that speak Cyphal/CAN, such as the
// contactless tool offset sensor.  The protocol is handled on the
// host - the code here only forwards frames (and notes the time at
// which each one arrived).

#include <string.h> // memcpy
#include "basecmd.h" // oid_alloc
#include "board/canfd_port.h" // canfd_port_hw_setup
#include "board/irq.h" // irq_disable
#include "board/misc.h" // timer_read_time
#include "command.h" // DECL_COMMAND
#include "sched.h" // DECL_TASK

// The size of the receive queue (a power of two)
#define RX_QUEUE 4
// The largest chunk of frame data that is sent in one message
#define RX_CHUNK 32

struct canfd_rx {
    uint32_t clock, id;
    uint8_t len;
    uint8_t data[CANFD_PORT_DATA_MAX];
};

struct canfd_port {
    uint8_t oid, rx_offset;
    uint32_t rx_lost, tx_dropped;
};

static struct task_wake canfd_port_wake;
static struct canfd_port *canfd_port;
static struct canfd_rx rx_queue[RX_QUEUE];
static volatile uint8_t rx_push, rx_pull;

void
canfd_port_note_lost(void)
{
    struct canfd_port *cp = canfd_port;
    if (cp)
        cp->rx_lost++;
}

void
canfd_port_note_dropped(uint_fast8_t count)
{
    irqstatus_t flag = irq_save();
    struct canfd_port *cp = canfd_port;
    if (cp)
        cp->tx_dropped += count;
    irq_restore(flag);
}

void
canfd_port_note_rx(uint32_t id, const void *data, uint_fast8_t len)
{
    uint32_t clock = timer_read_time();
    uint_fast8_t push = rx_push;
    if (!canfd_port || (uint8_t)(push - rx_pull) >= RX_QUEUE
        || len > CANFD_PORT_DATA_MAX) {
        canfd_port_note_lost();
        return;
    }
    struct canfd_rx *rx = &rx_queue[push % RX_QUEUE];
    rx->clock = clock;
    rx->id = id;
    rx->len = len;
    memcpy(rx->data, data, len);
    rx_push = push + 1;
    sched_wake_task(&canfd_port_wake);
}

// Forward received frames to the host
void
canfd_port_task(void)
{
    if (!sched_check_wake(&canfd_port_wake))
        return;
    struct canfd_port *cp = canfd_port;
    uint_fast8_t pull = rx_pull;
    if (!cp || pull == rx_push)
        return;
    // Send one message at a time (so as not to flood the transmit buffer)
    struct canfd_rx *rx = &rx_queue[pull % RX_QUEUE];
    uint_fast8_t offset = cp->rx_offset, count = rx->len - offset;
    if (count > RX_CHUNK)
        count = RX_CHUNK;
    sendf("canfd_port_rx oid=%c clock=%u id=%u len=%c offset=%c data=%*s"
          , cp->oid, rx->clock, rx->id, rx->len, offset
          , count, &rx->data[offset]);
    offset += count;
    if (offset >= rx->len) {
        offset = 0;
        rx_pull = pull + 1;
    }
    cp->rx_offset = offset;
    sched_wake_task(&canfd_port_wake);
}
DECL_TASK(canfd_port_task);

void
command_config_canfd_port(uint32_t *args)
{
    if (canfd_port)
        shutdown("canfd_port already configured");
    struct canfd_port *cp = oid_alloc(args[0], command_config_canfd_port
                                      , sizeof(*cp));
    cp->oid = args[0];
    canfd_port_hw_setup(args[1]);
    canfd_port = cp;
}
DECL_COMMAND(command_config_canfd_port, "config_canfd_port oid=%c bitrate=%u");

static int
check_fd_length(uint_fast8_t len)
{
    if (len <= 8)
        return 1;
    if (len <= 24)
        return !(len % 4);
    return len == 32 || len == 48 || len == 64;
}

void
command_canfd_port_send(uint32_t *args)
{
    oid_lookup(args[0], command_config_canfd_port);
    uint_fast8_t len = args[2];
    uint8_t *data = command_decode_ptr(args[3]);
    if (!check_fd_length(len))
        shutdown("Invalid canfd_port frame length");
    int ret = canfd_port_hw_send(args[1], data, len);
    if (ret < 0)
        canfd_port_note_dropped(1);
}
DECL_COMMAND(command_canfd_port_send, "canfd_port_send oid=%c id=%u data=%*s");

void
command_query_canfd_port_status(uint32_t *args)
{
    uint8_t oid = args[0];
    struct canfd_port *cp = oid_lookup(oid, command_config_canfd_port);
    irq_disable();
    uint32_t rx_lost = cp->rx_lost, tx_dropped = cp->tx_dropped;
    irq_enable();
    sendf("canfd_port_status oid=%c rx_lost=%u tx_dropped=%u hw_status=%u"
          , oid, rx_lost, tx_dropped, canfd_port_hw_status());
}
DECL_COMMAND(command_query_canfd_port_status,
             "query_canfd_port_status oid=%c");

void
canfd_port_reset(void)
{
    canfd_port = NULL;
    rx_pull = rx_push;
}
DECL_SHUTDOWN(canfd_port_reset);
