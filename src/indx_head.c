// Polling of a Prusa INDX tool head over the RS-485 "puppy" bus
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// The head runs its stock firmware and is a Modbus RTU slave.  It
// regulates its induction heater on its own, so the code here only
// relays a block of "config" registers from the host and forwards the
// block of "status" registers back.  Load cell samples arrive through
// a Modbus fifo - they are fed to trigger_analog (for probing) and are
// forwarded to the host in sensor_bulk messages.  The samples of the
// accelerometer come through the same fifo and are forwarded as they
// are.
//
// The head does not turn its heater off when its master goes silent.
// The code here is therefore responsible for doing that - both when the
// host stops refreshing the config and when the mcu enters shutdown.
//
// The bus has other devices (the extension board, with the filament
// sensors of the tools), and it has one master.  So while the head is
// polled, the host hands what it wants to ask another device to the
// code here ("aux" requests), which sends it between two requests to
// the head.  One such request can be left here, to be sent when the
// host is gone (the "final" request).

#include <string.h> // memcpy
#include "basecmd.h" // oid_alloc
#include "board/gpio.h" // gpio_out_write
#include "board/irq.h" // irq_disable
#include "board/misc.h" // timer_read_time
#include "board/puppybus.h" // puppybus_xfer_start
#include "command.h" // DECL_COMMAND
#include "indx_proto.h" // indx_req_fifo
#include "sched.h" // DECL_TASK
#include "sensor_bulk.h" // sensor_bulk_report
#include "trigger_analog.h" // trigger_analog_update

enum { IS_IDLE, IS_WAIT };
enum {
    IR_FIFO, IR_STATUS, IR_CONFIG, IR_COUNT, IR_AUX = IR_COUNT, IR_FINAL
};
enum { AS_NONE, AS_PENDING, AS_SENT, AS_REPORT };
enum {
    IF_ACTIVE = 1<<0, IF_VALID = 1<<1, IF_DIRTY = 1<<2, IF_HEATING = 1<<3,
    IF_FIFO_NEXT = 1<<4, IF_STREAM = 1<<5, IF_HAS_RESET = 1<<6,
    IF_SAFE = 1<<7,
};
// Sensor specific error codes reported via trigger_analog
enum { IE_COMMS };

#define BYTES_PER_SAMPLE 8
#define BYTES_PER_ACCEL 4
// Load cell samples that are sent as a short message (see below)
#define LOADCELL_EARLY_REPORT (3 * BYTES_PER_SAMPLE)
// Bytes of a load cell message in the fifo (type, time, value)
#define LOADCELL_MSG_SIZE 9
#define CONFIG_SIZE (INDX_CONFIG_REGS * 2)
#define STATUS_SIZE (INDX_STATUS_REGS * 2)
// The largest request to another device, the largest answer of one, and
// how much of an answer fits in a message to the host
#define AUX_REQ_MAX INDX_REQ_MAX
#define AUX_RESP_MAX PUPPYBUS_RESP_MAX
#define AUX_MSG_MAX 40
// The longest that such an answer may take: the head is not asked
// for anything in that time
#define AUX_TIMEOUT_US 50000
// How long the bus is left alone before a request to another device and
// after its answer.  Modbus wants 3.5 characters of silence between two
// frames (152us at the rate of this bus).  A request to the head that
// follows the head's own answer at once is answered; on the first
// printer, some of those that followed an answer of the extension board
// at once were not.
#define AUX_GAP_US 300
// An answer that takes several messages is passed on one message at a
// time: this long after what the last answer of the head had to be
// reported, and this far apart.  (A console drops a message that its
// transmit buffer has no room for, and that of a serial port holds
// less than two of these.)  And only while nothing is asked of the head:
// its next answer may have load cell samples in it, and they have to
// find room as well.
#define AUX_REPORT_DELAY_US 500
#define AUX_REPORT_US 1500
// How often the final request is tried
#define AUX_FINAL_TRIES 3
// Result of a request to another device that was not sent (the others
// are the results of indx_resp_check)
#define AUX_NOT_SENT (-16)

// The accelerometer stream of a head (it has an oid of its own, for
// its sensor_bulk messages)
struct indx_head_accel {
    struct sensor_bulk sb;
    uint8_t oid, enabled;
    // What had been received when the fifo of the head was last emptied
    uint32_t sync_time;
    uint16_t sync_sequence;
    uint8_t sync_buffered;
};

