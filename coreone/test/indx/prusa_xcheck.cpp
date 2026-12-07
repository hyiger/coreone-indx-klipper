// Check the INDX head protocol code against Prusa's own implementation
//
// This is linked with the Modbus server, the register definitions and
// the fifo encoder from a checkout of the Prusa-Firmware-Buddy sources
// (see prusa_xcheck.py), so that the requests built by indx_proto.c are
// answered by the code that runs on the head.  Only the glue between
// those parts (src/puppy/indx_head/src/modbus.cpp, which needs the
// head's hardware) is repeated here.
//
//   prusa_xcheck           - check indx_proto.c
//   prusa_xcheck config X  - write the config registers X (hex, as
//                            klippy sends them) and print what the head
//                            would find in its registers
//   prusa_xcheck status    - print status registers as klippy receives
//                            them, and the values they were built from
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <array>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <span>
#include <vector>

#include <accelerometer/common_structs.hpp>
#include <fifo_coder/fifo_encoder.hpp>
#include <indx_head/modbus.hpp>
#include <modbus/modbus.hpp>

extern "C" {
#include "indx_proto.h"
}

#define CHECK(cond)                                                     \
    do {                                                                \
        if (!(cond)) {                                                  \
            fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__       \
                    , __LINE__, #cond);                                 \
            exit(1);                                                    \
        }                                                               \
    } while (0)

// The layout that indx_proto.h and the micro-controller code rely on
static_assert(sizeof(indx_head::modbus::Status) == INDX_STATUS_REGS * 2);
static_assert(sizeof(indx_head::modbus::Config) == INDX_CONFIG_REGS * 2);
static_assert(indx_head::modbus::Status::address == INDX_STATUS_ADDR);
static_assert(indx_head::modbus::Config::address == INDX_CONFIG_ADDR);
static_assert(offsetof(indx_head::modbus::Config, nozzle_target_temperature)
              == INDX_CFG_TARGET * 2);
static_assert(offsetof(indx_head::modbus::Config, print_fan_pwm)
              == INDX_CFG_PRINT_FAN * 2);
static_assert(offsetof(indx_head::modbus::Config, clear_fault_status)
              == INDX_CFG_CLEAR_FAULTS * 2);
static_assert(fifo_coder::MODBUS_FIFO_LEN == INDX_FIFO_MAX_REGS);
static_assert((int)fifo_coder::MessageType::loadcell == INDX_MSG_LOADCELL);
static_assert((int)fifo_coder::MessageType::accelerometer_fast
              == INDX_MSG_ACCEL_FAST);
static_assert((int)fifo_coder::MessageType::accelerometer_sampling_rate
              == INDX_MSG_ACCEL_RATE);
static_assert((int)modbus::ServerAddress::indx_head == 0x22);

namespace {

constexpr uint8_t ADDR = (uint8_t)modbus::ServerAddress::indx_head;

constexpr float ACCEL_RATE = 1612.5f;

// The head's Modbus callbacks, without the head
struct Head final : public modbus::Callbacks {
    indx_head::modbus::Status status;
    indx_head::modbus::Config config;
    std::deque<fifo_coder::LoadcellRecord> loadcell;
    std::deque<fifo_coder::AccelerometerXyzSample> accel;
    int accel_counter = 0;

