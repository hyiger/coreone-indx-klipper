#ifndef __INDX_PROTO_H
#define __INDX_PROTO_H

#include <stdint.h> // uint8_t

// Modbus function codes used by the Prusa INDX head
enum {
    INDX_FC_READ_INPUT = 0x04,
    INDX_FC_WRITE_MULTIPLE = 0x10,
    INDX_FC_READ_FIFO = 0x18,
};

// Register blocks of the INDX head application
#define INDX_STATUS_ADDR 0x8060
#define INDX_STATUS_REGS 26
#define INDX_CONFIG_ADDR 0xE000
#define INDX_CONFIG_REGS 13
#define INDX_FIFO_ADDR 0x0000
#define INDX_FIFO_MAX_REGS 31

// Registers of the config block that the micro-controller code itself
// must understand (everything else is opaque to it)
#define INDX_CFG_TARGET 0
#define INDX_CFG_PRINT_FAN 1
#define INDX_CFG_CLEAR_FAULTS 11

// Largest request (config write) and response (full fifo) on the wire
#define INDX_REQ_MAX (9 + 2 * INDX_CONFIG_REGS)
#define INDX_RESP_MAX (6 + 2 * INDX_FIFO_MAX_REGS + 2)

// Results from indx_resp_check() and indx_resp_check_max()
enum {
    INDX_RESP_OK = 0, INDX_RESP_INCOMPLETE = 1,
    INDX_RESP_BAD_ADDR = -1, INDX_RESP_BAD_FUNC = -2, INDX_RESP_EXCEPTION = -3,
    INDX_RESP_BAD_LEN = -4, INDX_RESP_BAD_CRC = -5,
};

// Types of messages carried in the fifo stream
enum {
    INDX_MSG_PAD = 0, INDX_MSG_LOG = 1, INDX_MSG_LOADCELL = 2,
    INDX_MSG_ACCEL_FAST = 4, INDX_MSG_ACCEL_RATE = 5,
};

struct indx_fifo_iter {
    const uint8_t *data;
    uint8_t len, pos;
};

struct indx_fifo_msg {
    uint8_t type;
    uint32_t v0, v1;
};

uint16_t indx_crc16(const uint8_t *buf, uint_fast8_t len);
uint_fast8_t indx_req_read(uint8_t *buf, uint8_t addr, uint16_t reg
                           , uint8_t count);
uint_fast8_t indx_req_write(uint8_t *buf, uint8_t addr, uint16_t reg
                            , uint8_t count, const uint8_t *data);
uint_fast8_t indx_req_fifo(uint8_t *buf, uint8_t addr);
int indx_resp_check_max(const uint8_t *buf, uint_fast8_t len, uint8_t addr
                        , uint8_t func, uint_fast8_t max_len);
int indx_resp_check(const uint8_t *buf, uint_fast8_t len, uint8_t addr
                    , uint8_t func);
int indx_fifo_start(struct indx_fifo_iter *it, const uint8_t *resp
                    , uint_fast8_t len);
int indx_fifo_next(struct indx_fifo_iter *it, struct indx_fifo_msg *msg);

#endif // indx_proto.h