struct indx_head {
    struct timer timer;
    uint32_t tick_ticks, poll_ticks, status_ticks, response_ticks;
    uint32_t max_duration;
    uint32_t next_poll, next_status, next_write, start_time, deadline;
    uint32_t heat_deadline, safe_deadline;
    uint8_t addr, flags, state, req, func, resp_addr, resp_max;
    uint8_t max_errors, config_seq, write_seq;
    // Consecutive failures of each type of request
    uint8_t error_count[IR_COUNT];
    // The head may hold a heater target (one was sent to it, and no
    // write of a zero target has been confirmed since)
    uint8_t hot, write_hot;
    uint8_t reset_asserted, safe_acked;
    // Set while the host is known to listen (see indx_head_keepalive)
    uint8_t report;
    uint32_t report_deadline;
    struct gpio_out reset_pin;
    uint32_t timeouts, bad_frames, exceptions;
    // The longest that an answer took since the host last asked
    uint32_t max_response;
    struct trigger_analog *ta;
    struct indx_head_accel *accel;
    struct sensor_bulk sb;
    uint8_t config[CONFIG_SIZE];
    // When the last transfer was found to be over
    uint32_t bus_free;
    // A request of the host to another device of the bus, and its answer
    // while that is passed on
    uint8_t aux_state, aux_id, aux_len, aux_rx_len, aux_rx_pos;
    int8_t aux_result;
    uint32_t aux_ticks, aux_clock, aux_report_time;
    uint8_t aux[AUX_REQ_MAX];
    uint8_t aux_rx[AUX_RESP_MAX];
    // The request that is sent when the host does not renew it in time
    // (final_due: how often it is still tried)
    uint8_t final_len, final_due, final_armed;
    uint32_t final_ticks, final_timeout, final_deadline;
    uint8_t final[AUX_REQ_MAX];
};

static struct task_wake indx_head_wake;

void command_config_indx_head(uint32_t *args);

// How often the config is rewritten when it has not changed
#define KEEPALIVE_US 1000000
// The same after a shutdown, when nothing else is sent.  The head's
// firmware restarts the head if the bus stays silent for 900ms; this
// keeps it (and with it the heat break fan control) running.
#define SAFE_KEEPALIVE_US 250000
// How long the head has to acknowledge "heater off" after a shutdown
// before it is held in reset instead
#define SAFE_TIMEOUT_US 250000


/****************************************************************
 * Request scheduling
 ****************************************************************/

// Timer that wakes the task when there is a transfer to check or start
static uint_fast8_t
indx_head_event(struct timer *timer)
{
    struct indx_head *ih = container_of(timer, struct indx_head, timer);
    uint32_t cur = ih->timer.waketime;
    if (ih->state != IS_IDLE || ih->aux_state == AS_REPORT
        || !timer_is_before(cur, ih->next_poll))
        sched_wake_task(&indx_head_wake);
    ih->timer.waketime = cur + ih->tick_ticks;
    return SF_RESCHEDULE;
}

static void
indx_head_start_timer(struct indx_head *ih)
{
    irq_disable();
    ih->timer.waketime = timer_read_time() + ih->tick_ticks;
    sched_add_timer(&ih->timer);
    irq_enable();
}

// The head can no longer be commanded - hold it in reset if possible
static void
indx_head_hard_off(struct indx_head *ih)
{
    if (!(ih->flags & IF_HAS_RESET))
        // Nothing else to try - keep attempting to reach the head
        return;
    gpio_out_write(ih->reset_pin, ih->reset_asserted);
    puppybus_xfer_end();
    ih->state = IS_IDLE;
    ih->aux_state = AS_NONE;
    ih->final_due = 0;
    ih->flags &= ~(IF_ACTIVE | IF_HEATING | IF_STREAM);
    ih->hot = 0;
    memset(&ih->config[INDX_CFG_TARGET * 2], 0, 2);
    memset(&ih->config[INDX_CFG_PRINT_FAN * 2], 0, 2);
}

