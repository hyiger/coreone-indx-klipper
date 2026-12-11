#ifndef __GENERIC_CANFD_PORT_H
#define __GENERIC_CANFD_PORT_H

#include <stdint.h> // uint8_t

// A raw CAN FD port for devices that do not speak Klipper's own CAN
// protocol.  Only frames with 29-bit identifiers are handled, and
// frames are sent in the FD format without bit rate switching.

#define CANFD_PORT_DATA_MAX 64

// Start the controller at the given bit rate (board code)
void canfd_port_hw_setup(uint32_t bitrate);
// Queue a frame for transmission - returns 0 on success and a negative
// value if the frame could not be queued (board code).  The length
// must be a valid CAN FD frame length.
int canfd_port_hw_send(uint32_t id, const uint8_t *data, uint_fast8_t len);
// Return the error counters and state of the controller: transmit
// error counter in bits 0-7, receive error counter in bits 8-14,
// "error passive" in bit 16, "warning" in bit 17, "bus off" in bit 18
// (board code).
uint32_t canfd_port_hw_status(void);

// Note a received frame - may be called from irq context (it is the
// time of this call that gets reported as the time of the frame)
void canfd_port_note_rx(uint32_t id, const void *data, uint_fast8_t len);
// Note that a received frame was lost - may be called from irq context
void canfd_port_note_lost(void);
// Note that queued frames were not sent - may be called from irq context
void canfd_port_note_dropped(uint_fast8_t count);

#endif // canfd_port.h
