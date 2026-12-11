// Raw CAN FD port on the FDCAN peripheral of stm32h5 chips
//
// Copyright (C) 2026
//
// This file may be distributed under the terms of the GNU GPLv3 license.

// On the xBuddy extension board of the Prusa Core One the FDCAN1
// peripheral (PB5, PB6) is wired to the transceiver of the "PUB CAN"
// connector.  The controller is clocked from PLL1Q (48Mhz), as in the
// stock firmware of that board.

#include <string.h> // memcpy
#include "board/armcm_boot.h" // armcm_enable_irq
#include "board/canfd_port.h" // canfd_port_note_rx
#include "board/irq.h" // irq_save
#include "board/misc.h" // timer_read_time
#include "command.h" // DECL_CONSTANT_STR
#include "internal.h" // enable_pclock
#include "sched.h" // sched_add_timer

DECL_CONSTANT_STR("RESERVE_PINS_canfd_port", "PB5,PB6");
#define GPIO_Rx GPIO('B', 5)
#define GPIO_Tx GPIO('B', 6)
#define CAN_FUNCTION GPIO_FUNCTION(9)
#define KERNEL_CLOCK 48000000

struct fdcan_fifo {
    uint32_t id_section;
    uint32_t dlc_section;
    uint32_t data[64 / 4];
};

#define FDCAN_XTD (1<<30)
#define FDCAN_RTR (1<<29)
#define FDCAN_FDF (1<<21)

struct fdcan_msg_ram {
    uint32_t FLS[28]; // Filter list standard
    uint32_t FLE[16]; // Filter list extended
    struct fdcan_fifo RXF0[3];
    struct fdcan_fifo RXF1[3];
    uint32_t TEF[6]; // Tx event FIFO
    struct fdcan_fifo TXFIFO[3];
};

#define MSG_RAM (*(struct fdcan_msg_ram*)SRAMCAN_BASE)

static const uint8_t dlc_to_len[] = {
    0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64
};

// The time after which frames that could not be sent are dropped
#define TX_TIMEOUT_US 100000

static struct timer tx_timer;
static uint8_t tx_timer_active;

// Hand the frames in the receive fifo to the port
static void
rx_drain(void)
{
    for (;;) {
        uint32_t rxf0s = FDCAN1->RXF0S;
        if (!(rxf0s & FDCAN_RXF0S_F0FL))
            break;
        uint32_t idx = (rxf0s & FDCAN_RXF0S_F0GI) >> FDCAN_RXF0S_F0GI_Pos;
        struct fdcan_fifo *rxf0 = &MSG_RAM.RXF0[idx];
        uint32_t ids = rxf0->id_section, dlcs = rxf0->dlc_section;
        uint_fast8_t dlc = (dlcs >> 16) & 0x0f;
        uint_fast8_t len = dlcs & FDCAN_FDF ? dlc_to_len[dlc] : dlc;
        if (len > 8 && !(dlcs & FDCAN_FDF))
            len = 8;
        uint32_t words[CANFD_PORT_DATA_MAX / 4];
        uint_fast8_t i;
        for (i = 0; i < DIV_ROUND_UP(len, 4); i++)
            words[i] = rxf0->data[i];
        barrier();
        FDCAN1->RXF0A = idx;
        if (ids & FDCAN_XTD && !(ids & FDCAN_RTR))
            canfd_port_note_rx(ids & 0x1fffffff, words, len);
    }
}

// Nothing took the frames in the transmit fifo for a while - drop them
// (so that they are not sent at some later time)
static uint_fast8_t
tx_timer_event(struct timer *t)
{
    tx_timer_active = 0;
    uint32_t pending = FDCAN1->TXBRP & 0x07;
    if (!pending)
        return SF_DONE;
    // A transmit fifo is emptied by the reset of the fifos that comes
    // with CCE (its frames can not be cancelled one by one).  This
    // takes the controller off the bus for a moment, and it is what
    // has it rejoin the bus if it went "bus off".
    FDCAN1->CCCR |= FDCAN_CCCR_INIT;
    while (!(FDCAN1->CCCR & FDCAN_CCCR_INIT))
        ;
    rx_drain();
    FDCAN1->CCCR |= FDCAN_CCCR_CCE;
    barrier();
    FDCAN1->CCCR &= ~FDCAN_CCCR_CCE;
    FDCAN1->CCCR &= ~FDCAN_CCCR_INIT;
    canfd_port_note_dropped(__builtin_popcount(pending));
    return SF_DONE;
}

