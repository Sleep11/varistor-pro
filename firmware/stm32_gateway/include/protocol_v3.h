/**
 * @file protocol_v3.h
 * @brief VaristorPro 上行串口协议 0.3（PC <-> 安全控制网关）C99 零动态内存实现
 *
 * 严格遵循 docs/串口协议.md 与上位机 voltage_current_tester/protocol.py：
 * - 单帧上限 1024 字节，纯 ASCII，英文逗号分隔 KEY=VALUE；
 * - 强制 CRC-16/CCITT-FALSE（Poly=0x1021, Init=0xFFFF, RefIn/Out=false, XorOut=0x0000）；
 * - 拒绝重复字段、缺少 '='、非 ASCII 与超长帧；
 * - 全程零 malloc，适配 STM32F4/H7 工业级裸机或 RTOS 固件。
 */

#ifndef VARISTORPRO_PROTOCOL_V3_H
#define VARISTORPRO_PROTOCOL_V3_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PROTO_V3_VERSION        "0.3"
#define PROTO_V3_MAX_FRAME_LEN  1024U
#define PROTO_V3_MAX_FIELDS     20U

typedef enum {
    PROTO_OK = 0,
    PROTO_ERR_TOO_LONG,
    PROTO_ERR_NON_ASCII,
    PROTO_ERR_MISSING_CRC,
    PROTO_ERR_BAD_CRC_FMT,
    PROTO_ERR_CRC_MISMATCH,
    PROTO_ERR_BAD_CMD,
    PROTO_ERR_BAD_FIELD,
    PROTO_ERR_DUP_FIELD,
    PROTO_ERR_TOO_MANY_FIELDS,
    PROTO_ERR_BUF_SMALL
} proto_status_t;

typedef struct {
    const char *key;
    const char *val;
} proto_kv_t;

typedef struct {
    char        work_buf[PROTO_V3_MAX_FRAME_LEN + 1U];
    const char *command;
    proto_kv_t  fields[PROTO_V3_MAX_FIELDS];
    size_t      field_count;
} proto_frame_t;

/** 计算 CRC-16/CCITT-FALSE（与 Python crc16_ccitt_false 逐字节一致）。 */
uint16_t proto_crc16_ccitt_false(const uint8_t *data, size_t len);

/** 严格解析单行协议 0.3 帧（自动去除尾部 \r/\n）。 */
proto_status_t proto_parse_frame(const char *line, size_t len, proto_frame_t *out);

/** 查询指定字段值（未找到返回 NULL）。 */
const char *proto_get_field(const proto_frame_t *frame, const char *key);

/** 严格格式校验工具。 */
bool proto_is_hex_n(const char *s, size_t expected_len);
bool proto_is_hex16_nonzero(const char *s);
bool proto_is_hex32_nonzero(const char *s);
bool proto_parse_u32(const char *s, uint32_t *out_val);
bool proto_parse_u32_pos(const char *s, uint32_t *out_val);

/**
 * 严格解析有限正/非负十进制数并缩放为定点整数（scale_decimals=3 表示乘以 1000，如 1000.0 -> 1000000 nA）。
 * 禁止空白、前导加号、科学计数法与多余前导零。
 */
bool proto_parse_decimal_fixed(const char *s, uint8_t scale_decimals, int64_t *out_scaled);

/**
 * 为已构造好的帧体（不含 ",CRC=..."）追加 ",CRC=HHHH\n" 并返回总字节数（不含 '\0'）。
 * 返回 0 表示缓冲区不足。
 */
size_t proto_finalize_frame(char *buf, size_t buf_size, size_t body_len);

#ifdef __cplusplus
}
#endif

#endif /* VARISTORPRO_PROTOCOL_V3_H */