static void
indx_head_send_request(struct indx_head *ih, uint32_t now)
{
    uint8_t flags = ih->flags, req;
    if (flags & IF_SAFE)
        // The heater of the head comes first - the final request follows
        // each attempt to turn that off
        req = ih->final_due && ih->req == IR_CONFIG ? IR_FINAL : IR_CONFIG;
    else if (flags & IF_FIFO_NEXT)
        req = IR_FIFO;
    else if (flags & IF_DIRTY
             || (flags & IF_VALID && !timer_is_before(now, ih->next_write)))
        req = IR_CONFIG;
    else if (ih->final_due)
        req = IR_FINAL;
    else if (ih->aux_state == AS_PENDING)
        req = IR_AUX;
    else if (!timer_is_before(now, ih->next_status))
        req = IR_STATUS;
    else
        req = IR_FIFO;
    if (req >= IR_AUX) {
        uint32_t quiet = ih->bus_free + timer_from_us(AUX_GAP_US);
        if (timer_is_before(now, quiet)) {
            // Not yet (see AUX_GAP_US)
            ih->next_poll = quiet;
            return;
        }
    }

    uint8_t buf[INDX_REQ_MAX];
    uint_fast8_t len;
    uint32_t response_ticks = ih->response_ticks;
    ih->resp_addr = ih->addr;
    ih->resp_max = INDX_RESP_MAX;
    if (req >= IR_AUX) {
        // The frame is the host's: only where its answer comes from and
        // what kind of answer that is matters here
        if (req == IR_AUX) {
            len = ih->aux_len;
            memcpy(buf, ih->aux, len);
            ih->aux_state = AS_SENT;
            response_ticks = ih->aux_ticks;
        } else {
            len = ih->final_len;
            memcpy(buf, ih->final, len);
            response_ticks = ih->final_ticks;
        }
#if CONFIG_MACH_LINUX && defined(COREONE_SIMULATOR)
        // An answer that comes late after a pause of the VM must not be
        // taken for that of the next request: wait as for the head
        if (response_ticks < ih->response_ticks)
            response_ticks = ih->response_ticks;
#endif
        ih->resp_addr = buf[0];
        ih->func = buf[1];
        ih->resp_max = AUX_RESP_MAX;
    } else if (req == IR_CONFIG) {
        ih->write_seq = ih->config_seq;
        ih->write_hot = (ih->config[INDX_CFG_TARGET * 2]
                         | ih->config[INDX_CFG_TARGET * 2 + 1]);
        ih->hot |= ih->write_hot;
        flags &= ~IF_DIRTY;
        ih->func = INDX_FC_WRITE_MULTIPLE;
        len = indx_req_write(buf, ih->addr, INDX_CONFIG_ADDR
                             , INDX_CONFIG_REGS, ih->config);
    } else if (req == IR_STATUS) {
        ih->func = INDX_FC_READ_INPUT;
        len = indx_req_read(buf, ih->addr, INDX_STATUS_ADDR
                            , INDX_STATUS_REGS);
    } else {
        ih->func = INDX_FC_READ_FIFO;
        len = indx_req_fifo(buf, ih->addr);
    }
    // Always follow up other requests with a fifo read so that load
    // cell samples are never delayed by more than one request.
    if (req == IR_FIFO)
        flags &= ~IF_FIFO_NEXT;
    else
        flags |= IF_FIFO_NEXT;
    ih->flags = flags;
    ih->req = req;
    ih->start_time = now;
    ih->deadline = now + response_ticks;
    ih->state = IS_WAIT;
    if (puppybus_xfer_start(buf, len, &indx_head_wake) < 0)
        // No bus - this is handled as a response timeout
        ih->deadline = now;
}


/****************************************************************
 * Response handling
 ****************************************************************/

// Forward a load cell sample to the host
static void
indx_head_add_sample(struct indx_head *ih, uint8_t oid, uint32_t head_time
                     , uint32_t raw)
{
    uint8_t *d = &ih->sb.data[ih->sb.data_count];
    d[0] = head_time;
    d[1] = head_time >> 8;
    d[2] = head_time >> 16;
    d[3] = head_time >> 24;
    d[4] = raw;
    d[5] = raw >> 8;
    d[6] = raw >> 16;
    d[7] = raw >> 24;
    ih->sb.data_count += BYTES_PER_SAMPLE;
    if (ih->sb.data_count + BYTES_PER_SAMPLE > ARRAY_SIZE(ih->sb.data))
        sensor_bulk_report(&ih->sb, oid);
}

// Forward a sample of the accelerometer to the host (as the head packs
// it: 10 bits each of x, y and z, and two error flags).  Returns true
// if that sent a message.
static uint_fast8_t
indx_head_add_accel(struct indx_head_accel *ia, uint32_t sample)
{
    uint8_t *d = &ia->sb.data[ia->sb.data_count];
    d[0] = sample;
    d[1] = sample >> 8;
    d[2] = sample >> 16;
    d[3] = sample >> 24;
    ia->sb.data_count += BYTES_PER_ACCEL;
    if (ia->sb.data_count + BYTES_PER_ACCEL <= ARRAY_SIZE(ia->sb.data))
        return 0;
    sensor_bulk_report(&ia->sb, ia->oid);
    return 1;
}

// The samples of the accelerometer carry no time.  The head takes them
// at a fixed pace and hands out all it has (but for one, at times: it
// sends them in pairs) with each fifo read that it can answer in full.
// So what has been received after such a read is the number of samples
// taken up to the time of that read - which is what the host needs to
// know when each of them was taken.
static void
indx_head_accel_sync(struct indx_head_accel *ia, uint32_t time)
{
    ia->sync_time = time;
    ia->sync_sequence = ia->sb.sequence;
    ia->sync_buffered = ia->sb.data_count;
}

