import unittest
from decimal import Decimal

from voltage_current_tester.protocol import (
    ProtocolError,
    Sample,
    build_frame,
    build_hello,
    build_set,
    build_start_command,
    crc16_ccitt_false,
    interpolate_current_at_voltage,
    interpolate_voltage_at_current,
    parse_data,
    parse_data_line,
    parse_err,
    parse_event,
    parse_frame,
    parse_hello,
    parse_status,
)


def frame_with_body(body: str) -> str:
    """为手写帧体追加合法 CRC,用于构造缺字段/重复字段/非法值等测试帧。"""
    crc = crc16_ccitt_false(body.encode("ascii"))
    return f"{body},CRC={crc:04X}"


class ProtocolTest(unittest.TestCase):
    def test_build_start_command(self) -> None:
        self.assertEqual(build_start_command(1000, 5, 50), "START,LIMIT=1000,STEP=5,INTERVAL=50")

    def test_parse_data_line(self) -> None:
        sample = parse_data_line("DATA,V=5000.00,I=1001.50,OUT=500,STOP=OVER_CURRENT")
        self.assertIsNotNone(sample)
        assert sample is not None
        self.assertEqual(sample.voltage_v, 5000.0)
        self.assertEqual(sample.current_ua, 1001.5)
        self.assertEqual(sample.output, 500)
        self.assertEqual(sample.stop_reason, "OVER_CURRENT")

    def test_parse_ignores_non_data(self) -> None:
        self.assertIsNone(parse_data_line("OK"))

    def test_interpolation(self) -> None:
        samples = [
            Sample(voltage_v=100, current_ua=10),
            Sample(voltage_v=200, current_ua=30),
        ]
        self.assertEqual(interpolate_current_at_voltage(samples, 150), 20)

    def test_interpolation_out_of_range(self) -> None:
        samples = [Sample(voltage_v=100, current_ua=10)]
        self.assertIsNone(interpolate_current_at_voltage(samples, 75))

    def test_current_interpolation_uses_adjacent_acquisition_points(self) -> None:
        samples = [
            Sample(voltage_v=0, current_ua=0),
            Sample(voltage_v=100, current_ua=100),
            Sample(voltage_v=50, current_ua=500),
        ]

        self.assertEqual(interpolate_current_at_voltage(samples, 75), 75)

    def test_voltage_interpolation_at_current(self) -> None:
        samples = [
            Sample(voltage_v=4900, current_ua=900),
            Sample(voltage_v=5100, current_ua=1100),
        ]

        self.assertEqual(interpolate_voltage_at_current(samples, 1000), 5000)


