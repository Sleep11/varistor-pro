/**
 * @file stm32_port_example.c
 * @brief STM32F407 / STM32H743 硬件移植参考模板（HAL + DMA + TIM t3.5 + TC DE/RE）
 *
 * 注意：本文件为工程级移植骨架参考，需在 STM32CubeIDE 生成的工程中绑定真实外设句柄后编译。
 * 核心设计原则：
 * 1) 上行 USART1（隔离 USB-UART，115200 8N1）：DMA 循环接收 + IDLE 中断按 '\n' 切行送 gateway_on_line()；
 * 2) 下行 USART2（隔离 RS-485，38400/115200 8E1）：DMA 发送 + TC 中断后延迟 80us 拉低 DE/RE；
 *    接收使用硬件定时器 TIM6 精确计时 t3.5（mb_calc_t35_us(baud)）判定完整 RTU 帧；
 * 3) 安全控制：set_hv_enable(false) 同步拉低 MCU_HV_EN 脚并写 DAC=0，HV_DISABLE_FEEDBACK 由独立硬件光耦回读；
 * 4) 外部硬件看门狗（MAX706/TPS3823）：仅在主循环健康时翻转 WDI，严禁在定时器中断里无脑喂狗。
 */

#ifdef STM32_HAL_TARGET

#include "gateway_fsm.h"
#include "modbus_rtu.h"
#include "main.h"

extern UART_HandleTypeDef huart1; /* 上行：PC 协议 0.3 */
extern UART_HandleTypeDef huart2; /* 下行：高压电源 Modbus RTU */
extern TIM_HandleTypeDef  htim6;  /* 1us 分辨率定时器，用于 Modbus t3.5 帧尾判定 */

typedef struct {
    volatile bool rs485_tx_done;
    volatile bool rs485_rx_frame_ready;
    uint8_t       rs485_rx_buf[MB_MAX_ADU_LEN];
    volatile size_t rs485_rx_len;
    uint32_t      rs485_baud;
} stm32_hw_ctx_t;

static stm32_hw_ctx_t g_hw = { .rs485_baud = 38400U };

static uint32_t stm32_now_ms(void *ctx) {
    (void)ctx;
    return HAL_GetTick();
}

static void stm32_tx_line(void *ctx, const char *line, size_t len) {
    (void)ctx;
    (void)HAL_UART_Transmit(&huart1, (uint8_t *)line, (uint16_t)len, 100U);
}

static bool stm32_set_hv_enable(void *ctx, bool enable) {
    (void)ctx;
    /* 高压使能脚：低电平关断（Fail-Safe），高电平使能（须同时串联外部安全继电器常开触点） */
    HAL_GPIO_WritePin(HV_EN_GPIO_Port, HV_EN_Pin, enable ? GPIO_PIN_SET : GPIO_PIN_RESET);
    return true;
}

static bool stm32_read_hv_disable_feedback(void *ctx) {
    (void)ctx;
    /* 独立光耦回读：实际 HV_EN 线圈/安全继电器确实断电时返回 true */
    return HAL_GPIO_ReadPin(HV_DIS_FB_GPIO_Port, HV_DIS_FB_Pin) == GPIO_PIN_SET;
}

static bool stm32_read_interlock_ok(void *ctx) {
    (void)ctx;
    /* 安全继电器（2NC 门盖 + 急停）辅助反馈闭合正常返回 true */
    return HAL_GPIO_ReadPin(INTERLOCK_OK_GPIO_Port, INTERLOCK_OK_Pin) == GPIO_PIN_SET;
}

static bool stm32_read_hw_ocp_tripped(void *ctx) {
    (void)ctx;
    /* LM311/TLV3501 硬件过流比较器 SR 锁存器告警脚（低有效或高有效按原理图配置） */
    return HAL_GPIO_ReadPin(HW_OCP_LATCH_GPIO_Port, HW_OCP_LATCH_Pin) == GPIO_PIN_SET;
}

static void stm32_feed_ext_watchdog(void *ctx) {
    (void)ctx;
    HAL_GPIO_TogglePin(EXT_WDI_GPIO_Port, EXT_WDI_Pin);
}

/** 下行 RS-485 事务示例：发送完成 TC 中断切换 DE/RE + TIM6 精准 t3.5 收帧。 */
bool stm32_rs485_transact(const uint8_t *tx, size_t tx_len,
                          uint8_t *rx_out, size_t *rx_len_out, uint32_t timeout_ms) {
    /* 1. 清洗旧 RX 缓冲 */
    g_hw.rs485_rx_len = 0U;
    g_hw.rs485_rx_frame_ready = false;
    g_hw.rs485_tx_done = false;

    /* 2. 拉高 DE/RE 进入发送态并启动 DMA 发送 */
    HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_SET);
    if (HAL_UART_Transmit_DMA(&huart2, (uint8_t *)tx, (uint16_t)tx_len) != HAL_OK) {
        HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_RESET);
        return false;
    }

    /* 3. 等待 TC（移位寄存器完全发完最后一个停止位）中断拉低 DE/RE */
    uint32_t t0 = HAL_GetTick();
    while (!g_hw.rs485_tx_done) {
        if ((HAL_GetTick() - t0) > 20U) {
            HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_RESET);
            return false;
        }
    }

    /* 4. 等待 TIM6 触发 t3.5 完整帧结束标志 */
    uint32_t t_wait = HAL_GetTick();
    while (!g_hw.rs485_rx_frame_ready) {
        if ((HAL_GetTick() - t_wait) >= timeout_ms) {
            return false;
        }
    }
    if (g_hw.rs485_rx_len > MB_MAX_ADU_LEN) {
        return false;
    }
    for (size_t i = 0; i < g_hw.rs485_rx_len; ++i) {
        rx_out[i] = g_hw.rs485_rx_buf[i];
    }
    *rx_len_out = g_hw.rs485_rx_len;
    return true;
}

/* UART2 TC 中断回调：发送彻底完成后延迟 ~80us 释放 RS-485 总线 */
void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart) {
    if (huart == &huart2) {
        /* 约 80us 保护窗后释放 DE，避免截断最后停止位 */
        for (volatile uint32_t k = 0; k < 600U; ++k) { __NOP(); }
        HAL_GPIO_WritePin(RS485_DE_GPIO_Port, RS485_DE_Pin, GPIO_PIN_RESET);
        g_hw.rs485_tx_done = true;
    }
}

/* UART2 字节接收回调：每收到 1 字节重置 TIM6 为 mb_calc_t35_us(baud) */
void stm32_rs485_on_rx_byte(uint8_t byte) {
    if (g_hw.rs485_rx_len < MB_MAX_ADU_LEN) {
        g_hw.rs485_rx_buf[g_hw.rs485_rx_len++] = byte;
    }
    __HAL_TIM_SET_COUNTER(&htim6, 0U);
    __HAL_TIM_SET_AUTORELOAD(&htim6, mb_calc_t35_us(g_hw.rs485_baud));
    HAL_TIM_Base_Start_IT(&htim6);
}

/* TIM6 更新中断：总线静默满 t3.5 -> 标记一帧 Modbus RTU 接收完毕 */
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim) {
    if (htim == &htim6) {
        HAL_TIM_Base_Stop_IT(&htim6);
        if (g_hw.rs485_rx_len > 0U) {
            g_hw.rs485_rx_frame_ready = true;
        }
    }
}

#endif /* STM32_HAL_TARGET */