// Process the messages of a fifo response - returns the number of fifo
// registers that the response held (or negative if it is malformed).
static int
indx_head_handle_fifo(struct indx_head *ih, uint8_t oid, const uint8_t *rx
                      , uint_fast8_t len)
{
    struct indx_fifo_iter it;
    int regs = indx_fifo_start(&it, rx, len);
    if (regs < 0)
        return regs;
    struct indx_fifo_msg msg;
    struct indx_head_accel *ia = ih->accel;
    uint_fast8_t accel = ia && ia->enabled && ih->report, reported = 0;
    int ret;
    while ((ret = indx_fifo_next(&it, &msg)) > 0) {
        if (msg.type == INDX_MSG_ACCEL_FAST && accel) {
            reported |= indx_head_add_accel(ia, msg.v0);
            reported |= indx_head_add_accel(ia, msg.v1);
            continue;
        }
        if (msg.type != INDX_MSG_LOADCELL)
            continue;
#if CONFIG_MACH_LINUX && defined(COREONE_SIMULATOR)
        // The head of the simulator has no clock of its own
        trigger_analog_note_time(ih->ta, timer_from_host_us(msg.v0));
#endif
        trigger_analog_update(ih->ta, msg.v1);
        if (ih->flags & IF_STREAM && ih->report)
            indx_head_add_sample(ih, oid, msg.v0, msg.v1);
    }
    // Two messages full of samples are more than the transmit buffer of
    // a serial console holds, and a console drops what does not fit.
    // So next to the stream of the accelerometer, the samples of the
    // load cell are sent before their message is full, with a fifo read
    // that did not fill a message of the accelerometer.
    if (accel && !reported && ih->sb.data_count >= LOADCELL_EARLY_REPORT)
        sensor_bulk_report(&ih->sb, oid);
    return ret < 0 ? ret : regs;
}

static void
indx_head_handle_response(struct indx_head *ih, uint8_t oid, uint32_t now
                          , int ret, const uint8_t *rx, uint_fast8_t len)
{
    uint8_t req = ih->req, safe = ih->flags & IF_SAFE;
    uint32_t sent_time;
    puppybus_xfer_sent(&sent_time);
    // Start the next request without delay, except after a fifo read
    // (the fifo is polled at a fixed pace).
    ih->next_poll = now;
    if (req >= IR_AUX) {
        // The answer of another device (or that there is none) says
        // nothing about the head
        ih->next_poll = now + timer_from_us(AUX_GAP_US);
        if (req == IR_FINAL) {
            if (ret == INDX_RESP_OK || ret == INDX_RESP_EXCEPTION)
                ih->final_due = 0;
            else if (ih->final_due)
                ih->final_due--;
            return;
        }
        // It is the business of the host, and is kept for it: it may be
        // more than one message (see indx_head_aux_report)
        if (ret != INDX_RESP_OK && ret != INDX_RESP_EXCEPTION
            && len > AUX_MSG_MAX)
            len = AUX_MSG_MAX;
        memcpy(ih->aux_rx, rx, len);
        ih->aux_rx_len = len;
        ih->aux_rx_pos = 0;
        ih->aux_result = ret;
        ih->aux_clock = sent_time;
        ih->aux_report_time = now;
        ih->aux_state = AS_REPORT;
        return;
    }
    // How long the answer took, as seen from here: from the end of the
    // request to the pass of this task that found the answer complete.
    if (ret == INDX_RESP_OK && timer_is_before(sent_time, now)
        && now - sent_time > ih->max_response)
        ih->max_response = now - sent_time;

    if (ret == INDX_RESP_OK && req == IR_FIFO) {
        ret = indx_head_handle_fifo(ih, oid, rx, len);
        if (ret >= 0 && ret * 2 + LOADCELL_MSG_SIZE
            <= INDX_FIFO_MAX_REGS * 2) {
            // Another sample would have fit - the fifo has been emptied
            ih->next_poll = ih->start_time + ih->poll_ticks;
            if (ih->accel)
                indx_head_accel_sync(ih->accel, sent_time);
        }
        if (ret > 0)
            ret = INDX_RESP_OK;
    } else if (ret == INDX_RESP_OK && req == IR_STATUS
               && (len != 5 + STATUS_SIZE || rx[2] != STATUS_SIZE)) {
        // An answer to some other read request
        ret = INDX_RESP_BAD_LEN;
    }

    if (ret != INDX_RESP_OK) {
        if (ret == INDX_RESP_INCOMPLETE)
            ih->timeouts++;
        else if (ret == INDX_RESP_EXCEPTION)
            ih->exceptions++;
        else
            ih->bad_frames++;
        if (req == IR_FIFO) {
            // Load cell samples may have been lost
            trigger_analog_note_error(ih->ta, IE_COMMS);
            if (ih->accel)
                ih->accel->sb.possible_overflows++;
        }
        if (safe) {
            if (!ih->safe_acked && !timer_is_before(now, ih->safe_deadline))
                indx_head_hard_off(ih);
            return;
        }
        if (req == IR_CONFIG)
            ih->flags |= IF_DIRTY;
        // Each type of request is counted on its own: fifo reads
        // that succeed in between must not hide that, for example, the
        // heater target can not be delivered.
        if (++ih->error_count[req] >= ih->max_errors)
            shutdown("INDX head communication lost");
        return;
    }
    ih->error_count[req] = 0;

    if (req == IR_CONFIG) {
        if (!ih->write_hot)
            ih->hot = 0;
        ih->next_write = now + timer_from_us(KEEPALIVE_US);
        if (safe) {
            ih->safe_acked = 1;
            // (a final request that is due does not wait that long)
            if (!ih->final_due)
                ih->next_poll = now + timer_from_us(SAFE_KEEPALIVE_US);
            return;
        }
        if (ih->write_seq == ih->config_seq)
            // The request to clear faults must only be delivered once
            memset(&ih->config[INDX_CFG_CLEAR_FAULTS * 2], 0, 2);
        if (ih->report)
            sendf("indx_head_config_ack oid=%c seq=%c", oid, ih->write_seq);
    } else if (req == IR_STATUS) {
        ih->next_status = ih->start_time + ih->status_ticks;
        if (!ih->report)
            return;
        // The status does not fit in one message - send it in two halves
        sendf("indx_head_status oid=%c clock=%u offset=%c data=%*s"
              , oid, sent_time, 0, STATUS_SIZE / 2, &rx[3]);
        sendf("indx_head_status oid=%c clock=%u offset=%c data=%*s"
              , oid, sent_time, STATUS_SIZE / 2, STATUS_SIZE / 2
              , &rx[3 + STATUS_SIZE / 2]);
    }
}

