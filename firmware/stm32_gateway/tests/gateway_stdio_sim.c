/**
 * @file gateway_stdio_sim.c
 * @brief 主机 STDIO 联调桥：用编译后的 STM32 C99 固件直接与 Python TestCoordinator 实跑协议 0.3 联调
 */

#include "gateway_fsm.h"
#include "protocol_v3.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint32_t now_ms;
    bool     hv_enabled;
    uint32_t dac_out;
    bool     interlock_ok;
    bool     hw_ocp_tripped;
    int64_t  residual_mv;
} sim_hw_t;

static uint32_t s_now_ms(void *ctx) { return ((sim_hw_t *)ctx)->now_ms; }
static void s_tx_line(void *ctx, const char *line, size_t len) {
    (void)ctx;
    fwrite(line, 1U, len, stdout);
    fflush(stdout);
}
static bool s_set_hv(void *ctx, bool en) {
    sim_hw_t *m = (sim_hw_t *)ctx;
    m->hv_enabled = en;
    if (!en) {
        m->residual_mv = 10000LL;
    }
    return true;
}
static bool s_set_dac(void *ctx, uint32_t out_code) {
    ((sim_hw_t *)ctx)->dac_out = out_code;
    return true;
}
static bool s_hv_dis_fb(void *ctx) { return !((sim_hw_t *)ctx)->hv_enabled; }
static bool s_ilock(void *ctx) { return ((sim_hw_t *)ctx)->interlock_ok; }
static bool s_ocp(void *ctx) { return ((sim_hw_t *)ctx)->hw_ocp_tripped; }
static void s_delay(void *ctx, uint32_t ms) { ((sim_hw_t *)ctx)->now_ms += ms; }
static bool s_sample(void *ctx, uint32_t out_code, gw_vi_sample_t *out) {
    (void)ctx;
    double v = (double)out_code * 5.0;
    double i_ua = (v <= 0.0) ? 0.0 : (3.0 * (v / 3750.0) + 1000.0 * pow(v / 5000.0, 35.0));
    out->voltage_mv = (int64_t)(v * 1000.0 + 0.5);
    out->current_na = (int64_t)(i_ua * 1000.0 + 0.5);
    out->v_status = GW_SAMPLE_OK;
    out->i_status = GW_SAMPLE_OK;
    return true;
}
static bool s_res(void *ctx, gw_residual_t *out) {
    out->residual_mv = ((sim_hw_t *)ctx)->residual_mv;
    out->status = GW_SAMPLE_OK;
    return true;
}

int main(void) {
    sim_hw_t hw = {
        .now_ms = 100U,
        .hv_enabled = false,
        .dac_out = 0U,
        .interlock_ok = true,
        .hw_ocp_tripped = false,
        .residual_mv = 10000LL
    };
    gw_profile_t prof = {
        .device_name = "STM32-GW-HOST",
        .firmware_version = "0.3.0",
        .device_serial = "STM32-001",
        .calibration_id = "CAL-2026-01",
        .downstream_profile_id = "HYBRID-DAC16-MB38400-V1",
        .downstream_profile_sha256 = "0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF",
        .command_watchdog_ms = 500U,
        .hard_out_max = 10000U,
        .hard_step_max = 50U,
        .hard_limit_max_na = 1200000LL,
        .residual_safe_mv = 30000LL
    };
    gw_hal_t hal = {
        .user_ctx = &hw,
        .now_ms = s_now_ms,
        .tx_line = s_tx_line,
        .set_hv_enable = s_set_hv,
        .set_dac_out = s_set_dac,
        .read_hv_disable_feedback = s_hv_dis_fb,
        .read_interlock_ok = s_ilock,
        .read_hw_ocp_tripped = s_ocp,
        .delay_ms = s_delay,
        .sample_vi = s_sample,
        .read_residual = s_res,
        .feed_ext_watchdog = NULL
    };

    gateway_t gw;
    gateway_init(&gw, &prof, &hal, "0000000000000001");

    char line[1200];
    while (fgets(line, (int)sizeof(line), stdin) != NULL) {
        size_t len = strlen(line);
        if (strncmp(line, "#FAULT_OPEN_DOOR", 16U) == 0) {
            hw.interlock_ok = false;
            gateway_tick(&gw);
            continue;
        }
        if (strncmp(line, "#ADVANCE_MS=", 12U) == 0) {
            unsigned int add = 0U;
            if (sscanf(line + 12, "%u", &add) == 1) {
                hw.now_ms += add;
                gateway_tick(&gw);
            }
            continue;
        }
        gateway_on_line(&gw, line, len);
        gateway_tick(&gw);
    }
    return 0;
}
