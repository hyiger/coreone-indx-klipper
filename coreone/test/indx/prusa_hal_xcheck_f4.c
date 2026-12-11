// ST's HAL drivers for the USART and its DMA streams, set up as
// Prusa's firmware for the xBuddy sets up the bus of the tool heads
// (clocks as in core_init.cpp, USART6 and its streams as in
// hal_msp.cpp, the direction pin and the receiver as in PuppyBus.cpp),
// as a program for the emulated STM32F427
//
// That code runs on real boards.  If the models of stm32_emu.py find
// fault with it, or do not carry its bytes, the models are wrong.
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <string.h>
#include "stm32f4xx_hal.h"

extern volatile uint32_t xcheck_state;
void xcheck_fail(uint32_t code) __attribute__((noreturn));
// For the test to read
volatile uint32_t xcheck_exchanges, xcheck_timeouts, xcheck_mismatches;
volatile uint32_t xcheck_rx_events, xcheck_uart_errors;

static UART_HandleTypeDef huart;
static DMA_HandleTypeDef hdma_rx, hdma_tx;

// The receiver runs all the time, into a buffer that it fills in a circle
static uint8_t rx_ring[64];
static uint8_t response[256];
static volatile uint32_t response_len, tx_done;
static uint32_t ring_pos;

// The lengths of the requests: enough to go around the buffer a few
// times, with the end of a response at its middle and at its end
static const uint8_t lengths[] = {
    1, 2, 5, 24, 32, 7, 57, 64, 3, 61, 100, 31, 33, 0xff, 8, 200, 16
};
// A request of this length gets no answer
#define LEN_NO_ANSWER 0xff

void
HAL_UART_MspInit(UART_HandleTypeDef *h)
{
    __HAL_RCC_USART6_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_DMA2_CLK_ENABLE();

    // PC6 = USART6_TX, PC7 = USART6_RX
    GPIO_InitTypeDef gpio = {
        .Pin = GPIO_PIN_6 | GPIO_PIN_7,
        .Mode = GPIO_MODE_AF_PP,
        .Pull = GPIO_PULLUP,
        .Speed = GPIO_SPEED_FREQ_VERY_HIGH,
        .Alternate = GPIO_AF8_USART6,
    };
    HAL_GPIO_Init(GPIOC, &gpio);
    // PB7 = direction of the RS-485 transceiver (high: drive)
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_7, GPIO_PIN_RESET);
    GPIO_InitTypeDef de = {
        .Pin = GPIO_PIN_7,
        .Mode = GPIO_MODE_OUTPUT_PP,
        .Pull = GPIO_NOPULL,
        .Speed = GPIO_SPEED_FREQ_HIGH,
    };
    HAL_GPIO_Init(GPIOB, &de);

    hdma_rx.Instance = DMA2_Stream1;
    hdma_rx.Init.Channel = DMA_CHANNEL_5;
    hdma_rx.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma_rx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_rx.Init.MemInc = DMA_MINC_ENABLE;
    hdma_rx.Init.PeriphDataAlignment = DMA_PDATAALIGN_BYTE;
    hdma_rx.Init.MemDataAlignment = DMA_MDATAALIGN_BYTE;
    hdma_rx.Init.Mode = DMA_CIRCULAR;
    hdma_rx.Init.Priority = DMA_PRIORITY_LOW;
    hdma_rx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    if (HAL_DMA_Init(&hdma_rx) != HAL_OK)
        xcheck_fail(2);
    __HAL_LINKDMA(h, hdmarx, hdma_rx);

    hdma_tx.Instance = DMA2_Stream6;
    hdma_tx.Init.Channel = DMA_CHANNEL_5;
    hdma_tx.Init.Direction = DMA_MEMORY_TO_PERIPH;
    hdma_tx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_tx.Init.MemInc = DMA_MINC_ENABLE;
    hdma_tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_BYTE;
    hdma_tx.Init.MemDataAlignment = DMA_MDATAALIGN_BYTE;
    hdma_tx.Init.Mode = DMA_NORMAL;
    hdma_tx.Init.Priority = DMA_PRIORITY_LOW;
    hdma_tx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    if (HAL_DMA_Init(&hdma_tx) != HAL_OK)
        xcheck_fail(3);
    __HAL_LINKDMA(h, hdmatx, hdma_tx);

    HAL_NVIC_SetPriority(DMA2_Stream1_IRQn, 9, 0);
    HAL_NVIC_EnableIRQ(DMA2_Stream1_IRQn);
    HAL_NVIC_SetPriority(DMA2_Stream6_IRQn, 9, 0);
    HAL_NVIC_EnableIRQ(DMA2_Stream6_IRQn);
    HAL_NVIC_SetPriority(USART6_IRQn, 9, 0);
    HAL_NVIC_EnableIRQ(USART6_IRQn);
}

void
USART6_IRQHandler(void)
{
    HAL_UART_IRQHandler(&huart);
}