// Pass the answer of another device on to the host.  It may be longer
// than a message: each call sends one message at most (see
// AUX_REPORT_US), the last of them is indx_head_aux_response, and it is
// called when nothing else is reported.
static void
indx_head_aux_report(struct indx_head *ih, uint8_t oid, uint32_t now)
{
    if (ih->aux_state != AS_REPORT)
        return;
    if (!ih->report) {
        ih->aux_state = AS_NONE;
        return;
    }
    if (timer_is_before(now, ih->aux_report_time)
        || timer_is_before(now, ih->bus_free
                           + timer_from_us(AUX_REPORT_DELAY_US)))
        return;
    ih->aux_report_time = now + timer_from_us(AUX_REPORT_US);
    uint_fast8_t pos = ih->aux_rx_pos, left = ih->aux_rx_len - pos;
    if (left > AUX_MSG_MAX) {
        sendf("indx_head_aux_data oid=%c id=%c clock=%u offset=%c data=%*s"
              , oid, ih->aux_id, ih->aux_clock, pos, AUX_MSG_MAX
              , &ih->aux_rx[pos]);
        ih->aux_rx_pos = pos + AUX_MSG_MAX;
        return;
    }
    ih->aux_state = AS_NONE;
    sendf("indx_head_aux_response oid=%c id=%c result=%i data=%*s"
          , oid, ih->aux_id, ih->aux_result, left, &ih->aux_rx[pos]);
}

// The host did not renew the final request (or the mcu shuts down): it
// is due
static void
indx_head_final_due(struct indx_head *ih)
{
    if (!ih->final_armed)
        return;
    ih->final_armed = 0;
    ih->final_due = AUX_FINAL_TRIES;
}

static void
indx_head_poll(struct indx_head *ih, uint8_t oid)
{
    uint8_t flags = ih->flags;
    if (!(flags & IF_ACTIVE))
        return;
    uint32_t now = timer_read_time();
    if ((flags & (IF_HEATING | IF_SAFE)) == IF_HEATING
        && !timer_is_before(now, ih->heat_deadline))
        shutdown("Missed scheduling of next INDX head update");
    if (ih->report && !timer_is_before(now, ih->report_deadline))
        // The host no longer listens.  The head is still polled (it
        // would restart otherwise), but nothing is reported.
        ih->report = 0;
    if (ih->final_armed && !timer_is_before(now, ih->final_deadline))
        indx_head_final_due(ih);

    if (ih->state == IS_WAIT) {
        const uint8_t *rx;
        uint_fast8_t len = puppybus_xfer_read(&rx);
        int ret = indx_resp_check_max(rx, len, ih->resp_addr, ih->func
                                      , ih->resp_max);
        // Wait out the response window on a bad frame, as the head may
        // still be transmitting.
        if (ret != INDX_RESP_OK && ret != INDX_RESP_EXCEPTION
            && timer_is_before(now, ih->deadline))
            return;
        ih->state = IS_IDLE;
        indx_head_handle_response(ih, oid, now, ret, rx, len);
        puppybus_xfer_end();
        ih->bus_free = now;
        if (!(ih->flags & IF_ACTIVE))
            return;
    } else {
        indx_head_aux_report(ih, oid, now);
    }
    if (timer_is_before(now, ih->next_poll))
        return;
    if (ih->aux_state == AS_REPORT && ih->report
        && !timer_is_before(now, ih->aux_report_time)
        && timer_is_before(now, ih->bus_free
                           + timer_from_us(AUX_REPORT_DELAY_US)))
        // A piece of an answer goes out first (with requests that follow
        // each other at once there may be no other time for it)
        return;
    indx_head_send_request(ih, now);
}

