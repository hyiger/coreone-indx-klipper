// Start-up code of the programs of prusa_hal_xcheck.py
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <stdint.h>
#include <string.h>
#ifdef STM32H503xx
#include "stm32h5xx.h"
#else
#include "stm32f4xx.h"
#endif

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _stack_end;

// What the HAL wants from the "system" file of a project
uint32_t SystemCoreClock;
const uint8_t AHBPrescTable[16] = {
    0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 6, 7, 8, 9
};
const uint8_t APBPrescTable[8] = { 0, 0, 0, 0, 1, 2, 3, 4 };

// The HAL measures its timeouts (in ms) with this.  The cycle counter
// of the processor serves; it is not started with an interrupt as the
// tick of a HAL project is.
uint32_t
HAL_GetTick(void)
{
    return DWT->CYCCNT / (SystemCoreClock / 1000);
}

HAL_StatusTypeDef
HAL_InitTick(uint32_t prio)
{
    return HAL_OK;
}

// The test reads these
volatile uint32_t xcheck_state, xcheck_failed;

void __attribute__((noreturn))
xcheck_fail(uint32_t code)
{
    xcheck_failed = code;
    for (;;)
        ;
}

void
abort(void)
{
    xcheck_fail(0xab);
}

static void
unexpected_handler(void)
{
    xcheck_fail(0xe0 | (SCB->ICSR & 0x0f));
}

int main(void);

void
Reset_Handler(void)
{
    memcpy(&_sdata, &_sidata, (char*)&_edata - (char*)&_sdata);
    memset(&_sbss, 0, (char*)&_ebss - (char*)&_sbss);
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    main();
    xcheck_fail(0xff);
}

#ifdef STM32H503xx
void FDCAN1_IT0_IRQHandler(void);
#else
void USART6_IRQHandler(void);
void DMA2_Stream1_IRQHandler(void);
void DMA2_Stream6_IRQHandler(void);
#endif

const void *const xcheck_vectors[] __attribute__((section(".vectors"))) = {
    [0] = &_stack_end,
    [1] = Reset_Handler,
    [2 ... 15] = unexpected_handler,
#ifdef STM32H503xx
    [16 + FDCAN1_IT0_IRQn] = FDCAN1_IT0_IRQHandler,
#else
    [16 + DMA2_Stream1_IRQn] = DMA2_Stream1_IRQHandler,
    [16 + DMA2_Stream6_IRQn] = DMA2_Stream6_IRQHandler,
    [16 + USART6_IRQn] = USART6_IRQHandler,
#endif
};
