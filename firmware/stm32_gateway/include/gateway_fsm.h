/**
 * @file gateway_fsm.h
 * @brief VaristorPro 安全控制网关协议 0.3 状态机与硬件抽象层（HAL）
 *
 * 严格实现 docs/串口协议.md 与 docs/hardware/双链路通信协议联合评审与软硬件实现清单.md：
 * - 状态枚举与上位机 protocol.py 100% 一致：
 *   BOOT_SAFE / IDLE_SAFE / ARMED / EXECUTING / HOLDING / OUTPUT_INHIBITED / DISCHARGING / FAULT_LOCKED
 * - 强制安全红线：
 *   1) 仅当 IDLE_SAFE && 联锁闭合 && 无硬件过流锁存 && HV_DISABLE_FEEDBACK==1 && 残压<=阈值 时签发一次性 ARM_TOKEN；
 *   2) START 仅冻结参数、绝不自动升压，越界参数一律返回 ERR,CODE=INVALID_PARAM；
 *   3) 任一步 I >= LIMIT 时，先硬件拉低 EN、清零 DAC、读回 HV_DISABLE_FEEDBACK==1，再回传 STOP=TARGET_REACHED；
 *   4) 通信看门狗到期或硬线联锁/比较器动作立即本地关断并异步上发 EVENT。
 */

#ifndef VARISTORPRO_GATEWAY_FSM_H
#define VARISTORPRO_GATEWAY_FSM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    GW_STATE_BOOT_SAFE = 0,
    GW_STATE_IDLE_SAFE,
    GW_STATE_ARMED,
    GW_STATE_EXECUTING,
    GW_STATE_HOLDING,
    GW_STATE_OUTPUT_INHIBITED,
    GW_STATE_DISCHARGING,
    GW_STATE_FAULT_LOCKED
} gw_state_t;

typedef enum {
    GW_SAMPLE_OK = 0,
    GW_SAMPLE_BELOW_RANGE,
    GW_SAMPLE_OVER_RANGE,
    GW_SAMPLE_DISCONNECTED,
    GW_SAMPLE_SATURATED,
    GW_SAMPLE_STALE,
    GW_SAMPLE_UNCALIBRATED,
    GW_SAMPLE_FAULT
} gw_sample_status_t;

typedef struct {
    int64_t            voltage_mv;     /* 实际电压，单位 mV（例如 5000.00V -> 5000000） */
    int64_t            current_na;     /* 实际电流，单位 nA（例如 1000.00uA -> 1000000） */
    int64_t            i_bound_na;     /* BELOW_RANGE 时的估计上限，单位 nA */
    gw_sample_status_t v_status;
    gw_sample_status_t i_status;
} gw_vi_sample_t;

typedef struct {
    int64_t            residual_mv;    /* 残压，单位 mV */
    gw_sample_status_t status;         /* 仅 OK 允许判定安全 */
} gw_residual_t;

/** 固件身份与硬上限配置（冻结在 Flash / Hardware Profile 中）。 */
typedef struct {
    const char *device_name;
    const char *firmware_version;
    const char *device_serial;
    const char *calibration_id;
    const char *downstream_profile_id;
    const char *downstream_profile_sha256;
    uint32_t    command_watchdog_ms;
    uint32_t    hard_out_max;          /* 固件绝对 OUT 硬上限 */
    uint32_t    hard_step_max;         /* 固件绝对单步增量硬上限 */
    int64_t     hard_limit_max_na;     /* 固件电流阈值硬上限，单位 nA（如 1000uA = 1000000） */
    int64_t     residual_safe_mv;      /* 残压安全阈值，单位 mV（如 30V = 30000） */
} gw_profile_t;

/** 硬件抽象回调表（STM32 HAL 与主机测试桩共用同一接口）。 */
typedef struct {
    void     *user_ctx;
    uint32_t (*now_ms)(void *ctx);
    void     (*tx_line)(void *ctx, const char *line, size_t len);
    bool     (*set_hv_enable)(void *ctx, bool enable);
    bool     (*set_dac_out)(void *ctx, uint32_t out_code);
    bool     (*read_hv_disable_feedback)(void *ctx); /* true = 硬件确认高压已禁止 */
    bool     (*read_interlock_ok)(void *ctx);        /* true = 门盖联锁 + 急停全部闭合正常 */
    bool     (*read_hw_ocp_tripped)(void *ctx);      /* true = 硬件过流比较器已锁存动作 */
    void     (*delay_ms)(void *ctx, uint32_t ms);
    bool     (*sample_vi)(void *ctx, uint32_t out_code, gw_vi_sample_t *out_sample);
    bool     (*read_residual)(void *ctx, gw_residual_t *out_res);
    void     (*feed_ext_watchdog)(void *ctx);        /* 喂独立硬件看门狗 MAX706 */
} gw_hal_t;

typedef struct {
    gw_profile_t profile;
    gw_hal_t     hal;
    gw_state_t   state;
    char         boot_id[17];
    char         arm_token[33];
    bool         arm_token_valid;
    char         active_session[17];
    bool         has_active_session;
    bool         output_command_disabled;

    /* 本轮冻结参数 */
    int64_t      limit_na;
    uint32_t     out_start;
    uint32_t     out_max;
    uint32_t     step_max;
    uint32_t     settle_ms;
    uint32_t     sample_wait_ms;

    /* 单步序号与最近一帧缓存（支持精确重复 SET 幂等返回） */
    uint32_t     last_seq;
    uint32_t     last_out;
    bool         has_first_step;
    uint32_t     sample_id;
    uint32_t     status_id;
    uint32_t     last_cmd_ms;
    char         last_data_frame[512];
    size_t       last_data_len;
    uint32_t     token_counter;
} gateway_t;

/** 初始化网关进入安全态（立即硬件拉低 EN 与清零 DAC）。 */
void gateway_init(gateway_t *gw, const gw_profile_t *profile, const gw_hal_t *hal, const char *boot_id_hex16);

/** 处理上位机发来的一行协议 0.3 原始帧。 */
void gateway_on_line(gateway_t *gw, const char *line, size_t len);

/** 周期性主循环调用（建议 <= 5ms）：执行看门狗、联锁/硬件过流监控、泄放状态迁移与外狗喂狗。 */
void gateway_tick(gateway_t *gw);

/** 返回状态字符串（严格匹配 protocol.py MCU_STATES）。 */
const char *gateway_state_str(gw_state_t st);

#ifdef __cplusplus
}
#endif

#endif /* VARISTORPRO_GATEWAY_FSM_H */