void
indx_head_task(void)
{
    if (!sched_check_wake(&indx_head_wake))
        return;
    uint8_t oid;
    struct indx_head *ih;
    foreach_oid(oid, ih, command_config_indx_head) {
        indx_head_poll(ih, oid);
    }
}
DECL_TASK(indx_head_task);

// Turn the heater off when the mcu enters shutdown.  Polling continues
// so that the "off" request can be delivered (and so that the head's
// own heat break fan control keeps running).
void
indx_head_shutdown(void)
{
    uint8_t oid;
    struct indx_head *ih;
    foreach_oid(oid, ih, command_config_indx_head) {
        uint32_t now = timer_read_time(), next_poll = now;
        if (ih->state == IS_WAIT) {
            // The head may be answering (or about to): a request sent
            // on top of that would be lost - wait as indx_head_poll()
            const uint8_t *rx;
            uint_fast8_t len = puppybus_xfer_read(&rx);
            int ret = indx_resp_check_max(rx, len, ih->resp_addr, ih->func
                                          , ih->resp_max);
            if (ret != INDX_RESP_OK && ret != INDX_RESP_EXCEPTION
                && timer_is_before(now, ih->deadline))
                next_poll = ih->deadline;
        }
        puppybus_xfer_end();
        ih->state = IS_IDLE;
        ih->aux_state = AS_NONE;
        // (the first request is the one that turns the heater off)
        ih->req = IR_FIFO;
        ih->bus_free = next_poll;
        indx_head_final_due(ih);
        memset(&ih->config[INDX_CFG_TARGET * 2], 0, 2);
        memset(&ih->config[INDX_CFG_PRINT_FAN * 2], 0, 2);
        memset(&ih->config[INDX_CFG_CLEAR_FAULTS * 2], 0, 2);
        uint8_t flags = ih->flags;
        if (!(flags & IF_ACTIVE) && flags & IF_HAS_RESET) {
            // Not in contact with the head
            indx_head_hard_off(ih);
            continue;
        }
        if (!(flags & IF_SAFE)) {
            ih->safe_acked = 0;
            ih->safe_deadline = now + timer_from_us(SAFE_TIMEOUT_US);
        }
        ih->flags = (flags & IF_HAS_RESET) | IF_ACTIVE | IF_SAFE;
        ih->next_poll = next_poll;
        ih->timer.waketime = now + ih->tick_ticks;
        sched_add_timer(&ih->timer);
    }
}
DECL_SHUTDOWN(indx_head_shutdown);


/****************************************************************
 * Commands
 ****************************************************************/

void
command_config_indx_head(uint32_t *args)
{
    struct indx_head *ih = oid_alloc(args[0], command_config_indx_head
                                     , sizeof(*ih));
    ih->timer.func = indx_head_event;
    ih->addr = args[1];
    ih->max_duration = args[2];
    // Timing used if a shutdown occurs before polling was ever started
    ih->tick_ticks = timer_from_us(1000);
    ih->response_ticks = timer_from_us(10000);
}
DECL_COMMAND(command_config_indx_head
             , "config_indx_head oid=%c addr=%c max_duration=%u");

// Define the pin that resets the head - the head is held in reset
// until the host releases it
void
command_config_indx_head_reset(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    ih->reset_asserted = !!args[2];
    ih->reset_pin = gpio_out_setup(args[1], ih->reset_asserted);
    ih->flags |= IF_HAS_RESET;
}
DECL_COMMAND(command_config_indx_head_reset
             , "config_indx_head_reset oid=%c pin=%u asserted=%c");

void
command_indx_head_set_reset(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    if (!(ih->flags & IF_HAS_RESET))
        shutdown("INDX head has no reset pin");
    if (args[1]) {
        // A head that is held in reset is neither heating nor polled
        sched_del_timer(&ih->timer);
        indx_head_hard_off(ih);
    } else {
        gpio_out_write(ih->reset_pin, !ih->reset_asserted);
    }
}
DECL_COMMAND(command_indx_head_set_reset
             , "indx_head_set_reset oid=%c asserted=%c");

