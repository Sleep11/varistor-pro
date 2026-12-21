#include "modbus_rtu.h"

uint16_t mb_crc16(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFU;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint16_t)data[i];
        for (uint8_t bit = 0; bit < 8U; ++bit) {
            if ((crc & 0x0001U) != 0U) {
                crc = (uint16_t)((crc >> 1U) ^ 0xA001U);
            } else {
                crc = (uint16_t)(crc >> 1U);
            }
        }
    }
    return crc;
}

uint32_t mb_calc_t15_us(uint32_t baudrate) {
    if (baudrate == 0U || baudrate > 19200U) {
        return 750U;
    }
    /* 1.5 char * 11 bits * 1e6 / baud = 16500000 / baud（向上取整） */
    return (16500000U + baudrate - 1U) / baudrate;
}

uint32_t mb_calc_t35_us(uint32_t baudrate) {
    if (baudrate == 0U || baudrate > 19200U) {
        return 1750U;
    }
    /* 3.5 char * 11 bits * 1e6 / baud = 38500000 / baud（向上取整） */
    return (38500000U + baudrate - 1U) / baudrate;
}

static size_t append_crc_lsb_first(uint8_t *buf, size_t body_len, size_t cap) {
    if (body_len + 2U > cap) {
        return 0U;
    }
    uint16_t crc = mb_crc16(buf, body_len);
    buf[body_len]      = (uint8_t)(crc & 0xFFU);        /* LSB first */
    buf[body_len + 1U] = (uint8_t)((crc >> 8U) & 0xFFU); /* MSB second */
    return body_len + 2U;
}

static bool verify_crc_lsb_first(const uint8_t *buf, size_t len) {
    if (len < 4U) {
        return false;
    }
    uint16_t calc = mb_crc16(buf, len - 2U);
    uint16_t recv = (uint16_t)((uint16_t)buf[len - 2U] | ((uint16_t)buf[len - 1U] << 8U));
    return calc == recv;
}

size_t mb_build_read_regs(uint8_t slave, uint8_t fc, uint16_t start_addr, uint16_t qty,
                          uint8_t *out_buf, size_t out_cap) {
    if (out_buf == NULL || out_cap < 8U || qty == 0U || qty > 125U) {
        return 0U;
    }
    if (fc != MB_FC_READ_HOLDING && fc != MB_FC_READ_INPUT) {
        return 0U;
    }
    out_buf[0] = slave;
    out_buf[1] = fc;
    out_buf[2] = (uint8_t)(start_addr >> 8U);
    out_buf[3] = (uint8_t)(start_addr & 0xFFU);
    out_buf[4] = (uint8_t)(qty >> 8U);
    out_buf[5] = (uint8_t)(qty & 0xFFU);
    return append_crc_lsb_first(out_buf, 6U, out_cap);
}

size_t mb_build_write_single(uint8_t slave, uint16_t reg_addr, uint16_t reg_val,
                             uint8_t *out_buf, size_t out_cap) {
    if (out_buf == NULL || out_cap < 8U) {
        return 0U;
    }
    out_buf[0] = slave;
    out_buf[1] = MB_FC_WRITE_SINGLE;
    out_buf[2] = (uint8_t)(reg_addr >> 8U);
    out_buf[3] = (uint8_t)(reg_addr & 0xFFU);
    out_buf[4] = (uint8_t)(reg_val >> 8U);
    out_buf[5] = (uint8_t)(reg_val & 0xFFU);
    return append_crc_lsb_first(out_buf, 6U, out_cap);
}

