// Wire format helpers for the Prusa INDX head (Modbus RTU over RS-485)
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// This file has no dependencies on the rest of the micro-controller
// code so that it can also be compiled and tested on a host machine.

#include "indx_proto.h" // indx_crc16

// CRC16-Modbus (poly 0xA001, init 0xFFFF) calculated a nibble at a time
uint16_t
indx_crc16(const uint8_t *buf, uint_fast8_t len)
{
    static const uint16_t table[16] = {
        0x0000, 0xcc01, 0xd801, 0x1400, 0xf001, 0x3c00, 0x2800, 0xe401,
        0xa001, 0x6c00, 0x7800, 0xb401, 0x5000, 0x9c01, 0x8801, 0x4400,
    };
    uint16_t crc = 0xffff;
    while (len--) {
        crc ^= *buf++;
        crc = (crc >> 4) ^ table[crc & 0x0f];
        crc = (crc >> 4) ^ table[crc & 0x0f];
    }
    return crc;
}

// Append the crc (low byte first) and return the total frame length
static uint_fast8_t
add_crc(uint8_t *buf, uint_fast8_t len)
{
    uint16_t crc = indx_crc16(buf, len);
    buf[len] = crc;
    buf[len + 1] = crc >> 8;
    return len + 2;
}

// Build a "read input registers" request
uint_fast8_t
indx_req_read(uint8_t *buf, uint8_t addr, uint16_t reg, uint8_t count)
{
    buf[0] = addr;
    buf[1] = INDX_FC_READ_INPUT;
    buf[2] = reg >> 8;
    buf[3] = reg;
    buf[4] = 0;
    buf[5] = count;
    return add_crc(buf, 6);
}

// Build a "write multiple registers" request - 'data' is the register
// contents as they are sent on the wire (two bytes per register)
uint_fast8_t
indx_req_write(uint8_t *buf, uint8_t addr, uint16_t reg, uint8_t count
               , const uint8_t *data)
{
    buf[0] = addr;
    buf[1] = INDX_FC_WRITE_MULTIPLE;
    buf[2] = reg >> 8;
    buf[3] = reg;
    buf[4] = 0;
    buf[5] = count;
    buf[6] = count * 2;
    uint_fast8_t i;
    for (i = 0; i < count * 2; i++)
        buf[7 + i] = data[i];
    return add_crc(buf, 7 + count * 2);
}

// Build a "read fifo queue" request
uint_fast8_t
indx_req_fifo(uint8_t *buf, uint8_t addr)
{
    buf[0] = addr;
    buf[1] = INDX_FC_READ_FIFO;
    buf[2] = INDX_FIFO_ADDR >> 8;
    buf[3] = INDX_FIFO_ADDR & 0xff;
    return add_crc(buf, 4);
}

// Check a (possibly still arriving) response. Returns
// INDX_RESP_INCOMPLETE if more bytes are needed, INDX_RESP_OK if the
// frame is complete and valid, or a negative error code.  A response
// to a read of registers that would be longer than "max_len" is
// INDX_RESP_BAD_LEN.
int
indx_resp_check_max(const uint8_t *buf, uint_fast8_t len, uint8_t addr
                    , uint8_t func, uint_fast8_t max_len)
{
    if (len < 2)
        return INDX_RESP_INCOMPLETE;
    if (buf[0] != addr)
        return INDX_RESP_BAD_ADDR;
    uint_fast16_t need;
    if (buf[1] == (func | 0x80)) {
        need = 5;
    } else if (buf[1] != func) {
        return INDX_RESP_BAD_FUNC;
    } else if (func == INDX_FC_WRITE_MULTIPLE) {
        need = 8;
    } else if (func == INDX_FC_READ_FIFO) {
        if (len < 4)
            return INDX_RESP_INCOMPLETE;
        uint_fast16_t count = (buf[2] << 8) | buf[3];
        if (count < 2 || count > 2 + 2 * INDX_FIFO_MAX_REGS || (count & 1))
            return INDX_RESP_BAD_LEN;
        need = 4 + count + 2;
    } else {
        if (len < 3)
            return INDX_RESP_INCOMPLETE;
        if (buf[2] > max_len - 5 || (buf[2] & 1))
            return INDX_RESP_BAD_LEN;
        need = 3 + buf[2] + 2;
    }
    if (len < need)
        return INDX_RESP_INCOMPLETE;
    uint16_t crc = buf[need - 2] | (buf[need - 1] << 8);
    if (crc != indx_crc16(buf, need - 2))
        return INDX_RESP_BAD_CRC;
    if (buf[1] & 0x80)
        return INDX_RESP_EXCEPTION;
    return INDX_RESP_OK;
}

// The same for a response of the head (which is never longer than
// INDX_RESP_MAX)
int
indx_resp_check(const uint8_t *buf, uint_fast8_t len, uint8_t addr
                , uint8_t func)
{
    return indx_resp_check_max(buf, len, addr, func, INDX_RESP_MAX);
}

// Prepare to walk the messages in a validated fifo response. Returns
// the number of fifo registers in the response (or negative on error).
int
indx_fifo_start(struct indx_fifo_iter *it, const uint8_t *resp
                , uint_fast8_t len)
{
    it->pos = it->len = 0;
    if (len < 8)
        return INDX_RESP_BAD_LEN;
    uint_fast16_t bytes = (resp[2] << 8) | resp[3];
    uint_fast16_t regs = (resp[4] << 8) | resp[5];
    if (regs > INDX_FIFO_MAX_REGS || bytes != 2 + regs * 2
        || len < 6 + regs * 2 + 2)
        return INDX_RESP_BAD_LEN;
    it->data = &resp[6];
    it->len = regs * 2;
    return regs;
}

// The head fills its fifo registers as a little-endian byte stream, but
// each register travels high byte first - so swap within each pair.
static uint8_t
fifo_byte(struct indx_fifo_iter *it, uint_fast8_t pos)
{
    return it->data[pos ^ 1];
}

static uint32_t
fifo_le32(struct indx_fifo_iter *it, uint_fast8_t pos)
{
    return (fifo_byte(it, pos) | (fifo_byte(it, pos + 1) << 8)
            | ((uint32_t)fifo_byte(it, pos + 2) << 16)
            | ((uint32_t)fifo_byte(it, pos + 3) << 24));
}

// Extract the next message. Returns 1 if a message was stored in
// 'msg', 0 at the end of the stream, and negative if the stream is
// malformed (the remainder of the response should be discarded).
int
indx_fifo_next(struct indx_fifo_iter *it, struct indx_fifo_msg *msg)
{
    for (;;) {
        uint_fast8_t pos = it->pos, avail = it->len - pos;
        if (!avail)
            return 0;
        uint8_t type = fifo_byte(it, pos);
        uint_fast8_t size;
        switch (type) {
        case INDX_MSG_PAD:
            it->pos = pos + 1;
            continue;
        case INDX_MSG_LOG:
        case INDX_MSG_LOADCELL:
        case INDX_MSG_ACCEL_FAST:
            size = 9;
            break;
        case INDX_MSG_ACCEL_RATE:
            size = 5;
            break;
        default:
            it->pos = it->len;
            return -1;
        }
        if (avail < size) {
            it->pos = it->len;
            return -1;
        }
        msg->type = type;
        msg->v0 = fifo_le32(it, pos + 1);
        msg->v1 = size > 5 ? fifo_le32(it, pos + 5) : 0;
        it->pos = pos + size;
        return 1;
    }
}