// Start (or stop) polling the head
void
command_query_indx_head(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    sched_del_timer(&ih->timer);
    puppybus_xfer_end();
    ih->state = IS_IDLE;
    ih->aux_state = AS_NONE;
    // (a final request is the business of the host that left it)
    ih->final_due = ih->final_armed = ih->final_len = 0;
    uint8_t flags = ih->flags;
    if (!args[1]) {
        // The head would keep heating with nobody watching it
        if (flags & IF_ACTIVE && (flags & (IF_HEATING | IF_DIRTY) || ih->hot))
            shutdown("INDX head polling stopped while heating");
        ih->flags = flags & IF_HAS_RESET;
        return;
    }
    ih->tick_ticks = args[1];
    ih->poll_ticks = args[2];
    ih->status_ticks = args[3];
    ih->response_ticks = args[4];
    ih->max_errors = args[5];
    memset(ih->error_count, 0, sizeof(ih->error_count));
    ih->flags = (flags & (IF_HAS_RESET | IF_VALID | IF_HEATING | IF_STREAM))
        | IF_ACTIVE | (flags & IF_VALID ? IF_DIRTY : 0);
    ih->next_poll = ih->next_status = ih->bus_free = timer_read_time();
    if (flags & IF_HEATING)
        ih->heat_deadline = ih->next_poll + ih->max_duration;
    indx_head_start_timer(ih);
}
DECL_COMMAND(command_query_indx_head
             , "query_indx_head oid=%c tick_ticks=%u poll_ticks=%u"
             " status_ticks=%u response_ticks=%u max_errors=%c");

// Set the contents of the head's config registers ("data" holds them as
// they are sent on the wire).  A non-zero heater target must be confirmed
// by the host (with "refresh" set) at least every "max_duration".
void
command_indx_head_set_config(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    uint8_t refresh = args[2], data_len = args[3];
    uint8_t *data = command_decode_ptr(args[4]);
    if (data_len != CONFIG_SIZE)
        shutdown("Invalid INDX head config size");
    memcpy(ih->config, data, CONFIG_SIZE);
    ih->config_seq = args[1];
    uint8_t flags = ih->flags | IF_VALID | IF_DIRTY;
    if (data[INDX_CFG_TARGET * 2] | data[INDX_CFG_TARGET * 2 + 1]) {
        // Other changes of the config (fan, leds) do not extend the time
        // that the heater may stay on.
        if (refresh || !(flags & IF_HEATING))
            ih->heat_deadline = timer_read_time() + ih->max_duration;
        flags |= IF_HEATING;
    } else {
        flags &= ~IF_HEATING;
    }
    ih->flags = flags;
    sched_wake_task(&indx_head_wake);
}
DECL_COMMAND(command_indx_head_set_config
             , "indx_head_set_config oid=%c seq=%c refresh=%c data=%*s");

// The host tells that it is listening: status reports, config
// acknowledgments and load cell samples are only sent to it for
// "report_ticks" from now on (zero ends them right away).  Reports that
// arrive unasked while a host connects can stall its handshake.
void
command_indx_head_keepalive(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    uint32_t report_ticks = args[1];
    ih->report_deadline = timer_read_time() + report_ticks;
    ih->report = !!report_ticks;
}
DECL_COMMAND(command_indx_head_keepalive
             , "indx_head_keepalive oid=%c report_ticks=%u");

// A request to another device of the bus, sent between two requests to
// the head: "data" is the whole frame (with its crc), and its answer
// has "response_ticks" to arrive.  One at a time; indx_head_aux_response
// has the answer as it came, with the result of indx_resp_check (or
// AUX_NOT_SENT: the head is not polled, or the last request is not done).
// What does not fit in that message of an answer comes before it, in
// indx_head_aux_data messages ("clock": when the request had left the
// wire).  This delays what is read from the head by the time that the
// exchange takes, so it is not for the time of a probing move.
void
command_indx_head_aux_request(uint32_t *args)
{
    uint8_t oid = args[0];
    struct indx_head *ih = oid_lookup(oid, command_config_indx_head);
    uint8_t id = args[1], data_len = args[3];
    uint8_t *data = command_decode_ptr(args[4]);
    if (data_len < 4 || data_len > AUX_REQ_MAX
        || args[2] > timer_from_us(AUX_TIMEOUT_US))
        shutdown("Invalid INDX head aux request");
    if ((ih->flags & (IF_ACTIVE | IF_SAFE)) != IF_ACTIVE
        || ih->aux_state != AS_NONE) {
        sendf("indx_head_aux_response oid=%c id=%c result=%i data=%*s"
              , oid, id, AUX_NOT_SENT, 0, data);
        return;
    }
    memcpy(ih->aux, data, data_len);
    ih->aux_len = data_len;
    ih->aux_id = id;
    ih->aux_ticks = args[2];
    ih->aux_state = AS_PENDING;
}
DECL_COMMAND(command_indx_head_aux_request
             , "indx_head_aux_request oid=%c id=%c response_ticks=%u"
             " data=%*s");
