/**
 * @file test_gateway_host.c
 * @brief STM32 安全控制网关核心 C99 主机单元测试套件（零依赖，-Wall -Wextra -Werror 编译）
 */

#include "gateway_fsm.h"
#include "modbus_rtu.h"
#include "protocol_v3.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint32_t now_ms;
    bool     hv_enabled;
    uint32_t dac_out;
    bool     interlock_ok;
    bool     hw_ocp_tripped;
    bool     force_fb_stuck_active;
    bool     force_below_range;
    int64_t  force_below_bound_na;
    int64_t  residual_mv;
    uint32_t wdg_feeds;
    char     last_tx[1024];
    size_t   last_tx_len;
    uint32_t tx_count;
} mock_hw_t;

static uint32_t mock_now_ms(void *ctx) { return ((mock_hw_t *)ctx)->now_ms; }

static void mock_tx_line(void *ctx, const char *line, size_t len) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    assert(len < sizeof(m->last_tx));
    memcpy(m->last_tx, line, len);
    m->last_tx[len] = '\0';
    m->last_tx_len = len;
    m->tx_count++;
}

static bool mock_set_hv_en(void *ctx, bool en) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    m->hv_enabled = en;
    if (!en) {
        m->residual_mv = 15000LL; /* 模拟关断后残压已泄放至 15.00V (<30V) */
    }
    return true;
}

static bool mock_set_dac(void *ctx, uint32_t out_code) {
    ((mock_hw_t *)ctx)->dac_out = out_code;
    return true;
}

static bool mock_hv_dis_fb(void *ctx) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    if (m->force_fb_stuck_active) {
        return false;
    }
    return !m->hv_enabled;
}

static bool mock_ilock(void *ctx) { return ((mock_hw_t *)ctx)->interlock_ok; }
static bool mock_ocp(void *ctx)   { return ((mock_hw_t *)ctx)->hw_ocp_tripped; }
static void mock_delay(void *ctx, uint32_t ms) { ((mock_hw_t *)ctx)->now_ms += ms; }
static void mock_wdg(void *ctx) { ((mock_hw_t *)ctx)->wdg_feeds++; }

static bool mock_sample_vi(void *ctx, uint32_t out_code, gw_vi_sample_t *out) {
    mock_hw_t *m = (mock_hw_t *)ctx;
    /* 确定性氧化锌模型：V = out_code * 5 V，I(5000V) = 1000uA */
    double v = (double)out_code * 5.0;
    double i_ua = (v <= 0.0) ? 0.0 : (3.0 * (v / 3750.0) + 1000.0 * pow(v / 5000.0, 35.0));
    out->voltage_mv = (int64_t)(v * 1000.0 + 0.5);
    out->current_na = (int64_t)(i_ua * 1000.0 + 0.5);
    out->v_status = GW_SAMPLE_OK;
    if (m->force_below_range) {
        out->i_status = GW_SAMPLE_BELOW_RANGE;
        out->i_bound_na = m->force_below_bound_na;
    } else {
        out->i_status = GW_SAMPLE_OK;
        out->i_bound_na = 0LL;
    }
    return true;
}

static bool mock_read_res(void *ctx, gw_residual_t *out) {
    out->residual_mv = ((mock_hw_t *)ctx)->residual_mv;
    out->status = GW_SAMPLE_OK;
    return true;
}

static void send_cmd(gateway_t *gw, const char *body) {
    char buf[1024];
    size_t blen = strlen(body);
    memcpy(buf, body, blen);
    size_t total = proto_finalize_frame(buf, sizeof(buf), blen);
    assert(total > 0U);
    gateway_on_line(gw, buf, total);
}

