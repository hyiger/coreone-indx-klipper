// The CAN FD driver of Prusa's firmware for the xBuddy extension board
// (hal_pub.cpp and hal_clock.cpp of a Prusa-Firmware-Buddy checkout,
// on ST's HAL), as a program for the emulated STM32H503
//
// That code runs on real boards.  If the models of stm32_emu.py find
// fault with it, or do not carry its frames, the models are wrong.
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <cstdint>
#include <stm32h5xx_hal.h>
#include "hal_clock.hpp"
#include "hal_pub.hpp"

extern "C" {
extern volatile uint32_t xcheck_state;
[[noreturn]] void xcheck_fail(uint32_t code);
// For the test to read
volatile uint32_t xcheck_received, xcheck_sent, xcheck_refused;
volatile uint32_t xcheck_irqs;
}
extern FDCAN_HandleTypeDef hfdcan;

// Frames with these identifiers are commands to this program. Every
// other frame is answered with the identifier plus one and the data
// inverted.
enum : uint32_t {
    ID_BURST = 0x1fff0000, // Send data[0] frames as fast as they are taken
    ID_USE_IRQ = 0x1fff0001, // Sleep, and have an interrupt announce frames
};

static volatile bool rx_flag;

extern "C" void
HAL_FDCAN_RxFifo0Callback(FDCAN_HandleTypeDef *, uint32_t its)
{
    xcheck_irqs = xcheck_irqs + 1;
    if (its & FDCAN_IT_RX_FIFO0_NEW_MESSAGE)
        rx_flag = true;
}

static void
send(uint32_t id, const uint8_t *data, size_t size)
{
    if (hal::pub::transmit(id, { (const std::byte *)data, size }))
        xcheck_sent = xcheck_sent + 1;
    else
        xcheck_refused = xcheck_refused + 1;
}

int
main()
{
    hal::overclock();
    hal::pub::init();
    xcheck_state = 1;
    bool use_irq = false;
    for (;;) {
        if (use_irq) {
            __disable_irq();
            if (!rx_flag)
                __WFI();
            rx_flag = false;
            __enable_irq();
        }
        hal::pub::RxFrame frame;
        while (hal::pub::receive(frame)) {
            xcheck_received = xcheck_received + 1;
            if (frame.identifier == ID_BURST) {
                uint8_t data[8] = {};
                for (uint8_t i = 0; i < frame.data[0]; i++) {
                    data[0] = i;
                    send(ID_BURST + 0x100, data, sizeof(data));
                }
            } else if (frame.identifier == ID_USE_IRQ) {
                if (HAL_FDCAN_ActivateNotification(
                        &hfdcan, FDCAN_IT_RX_FIFO0_NEW_MESSAGE, 0)
                    != HAL_OK)
                    xcheck_fail(1);
                use_irq = true;
                xcheck_state = 2;
            } else {
                for (size_t i = 0; i < frame.size; i++)
                    frame.data[i] ^= 0xff;
                send(frame.identifier + 1, frame.data, frame.size);
            }
        }
    }
}