DECL_CONSTANT("INDX_HEAD_AUX_MAX", AUX_RESP_MAX);

// A request to another device that is sent without the host: when the
// host has not repeated this command for "timeout_ticks", and when the
// mcu shuts down.  It is for what only the host keeps in check - the
// extension board halts when the samples of the tool offset sensor are
// not taken from it in time, so the request that stops those samples is
// left here, and the host repeats the command as long as it takes them.
// (Other requests of the host do not count: what else it asks the
// board says nothing about the samples.)  The request is tried until
// the device answers it (AUX_FINAL_TRIES times at most) and nothing is
// reported of it.  No data: there is no such request any more.
void
command_indx_head_aux_final(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    uint8_t data_len = args[3];
    uint8_t *data = command_decode_ptr(args[4]);
    if ((data_len && data_len < 4) || data_len > AUX_REQ_MAX
        || args[1] > timer_from_us(AUX_TIMEOUT_US))
        shutdown("Invalid INDX head aux request");
    ih->final_due = 0;
    memcpy(ih->final, data, data_len);
    ih->final_len = data_len;
    ih->final_ticks = args[1];
    ih->final_timeout = args[2];
    ih->final_deadline = timer_read_time() + ih->final_timeout;
    ih->final_armed = !!data_len;
}
DECL_COMMAND(command_indx_head_aux_final
             , "indx_head_aux_final oid=%c response_ticks=%u"
             " timeout_ticks=%u data=%*s");

// Start (or stop) forwarding load cell samples to the host
void
command_query_indx_head_loadcell(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    ih->flags &= ~IF_STREAM;
    if (!args[1])
        return;
    sensor_bulk_reset(&ih->sb);
    ih->flags |= IF_STREAM;
}
DECL_COMMAND(command_query_indx_head_loadcell
             , "query_indx_head_loadcell oid=%c enable=%c");

// The accelerometer of the head: samples are forwarded under this oid
void
command_config_indx_head_accel(uint32_t *args)
{
    struct indx_head_accel *ia = oid_alloc(
        args[0], command_config_indx_head_accel, sizeof(*ia));
    struct indx_head *ih = oid_lookup(args[1], command_config_indx_head);
    if (ih->accel)
        shutdown("INDX head accelerometer already configured");
    ia->oid = args[0];
    ih->accel = ia;
}
DECL_COMMAND(command_config_indx_head_accel
             , "config_indx_head_accel oid=%c head_oid=%c");

// Start (or stop) forwarding accelerometer samples to the host.  (The
// head sends them when its config tells it to.)
void
command_query_indx_head_accel(uint32_t *args)
{
    struct indx_head_accel *ia = oid_lookup(
        args[0], command_config_indx_head_accel);
    ia->enabled = 0;
    if (!args[1])
        return;
    sensor_bulk_reset(&ia->sb);
    indx_head_accel_sync(ia, timer_read_time());
    ia->enabled = 1;
}
DECL_COMMAND(command_query_indx_head_accel
             , "query_indx_head_accel oid=%c enable=%c");

void
command_query_indx_head_accel_status(uint32_t *args)
{
    struct indx_head_accel *ia = oid_lookup(
        args[0], command_config_indx_head_accel);
    sendf("sensor_bulk_status oid=%c clock=%u query_ticks=%u"
          " next_sequence=%hu buffered=%u possible_overflows=%hu"
          , ia->oid, ia->sync_time, 0, ia->sync_sequence
          , ia->sync_buffered, ia->sb.possible_overflows);
}
DECL_COMMAND(command_query_indx_head_accel_status
             , "query_indx_head_accel_status oid=%c");

void
command_indx_head_attach_trigger_analog(uint32_t *args)
{
    struct indx_head *ih = oid_lookup(args[0], command_config_indx_head);
    ih->ta = trigger_analog_oid_lookup(args[1]);
}
DECL_COMMAND(command_indx_head_attach_trigger_analog
             , "indx_head_attach_trigger_analog oid=%c trigger_analog_oid=%c");

void
command_query_indx_head_stats(uint32_t *args)
{
    uint8_t oid = args[0];
    struct indx_head *ih = oid_lookup(oid, command_config_indx_head);
    sendf("indx_head_stats oid=%c timeouts=%u bad_frames=%u exceptions=%u"
          " max_response=%u"
          , oid, ih->timeouts, ih->bad_frames, ih->exceptions
          , ih->max_response);
    ih->max_response = 0;
}
DECL_COMMAND(command_query_indx_head_stats, "query_indx_head_stats oid=%c");