size_t mb_build_write_multiple(uint8_t slave, uint16_t start_addr, const uint16_t *vals,
                               uint16_t qty, uint8_t *out_buf, size_t out_cap) {
    if (out_buf == NULL || vals == NULL || qty == 0U || qty > 123U) {
        return 0U;
    }
    size_t body_len = 7U + (size_t)qty * 2U;
    if (body_len + 2U > out_cap) {
        return 0U;
    }
    out_buf[0] = slave;
    out_buf[1] = MB_FC_WRITE_MULTIPLE;
    out_buf[2] = (uint8_t)(start_addr >> 8U);
    out_buf[3] = (uint8_t)(start_addr & 0xFFU);
    out_buf[4] = (uint8_t)(qty >> 8U);
    out_buf[5] = (uint8_t)(qty & 0xFFU);
    out_buf[6] = (uint8_t)(qty * 2U);
    for (uint16_t i = 0; i < qty; ++i) {
        out_buf[7U + i * 2U]      = (uint8_t)(vals[i] >> 8U);
        out_buf[7U + i * 2U + 1U] = (uint8_t)(vals[i] & 0xFFU);
    }
    return append_crc_lsb_first(out_buf, body_len, out_cap);
}

mb_status_t mb_parse_read_regs_resp(const uint8_t *rx, size_t rx_len,
                                    uint8_t expected_slave, uint8_t expected_fc,
                                    uint16_t expected_qty,
                                    uint16_t *out_regs, uint8_t *out_exc_code) {
    if (rx == NULL || out_regs == NULL || expected_qty == 0U) {
        return MB_ERR_PARAM;
    }
    if (rx_len < 5U) {
        return MB_ERR_SHORT_FRAME;
    }
    if (!verify_crc_lsb_first(rx, rx_len)) {
        return MB_ERR_CRC_MISMATCH;
    }
    if (rx[0] != expected_slave) {
        return MB_ERR_SLAVE_MISMATCH;
    }
    if (rx[1] == (uint8_t)(expected_fc | 0x80U)) {
        if (out_exc_code != NULL) {
            *out_exc_code = rx[2];
        }
        return MB_ERR_EXCEPTION;
    }
    if (rx[1] != expected_fc) {
        return MB_ERR_FC_MISMATCH;
    }
    size_t expected_bytes = (size_t)expected_qty * 2U;
    if (rx[2] != (uint8_t)expected_bytes || rx_len != 3U + expected_bytes + 2U) {
        return MB_ERR_LEN_MISMATCH;
    }
    for (uint16_t i = 0; i < expected_qty; ++i) {
        out_regs[i] = (uint16_t)(((uint16_t)rx[3U + i * 2U] << 8U) | (uint16_t)rx[4U + i * 2U]);
    }
    return MB_OK;
}

mb_status_t mb_parse_write_single_resp(const uint8_t *rx, size_t rx_len,
                                       uint8_t expected_slave, uint16_t expected_addr,
                                       uint16_t expected_val, uint8_t *out_exc_code) {
    if (rx == NULL) {
        return MB_ERR_PARAM;
    }
    if (rx_len < 5U) {
        return MB_ERR_SHORT_FRAME;
    }
    if (!verify_crc_lsb_first(rx, rx_len)) {
        return MB_ERR_CRC_MISMATCH;
    }
    if (rx[0] != expected_slave) {
        return MB_ERR_SLAVE_MISMATCH;
    }
    if (rx[1] == (uint8_t)(MB_FC_WRITE_SINGLE | 0x80U)) {
        if (out_exc_code != NULL) {
            *out_exc_code = rx[2];
        }
        return MB_ERR_EXCEPTION;
    }
    if (rx[1] != MB_FC_WRITE_SINGLE) {
        return MB_ERR_FC_MISMATCH;
    }
    if (rx_len != 8U) {
        return MB_ERR_LEN_MISMATCH;
    }
    uint16_t addr = (uint16_t)(((uint16_t)rx[2] << 8U) | (uint16_t)rx[3]);
    uint16_t val  = (uint16_t)(((uint16_t)rx[4] << 8U) | (uint16_t)rx[5]);
    if (addr != expected_addr || val != expected_val) {
        return MB_ERR_LEN_MISMATCH;
    }
    return MB_OK;
}
