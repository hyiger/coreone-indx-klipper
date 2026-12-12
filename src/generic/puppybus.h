#ifndef __GENERIC_PUPPYBUS_H
#define __GENERIC_PUPPYBUS_H

#include <stdint.h> // uint8_t

// Non-blocking request/response transfers on the half-duplex RS-485
// "puppy" bus.  A transfer is started with puppybus_xfer_start(), the
// caller then polls puppybus_xfer_sent() and puppybus_xfer_read() from
// task context, and it must always finish with puppybus_xfer_end().
// The caller decides when a response is complete (and when to give up).

// The largest request and the largest response.  (A register file of
// 122 registers, which is what the extension board hands the samples of
// the tool offset sensor out in, is a response of 249 bytes.  The
// lengths are kept in a byte.)
#define PUPPYBUS_XFER_MAX 72
#define PUPPYBUS_RESP_MAX 255

struct task_wake;

// Start sending a request - returns 0 on success, negative if the bus
// is not configured or the request is too large.  If 'wake' is not
// NULL then it may be woken when the transfer makes progress (callers
// must still poll, as not all implementations can detect that).
int puppybus_xfer_start(const uint8_t *tx, uint_fast8_t len
                        , struct task_wake *wake);
// Returns true once the request has left the wire - the time at which
// that happened is stored in end_time
int puppybus_xfer_sent(uint32_t *end_time);
// Return the response bytes received so far
uint_fast8_t puppybus_xfer_read(const uint8_t **rx);
// Stop any transfer in progress and release the bus
void puppybus_xfer_end(void);

#endif // puppybus.h
