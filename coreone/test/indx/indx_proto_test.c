// Host-side unit test of src/indx_proto.c
//
// Build and run it with coreone/test/indx/run_tests.sh
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <stdio.h> // printf
#include <string.h> // memcmp
#include "indx_proto.h" // indx_crc16

static int failures;

#define CHECK(cond) do {                                                \
        if (!(cond)) {                                                  \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            failures++;                                                 \
        }                                                               \
    } while (0)

// Bit at a time reference implementation of CRC16-Modbus
static uint16_t
ref_crc16(const uint8_t *buf, int len)
{
    uint16_t crc = 0xffff;
    while (len--) {
        crc ^= *buf++;
        int i;
        for (i = 0; i < 8; i++)
            crc = crc & 1 ? (crc >> 1) ^ 0xa001 : crc >> 1;
    }
    return crc;
}

static int
add_crc(uint8_t *buf, int len)
{
    uint16_t crc = ref_crc16(buf, len);
    buf[len] = crc;
    buf[len + 1] = crc >> 8;
    return len + 2;
}

static void
test_crc(void)
{
    CHECK(indx_crc16((const uint8_t *)"123456789", 9) == 0x4b37);
    uint8_t buf[70];
    int i;
    for (i = 0; i < sizeof(buf); i++)
        buf[i] = i * 37 + 11;
    for (i = 0; i <= sizeof(buf); i++)
        CHECK(indx_crc16(buf, i) == ref_crc16(buf, i));
}

static void
test_requests(void)
{
    uint8_t buf[INDX_REQ_MAX];
    // Read of the whole status block
    int len = indx_req_read(buf, 0x22, INDX_STATUS_ADDR, INDX_STATUS_REGS);
    static const uint8_t rd[] = { 0x22, 0x04, 0x80, 0x60, 0x00, 0x1a };
    CHECK(len == 8 && !memcmp(buf, rd, 6));
    CHECK((buf[6] | (buf[7] << 8)) == ref_crc16(buf, 6));
    // Standard Modbus example (read 2 input registers at 0 from unit 1)
    len = indx_req_read(buf, 0x01, 0x0000, 2);
    static const uint8_t ex[] = { 0x01, 0x04, 0x00, 0x00, 0x00, 0x02
                                  , 0x71, 0xcb };
    CHECK(len == 8 && !memcmp(buf, ex, 8));
    // Write of the whole config block
    uint8_t data[INDX_CONFIG_REGS * 2];
    int i;
    for (i = 0; i < sizeof(data); i++)
        data[i] = 0xa0 + i;
    len = indx_req_write(buf, 0x22, INDX_CONFIG_ADDR, INDX_CONFIG_REGS, data);
    static const uint8_t wr[] = { 0x22, 0x10, 0xe0, 0x00, 0x00, 0x0d, 0x1a };
    CHECK(len == INDX_REQ_MAX && !memcmp(buf, wr, 7));
    CHECK(!memcmp(&buf[7], data, sizeof(data)));
    CHECK((buf[33] | (buf[34] << 8)) == ref_crc16(buf, 33));
    // Fifo read
    len = indx_req_fifo(buf, 0x22);
    static const uint8_t ff[] = { 0x22, 0x18, 0x00, 0x00 };
    CHECK(len == 6 && !memcmp(buf, ff, 4));
    CHECK((buf[4] | (buf[5] << 8)) == ref_crc16(buf, 4));
}

// Check that every prefix of a valid frame is "incomplete"
static void
check_frame(uint8_t *buf, int len, uint8_t func, int result)
{
    int i;
    for (i = 0; i < len; i++)
        CHECK(indx_resp_check(buf, i, 0x22, func) == INDX_RESP_INCOMPLETE);
    CHECK(indx_resp_check(buf, len, 0x22, func) == result);
    // Trailing garbage does not matter
    CHECK(indx_resp_check(buf, len + 2, 0x22, func) == result);
    if (result != INDX_RESP_OK)
        return;
    // Any single corrupted bit must be noticed
    for (i = 0; i < len * 8; i++) {
        buf[i / 8] ^= 1 << (i % 8);
        int ret = indx_resp_check(buf, len, 0x22, func);
        CHECK(ret != INDX_RESP_OK);
        buf[i / 8] ^= 1 << (i % 8);
    }
}