static void test_crc_and_protocol_parser(void) {
    /* 标准 CRC-16/CCITT-FALSE 测试向量 "123456789" -> 0x29B1 */
    uint16_t c = proto_crc16_ccitt_false((const uint8_t *)"123456789", 9U);
    assert(c == 0x29B1U);

    /* 与 docs/串口协议.md 示例完全一致 */
    const char *hello_ex = "HELLO,HELLO_ID=1122334455667788,CRC=A80A\n";
    proto_frame_t f;
    assert(proto_parse_frame(hello_ex, strlen(hello_ex), &f) == PROTO_OK);
    assert(strcmp(f.command, "HELLO") == 0);
    assert(strcmp(proto_get_field(&f, "HELLO_ID"), "1122334455667788") == 0);

    /* 错 CRC 拒绝 */
    const char *bad_crc = "HELLO,HELLO_ID=1122334455667788,CRC=0000\n";
    assert(proto_parse_frame(bad_crc, strlen(bad_crc), &f) == PROTO_ERR_CRC_MISMATCH);

    /* 重复字段拒绝 */
    char dup[128];
    const char *dup_body = "SET,SEQ=1,SEQ=2";
    memcpy(dup, dup_body, strlen(dup_body));
    size_t dl = proto_finalize_frame(dup, sizeof(dup), strlen(dup_body));
    assert(proto_parse_frame(dup, dl, &f) == PROTO_ERR_DUP_FIELD);

    /* 严格十进制解析 */
    int64_t scaled = 0;
    assert(proto_parse_decimal_fixed("1000", 3U, &scaled) && scaled == 1000000LL);
    assert(proto_parse_decimal_fixed("500.25", 3U, &scaled) && scaled == 500250LL);
    assert(!proto_parse_decimal_fixed("0100", 3U, &scaled));
    assert(!proto_parse_decimal_fixed("1e3", 3U, &scaled));
    assert(!proto_parse_decimal_fixed("+100", 3U, &scaled));
    printf("[PASS] test_crc_and_protocol_parser\n");
}

static void test_modbus_rtu_v102(void) {
    /* 1. V1.02 t1.5 / t3.5 规范校验 */
    assert(mb_calc_t35_us(9600U) == 4011U);
    assert(mb_calc_t15_us(9600U) == 1719U);
    assert(mb_calc_t35_us(38400U) == 1750U);
    assert(mb_calc_t15_us(38400U) == 750U);
    assert(mb_calc_t35_us(115200U) == 1750U);

    /* 2. FC03 组帧与标准 CRC-16/MODBUS（01 03 00 00 00 02 -> C4 0B） */
    uint8_t tx[32];
    size_t n = mb_build_read_regs(0x01U, MB_FC_READ_HOLDING, 0x0000U, 2U, tx, sizeof(tx));
    assert(n == 8U);
    assert(tx[6] == 0xC4U && tx[7] == 0x0BU);

    /* 3. FC03 正常响应解析 */
    uint8_t rx_ok[9] = { 0x01U, 0x03U, 0x04U, 0x13U, 0x88U, 0x03U, 0xE8U, 0x00U, 0x00U };
    uint16_t rcrc = mb_crc16(rx_ok, 7U);
    rx_ok[7] = (uint8_t)(rcrc & 0xFFU);
    rx_ok[8] = (uint8_t)(rcrc >> 8U);
    uint16_t regs[2] = {0};
    uint8_t exc = 0;
    assert(mb_parse_read_regs_resp(rx_ok, 9U, 0x01U, MB_FC_READ_HOLDING, 2U, regs, &exc) == MB_OK);
    assert(regs[0] == 5000U && regs[1] == 1000U);

    /* 4. 异常码响应识别 */
    uint8_t rx_exc[5] = { 0x01U, 0x83U, 0x02U, 0x00U, 0x00U };
    uint16_t ecrc = mb_crc16(rx_exc, 3U);
    rx_exc[3] = (uint8_t)(ecrc & 0xFFU);
    rx_exc[4] = (uint8_t)(ecrc >> 8U);
    assert(mb_parse_read_regs_resp(rx_exc, 5U, 0x01U, MB_FC_READ_HOLDING, 2U, regs, &exc) == MB_ERR_EXCEPTION);
    assert(exc == 0x02U);

    /* 5. FC06 写单寄存器与回显校验 */
    size_t wn = mb_build_write_single(0x01U, 0x0010U, 0x0FA0U, tx, sizeof(tx));
    assert(wn == 8U);
    assert(mb_parse_write_single_resp(tx, wn, 0x01U, 0x0010U, 0x0FA0U, &exc) == MB_OK);
    tx[7] ^= 0xFFU; /* 破坏 CRC */
    assert(mb_parse_write_single_resp(tx, wn, 0x01U, 0x0010U, 0x0FA0U, &exc) == MB_ERR_CRC_MISMATCH);
    printf("[PASS] test_modbus_rtu_v102\n");
}