    template <typename Block>
    static bool in_range(uint16_t address, size_t count) {
        return address >= Block::address
            && address + count <= Block::address + sizeof(Block) / 2;
    }
    modbus::ServerAddress server_address() const final {
        return modbus::ServerAddress::indx_head;
    }
    Status read_registers(uint16_t address, std::span<uint16_t> out) final {
        if (!in_range<indx_head::modbus::Status>(address, out.size()))
            return Status::IllegalAddress;
        size_t offset = (address - indx_head::modbus::Status::address) * 2;
        memcpy(out.data(), (const uint8_t *)&status + offset
               , out.size() * 2);
        return Status::Ok;
    }
    Status write_registers(uint16_t address
                           , std::span<const uint16_t> in) final {
        if (!in_range<indx_head::modbus::Config>(address, in.size()))
            return Status::IllegalAddress;
        size_t offset = (address - indx_head::modbus::Config::address) * 2;
        memcpy((uint8_t *)&config + offset, in.data(), in.size() * 2);
        return Status::Ok;
    }
    Status custom_function(uint8_t func_code, Bytes
                           , WritableBytes &out) final {
        if (func_code != INDX_FC_READ_FIFO)
            return Status::IllegalFunction;
        using namespace fifo_coder;
        std::array<uint16_t, MODBUS_FIFO_LEN> fifo_buffer {};
        Encoder encoder(fifo_buffer);
        // (in the order of the head's firmware)
        bool encoded = true;
        while (encoded) {
            encoded = false;
            if (accel.size() >= 2
                && encoder.can_encode<AccelerometerFastData>()) {
                AccelerometerFastData samples { accel[0], accel[1] };
                accel.pop_front();
                accel.pop_front();
                accel_counter += 2;
                encoder.encode(samples);
                encoded = true;
            }
            if (!loadcell.empty() && encoder.can_encode<LoadcellRecord>()) {
                encoder.encode(loadcell.front());
                loadcell.pop_front();
                encoded = true;
            }
            if (accel_counter >= 100) {
                accel_counter = 0;
                if (encoder.can_encode<AccelerometerSamplingRate>()) {
                    AccelerometerSamplingRate rate = { ACCEL_RATE };
                    encoded = encoder.encode(rate);
                }
            }
        }
        encoder.padd();
        size_t fifo_count = encoder.position();
        uint16_t byte_count = 2 + fifo_count * 2;
        out[0] = std::byte(byte_count >> 8);
        out[1] = std::byte(byte_count & 0xff);
        out[2] = std::byte(fifo_count >> 8);
        out[3] = std::byte(fifo_count & 0xff);
        for (size_t i = 0; i < fifo_count; ++i) {
            out[4 + i * 2] = std::byte(fifo_buffer[i] >> 8);
            out[4 + i * 2 + 1] = std::byte(fifo_buffer[i] & 0xff);
        }
        out = out.subspan(0, 4 + fifo_count * 2);
        return Status::Ok;
    }
};

Head head;

// Hand a request to the head, return its response
std::vector<uint8_t>
transact(const uint8_t *req, size_t len)
{
    alignas(uint16_t) static std::array<std::byte, 256> request;
    alignas(uint16_t) static std::array<std::byte, 256> response;
    memcpy(request.data(), req, len);
    auto handlers = std::to_array<modbus::Callbacks *>({ &head });
    modbus::Dispatch dispatch(std::span { handlers });
    auto resp = modbus::handle_transaction(
        dispatch, std::span(request).subspan(0, len), response);
    std::vector<uint8_t> out(resp.size());
    memcpy(out.data(), resp.data(), resp.size());
    return out;
}

std::vector<uint8_t>
read_status(void)
{
    uint8_t req[INDX_REQ_MAX];
    size_t len = indx_req_read(req, ADDR, INDX_STATUS_ADDR, INDX_STATUS_REGS);
    auto resp = transact(req, len);
    CHECK(resp.size() == 5 + INDX_STATUS_REGS * 2);
    CHECK(indx_resp_check(resp.data(), resp.size(), ADDR
                          , INDX_FC_READ_INPUT) == INDX_RESP_OK);
    // The micro-controller forwards the data bytes as they are
    return std::vector<uint8_t>(resp.begin() + 3, resp.end() - 2);
}

void
write_config(const uint8_t *wire)
{
    uint8_t req[INDX_REQ_MAX];
    size_t len = indx_req_write(req, ADDR, INDX_CONFIG_ADDR, INDX_CONFIG_REGS
                                , wire);
    CHECK(len == INDX_REQ_MAX);
    auto resp = transact(req, len);
    CHECK(resp.size() == 8);
    CHECK(indx_resp_check(resp.data(), resp.size(), ADDR
                          , INDX_FC_WRITE_MULTIPLE) == INDX_RESP_OK);
}

std::vector<fifo_coder::AccelerometerXyzSample> got_accel;
int got_rates;

// Fetch the queued samples the way the poller does
std::vector<fifo_coder::LoadcellRecord>
read_fifo(int *requests)
{
    std::vector<fifo_coder::LoadcellRecord> out;
    got_accel.clear();
    got_rates = 0;
    for (*requests = 0;; ++*requests) {
        uint8_t req[INDX_REQ_MAX];
        size_t len = indx_req_fifo(req, ADDR);
        auto resp = transact(req, len);
        CHECK(!resp.empty() && resp.size() <= INDX_RESP_MAX);
        // Any shorter frame is seen as unfinished
        for (size_t i = 0; i < resp.size(); i++)
            CHECK(indx_resp_check(resp.data(), i, ADDR, INDX_FC_READ_FIFO)
                  == INDX_RESP_INCOMPLETE);
        CHECK(indx_resp_check(resp.data(), resp.size(), ADDR
                              , INDX_FC_READ_FIFO) == INDX_RESP_OK);
        struct indx_fifo_iter it;
        CHECK(indx_fifo_start(&it, resp.data(), resp.size()) >= 0);
        struct indx_fifo_msg msg;
        int ret, count = 0;
        while ((ret = indx_fifo_next(&it, &msg)) > 0) {
            count++;
            if (msg.type == INDX_MSG_ACCEL_FAST) {
                got_accel.push_back(msg.v0);
                got_accel.push_back(msg.v1);
                continue;
            }
            if (msg.type == INDX_MSG_ACCEL_RATE) {
                float rate;
                memcpy(&rate, &msg.v0, sizeof(rate));
                CHECK(rate == ACCEL_RATE);
                got_rates++;
                continue;
            }
            CHECK(msg.type == INDX_MSG_LOADCELL);
            out.push_back({ msg.v0, msg.v1 });
        }
        CHECK(ret == 0);
        if (!count)
            return out;
    }
}

void
check_proto(void)
{
    // Status: what the head stores is what arrives, high byte first
    auto &st = head.status;
    uint16_t *regs = (uint16_t *)&st;
    for (int i = 0; i < INDX_STATUS_REGS; i++)
        regs[i] = 0x1100 * (i + 1) + (0xff - i);
    auto data = read_status();
    for (int i = 0; i < INDX_STATUS_REGS; i++)
        CHECK(((data[i * 2] << 8) | data[i * 2 + 1]) == regs[i]);

    // Requests outside of the register blocks are refused, and that
    // is recognised
    uint8_t req[INDX_REQ_MAX];
    size_t len = indx_req_read(req, ADDR, INDX_STATUS_ADDR + 1
                               , INDX_STATUS_REGS);
    auto resp = transact(req, len);
    CHECK(indx_resp_check(resp.data(), resp.size(), ADDR
                          , INDX_FC_READ_INPUT) == INDX_RESP_EXCEPTION);
    // Another device on the bus does not answer
    len = indx_req_read(req, ADDR + 1, INDX_STATUS_ADDR, INDX_STATUS_REGS);
    CHECK(transact(req, len).empty());
    // A damaged request is not answered
    len = indx_req_fifo(req, ADDR);
    req[1] ^= 0x01;
    CHECK(transact(req, len).empty());

    // Config: the registers arrive in the head as they were sent
    uint8_t wire[INDX_CONFIG_REGS * 2];
    for (size_t i = 0; i < sizeof(wire); i++)
        wire[i] = 0xa0 + i;
    write_config(wire);
    const uint8_t *cfg = (const uint8_t *)&head.config;
    for (size_t i = 0; i < sizeof(wire); i++)
        CHECK(cfg[i ^ 1] == wire[i]);
    CHECK(head.config.nozzle_target_temperature
          == ((wire[INDX_CFG_TARGET * 2] << 8)
              | wire[INDX_CFG_TARGET * 2 + 1]));
    CHECK(head.config.print_fan_pwm.value == wire[INDX_CFG_PRINT_FAN * 2 + 1]);
    CHECK(head.config.clear_fault_status
          == ((wire[INDX_CFG_CLEAR_FAULTS * 2] << 8)
              | wire[INDX_CFG_CLEAR_FAULTS * 2 + 1]));

    // Fifo: any number of queued samples arrives complete and in order
    for (int count = 0; count <= 40; count++) {
        std::vector<fifo_coder::LoadcellRecord> sent;
        for (int i = 0; i < count; i++) {
            fifo_coder::LoadcellRecord rec = {
                0xfffffff0u + i * 2731u + count,
                (uint32_t)(-8388608 + i * 419431 + count * 7),
            };
            sent.push_back(rec);
            head.loadcell.push_back(rec);
        }
        int requests;
        auto got = read_fifo(&requests);
        CHECK(got.size() == sent.size());
        for (size_t i = 0; i < got.size(); i++) {
            CHECK(got[i].timestamp == sent[i].timestamp);
            CHECK(got[i].loadcell_raw_value == sent[i].loadcell_raw_value);
        }
        // Six samples fit in a response
        CHECK(requests == (count + 5) / 6);
    }

    // ... and so do the samples of the accelerometer, which travel in
    // pairs between those of the load cell, and the rate that the head
    // sends after every 100 of them
    int accel_total = 0, rates = 0;
    for (int count = 0; count <= 90; count += 2) {
        std::vector<fifo_coder::AccelerometerXyzSample> sent;
        for (int i = 0; i < count; i++) {
            fifo_coder::AccelerometerXyzSample sample
                = 0xc0000000u + i * 0x01234567u + count * 77u;
            sent.push_back(sample);
            head.accel.push_back(sample);
        }
        int loadcell = count % 7;
        for (int i = 0; i < loadcell; i++)
            head.loadcell.push_back({ 1000u + i, 2000u + i });
        int requests;
        auto got = read_fifo(&requests);
        CHECK((int)got.size() == loadcell);
        for (int i = 0; i < loadcell; i++)
            CHECK(got[i].timestamp == 1000u + i
                  && got[i].loadcell_raw_value == 2000u + i);
        CHECK(got_accel == sent);
        accel_total += count;
        rates += got_rates;
    }
    CHECK(rates == accel_total / 100);
}

int
hexval(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    fprintf(stderr, "bad hex digit\n");
    exit(1);
}

void
do_config(const char *hex)
{
    uint8_t wire[INDX_CONFIG_REGS * 2];
    CHECK(strlen(hex) == sizeof(wire) * 2);
    for (size_t i = 0; i < sizeof(wire); i++)
        wire[i] = (hexval(hex[i * 2]) << 4) | hexval(hex[i * 2 + 1]);
    write_config(wire);
    const auto &c = head.config;
    printf("target=%d\n", c.nozzle_target_temperature);
    printf("fan=%d\n", c.print_fan_pwm.value);
    printf("fan_padding=%d\n", c.print_fan_pwm.padding);
    printf("led_color=%d,%d,%d\n", c.leds.primary.r, c.leds.primary.g
           , c.leds.primary.b);
    printf("led_color2=%d,%d,%d\n", c.leds.secondary.r, c.leds.secondary.g
           , c.leds.secondary.b);
    printf("led_delay=%d\n", (int)c.leds.delay_ms);
    printf("led_mode=%d\n", (int)c.leds.mode);
    printf("compensation_c100=%d\n", c.hotend_temperature_compensation_c100);
    printf("nozzle_token=%d\n", c.invalidate_nozzle_presence);
    printf("loadcell=%d\n", c.loadcell_enabled);
    printf("accelerometer=%d\n", c.accelerometer_enabled);
    printf("clear_faults=%d\n", c.clear_fault_status);
    printf("selftest=%d\n", c.selftest_mode);
}

void
do_status(void)
{
    using indx_head::errors::FaultStatusMask;
    auto &s = head.status;
    s.fault_status = (FaultStatusMask)((int)FaultStatusMask::nozzle_max_temp
                                       | (int)FaultStatusMask::pin_reset);
    s.hotend_measured_temperature_uncompensated_c100 = 21234;
    s.hotend_measured_temperature_compensated_c100 = 21567;
    s.hotend_temp_raw_c100_dt_s = -321;
    s.hotend_pwm_averaged = 201;
    s.hotend_energy_consumed_uJ_lo = 0x1234;
    s.hotend_energy_consumed_uJ_hi = 0xfedc;
    s.tpis_ambient_temperature_c100 = -1050;
    s.board_temperature = 41;
    s.mcu_temperature = -3;
    s.print_fan_rpm = 5210;
    s.print_fan_pwm = 128;
    s.print_fan_state = 2;
    s.print_fan_is_rpm_ok = 1;
    s.heatbreak_fan_rpm = 9870;
    s.heatbreak_fan_pwm = 255;
    s.heatbreak_fan_state = 3;
    s.heatbreak_fan_is_rpm_ok = 0;
    s.system_24V_mV = 24113;
    s.time_sync_lo = 0xbeef;
    s.time_sync_hi = 0xdead;
    s.nozzle_present = 2;
    s.nozzle_invalidation_ack = 4711;
    s.temps_valid = 1;
    s.ringdown_decay = -17;
    s.heater_current_mA = 2345;
    auto data = read_status();
    printf("data=");
    for (uint8_t b : data)
        printf("%02x", b);
    printf("\n");
    printf("fault_status=%d\n", (int)s.fault_status);
    printf("nozzle_temp_uncompensated_c100=%d\n"
           , s.hotend_measured_temperature_uncompensated_c100);
    printf("nozzle_temp_c100=%d\n"
           , s.hotend_measured_temperature_compensated_c100);
    printf("nozzle_temp_rate_c100=%d\n", s.hotend_temp_raw_c100_dt_s);
    printf("heater_pwm=%d\n", s.hotend_pwm_averaged);
    printf("energy_uj_lo=%d\n", s.hotend_energy_consumed_uJ_lo);
    printf("energy_uj_hi=%d\n", s.hotend_energy_consumed_uJ_hi);
    printf("ambient_temp_c100=%d\n", s.tpis_ambient_temperature_c100);
    printf("board_temp=%d\n", s.board_temperature);
    printf("mcu_temp=%d\n", s.mcu_temperature);
    printf("print_fan_rpm=%d\n", s.print_fan_rpm);
    printf("print_fan_pwm=%d\n", s.print_fan_pwm);
    printf("print_fan_state=%d\n", s.print_fan_state);
    printf("print_fan_rpm_ok=%d\n", s.print_fan_is_rpm_ok);
    printf("heatbreak_fan_rpm=%d\n", s.heatbreak_fan_rpm);
    printf("heatbreak_fan_pwm=%d\n", s.heatbreak_fan_pwm);
    printf("heatbreak_fan_state=%d\n", s.heatbreak_fan_state);
    printf("heatbreak_fan_rpm_ok=%d\n", s.heatbreak_fan_is_rpm_ok);
    printf("voltage_mv=%d\n", s.system_24V_mV);
    printf("time_sync_lo=%d\n", s.time_sync_lo);
    printf("time_sync_hi=%d\n", s.time_sync_hi);
    printf("nozzle_present=%d\n", s.nozzle_present);
    printf("nozzle_invalidation_ack=%d\n", s.nozzle_invalidation_ack);
    printf("temps_valid=%d\n", s.temps_valid);
    printf("ringdown_decay=%d\n", s.ringdown_decay);
    printf("heater_current_ma=%d\n", s.heater_current_mA);
}

} // namespace

// The Modbus server reports broken invariants through these
extern "C" {
[[noreturn]] void
_bsod(const char *fmt, const char *file_name, int line_number, ...)
{
    fprintf(stderr, "bsod at %s:%d: %s\n", file_name ? file_name : "?"
            , line_number, fmt);
    exit(1);
}
}

int
main(int argc, char **argv)
{
    if (argc == 1) {
        check_proto();
        printf("indx_proto agrees with the Prusa sources\n");
    } else if (argc == 3 && !strcmp(argv[1], "config")) {
        do_config(argv[2]);
    } else if (argc == 2 && !strcmp(argv[1], "accel")) {
        // What one count of the 10 bits of an accelerometer sample is,
        // in m/s^2
        printf("scale=%.9g\n", accelerometer::raw_to_accel(64));
        printf("full=%.9g\n", accelerometer::raw_to_accel(-512 * 64));
    } else if (argc == 2 && !strcmp(argv[1], "status")) {
        do_status();
    } else {
        fprintf(stderr, "usage: %s [config <hex> | status | accel]\n", argv[0]);
        return 1;
    }
    return 0;
}