int
canfd_port_hw_send(uint32_t id, const uint8_t *data, uint_fast8_t len)
{
    uint_fast8_t dlc = 0;
    while (dlc_to_len[dlc] < len)
        dlc++;
    uint32_t words[CANFD_PORT_DATA_MAX / 4] = { 0 };
    memcpy(words, data, len);

    int ret = -1;
    irqstatus_t flag = irq_save();
    uint32_t cccr = FDCAN1->CCCR, txfqs = FDCAN1->TXFQS;
    if (cccr & FDCAN_CCCR_INIT) {
        // The controller went "bus off" - have it rejoin the bus
        FDCAN1->CCCR = cccr & ~FDCAN_CCCR_INIT;
    } else if (!(txfqs & FDCAN_TXFQS_TFQF)) {
        uint32_t w_index = (txfqs & FDCAN_TXFQS_TFQPI) >> FDCAN_TXFQS_TFQPI_Pos;
        struct fdcan_fifo *txfifo = &MSG_RAM.TXFIFO[w_index];
        txfifo->id_section = (id & 0x1fffffff) | FDCAN_XTD;
        txfifo->dlc_section = (dlc << 16) | FDCAN_FDF;
        uint_fast8_t i;
        for (i = 0; i < DIV_ROUND_UP(len, 4); i++)
            txfifo->data[i] = words[i];
        barrier();
        FDCAN1->TXBAR = (uint32_t)1 << w_index;
        // The frames in the fifo have this long from now on
        if (tx_timer_active)
            sched_del_timer(&tx_timer);
        tx_timer.func = tx_timer_event;
        tx_timer.waketime = timer_read_time() + timer_from_us(TX_TIMEOUT_US);
        sched_add_timer(&tx_timer);
        tx_timer_active = 1;
        ret = 0;
    }
    irq_restore(flag);
    return ret;
}

uint32_t
canfd_port_hw_status(void)
{
    uint32_t ecr = FDCAN1->ECR, psr = FDCAN1->PSR;
    return (ecr & 0x7fff) | (psr & FDCAN_PSR_EP ? 1 << 16 : 0)
        | (psr & FDCAN_PSR_EW ? 1 << 17 : 0)
        | (psr & FDCAN_PSR_BO ? 1 << 18 : 0);
}

void
FDCAN1_IT0_IRQHandler(void)
{
    uint32_t ir = FDCAN1->IR;
    FDCAN1->IR = ir & (FDCAN_IR_RF0N | FDCAN_IR_RF0L);
    if (ir & FDCAN_IR_RF0L)
        canfd_port_note_lost();
    rx_drain();
}

// The timers are gone after a shutdown
void
canfd_port_hw_shutdown(void)
{
    tx_timer_active = 0;
}
DECL_SHUTDOWN(canfd_port_hw_shutdown);

// Find a bit timing with a sample point at 87.5% of the bit time
static uint32_t
compute_nbtp(uint32_t bitrate)
{
    uint32_t brp;
    for (brp = 1; brp <= 512; brp++) {
        uint32_t qs = KERNEL_CLOCK / (brp * bitrate);
        if (qs * brp * bitrate != KERNEL_CLOCK || qs > 128 || qs % 8)
            continue;
        if (qs < 8)
            break;
        uint32_t seg2 = qs / 8, seg1 = qs - 1 - seg2;
        return ((seg2 - 1) << FDCAN_NBTP_NSJW_Pos
                | (seg1 - 1) << FDCAN_NBTP_NTSEG1_Pos
                | (seg2 - 1) << FDCAN_NBTP_NTSEG2_Pos
                | (brp - 1) << FDCAN_NBTP_NBRP_Pos);
    }
    shutdown("Unsupported canfd_port bitrate");
}

void
canfd_port_hw_setup(uint32_t bitrate)
{
    if (!bitrate)
        shutdown("Unsupported canfd_port bitrate");
    uint32_t nbtp = compute_nbtp(bitrate);

    // Clock the controller from PLL1Q
    RCC->CCIPR5 = ((RCC->CCIPR5 & ~RCC_CCIPR5_FDCANSEL_Msk)
                   | RCC_CCIPR5_FDCANSEL_0);
    enable_pclock((uint32_t)FDCAN1);
    gpio_peripheral(GPIO_Rx, CAN_FUNCTION, 1);
    gpio_peripheral(GPIO_Tx, CAN_FUNCTION, 0);

    FDCAN1->CCCR |= FDCAN_CCCR_INIT;
    while (!(FDCAN1->CCCR & FDCAN_CCCR_INIT))
        ;
    FDCAN1->CCCR |= FDCAN_CCCR_CCE;
    FDCAN_CONFIG->CKDIV = 0;
    // FD frames without bit rate switching, automatic retransmission,
    // no protocol exception handling (as Prusa's firmware sets it)
    FDCAN1->CCCR = ((FDCAN1->CCCR | FDCAN_CCCR_FDOE | FDCAN_CCCR_PXHD)
                    & ~(FDCAN_CCCR_BRSE | FDCAN_CCCR_DAR | FDCAN_CCCR_MON
                        | FDCAN_CCCR_TEST | FDCAN_CCCR_ASM | FDCAN_CCCR_CSR
                        | FDCAN_CCCR_TXP | FDCAN_CCCR_NISO));
    FDCAN1->NBTP = nbtp;
    // All frames with 29-bit identifiers go to fifo 0 - reject the rest
    FDCAN1->RXGFC = (2 << FDCAN_RXGFC_ANFS_Pos | FDCAN_RXGFC_RRFS
                     | FDCAN_RXGFC_RRFE);
    FDCAN1->TXBC = 0;
    FDCAN1->IE = FDCAN_IE_RF0NE | FDCAN_IE_RF0LE;
    FDCAN1->ILS = 0;
    FDCAN1->ILE = FDCAN_ILE_EINT0;
    barrier();
    FDCAN1->CCCR &= ~FDCAN_CCCR_CCE;
    FDCAN1->CCCR &= ~FDCAN_CCCR_INIT;

    armcm_enable_irq(FDCAN1_IT0_IRQHandler, FDCAN1_IT0_IRQn, 1);
}