void
DMA2_Stream1_IRQHandler(void)
{
    HAL_DMA_IRQHandler(&hdma_rx);
}

void
DMA2_Stream6_IRQHandler(void)
{
    HAL_DMA_IRQHandler(&hdma_tx);
}

// The transceiver lets go of the receive pin while it drives the bus,
// and some boards pull that pin down: the receiver is off meanwhile
static void
set_direction(int transmit)
{
    if (transmit) {
        CLEAR_BIT(huart.Instance->CR1, USART_CR1_RE);
        HAL_GPIO_WritePin(GPIOB, GPIO_PIN_7, GPIO_PIN_SET);
    } else {
        HAL_GPIO_WritePin(GPIOB, GPIO_PIN_7, GPIO_PIN_RESET);
        SET_BIT(huart.Instance->CR1, USART_CR1_RE);
    }
}

void
HAL_UART_TxCpltCallback(UART_HandleTypeDef *h)
{
    set_direction(0);
    tx_done = 1;
}

// Called with the place that the receiver has reached in its buffer:
// at the middle, at the end, and when the line goes idle
void
HAL_UARTEx_RxEventCallback(UART_HandleTypeDef *h, uint16_t pos)
{
    xcheck_rx_events++;
    uint32_t len = response_len;
    while (ring_pos != pos) {
        if (ring_pos == sizeof(rx_ring)) {
            ring_pos = 0;
            continue;
        }
        if (len < sizeof(response))
            response[len++] = rx_ring[ring_pos];
        ring_pos++;
    }
    response_len = len;
}

void
HAL_UART_ErrorCallback(UART_HandleTypeDef *h)
{
    xcheck_uart_errors++;
}

static void
clock_init(void)
{
    __HAL_RCC_PWR_CLK_ENABLE();
    __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);
    RCC_OscInitTypeDef osc = {
        .OscillatorType = RCC_OSCILLATORTYPE_HSE,
        .HSEState = RCC_HSE_ON,
        .PLL = {
            .PLLState = RCC_PLL_ON,
            .PLLSource = RCC_PLLSOURCE_HSE,
            .PLLM = 6,
            .PLLN = 168,
            .PLLP = RCC_PLLP_DIV2,
            .PLLQ = 7,
        },
    };
    if (HAL_RCC_OscConfig(&osc) != HAL_OK)
        xcheck_fail(4);
    RCC_ClkInitTypeDef clk = {
        .ClockType = (RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_SYSCLK
                      | RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2),
        .SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK,
        .AHBCLKDivider = RCC_SYSCLK_DIV1,
        .APB1CLKDivider = RCC_HCLK_DIV4,
        .APB2CLKDivider = RCC_HCLK_DIV2,
    };
    if (HAL_RCC_ClockConfig(&clk, FLASH_LATENCY_5) != HAL_OK)
        xcheck_fail(5);
}

static void
wait(volatile uint32_t *flag, uint32_t want, uint32_t timeout_ms)
{
    uint32_t start = HAL_GetTick();
    while (*flag < want && HAL_GetTick() - start < timeout_ms)
        ;
}

int
main(void)
{
    SystemCoreClock = HSI_VALUE;
    clock_init();

    huart.Instance = USART6;
    huart.Init.BaudRate = 230400;
    huart.Init.WordLength = UART_WORDLENGTH_8B;
    huart.Init.StopBits = UART_STOPBITS_1;
    huart.Init.Parity = UART_PARITY_NONE;
    huart.Init.Mode = UART_MODE_TX_RX;
    huart.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    huart.Init.OverSampling = UART_OVERSAMPLING_16;
    if (HAL_UART_Init(&huart) != HAL_OK)
        xcheck_fail(6);
    if (HAL_UARTEx_ReceiveToIdle_DMA(&huart, rx_ring, sizeof(rx_ring))
        != HAL_OK)
        xcheck_fail(7);
    xcheck_state = 1;

    static uint8_t request[256];
    for (uint32_t i = 0; i < sizeof(lengths); i++) {
        uint32_t len = lengths[i];
        for (uint32_t j = 0; j < len; j++)
            request[j] = len + i * 17 + j * 3;
        response_len = 0;
        tx_done = 0;
        set_direction(1);
        if (HAL_UART_Transmit_DMA(&huart, request, len) != HAL_OK)
            xcheck_fail(8);
        wait(&tx_done, 1, 50);
        if (!tx_done)
            xcheck_fail(9);
        // The device answers with what it got, inverted
        wait(&response_len, len, 10);
        // Something more would follow at once
        HAL_Delay(1);
        if (len == LEN_NO_ANSWER) {
            if (response_len)
                xcheck_mismatches++;
            else
                xcheck_timeouts++;
            continue;
        }
        int bad = response_len != len;
        for (uint32_t j = 0; j < len && !bad; j++)
            bad = response[j] != (uint8_t)~request[j];
        if (bad)
            xcheck_mismatches++;
        else
            xcheck_exchanges++;
    }
    xcheck_state = 2;
    for (;;)
        __WFI();
}