class ProtocolV3Test(unittest.TestCase):
    """协议 0.3 帧层:CRC 固定向量、构造、严格解析与非法输入。

    非法帧一律用 frame_with_body 构造合法 CRC,确保走到字段/值校验逻辑
    (避免假 CRC 先被 parse_frame 拒绝造成的假阳性)。
    """

    DATA_BODY = ("DATA,SESSION=A1B2C3D4E5F60708,SEQ=137,OUT=685,V=3425.6,I=125.3,"
                 "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=137")

    def test_crc16_matches_document_fixed_vectors(self) -> None:
        cases = [
            ("HELLO,HELLO_ID=1122334455667788", 0xA80A),
            ("SET,SESSION=A1B2C3D4E5F60708,SEQ=137,OUT=685", 0x4D14),
            (self.DATA_BODY, 0x51AE),
            ("DATA,SESSION=A1B2C3D4E5F60708,SEQ=864,OUT=4315,V=5007.8,I=1021.7,"
             "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=864,STOP=TARGET_REACHED,"
             "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1", 0xE196),
            ("START,BOOT_ID=0000000000000001,ARM_TOKEN=3132333435363738393A3B3C3D3E3F40,"
             "SESSION=A1B2C3D4E5F60708,LIMIT=1000,OUT_START=0,OUT_MAX=10000,"
             "STEP_MAX=5,SETTLE_MS=20,SAMPLE_WAIT_MS=5", 0xCB9D),
        ]
        for body, expected in cases:
            self.assertEqual(crc16_ccitt_false(body.encode("ascii")), expected)

    def test_build_hello_matches_document_example(self) -> None:
        self.assertEqual(build_hello("1122334455667788"), "HELLO,HELLO_ID=1122334455667788,CRC=A80A")

    def test_build_set_matches_document_example(self) -> None:
        self.assertEqual(
            build_set("A1B2C3D4E5F60708", 137, 685),
            "SET,SESSION=A1B2C3D4E5F60708,SEQ=137,OUT=685,CRC=4D14",
        )

    def test_build_frame_rejects_non_hex_id(self) -> None:
        with self.assertRaises(ProtocolError):
            build_hello("not-hex")

    def test_parse_data_accepts_document_example(self) -> None:
        sample = parse_data(frame_with_body(self.DATA_BODY))
        self.assertEqual(sample.seq, 137)
        self.assertEqual(sample.out, 685)
        self.assertEqual(sample.voltage_v, Decimal("3425.6"))
        self.assertEqual(sample.current_ua, Decimal("125.3"))
        self.assertIsNone(sample.stop)
        self.assertIsNone(sample.i_bound_ua)

    def test_parse_data_accepts_target_reached(self) -> None:
        sample = parse_data(frame_with_body(
            "DATA,SESSION=A1B2C3D4E5F60708,SEQ=864,OUT=4315,V=5007.8,I=1021.7,"
            "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=864,STOP=TARGET_REACHED,"
            "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
        ))
        self.assertEqual(sample.stop, "TARGET_REACHED")
        self.assertTrue(sample.output_command_disabled)
        self.assertTrue(sample.hv_disable_feedback)

    def test_bad_crc_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY)[:-4] + "0000")

    def test_missing_required_field_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=137,V=3425.6,I=125.3,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=137"
            ))

    def test_unknown_field_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY + ",EXTRA=1"))

    def test_duplicate_field_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY + ",SEQ=138"))

    def test_non_target_stop_value_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=0.0,I=0.0,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=1,STOP=MAX_OUTPUT,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
            ))

    def test_negative_voltage_or_current_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("V=3425.6", "V=-0.1")))
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("I=125.3", "I=-1")))

    def test_below_range_requires_i_bound(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=1.0,I=1.0,"
                "V_STATUS=OK,I_STATUS=BELOW_RANGE,SAMPLE_ID=1"
            ))
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=1.0,I=1.0,"
                "V_STATUS=OK,I_STATUS=BELOW_RANGE,I_BOUND_UA=-0.1,SAMPLE_ID=1"
            ))

    def test_i_bound_requires_below_range(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=0.0,I=1.0,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=1,I_BOUND_UA=5.0"
            ))

    def test_disable_fields_without_stop_are_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=0.0,I=1.0,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=1,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
            ))

    def test_target_reached_requires_disable_fields(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=0.0,I=1100.0,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=1,STOP=TARGET_REACHED"
            ))

    def test_target_reached_requires_i_status_ok(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(
                "DATA,SESSION=A1B2C3D4E5F60708,SEQ=1,OUT=0,V=0.0,I=1100.0,"
                "V_STATUS=OK,I_STATUS=BELOW_RANGE,SAMPLE_ID=1,STOP=TARGET_REACHED,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
            ))

    def test_nan_and_inf_are_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("V=3425.6", "V=NaN")))
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("I=125.3", "I=Inf")))

    def test_scientific_notation_and_leading_zeros_are_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("V=3425.6", "V=1e3")))
        with self.assertRaises(ProtocolError):
            parse_data(frame_with_body(self.DATA_BODY.replace("I=125.3", "I=01.0")))

    def test_hello_idle_safe_with_active_session_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_hello(frame_with_body(
                "HELLO,HELLO_ID=1122334455667788,PROTOCOL=0.3,DEVICE=SIMULATOR,"
                "FIRMWARE=1.0.0,BOOT_ID=0000000000000001,DEVICE_SERIAL=SIM-001,"
                "CALIBRATION_ID=SIMULATION,DOWNSTREAM_PROFILE_ID=SIM-DOWNSTREAM-V1,"
                "DOWNSTREAM_PROFILE_SHA256=A1D6F1EE95A8C7961851F7D5B4ACF06315ED7E34C6F09FF5F509D11E233E2618,"
                "COMMAND_WATCHDOG_MS=500,STATE=IDLE_SAFE,ACTIVE_SESSION=A1B2C3D4E5F60708,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
            ))

    def test_hello_active_state_requires_session(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_hello(frame_with_body(
                "HELLO,HELLO_ID=1122334455667788,PROTOCOL=0.3,DEVICE=SIMULATOR,"
                "FIRMWARE=1.0.0,BOOT_ID=0000000000000001,DEVICE_SERIAL=SIM-001,"
                "CALIBRATION_ID=SIMULATION,DOWNSTREAM_PROFILE_ID=SIM-DOWNSTREAM-V1,"
                "DOWNSTREAM_PROFILE_SHA256=A1D6F1EE95A8C7961851F7D5B4ACF06315ED7E34C6F09FF5F509D11E233E2618,"
                "COMMAND_WATCHDOG_MS=500,STATE=ARMED,ACTIVE_SESSION=NONE,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1"
            ))

    def test_status_arm_token_only_when_safe(self) -> None:
        # 非安全状态携带 ARM_TOKEN 拒绝
        with self.assertRaises(ProtocolError):
            parse_status(frame_with_body(
                "STATUS,BOOT_ID=0000000000000001,QUERY_ID=2122232425262728,STATUS_ID=1,"
                "STATE=DISCHARGING,OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1,"
                "RESIDUAL_V=120.0,RESIDUAL_STATUS=OK,RESIDUAL_SAFE=0,"
                "ARM_TOKEN=3132333435363738393A3B3C3D3E3F40"
            ))
        # 安全状态通过
        status = parse_status(frame_with_body(
            "STATUS,BOOT_ID=0000000000000001,QUERY_ID=3132333435363738,STATUS_ID=2,"
            "STATE=IDLE_SAFE,OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1,"
            "RESIDUAL_V=20.0,RESIDUAL_STATUS=OK,RESIDUAL_SAFE=1,"
            "ARM_TOKEN=3132333435363738393A3B3C3D3E3F40"
        ))
        self.assertTrue(status.residual_safe)

    def test_residual_safe_requires_all_conditions(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_status(frame_with_body(
                "STATUS,BOOT_ID=0000000000000001,QUERY_ID=2122232425262728,STATUS_ID=1,"
                "STATE=DISCHARGING,OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1,"
                "RESIDUAL_V=120.0,RESIDUAL_STATUS=OK,RESIDUAL_SAFE=1"
            ))

    def test_event_residual_fields_must_be_grouped(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_event(frame_with_body(
                "EVENT,BOOT_ID=0000000000000001,CODE=COMM_TIMEOUT,STATE=DISCHARGING,"
                "OUTPUT_COMMAND_DISABLED=1,HV_DISABLE_FEEDBACK=1,RESIDUAL_V=120.0"
            ))

    def test_unknown_err_code_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_err(frame_with_body("ERR,CODE=UNKNOWN_CODE"))

    def test_invalid_msg_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_err(frame_with_body("ERR,CODE=BAD_FRAME,MSG=has space"))

    def test_frame_too_long_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_frame("HELLO,HELLO_ID=" + "A" * 1100 + ",CRC=0000")

    def test_non_ascii_frame_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_frame("HELLO,HELLO_ID=1122334455667788,MSG=中文,CRC=0000")

    def test_missing_crc_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_frame(self.DATA_BODY)

    def test_field_without_equals_is_rejected(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_frame(frame_with_body(self.DATA_BODY.replace(",I=125.3", ",BROKEN")))

    def test_crlf_terminated_line_is_accepted(self) -> None:
        frame = parse_frame("HELLO,HELLO_ID=1122334455667788,CRC=A80A\r")
        self.assertEqual(frame.command, "HELLO")


if __name__ == "__main__":
    unittest.main()
