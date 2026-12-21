#include "gateway_fsm.h"
#include "protocol_v3.h"

#include <stdio.h>
#include <string.h>

const char *gateway_state_str(gw_state_t st) {
    switch (st) {
        case GW_STATE_BOOT_SAFE:        return "BOOT_SAFE";
        case GW_STATE_IDLE_SAFE:        return "IDLE_SAFE";
        case GW_STATE_ARMED:            return "ARMED";
        case GW_STATE_EXECUTING:        return "EXECUTING";
        case GW_STATE_HOLDING:          return "HOLDING";
        case GW_STATE_OUTPUT_INHIBITED: return "OUTPUT_INHIBITED";
        case GW_STATE_DISCHARGING:      return "DISCHARGING";
        case GW_STATE_FAULT_LOCKED:     return "FAULT_LOCKED";
        default:                        return "FAULT_LOCKED";
    }
}

static const char *sample_status_str(gw_sample_status_t st) {
    switch (st) {
        case GW_SAMPLE_OK:           return "OK";
        case GW_SAMPLE_BELOW_RANGE:  return "BELOW_RANGE";
        case GW_SAMPLE_OVER_RANGE:   return "OVER_RANGE";
        case GW_SAMPLE_DISCONNECTED: return "DISCONNECTED";
        case GW_SAMPLE_SATURATED:    return "SATURATED";
        case GW_SAMPLE_STALE:        return "STALE";
        case GW_SAMPLE_UNCALIBRATED: return "UNCALIBRATED";
        case GW_SAMPLE_FAULT:
        default:                     return "FAULT";
    }
}

static void send_finalized(gateway_t *gw, char *buf, size_t buf_sz, size_t body_len) {
    size_t total = proto_finalize_frame(buf, buf_sz, body_len);
    if (total > 0U && gw->hal.tx_line != NULL) {
        gw->hal.tx_line(gw->hal.user_ctx, buf, total);
    }
}

