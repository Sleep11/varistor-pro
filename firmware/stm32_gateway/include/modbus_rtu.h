/**
 * @file modbus_rtu.h
 * @brief 下行高压电源 Modbus RTU 主站核心（严格遵循 Modbus over Serial Line V1.02）
 *
 * - 精准实现 CRC-16/MODBUS（Poly=0x8005 / 反转 0xA001，低字节先发 LSB-first）；
 * - 按 V1.02 规范计算 t1.5 / t3.5（<=19200 bps 缩放，>19200 bps 固定 750us / 1750us）；
 * - 支持 FC03 / FC04 / FC06 / FC16 组帧与严格应答校验（含异常码识别）。
 */

#ifndef VARISTORPRO_MODBUS_RTU_H
#define VARISTORPRO_MODBUS_RTU_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MB_FC_READ_HOLDING     0x03U
#define MB_FC_READ_INPUT       0x04U
#define MB_FC_WRITE_SINGLE     0x06U
#define MB_FC_WRITE_MULTIPLE   0x10U
#define MB_MAX_ADU_LEN         256U

typedef enum {
    MB_OK = 0,
    MB_ERR_PARAM,
    MB_ERR_SHORT_FRAME,
    MB_ERR_CRC_MISMATCH,
    MB_ERR_SLAVE_MISMATCH,
    MB_ERR_FC_MISMATCH,
    MB_ERR_EXCEPTION,
    MB_ERR_LEN_MISMATCH
} mb_status_t;

/** 计算 CRC-16/MODBUS（反转多项式 0xA001，初值 0xFFFF）。 */
uint16_t mb_crc16(const uint8_t *data, size_t len);

/** 按 Modbus Serial Line V1.02 计算帧内最大字节间隔 t1.5（微秒）。 */
uint32_t mb_calc_t15_us(uint32_t baudrate);

/** 按 Modbus Serial Line V1.02 计算帧间最小静默间隔 t3.5（微秒）。 */
uint32_t mb_calc_t35_us(uint32_t baudrate);

/** 构造 FC03 / FC04 读寄存器请求帧（固定 8 字节）。 */
size_t mb_build_read_regs(uint8_t slave, uint8_t fc, uint16_t start_addr, uint16_t qty,
                          uint8_t *out_buf, size_t out_cap);

/** 构造 FC06 写单寄存器请求帧（固定 8 字节）。 */
size_t mb_build_write_single(uint8_t slave, uint16_t reg_addr, uint16_t reg_val,
                             uint8_t *out_buf, size_t out_cap);

/** 构造 FC16 写多寄存器请求帧。 */
size_t mb_build_write_multiple(uint8_t slave, uint16_t start_addr, const uint16_t *vals,
                               uint16_t qty, uint8_t *out_buf, size_t out_cap);

/** 校验 FC03 / FC04 读响应并提取大端 16 位寄存器数组。 */
mb_status_t mb_parse_read_regs_resp(const uint8_t *rx, size_t rx_len,
                                    uint8_t expected_slave, uint8_t expected_fc,
                                    uint16_t expected_qty,
                                    uint16_t *out_regs, uint8_t *out_exc_code);

/** 校验 FC06 写单寄存器回显响应。 */
mb_status_t mb_parse_write_single_resp(const uint8_t *rx, size_t rx_len,
                                       uint8_t expected_slave, uint16_t expected_addr,
                                       uint16_t expected_val, uint8_t *out_exc_code);

#ifdef __cplusplus
}
#endif

#endif /* VARISTORPRO_MODBUS_RTU_H */