static void
test_responses(void)
{
    uint8_t buf[INDX_RESP_MAX + 2];
    memset(buf, 0, sizeof(buf));
    int i;
    // Status read
    buf[0] = 0x22;
    buf[1] = INDX_FC_READ_INPUT;
    buf[2] = INDX_STATUS_REGS * 2;
    for (i = 0; i < INDX_STATUS_REGS * 2; i++)
        buf[3 + i] = i + 1;
    int len = add_crc(buf, 3 + INDX_STATUS_REGS * 2);
    CHECK(len == 57);
    check_frame(buf, len, INDX_FC_READ_INPUT, INDX_RESP_OK);
    CHECK(indx_resp_check(buf, len, 0x23, INDX_FC_READ_INPUT)
          == INDX_RESP_BAD_ADDR);
    CHECK(indx_resp_check(buf, len, 0x22, INDX_FC_READ_FIFO)
          == INDX_RESP_BAD_FUNC);
    // Write acknowledge
    static const uint8_t wr[] = { 0x22, 0x10, 0xe0, 0x00, 0x00, 0x0d };
    memcpy(buf, wr, 6);
    len = add_crc(buf, 6);
    check_frame(buf, len, INDX_FC_WRITE_MULTIPLE, INDX_RESP_OK);
    // Exception
    buf[0] = 0x22;
    buf[1] = INDX_FC_WRITE_MULTIPLE | 0x80;
    buf[2] = 0x02;
    len = add_crc(buf, 3);
    check_frame(buf, len, INDX_FC_WRITE_MULTIPLE, INDX_RESP_EXCEPTION);
    // Fifo responses of every size
    int regs;
    for (regs = 0; regs <= INDX_FIFO_MAX_REGS; regs++) {
        buf[0] = 0x22;
        buf[1] = INDX_FC_READ_FIFO;
        buf[2] = 0;
        buf[3] = 2 + regs * 2;
        buf[4] = 0;
        buf[5] = regs;
        for (i = 0; i < regs * 2; i++)
            buf[6 + i] = 0;
        len = add_crc(buf, 6 + regs * 2);
        check_frame(buf, len, INDX_FC_READ_FIFO, INDX_RESP_OK);
        struct indx_fifo_iter it;
        CHECK(indx_fifo_start(&it, buf, len) == regs);
    }
    CHECK(len == INDX_RESP_MAX);
    // Fifo response with an impossible length
    buf[3] = 2 + 32 * 2;
    CHECK(indx_resp_check(buf, 6, 0x22, INDX_FC_READ_FIFO)
          == INDX_RESP_BAD_LEN);
}

// Build a fifo response the way the head does: the messages form a
// little-endian byte stream that is stored in 16bit registers, and
// every register is then transmitted high byte first.
static int
build_fifo(uint8_t *buf, const uint8_t *stream, int stream_len)
{
    int regs = (stream_len + 1) / 2, i;
    buf[0] = 0x22;
    buf[1] = INDX_FC_READ_FIFO;
    buf[2] = 0;
    buf[3] = 2 + regs * 2;
    buf[4] = 0;
    buf[5] = regs;
    for (i = 0; i < regs; i++) {
        uint8_t lo = stream[2 * i];
        uint8_t hi = 2 * i + 1 < stream_len ? stream[2 * i + 1] : 0;
        uint16_t reg = lo | (hi << 8);
        buf[6 + 2 * i] = reg >> 8;
        buf[7 + 2 * i] = reg;
    }
    return add_crc(buf, 6 + regs * 2);
}

static int
put_le32(uint8_t *p, uint32_t v)
{
    p[0] = v;
    p[1] = v >> 8;
    p[2] = v >> 16;
    p[3] = v >> 24;
    return 4;
}

// An answer of another device: longer than any of the head
static void
test_long_response(void)
{
    uint8_t buf[255];
    int i;
    // A read of 122 registers (the extension board's queue of samples)
    buf[0] = 0x21;
    buf[1] = INDX_FC_READ_INPUT;
    buf[2] = 244;
    for (i = 0; i < 244; i++)
        buf[3 + i] = i * 7 + 1;
    uint16_t crc = indx_crc16(buf, 247);
    buf[247] = crc;
    buf[248] = crc >> 8;
    for (i = 3; i < 249; i++)
        CHECK(indx_resp_check_max(buf, i, 0x21, INDX_FC_READ_INPUT, 255)
              == INDX_RESP_INCOMPLETE);
    CHECK(indx_resp_check_max(buf, 249, 0x21, INDX_FC_READ_INPUT, 255)
          == INDX_RESP_OK);
    CHECK(indx_resp_check_max(buf, 249, 0x21, INDX_FC_READ_INPUT, 249)
          == INDX_RESP_OK);
    // ... is no answer of the head, and none where less is expected
    CHECK(indx_resp_check_max(buf, 249, 0x21, INDX_FC_READ_INPUT, 248)
          == INDX_RESP_BAD_LEN);
    CHECK(indx_resp_check(buf, 249, 0x21, INDX_FC_READ_INPUT)
          == INDX_RESP_BAD_LEN);
    buf[100] ^= 4;
    CHECK(indx_resp_check_max(buf, 249, 0x21, INDX_FC_READ_INPUT, 255)
          == INDX_RESP_BAD_CRC);
    // The longest that fits (125 registers)
    buf[2] = 250;
    crc = indx_crc16(buf, 253);
    buf[253] = crc;
    buf[254] = crc >> 8;
    CHECK(indx_resp_check_max(buf, 255, 0x21, INDX_FC_READ_INPUT, 255)
          == INDX_RESP_OK);
    buf[2] = 252;
    CHECK(indx_resp_check_max(buf, 255, 0x21, INDX_FC_READ_INPUT, 255)
          == INDX_RESP_BAD_LEN);
}