static void test_gateway_full_flow_and_safety(void) {
    mock_hw_t hw;
    memset(&hw, 0, sizeof(hw));
    hw.interlock_ok = true;
    hw.hw_ocp_tripped = false;
    hw.residual_mv = 12000LL; /* 12V < 30V */

    gw_profile_t prof = {
        .device_name = "STM32-GW-V1",
        .firmware_version = "0.3.0",
        .device_serial = "GW-2026-001",
        .calibration_id = "CAL-2026-01",
        .downstream_profile_id = "HYBRID-DAC16-MB38400-V1",
        .downstream_profile_sha256 = "0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF",
        .command_watchdog_ms = 500U,
        .hard_out_max = 2000U,
        .hard_step_max = 25U,
        .hard_limit_max_na = 1200000LL, /* 1200 uA */
        .residual_safe_mv = 30000LL     /* 30 V */
    };
    gw_hal_t hal = {
        .user_ctx = &hw,
        .now_ms = mock_now_ms,
        .tx_line = mock_tx_line,
        .set_hv_enable = mock_set_hv_en,
        .set_dac_out = mock_set_dac,
        .read_hv_disable_feedback = mock_hv_dis_fb,
        .read_interlock_ok = mock_ilock,
        .read_hw_ocp_tripped = mock_ocp,
        .delay_ms = mock_delay,
        .sample_vi = mock_sample_vi,
        .read_residual = mock_read_res,
        .feed_ext_watchdog = mock_wdg
    };

    gateway_t gw;
    gateway_init(&gw, &prof, &hal, "0000000000000001");
    assert(gw.state == GW_STATE_IDLE_SAFE);
    assert(!hw.hv_enabled && hw.dac_out == 0U);

    /* 1. HELLO 握手 */
    send_cmd(&gw, "HELLO,HELLO_ID=1122334455667788");
    proto_frame_t resp;
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "HELLO") == 0);
    assert(strcmp(proto_get_field(&resp, "PROTOCOL"), "0.3") == 0);
    assert(strcmp(proto_get_field(&resp, "STATE"), "IDLE_SAFE") == 0);

    /* 2. STATUS 签发一次性 ARM_TOKEN */
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000001,QUERY_ID=2122232425262728");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    const char *tok = proto_get_field(&resp, "ARM_TOKEN");
    assert(proto_is_hex32_nonzero(tok));
    char saved_tok[33];
    memcpy(saved_tok, tok, 33U);

    /* 3. 越界参数 START 必须拒绝且消费 ARM_TOKEN */
    char start_bad[256];
    snprintf(start_bad, sizeof(start_bad),
             "START,BOOT_ID=0000000000000001,ARM_TOKEN=%s,SESSION=A1B2C3D4E5F60708,"
             "LIMIT=5000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=10,SAMPLE_WAIT_MS=5",
             saved_tok);
    send_cmd(&gw, start_bad);
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "ERR") == 0);
    assert(strcmp(proto_get_field(&resp, "CODE"), "INVALID_PARAM") == 0);
    assert(!gw.arm_token_valid); /* 已被原子消费 */

    /* 4. 重新查 STATUS 并合法 START -> 完整单步升压直至本地判停 TARGET_REACHED */
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000001,QUERY_ID=2122232425262729");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    memcpy(saved_tok, proto_get_field(&resp, "ARM_TOKEN"), 33U);

    char start_ok[256];
    snprintf(start_ok, sizeof(start_ok),
             "START,BOOT_ID=0000000000000001,ARM_TOKEN=%s,SESSION=A1B2C3D4E5F60708,"
             "LIMIT=1000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=5,SAMPLE_WAIT_MS=2",
             saved_tok);
    send_cmd(&gw, start_ok);
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "OK") == 0 && gw.state == GW_STATE_ARMED);
    assert(!hw.hv_enabled); /* START 绝不自动升压 */

    bool reached = false;
    for (uint32_t seq = 1U, out_c = 0U; seq <= 80U; ++seq, out_c += 20U) {
        char set_cmd[128];
        snprintf(set_cmd, sizeof(set_cmd), "SET,SESSION=A1B2C3D4E5F60708,SEQ=%u,OUT=%u",
                 (unsigned)seq, (unsigned)out_c);
        send_cmd(&gw, set_cmd);
        assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
        assert(strcmp(resp.command, "DATA") == 0);
        const char *stop = proto_get_field(&resp, "STOP");
        if (stop != NULL) {
            assert(strcmp(stop, "TARGET_REACHED") == 0);
            assert(strcmp(proto_get_field(&resp, "OUTPUT_COMMAND_DISABLED"), "1") == 0);
            assert(strcmp(proto_get_field(&resp, "HV_DISABLE_FEEDBACK"), "1") == 0);
            assert(!hw.hv_enabled && hw.dac_out == 0U);
            reached = true;
            break;
        }
    }
    assert(reached);

    /* 5. 看门狗超时保护测试（PC 失联自动本地关断并上发 EVENT,CODE=COMM_TIMEOUT） */
    gateway_tick(&gw);
    assert(gw.state == GW_STATE_IDLE_SAFE);
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000001,QUERY_ID=3122232425262728");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    memcpy(saved_tok, proto_get_field(&resp, "ARM_TOKEN"), 33U);
    snprintf(start_ok, sizeof(start_ok),
             "START,BOOT_ID=0000000000000001,ARM_TOKEN=%s,SESSION=B1B2C3D4E5F60708,"
             "LIMIT=1000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=5,SAMPLE_WAIT_MS=2",
             saved_tok);
    send_cmd(&gw, start_ok);
    send_cmd(&gw, "SET,SESSION=B1B2C3D4E5F60708,SEQ=1,OUT=0");
    assert(hw.hv_enabled);
    hw.now_ms += 600U; /* 超过 500ms 看门狗 */
    gateway_tick(&gw);
    assert(!hw.hv_enabled && hw.dac_out == 0U);
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "EVENT") == 0);
    assert(strcmp(proto_get_field(&resp, "CODE"), "COMM_TIMEOUT") == 0);
    assert(strcmp(proto_get_field(&resp, "STATE"), "DISCHARGING") == 0);
    assert(gw.state == GW_STATE_DISCHARGING);

    /* 6. 门盖联锁断开实时硬关断 + FAULT_LOCKED 停止喂外部看门狗测试 */
    gateway_tick(&gw);
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000001,QUERY_ID=4122232425262728");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    memcpy(saved_tok, proto_get_field(&resp, "ARM_TOKEN"), 33U);
    snprintf(start_ok, sizeof(start_ok),
             "START,BOOT_ID=0000000000000001,ARM_TOKEN=%s,SESSION=C1B2C3D4E5F60708,"
             "LIMIT=1000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=5,SAMPLE_WAIT_MS=2",
             saved_tok);
    send_cmd(&gw, start_ok);
    send_cmd(&gw, "SET,SESSION=C1B2C3D4E5F60708,SEQ=1,OUT=0");
    hw.interlock_ok = false; /* 模拟开门 */
    gateway_tick(&gw);
    assert(!hw.hv_enabled && hw.dac_out == 0U && gw.state == GW_STATE_FAULT_LOCKED);
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "EVENT") == 0);
    assert(strcmp(proto_get_field(&resp, "CODE"), "SAFETY_TRIP") == 0);
    assert(hw.wdg_feeds > 0U);
    uint32_t feeds_before = hw.wdg_feeds;
    gateway_tick(&gw);
    assert(hw.wdg_feeds == feeds_before); /* FAULT_LOCKED 不得继续喂外部看门狗 */

    /* 7. BELOW_RANGE 上界边界测试（0 < bound < LIMIT 正常回 DATA；bound <= 0 或 >= LIMIT 触发 SENSOR_FAULT + FAULT_LOCKED） */
    hw.interlock_ok = true;
    gateway_init(&gw, &prof, &hal, "0000000000000002");
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000002,QUERY_ID=5122232425262728");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    memcpy(saved_tok, proto_get_field(&resp, "ARM_TOKEN"), 33U);
    snprintf(start_ok, sizeof(start_ok),
             "START,BOOT_ID=0000000000000002,ARM_TOKEN=%s,SESSION=D1B2C3D4E5F60708,"
             "LIMIT=1000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=5,SAMPLE_WAIT_MS=2",
             saved_tok);
    send_cmd(&gw, start_ok);
    hw.force_below_range = true;
    hw.force_below_bound_na = 500000LL; /* 500 uA < 1000 uA: 合法 */
    send_cmd(&gw, "SET,SESSION=D1B2C3D4E5F60708,SEQ=1,OUT=0");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "DATA") == 0);
    assert(strcmp(proto_get_field(&resp, "I_STATUS"), "BELOW_RANGE") == 0);
    assert(strcmp(proto_get_field(&resp, "I_BOUND_UA"), "500.00") == 0);
    hw.force_below_bound_na = 1000000LL; /* 1000 uA >= LIMIT: 必须 SENSOR_FAULT + FAULT_LOCKED */
    send_cmd(&gw, "SET,SESSION=D1B2C3D4E5F60708,SEQ=2,OUT=20");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "EVENT") == 0);
    assert(strcmp(proto_get_field(&resp, "CODE"), "SENSOR_FAULT") == 0);
    assert(gw.state == GW_STATE_FAULT_LOCKED && !hw.hv_enabled && hw.dac_out == 0U);

    gateway_init(&gw, &prof, &hal, "0000000000000003");
    send_cmd(&gw, "STATUS,BOOT_ID=0000000000000003,QUERY_ID=6122232425262728");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    memcpy(saved_tok, proto_get_field(&resp, "ARM_TOKEN"), 33U);
    snprintf(start_ok, sizeof(start_ok),
             "START,BOOT_ID=0000000000000003,ARM_TOKEN=%s,SESSION=E1B2C3D4E5F60708,"
             "LIMIT=1000,OUT_START=0,OUT_MAX=1200,STEP_MAX=20,SETTLE_MS=5,SAMPLE_WAIT_MS=2",
             saved_tok);
    send_cmd(&gw, start_ok);
    hw.force_below_bound_na = 0LL; /* <= 0: 必须 SENSOR_FAULT + FAULT_LOCKED */
    send_cmd(&gw, "SET,SESSION=E1B2C3D4E5F60708,SEQ=1,OUT=0");
    assert(proto_parse_frame(hw.last_tx, hw.last_tx_len, &resp) == PROTO_OK);
    assert(strcmp(resp.command, "EVENT") == 0);
    assert(strcmp(proto_get_field(&resp, "CODE"), "SENSOR_FAULT") == 0);
    assert(gw.state == GW_STATE_FAULT_LOCKED && !hw.hv_enabled && hw.dac_out == 0U);
    hw.force_below_range = false;

    printf("[PASS] test_gateway_full_flow_and_safety\n");
}

int main(void) {
    test_crc_and_protocol_parser();
    test_modbus_rtu_v102();
    test_gateway_full_flow_and_safety();
    printf("ALL_STM32_GATEWAY_HOST_TESTS_PASSED\n");
    return 0;
}
