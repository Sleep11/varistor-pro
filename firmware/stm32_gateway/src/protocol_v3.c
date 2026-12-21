#include "protocol_v3.h"

#include <stdio.h>
#include <string.h>

uint16_t proto_crc16_ccitt_false(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFU;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint16_t)((uint16_t)data[i] << 8U);
        for (uint8_t bit = 0; bit < 8U; ++bit) {
            if ((crc & 0x8000U) != 0U) {
                crc = (uint16_t)((crc << 1U) ^ 0x1021U);
            } else {
                crc = (uint16_t)(crc << 1U);
            }
        }
    }
    return crc;
}

static bool is_upper_hex(char c) {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F');
}

static bool is_upper_cmd_char(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
}

bool proto_is_hex_n(const char *s, size_t expected_len) {
    if (s == NULL) {
        return false;
    }
    size_t i = 0;
    for (; s[i] != '\0'; ++i) {
        if (!is_upper_hex(s[i])) {
            return false;
        }
    }
    return i == expected_len;
}

static bool is_all_zero_hex(const char *s) {
    for (size_t i = 0; s[i] != '\0'; ++i) {
        if (s[i] != '0') {
            return false;
        }
    }
    return true;
}

bool proto_is_hex16_nonzero(const char *s) {
    return proto_is_hex_n(s, 16U) && !is_all_zero_hex(s);
}

bool proto_is_hex32_nonzero(const char *s) {
    return proto_is_hex_n(s, 32U) && !is_all_zero_hex(s);
}

bool proto_parse_u32(const char *s, uint32_t *out_val) {
    if (s == NULL || s[0] == '\0' || out_val == NULL) {
        return false;
    }
    if (s[0] == '0' && s[1] != '\0') {
        return false; /* 禁止多余前导零 */
    }
    uint64_t acc = 0;
    for (size_t i = 0; s[i] != '\0'; ++i) {
        if (s[i] < '0' || s[i] > '9') {
            return false;
        }
        acc = acc * 10U + (uint64_t)(s[i] - '0');
        if (acc > 0xFFFFFFFFULL) {
            return false;
        }
    }
    *out_val = (uint32_t)acc;
    return true;
}

bool proto_parse_u32_pos(const char *s, uint32_t *out_val) {
    uint32_t v = 0;
    if (!proto_parse_u32(s, &v) || v == 0U) {
        return false;
    }
    *out_val = v;
    return true;
}

bool proto_parse_decimal_fixed(const char *s, uint8_t scale_decimals, int64_t *out_scaled) {
    if (s == NULL || s[0] == '\0' || out_scaled == NULL || scale_decimals > 6U) {
        return false;
    }
    size_t idx = 0;
    bool neg = false;
    if (s[idx] == '-') {
        neg = true;
        idx++;
        if (s[idx] == '\0') {
            return false;
        }
    }
    /* 整数部分：0 或 [1-9][0-9]* */
    if (s[idx] < '0' || s[idx] > '9') {
        return false;
    }
    if (s[idx] == '0' && s[idx + 1U] >= '0' && s[idx + 1U] <= '9') {
        return false;
    }
    int64_t int_part = 0;
    while (s[idx] >= '0' && s[idx] <= '9') {
        int_part = int_part * 10 + (int64_t)(s[idx] - '0');
        if (int_part > 1000000000LL) {
            return false;
        }
        idx++;
    }
    int64_t scale_mul = 1;
    for (uint8_t k = 0; k < scale_decimals; ++k) {
        scale_mul *= 10;
    }
    int64_t frac_part = 0;
    if (s[idx] == '.') {
        idx++;
        if (s[idx] < '0' || s[idx] > '9') {
            return false;
        }
        uint8_t seen = 0;
        while (s[idx] >= '0' && s[idx] <= '9') {
            if (seen < scale_decimals) {
                frac_part = frac_part * 10 + (int64_t)(s[idx] - '0');
                seen++;
            }
            idx++;
        }
        while (seen < scale_decimals) {
            frac_part *= 10;
            seen++;
        }
    }
    if (s[idx] != '\0') {
        return false; /* 拒绝空白、指数 e/E 等非法尾部 */
    }
    int64_t total = int_part * scale_mul + frac_part;
    *out_scaled = neg ? -total : total;
    return true;
}

static uint16_t parse_hex4(const char *s) {
    uint16_t v = 0;
    for (size_t i = 0; i < 4U; ++i) {
        char c = s[i];
        uint16_t nibble = (uint16_t)((c >= '0' && c <= '9') ? (c - '0') : (c - 'A' + 10));
        v = (uint16_t)((v << 4U) | nibble);
    }
    return v;
}