static void
test_fifo(void)
{
    uint8_t stream[62], buf[INDX_RESP_MAX];
    struct indx_fifo_iter it;
    struct indx_fifo_msg msg;
    // Two load cell samples, an accelerometer rate message and a log
    // message - an odd number of bytes, so the head pads the stream.
    int pos = 0;
    stream[pos++] = INDX_MSG_LOADCELL;
    pos += put_le32(&stream[pos], 0x11223344);
    pos += put_le32(&stream[pos], (uint32_t)-123456);
    stream[pos++] = INDX_MSG_ACCEL_RATE;
    pos += put_le32(&stream[pos], 0x44c80000);
    stream[pos++] = INDX_MSG_LOG;
    pos += put_le32(&stream[pos], 0x64636261);
    pos += put_le32(&stream[pos], 0x68676665);
    stream[pos++] = INDX_MSG_LOADCELL;
    pos += put_le32(&stream[pos], 0xfffffff0);
    pos += put_le32(&stream[pos], 0x007fffff);
    CHECK(pos == 32);
    stream[pos++] = INDX_MSG_PAD;
    int len = build_fifo(buf, stream, pos);
    CHECK(indx_resp_check(buf, len, 0x22, INDX_FC_READ_FIFO) == INDX_RESP_OK);
    CHECK(indx_fifo_start(&it, buf, len) == 17);
    CHECK(indx_fifo_next(&it, &msg) == 1 && msg.type == INDX_MSG_LOADCELL
          && msg.v0 == 0x11223344 && (int32_t)msg.v1 == -123456);
    CHECK(indx_fifo_next(&it, &msg) == 1 && msg.type == INDX_MSG_ACCEL_RATE
          && msg.v0 == 0x44c80000 && msg.v1 == 0);
    CHECK(indx_fifo_next(&it, &msg) == 1 && msg.type == INDX_MSG_LOG
          && msg.v0 == 0x64636261 && msg.v1 == 0x68676665);
    CHECK(indx_fifo_next(&it, &msg) == 1 && msg.type == INDX_MSG_LOADCELL
          && msg.v0 == 0xfffffff0 && msg.v1 == 0x007fffff);
    CHECK(indx_fifo_next(&it, &msg) == 0);
    CHECK(indx_fifo_next(&it, &msg) == 0);

    // A full fifo: six samples and eight bytes of padding
    pos = 0;
    int i;
    for (i = 0; i < 6; i++) {
        stream[pos++] = INDX_MSG_LOADCELL;
        pos += put_le32(&stream[pos], 1000 + i);
        pos += put_le32(&stream[pos], 2000 + i);
    }
    while (pos < 62)
        stream[pos++] = INDX_MSG_PAD;
    len = build_fifo(buf, stream, pos);
    CHECK(len == INDX_RESP_MAX);
    CHECK(indx_fifo_start(&it, buf, len) == INDX_FIFO_MAX_REGS);
    for (i = 0; i < 6; i++)
        CHECK(indx_fifo_next(&it, &msg) == 1 && msg.v0 == 1000 + i
              && msg.v1 == 2000 + i);
    CHECK(indx_fifo_next(&it, &msg) == 0);

    // An empty fifo
    len = build_fifo(buf, stream, 0);
    CHECK(indx_fifo_start(&it, buf, len) == 0);
    CHECK(indx_fifo_next(&it, &msg) == 0);

    // A truncated message and an unknown message type end the stream
    stream[0] = INDX_MSG_LOADCELL;
    len = build_fifo(buf, stream, 6);
    CHECK(indx_fifo_start(&it, buf, len) == 3);
    CHECK(indx_fifo_next(&it, &msg) < 0);
    CHECK(indx_fifo_next(&it, &msg) == 0);
    stream[0] = 0x7f;
    len = build_fifo(buf, stream, 10);
    CHECK(indx_fifo_start(&it, buf, len) == 5);
    CHECK(indx_fifo_next(&it, &msg) < 0);

    // The header of a fifo response must be consistent
    len = build_fifo(buf, stream, 10);
    buf[5] = 4;
    CHECK(indx_fifo_start(&it, buf, len) < 0);
}

int
main(void)
{
    test_crc();
    test_requests();
    test_responses();
    test_long_response();
    test_fifo();
    if (failures) {
        printf("%d checks failed\n", failures);
        return 1;
    }
    printf("indx_proto: all checks passed\n");
    return 0;
}