static void send_err(gateway_t *gw, const char *code, const char *session_opt) {
    char buf[256];
    int n = 0;
    if (session_opt != NULL && session_opt[0] != '\0') {
        n = snprintf(buf, sizeof(buf), "ERR,SESSION=%s,CODE=%s", session_opt, code);
    } else {
        n = snprintf(buf, sizeof(buf), "ERR,CODE=%s", code);
    }
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

static void fmt_fixed3(char *dst, size_t dst_sz, int64_t val_milli) {
    bool neg = val_milli < 0;
    uint64_t mag = neg ? (uint64_t)(-val_milli) : (uint64_t)val_milli;
    uint64_t ip = mag / 1000ULL;
    uint64_t fp = (mag % 1000ULL) / 10ULL; /* 保留 2 位小数 */
    snprintf(dst, dst_sz, "%s%llu.%02llu", neg ? "-" : "",
             (unsigned long long)ip, (unsigned long long)fp);
}

static bool hardware_disable_output(gateway_t *gw) {
    gw->output_command_disabled = true;
    if (gw->hal.set_hv_enable != NULL) {
        (void)gw->hal.set_hv_enable(gw->hal.user_ctx, false);
    }
    if (gw->hal.set_dac_out != NULL) {
        (void)gw->hal.set_dac_out(gw->hal.user_ctx, 0U);
    }
    if (gw->hal.read_hv_disable_feedback != NULL) {
        return gw->hal.read_hv_disable_feedback(gw->hal.user_ctx);
    }
    return false;
}

static bool read_residual_safe(gateway_t *gw, gw_residual_t *out_res) {
    out_res->residual_mv = 99999999LL;
    out_res->status = GW_SAMPLE_FAULT;
    if (gw->hal.read_residual != NULL && gw->hal.read_residual(gw->hal.user_ctx, out_res)) {
        return (out_res->status == GW_SAMPLE_OK) &&
               (out_res->residual_mv >= 0) &&
               (out_res->residual_mv <= gw->profile.residual_safe_mv);
    }
    return false;
}

static bool is_hardware_safe_idle(gateway_t *gw, gw_residual_t *out_res, bool *out_hv_fb) {
    bool hv_fb = (gw->hal.read_hv_disable_feedback != NULL)
                     ? gw->hal.read_hv_disable_feedback(gw->hal.user_ctx)
                     : false;
    bool ilock = (gw->hal.read_interlock_ok != NULL)
                     ? gw->hal.read_interlock_ok(gw->hal.user_ctx)
                     : false;
    bool ocp = (gw->hal.read_hw_ocp_tripped != NULL)
                   ? gw->hal.read_hw_ocp_tripped(gw->hal.user_ctx)
                   : true;
    bool res_ok = read_residual_safe(gw, out_res);
    *out_hv_fb = hv_fb;
    return gw->output_command_disabled && hv_fb && ilock && !ocp && res_ok;
}

static void generate_arm_token(gateway_t *gw) {
    gw->token_counter++;
    uint32_t t = (gw->hal.now_ms != NULL) ? gw->hal.now_ms(gw->hal.user_ctx) : 1U;
    uint32_t s1 = t ^ (gw->token_counter * 0x9E3779B9U);
    uint32_t s2 = (gw->token_counter * 0x85EBCA6BU) ^ 0xA5A55A5AU;
    uint32_t s3 = s1 ^ (s2 >> 3U) ^ 0xC2B2AE35U;
    uint32_t s4 = s2 ^ (s1 << 5U) ^ 0x165667B1U;
    snprintf(gw->arm_token, sizeof(gw->arm_token), "%08X%08X%08X%08X",
             (unsigned)(s1 | 1U), (unsigned)s2, (unsigned)s3, (unsigned)s4);
    gw->arm_token_valid = true;
}

static void emit_event(gateway_t *gw, const char *code, gw_state_t next_state) {
    bool hv_fb = hardware_disable_output(gw);
    gw->state = next_state;
    gw->arm_token_valid = false;
    gw_residual_t res;
    bool res_safe = read_residual_safe(gw, &res) &&
                    (gw->state == GW_STATE_IDLE_SAFE) &&
                    gw->output_command_disabled && hv_fb;
    char res_v_str[32];
    fmt_fixed3(res_v_str, sizeof(res_v_str), res.residual_mv);

    char buf[512];
    int n = 0;
    if (gw->has_active_session) {
        n = snprintf(
            buf, sizeof(buf),
            "EVENT,BOOT_ID=%s,SESSION=%s,CODE=%s,STATE=%s,"
            "OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u,"
            "RESIDUAL_V=%s,RESIDUAL_STATUS=%s,RESIDUAL_SAFE=%u",
            gw->boot_id, gw->active_session, code, gateway_state_str(gw->state),
            gw->output_command_disabled ? 1U : 0U,
            hv_fb ? 1U : 0U,
            res_v_str, sample_status_str(res.status), res_safe ? 1U : 0U);
    } else {
        n = snprintf(
            buf, sizeof(buf),
            "EVENT,BOOT_ID=%s,CODE=%s,STATE=%s,"
            "OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u,"
            "RESIDUAL_V=%s,RESIDUAL_STATUS=%s,RESIDUAL_SAFE=%u",
            gw->boot_id, code, gateway_state_str(gw->state),
            gw->output_command_disabled ? 1U : 0U,
            hv_fb ? 1U : 0U,
            res_v_str, sample_status_str(res.status), res_safe ? 1U : 0U);
    }
    gw->has_active_session = false;
    gw->active_session[0] = '\0';
    gw->has_first_step = false;
    gw->last_data_len = 0U;
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

void gateway_init(gateway_t *gw, const gw_profile_t *profile, const gw_hal_t *hal, const char *boot_id_hex16) {
    memset(gw, 0, sizeof(*gw));
    gw->profile = *profile;
    gw->hal = *hal;
    if (boot_id_hex16 != NULL && proto_is_hex16_nonzero(boot_id_hex16)) {
        memcpy(gw->boot_id, boot_id_hex16, 17U);
    } else {
        memcpy(gw->boot_id, "0000000000000001", 17U);
    }
    gw->state = GW_STATE_BOOT_SAFE;
    (void)hardware_disable_output(gw);

    gw_residual_t res;
    bool hv_fb = false;
    if (is_hardware_safe_idle(gw, &res, &hv_fb)) {
        gw->state = GW_STATE_IDLE_SAFE;
    } else {
        gw->state = GW_STATE_DISCHARGING;
    }
}

static void handle_hello(gateway_t *gw, const proto_frame_t *f) {
    const char *hello_id = proto_get_field(f, "HELLO_ID");
    if (f->field_count != 1U || !proto_is_hex16_nonzero(hello_id)) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }
    bool hv_fb = (gw->hal.read_hv_disable_feedback != NULL)
                     ? gw->hal.read_hv_disable_feedback(gw->hal.user_ctx)
                     : false;
    if (!gw->output_command_disabled) {
        hv_fb = false; /* HV_DISABLE_FEEDBACK=1 implies OUTPUT_COMMAND_DISABLED=1 */
    }
    const char *sess = gw->has_active_session ? gw->active_session : "NONE";
    char buf[768];
    int n = snprintf(
        buf, sizeof(buf),
        "HELLO,HELLO_ID=%s,PROTOCOL=%s,DEVICE=%s,FIRMWARE=%s,BOOT_ID=%s,"
        "DEVICE_SERIAL=%s,CALIBRATION_ID=%s,DOWNSTREAM_PROFILE_ID=%s,"
        "DOWNSTREAM_PROFILE_SHA256=%s,COMMAND_WATCHDOG_MS=%u,STATE=%s,"
        "ACTIVE_SESSION=%s,OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u",
        hello_id, PROTO_V3_VERSION,
        gw->profile.device_name, gw->profile.firmware_version, gw->boot_id,
        gw->profile.device_serial, gw->profile.calibration_id,
        gw->profile.downstream_profile_id, gw->profile.downstream_profile_sha256,
        (unsigned)gw->profile.command_watchdog_ms,
        gateway_state_str(gw->state), sess,
        gw->output_command_disabled ? 1U : 0U,
        hv_fb ? 1U : 0U);
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

static void handle_status(gateway_t *gw, const proto_frame_t *f) {
    const char *boot_id = proto_get_field(f, "BOOT_ID");
    const char *query_id = proto_get_field(f, "QUERY_ID");
    if (f->field_count != 2U || !proto_is_hex16_nonzero(boot_id) || !proto_is_hex16_nonzero(query_id)) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }
    if (strcmp(boot_id, gw->boot_id) != 0) {
        send_err(gw, "STATE_ERROR", NULL);
        return;
    }

    gw_residual_t res;
    bool hv_fb = false;
    bool all_safe = is_hardware_safe_idle(gw, &res, &hv_fb);
    if ((gw->state == GW_STATE_DISCHARGING || gw->state == GW_STATE_OUTPUT_INHIBITED ||
         gw->state == GW_STATE_BOOT_SAFE) && all_safe) {
        gw->state = GW_STATE_IDLE_SAFE;
    }

    bool can_arm = (gw->state == GW_STATE_IDLE_SAFE) && all_safe;
    if (can_arm) {
        generate_arm_token(gw);
    } else {
        gw->arm_token_valid = false;
    }
    gw->status_id++;
    if (gw->status_id == 0U) {
        gw->status_id = 1U;
    }

    char res_v_str[32];
    fmt_fixed3(res_v_str, sizeof(res_v_str), res.residual_mv);

    char buf[512];
    int n = 0;
    if (can_arm) {
        n = snprintf(
            buf, sizeof(buf),
            "STATUS,BOOT_ID=%s,QUERY_ID=%s,STATUS_ID=%u,STATE=%s,"
            "OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u,"
            "RESIDUAL_V=%s,RESIDUAL_STATUS=%s,RESIDUAL_SAFE=1,ARM_TOKEN=%s",
            gw->boot_id, query_id, (unsigned)gw->status_id, gateway_state_str(gw->state),
            gw->output_command_disabled ? 1U : 0U, hv_fb ? 1U : 0U,
            res_v_str, sample_status_str(res.status), gw->arm_token);
    } else if (gw->has_active_session) {
        n = snprintf(
            buf, sizeof(buf),
            "STATUS,BOOT_ID=%s,QUERY_ID=%s,STATUS_ID=%u,STATE=%s,"
            "OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u,"
            "RESIDUAL_V=%s,RESIDUAL_STATUS=%s,RESIDUAL_SAFE=0,SESSION=%s",
            gw->boot_id, query_id, (unsigned)gw->status_id, gateway_state_str(gw->state),
            gw->output_command_disabled ? 1U : 0U, hv_fb ? 1U : 0U,
            res_v_str, sample_status_str(res.status), gw->active_session);
    } else {
        n = snprintf(
            buf, sizeof(buf),
            "STATUS,BOOT_ID=%s,QUERY_ID=%s,STATUS_ID=%u,STATE=%s,"
            "OUTPUT_COMMAND_DISABLED=%u,HV_DISABLE_FEEDBACK=%u,"
            "RESIDUAL_V=%s,RESIDUAL_STATUS=%s,RESIDUAL_SAFE=0",
            gw->boot_id, query_id, (unsigned)gw->status_id, gateway_state_str(gw->state),
            gw->output_command_disabled ? 1U : 0U, hv_fb ? 1U : 0U,
            res_v_str, sample_status_str(res.status));
    }
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

static void handle_start(gateway_t *gw, const proto_frame_t *f) {
    const char *boot_id     = proto_get_field(f, "BOOT_ID");
    const char *arm_token   = proto_get_field(f, "ARM_TOKEN");
    const char *session     = proto_get_field(f, "SESSION");
    const char *limit_s     = proto_get_field(f, "LIMIT");
    const char *out_start_s = proto_get_field(f, "OUT_START");
    const char *out_max_s   = proto_get_field(f, "OUT_MAX");
    const char *step_max_s  = proto_get_field(f, "STEP_MAX");
    const char *settle_s    = proto_get_field(f, "SETTLE_MS");
    const char *sample_w_s  = proto_get_field(f, "SAMPLE_WAIT_MS");

    if (f->field_count != 9U ||
        !proto_is_hex16_nonzero(boot_id) ||
        !proto_is_hex32_nonzero(arm_token) ||
        !proto_is_hex16_nonzero(session) ||
        limit_s == NULL || out_start_s == NULL || out_max_s == NULL ||
        step_max_s == NULL || settle_s == NULL || sample_w_s == NULL) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }

    if (gw->state != GW_STATE_IDLE_SAFE || strcmp(boot_id, gw->boot_id) != 0 ||
        !gw->arm_token_valid || strcmp(arm_token, gw->arm_token) != 0) {
        send_err(gw, "STATE_ERROR", session);
        return;
    }

    /* 原子消费 ARM_TOKEN（即使后续参数校验失败也必须重查 STATUS 获取新令牌） */
    gw->arm_token_valid = false;

    int64_t limit_na = 0;
    uint32_t out_start = 0, out_max = 0, step_max = 0, settle_ms = 0, sample_wait_ms = 0;
    if (!proto_parse_decimal_fixed(limit_s, 3U, &limit_na) ||
        !proto_parse_u32(out_start_s, &out_start) ||
        !proto_parse_u32(out_max_s, &out_max) ||
        !proto_parse_u32_pos(step_max_s, &step_max) ||
        !proto_parse_u32(settle_s, &settle_ms) ||
        !proto_parse_u32(sample_w_s, &sample_wait_ms)) {
        send_err(gw, "INVALID_PARAM", session);
        return;
    }

    /* 固件绝对硬边界校验（严禁静默钳制） */
    if (limit_na <= 0 || limit_na > gw->profile.hard_limit_max_na ||
        out_start > out_max || out_max > gw->profile.hard_out_max ||
        step_max > gw->profile.hard_step_max ||
        settle_ms > 500U || sample_wait_ms > 200U) {
        send_err(gw, "INVALID_PARAM", session);
        return;
    }

    gw_residual_t res;
    bool hv_fb = false;
    if (!is_hardware_safe_idle(gw, &res, &hv_fb)) {
        send_err(gw, "STATE_ERROR", session);
        return;
    }

    /* 冻结本轮参数，转入 ARMED（不自动升压！） */
    memcpy(gw->active_session, session, 17U);
    gw->has_active_session = true;
    gw->limit_na = limit_na;
    gw->out_start = out_start;
    gw->out_max = out_max;
    gw->step_max = step_max;
    gw->settle_ms = settle_ms;
    gw->sample_wait_ms = sample_wait_ms;
    gw->has_first_step = false;
    gw->last_seq = 0U;
    gw->last_out = 0U;
    gw->sample_id = 0U;
    gw->last_data_len = 0U;
    gw->state = GW_STATE_ARMED;
    gw->last_cmd_ms = (gw->hal.now_ms != NULL) ? gw->hal.now_ms(gw->hal.user_ctx) : 0U;

    char buf[512];
    int n = snprintf(
        buf, sizeof(buf),
        "OK,COMMAND=START,BOOT_ID=%s,ARM_TOKEN=%s,SESSION=%s,LIMIT=%s,"
        "OUT_START=%u,OUT_MAX=%u,STEP_MAX=%u,SETTLE_MS=%u,SAMPLE_WAIT_MS=%u",
        gw->boot_id, arm_token, gw->active_session, limit_s,
        (unsigned)out_start, (unsigned)out_max, (unsigned)step_max,
        (unsigned)settle_ms, (unsigned)sample_wait_ms);
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

static void handle_set(gateway_t *gw, const proto_frame_t *f) {
    const char *session = proto_get_field(f, "SESSION");
    const char *seq_s   = proto_get_field(f, "SEQ");
    const char *out_s   = proto_get_field(f, "OUT");
    uint32_t seq = 0, out_code = 0;

    if (f->field_count != 3U || !proto_is_hex16_nonzero(session) ||
        !proto_parse_u32_pos(seq_s, &seq) || !proto_parse_u32(out_s, &out_code)) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }
    if (!gw->has_active_session || strcmp(session, gw->active_session) != 0) {
        send_err(gw, "SESSION_MISMATCH", session);
        return;
    }
    if (gw->state != GW_STATE_ARMED && gw->state != GW_STATE_HOLDING) {
        send_err(gw, "STATE_ERROR", session);
        return;
    }

    /* 精确重复最近一条 SET：直接返回缓存 DATA，不产生新采样 */
    if (gw->has_first_step && seq == gw->last_seq) {
        if (out_code == gw->last_out && gw->last_data_len > 0U && gw->hal.tx_line != NULL) {
            gw->hal.tx_line(gw->hal.user_ctx, gw->last_data_frame, gw->last_data_len);
            return;
        }
        send_err(gw, "SEQ_CONFLICT", session);
        return;
    }

    if (seq != gw->last_seq + 1U) {
        send_err(gw, "SEQ_MISMATCH", session);
        return;
    }
    if (out_code > gw->out_max || out_code > gw->profile.hard_out_max) {
        send_err(gw, "OUT_RANGE", session);
        return;
    }
    if (!gw->has_first_step) {
        if (out_code != gw->out_start) {
            send_err(gw, "OUT_RANGE", session);
            return;
        }
    } else {
        if (out_code <= gw->last_out || (out_code - gw->last_out) > gw->step_max) {
            send_err(gw, "STEP_RANGE", session);
            return;
        }
    }

    /* 安全硬线前置复检 */
    bool ilock = (gw->hal.read_interlock_ok != NULL) ? gw->hal.read_interlock_ok(gw->hal.user_ctx) : false;
    bool ocp   = (gw->hal.read_hw_ocp_tripped != NULL) ? gw->hal.read_hw_ocp_tripped(gw->hal.user_ctx) : true;
    if (!ilock || ocp) {
        emit_event(gw, "SAFETY_TRIP", GW_STATE_FAULT_LOCKED);
        return;
    }

    gw->state = GW_STATE_EXECUTING;
    gw->last_cmd_ms = (gw->hal.now_ms != NULL) ? gw->hal.now_ms(gw->hal.user_ctx) : 0U;

    /* 更新输出 */
    gw->output_command_disabled = false;
    if (gw->hal.set_hv_enable != NULL && !gw->hal.set_hv_enable(gw->hal.user_ctx, true)) {
        emit_event(gw, "HW_ENABLE_FAULT", GW_STATE_FAULT_LOCKED);
        return;
    }
    if (gw->hal.set_dac_out != NULL && !gw->hal.set_dac_out(gw->hal.user_ctx, out_code)) {
        emit_event(gw, "DOWNSTREAM_FAULT", GW_STATE_FAULT_LOCKED);
        return;
    }

    if (gw->hal.delay_ms != NULL) {
        if (gw->settle_ms > 0U) {
            gw->hal.delay_ms(gw->hal.user_ctx, gw->settle_ms);
        }
        if (gw->sample_wait_ms > 0U) {
            gw->hal.delay_ms(gw->hal.user_ctx, gw->sample_wait_ms);
        }
    }

    /* 采样前后再次检查硬件比较器与联锁 */
    ilock = (gw->hal.read_interlock_ok != NULL) ? gw->hal.read_interlock_ok(gw->hal.user_ctx) : false;
    ocp   = (gw->hal.read_hw_ocp_tripped != NULL) ? gw->hal.read_hw_ocp_tripped(gw->hal.user_ctx) : true;
    if (!ilock || ocp) {
        emit_event(gw, "SAFETY_TRIP", GW_STATE_FAULT_LOCKED);
        return;
    }

    gw_vi_sample_t smp;
    memset(&smp, 0, sizeof(smp));
    smp.v_status = GW_SAMPLE_FAULT;
    smp.i_status = GW_SAMPLE_FAULT;
    if (gw->hal.sample_vi == NULL || !gw->hal.sample_vi(gw->hal.user_ctx, out_code, &smp)) {
        emit_event(gw, "SENSOR_FAULT", GW_STATE_FAULT_LOCKED);
        return;
    }

    /* 采样故障必须立即先关断高压再发 EVENT */
    if (smp.v_status != GW_SAMPLE_OK ||
        (smp.i_status != GW_SAMPLE_OK && smp.i_status != GW_SAMPLE_BELOW_RANGE)) {
        emit_event(gw, "SENSOR_FAULT", GW_STATE_FAULT_LOCKED);
        return;
    }

    gw->has_first_step = true;
    gw->last_seq = seq;
    gw->last_out = out_code;
    gw->sample_id++;

    char v_str[32], i_str[32], ib_str[32];
    fmt_fixed3(v_str, sizeof(v_str), smp.voltage_mv);
    fmt_fixed3(i_str, sizeof(i_str), smp.current_na);

    /* 核心本地过流判停：达到 LIMIT 时先硬件关断并验证反馈，再回传 TARGET_REACHED */
    bool target_reached = (smp.i_status == GW_SAMPLE_OK) && (smp.current_na >= gw->limit_na);
    char buf[512];
    int n = 0;

    if (target_reached) {
        bool hv_fb = hardware_disable_output(gw);
        if (!hv_fb) {
            emit_event(gw, "HV_DISABLE_FEEDBACK_FAILED", GW_STATE_FAULT_LOCKED);
            return;
        }
        gw->state = GW_STATE_DISCHARGING;
        n = snprintf(
            buf, sizeof(buf),
            "DATA,SESSION=%s,SEQ=%u,OUT=%u,V=%s,I=%s,V_STATUS=%s,I_STATUS=%s,"
            "SAMPLE_ID=%u,STOP=TARGET_REACHED,OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1",
            gw->active_session, (unsigned)seq, (unsigned)out_code,
            v_str, i_str, sample_status_str(smp.v_status), sample_status_str(smp.i_status),
            (unsigned)gw->sample_id);
        gw->has_active_session = false;
        gw->active_session[0] = '\0';
    } else if (smp.i_status == GW_SAMPLE_BELOW_RANGE) {
        /* 只有估计上限严格低于 LIMIT 才允许继续升压，否则按传感器故障关断。 */
        if (smp.i_bound_na <= 0 || smp.i_bound_na >= gw->limit_na) {
            emit_event(gw, "SENSOR_FAULT", GW_STATE_FAULT_LOCKED);
            return;
        }
        fmt_fixed3(ib_str, sizeof(ib_str), smp.i_bound_na);
        gw->state = GW_STATE_HOLDING;
        n = snprintf(
            buf, sizeof(buf),
            "DATA,SESSION=%s,SEQ=%u,OUT=%u,V=%s,I=%s,V_STATUS=%s,I_STATUS=%s,"
            "I_BOUND_UA=%s,SAMPLE_ID=%u",
            gw->active_session, (unsigned)seq, (unsigned)out_code,
            v_str, i_str, sample_status_str(smp.v_status), sample_status_str(smp.i_status),
            ib_str, (unsigned)gw->sample_id);
    } else {
        gw->state = GW_STATE_HOLDING;
        n = snprintf(
            buf, sizeof(buf),
            "DATA,SESSION=%s,SEQ=%u,OUT=%u,V=%s,I=%s,V_STATUS=%s,I_STATUS=%s,SAMPLE_ID=%u",
            gw->active_session, (unsigned)seq, (unsigned)out_code,
            v_str, i_str, sample_status_str(smp.v_status), sample_status_str(smp.i_status),
            (unsigned)gw->sample_id);
    }

    if (n > 0) {
        size_t total = proto_finalize_frame(buf, sizeof(buf), (size_t)n);
        if (total > 0U) {
            memcpy(gw->last_data_frame, buf, total);
            gw->last_data_len = total;
            if (gw->hal.tx_line != NULL) {
                gw->hal.tx_line(gw->hal.user_ctx, buf, total);
            }
        }
    }
}

static void handle_stop(gateway_t *gw, const proto_frame_t *f) {
    const char *session   = proto_get_field(f, "SESSION");
    const char *action_id = proto_get_field(f, "ACTION_ID");
    if (f->field_count != 2U || !proto_is_hex16_nonzero(session) || !proto_is_hex16_nonzero(action_id)) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }
    bool hv_fb = hardware_disable_output(gw);
    gw->arm_token_valid = false;
    gw->has_active_session = false;
    gw->active_session[0] = '\0';
    gw->state = hv_fb ? GW_STATE_DISCHARGING : GW_STATE_FAULT_LOCKED;

    char buf[256];
    int n = snprintf(
        buf, sizeof(buf),
        "OK,COMMAND=STOP,SESSION=%s,ACTION_ID=%s,OUTPUT_COMMAND_DISABLED=1,"
        "HV_DISABLE_FEEDBACK=%u,STATE=%s",
        session, action_id, hv_fb ? 1U : 0U, gateway_state_str(gw->state));
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

static void handle_disable_output(gateway_t *gw, const proto_frame_t *f) {
    const char *boot_id   = proto_get_field(f, "BOOT_ID");
    const char *action_id = proto_get_field(f, "ACTION_ID");
    if (f->field_count != 2U || !proto_is_hex16_nonzero(boot_id) || !proto_is_hex16_nonzero(action_id)) {
        send_err(gw, "BAD_FRAME", NULL);
        return;
    }
    bool hv_fb = hardware_disable_output(gw);
    gw->arm_token_valid = false;
    gw->has_active_session = false;
    gw->active_session[0] = '\0';
    gw->state = hv_fb ? GW_STATE_DISCHARGING : GW_STATE_FAULT_LOCKED;

    char buf[256];
    int n = snprintf(
        buf, sizeof(buf),
        "OK,COMMAND=DISABLE_OUTPUT,BOOT_ID=%s,ACTION_ID=%s,OUTPUT_COMMAND_DISABLED=1,"
        "HV_DISABLE_FEEDBACK=%u,STATE=%s",
        gw->boot_id, action_id, hv_fb ? 1U : 0U, gateway_state_str(gw->state));
    if (n > 0) {
        send_finalized(gw, buf, sizeof(buf), (size_t)n);
    }
}

void gateway_on_line(gateway_t *gw, const char *line, size_t len) {
    if (gw == NULL || line == NULL) {
        return;
    }
    proto_frame_t frame;
    proto_status_t st = proto_parse_frame(line, len, &frame);
    if (st == PROTO_ERR_CRC_MISMATCH || st == PROTO_ERR_BAD_CRC_FMT) {
        send_err(gw, "BAD_CRC", gw->has_active_session ? gw->active_session : NULL);
        return;
    }
    if (st != PROTO_OK) {
        send_err(gw, "BAD_FRAME", gw->has_active_session ? gw->active_session : NULL);
        return;
    }

    if (strcmp(frame.command, "HELLO") == 0) {
        handle_hello(gw, &frame);
    } else if (strcmp(frame.command, "STATUS") == 0) {
        handle_status(gw, &frame);
    } else if (strcmp(frame.command, "START") == 0) {
        handle_start(gw, &frame);
    } else if (strcmp(frame.command, "SET") == 0) {
        handle_set(gw, &frame);
    } else if (strcmp(frame.command, "STOP") == 0) {
        handle_stop(gw, &frame);
    } else if (strcmp(frame.command, "DISABLE_OUTPUT") == 0) {
        handle_disable_output(gw, &frame);
    } else {
        send_err(gw, "BAD_FRAME", gw->has_active_session ? gw->active_session : NULL);
    }
}

void gateway_tick(gateway_t *gw) {
    if (gw == NULL) {
        return;
    }
    /* 仅健康态喂狗：FAULT_LOCKED 时停止翻转 WDI，允许外部 MAX706 复位卡死软件。 */
    if (gw->hal.feed_ext_watchdog != NULL && gw->state != GW_STATE_FAULT_LOCKED) {
        gw->hal.feed_ext_watchdog(gw->hal.user_ctx);
    }

    bool active = (gw->state == GW_STATE_ARMED || gw->state == GW_STATE_EXECUTING ||
                   gw->state == GW_STATE_HOLDING);
    if (active) {
        /* 1. 硬件联锁与比较器实时保护 */
        bool ilock = (gw->hal.read_interlock_ok != NULL) ? gw->hal.read_interlock_ok(gw->hal.user_ctx) : false;
        bool ocp   = (gw->hal.read_hw_ocp_tripped != NULL) ? gw->hal.read_hw_ocp_tripped(gw->hal.user_ctx) : true;
        if (!ilock || ocp) {
            emit_event(gw, "SAFETY_TRIP", GW_STATE_FAULT_LOCKED);
            return;
        }
        /* 2. 通信看门狗保护（PC 失联自动本地关断） */
        if (gw->hal.now_ms != NULL && gw->profile.command_watchdog_ms > 0U) {
            uint32_t now = gw->hal.now_ms(gw->hal.user_ctx);
            if ((uint32_t)(now - gw->last_cmd_ms) >= gw->profile.command_watchdog_ms) {
                emit_event(gw, "COMM_TIMEOUT", GW_STATE_DISCHARGING);
                return;
            }
        }
    } else if (gw->state == GW_STATE_DISCHARGING || gw->state == GW_STATE_OUTPUT_INHIBITED) {
        gw_residual_t res;
        bool hv_fb = false;
        if (is_hardware_safe_idle(gw, &res, &hv_fb)) {
            gw->state = GW_STATE_IDLE_SAFE;
        }
    }
}