proto_status_t proto_parse_frame(const char *line, size_t len, proto_frame_t *out) {
    if (line == NULL || out == NULL) {
        return PROTO_ERR_BAD_FIELD;
    }
    if (len > PROTO_V3_MAX_FRAME_LEN) {
        return PROTO_ERR_TOO_LONG;
    }
    /* 去除尾随 \n 和兼容 \r */
    while (len > 0U && (line[len - 1U] == '\n' || line[len - 1U] == '\r')) {
        len--;
    }
    if (len == 0U) {
        return PROTO_ERR_BAD_CMD;
    }
    for (size_t i = 0; i < len; ++i) {
        unsigned char uc = (unsigned char)line[i];
        if (uc < 0x20U || uc > 0x7EU) {
            return PROTO_ERR_NON_ASCII;
        }
    }
    memcpy(out->work_buf, line, len);
    out->work_buf[len] = '\0';
    out->command = NULL;
    out->field_count = 0U;

    /* 查找最后一个 ",CRC=" */
    const char *marker = ",CRC=";
    const size_t marker_len = 5U;
    if (len < marker_len + 4U) {
        return PROTO_ERR_MISSING_CRC;
    }
    const char *crc_pos = NULL;
    for (size_t i = len - marker_len; ; --i) {
        if (memcmp(out->work_buf + i, marker, marker_len) == 0) {
            crc_pos = out->work_buf + i;
            break;
        }
        if (i == 0U) {
            break;
        }
    }
    if (crc_pos == NULL) {
        return PROTO_ERR_MISSING_CRC;
    }
    const char *crc_str = crc_pos + marker_len;
    if (!proto_is_hex_n(crc_str, 4U)) {
        return PROTO_ERR_BAD_CRC_FMT;
    }
    size_t body_len = (size_t)(crc_pos - out->work_buf);
    uint16_t calc_crc = proto_crc16_ccitt_false((const uint8_t *)out->work_buf, body_len);
    uint16_t recv_crc = parse_hex4(crc_str);
    if (calc_crc != recv_crc) {
        return PROTO_ERR_CRC_MISMATCH;
    }

    /* 原地切分 body */
    out->work_buf[body_len] = '\0';
    char *p = out->work_buf;
    char *comma = strchr(p, ',');
    if (comma != NULL) {
        *comma = '\0';
    }
    if (p[0] == '\0') {
        return PROTO_ERR_BAD_CMD;
    }
    for (size_t i = 0; p[i] != '\0'; ++i) {
        if (!is_upper_cmd_char(p[i])) {
            return PROTO_ERR_BAD_CMD;
        }
    }
    out->command = p;

    if (comma == NULL) {
        return PROTO_OK;
    }
    p = comma + 1;
    while (p != NULL) {
        char *next = strchr(p, ',');
        if (next != NULL) {
            *next = '\0';
        }
        if (p[0] == '\0') {
            return PROTO_ERR_BAD_FIELD;
        }
        char *eq = strchr(p, '=');
        if (eq == NULL || eq == p) {
            return PROTO_ERR_BAD_FIELD;
        }
        *eq = '\0';
        const char *key = p;
        const char *val = eq + 1;
        for (size_t i = 0; key[i] != '\0'; ++i) {
            if (!is_upper_cmd_char(key[i])) {
                return PROTO_ERR_BAD_FIELD;
            }
        }
        for (size_t k = 0; k < out->field_count; ++k) {
            if (strcmp(out->fields[k].key, key) == 0) {
                return PROTO_ERR_DUP_FIELD;
            }
        }
        if (out->field_count >= PROTO_V3_MAX_FIELDS) {
            return PROTO_ERR_TOO_MANY_FIELDS;
        }
        out->fields[out->field_count].key = key;
        out->fields[out->field_count].val = val;
        out->field_count++;

        p = (next != NULL) ? (next + 1) : NULL;
    }
    return PROTO_OK;
}

const char *proto_get_field(const proto_frame_t *frame, const char *key) {
    if (frame == NULL || key == NULL) {
        return NULL;
    }
    for (size_t i = 0; i < frame->field_count; ++i) {
        if (strcmp(frame->fields[i].key, key) == 0) {
            return frame->fields[i].val;
        }
    }
    return NULL;
}

size_t proto_finalize_frame(char *buf, size_t buf_size, size_t body_len) {
    /* 需要追加 ",CRC=HHHH\n"（10字节）+ '\0' */
    if (buf == NULL || body_len == 0U || body_len + 11U > buf_size) {
        return 0U;
    }
    uint16_t crc = proto_crc16_ccitt_false((const uint8_t *)buf, body_len);
    int n = snprintf(buf + body_len, buf_size - body_len, ",CRC=%04X\n", (unsigned)crc);
    if (n != 10) {
        return 0U;
    }
    return body_len + 10U;
}
