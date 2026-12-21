import unittest
import time
from decimal import Decimal
from unittest.mock import patch

from voltage_current_tester.backends import SimulatorBackend, SimulatorV3Backend
from voltage_current_tester.protocol import (
    ProtocolError,
    build_hello,
    build_set,
    build_start,
    build_start_command,
    build_status,
    parse_data,
    parse_data_line,
    parse_err,
    parse_event,
    parse_ok,
    parse_status,
)


class SimulatorTest(unittest.TestCase):
    def test_simulator_models_zinc_oxide_u1ma_and_75_percent_leakage(self) -> None:
        backend = SimulatorBackend()
        backend.open()
        backend.send(build_start_command(limit_ua=1000, step=10, interval_ms=1))

        samples = []
        for _ in range(1000):
            line = backend.readline()
            if line:
                sample = parse_data_line(line)
                if sample is not None:
                    samples.append(sample)
                    if sample.stop_reason:
                        break
            time.sleep(0.001)

        backend.close()

        self.assertTrue(samples)
        stop_sample = samples[-1]
        self.assertAlmostEqual(stop_sample.voltage_v, 5000.0, delta=100.0)

        target_voltage = stop_sample.voltage_v * 0.75
        leakage_sample = min(samples, key=lambda item: abs(item.voltage_v - target_voltage))
        self.assertLessEqual(abs(leakage_sample.voltage_v - target_voltage), 100.0)
        self.assertGreaterEqual(leakage_sample.current_ua, 2.0)
        self.assertLessEqual(leakage_sample.current_ua, 5.0)

    def test_simulator_reaches_over_current(self) -> None:
        backend = SimulatorBackend()
        backend.open()
        backend.send(build_start_command(limit_ua=1000, step=30, interval_ms=1))

        samples = []
        for _ in range(2000):
            line = backend.readline()
            if line:
                sample = parse_data_line(line)
                if sample is not None:
                    samples.append(sample)
                    if sample.stop_reason:
                        break
            time.sleep(0.001)

        backend.close()

        self.assertTrue(samples)
        self.assertEqual(samples[-1].stop_reason, "OVER_CURRENT")
        self.assertGreaterEqual(samples[-1].current_ua, 1000)


class SimulatorV3Test(unittest.TestCase):
    """协议 0.3 单步模拟 MCU:一条 SET 一条 DATA、缓存、故障注入。"""

    SESSION = "A1B2C3D4E5F60708"

    def _started(self) -> SimulatorV3Backend:
        backend = SimulatorV3Backend()
        backend.open()
        backend.send(build_hello("1122334455667788"))
        backend.readline()
        backend.send(build_status(backend.BOOT_ID, "2122232425262728"))
        status = parse_status(backend.readline())
        backend.send(build_start(backend.BOOT_ID, status.arm_token, self.SESSION,
                                 "1000", 0, 10000, 5, 20, 5))
        parse_ok(backend.readline())
        return backend

    def test_simulate_delay_flag_controls_sleep(self) -> None:
        """模拟真实节奏开关:开启时按 SETTLE+SAMPLE 延时,关闭时立即响应。"""
        backend = self._started()
        try:
            backend.simulate_delay = False
            with patch("voltage_current_tester.backends.time.sleep") as mock_sleep:
                backend.send(build_set(self.SESSION, 1, 0))
                backend.readline()
                mock_sleep.assert_not_called()
            backend.simulate_delay = True
            with patch("voltage_current_tester.backends.time.sleep") as mock_sleep:
                backend.send(build_set(self.SESSION, 2, 5))
                backend.readline()
                mock_sleep.assert_called_once()
        finally:
            backend.close()

    def test_one_set_produces_one_associated_data(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            line = backend.readline()
            self.assertIsNotNone(line)
            sample = parse_data(line)
            self.assertEqual(sample.seq, 1)
            self.assertEqual(sample.out, 0)
            self.assertIsNone(backend.readline())
        finally:
            backend.close()

    def test_repeated_set_returns_cache_without_new_sample_id(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            first = parse_data(backend.readline())
            backend.send(build_set(self.SESSION, 1, 0))
            second = parse_data(backend.readline())
            self.assertEqual(second.sample_id, first.sample_id)
            self.assertEqual(second.seq, first.seq)
        finally:
            backend.close()

    def test_set_before_start_is_state_error(self) -> None:
        backend = SimulatorV3Backend()
        backend.open()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            err = parse_err(backend.readline())
            self.assertEqual(err.code, "STATE_ERROR")
        finally:
            backend.close()

    def test_wrong_session_is_rejected(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set("FEDCBA9876543210", 1, 0))
            err = parse_err(backend.readline())
            self.assertEqual(err.code, "SESSION_MISMATCH")
        finally:
            backend.close()

    def test_seq_mismatch_is_rejected(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 5, 0))
            err = parse_err(backend.readline())
            self.assertEqual(err.code, "SEQ_MISMATCH")
        finally:
            backend.close()

    def test_first_set_out_must_equal_out_start(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 5))
            err = parse_err(backend.readline())
            self.assertEqual(err.code, "OUT_RANGE")
        finally:
            backend.close()

    def test_step_above_step_max_is_rejected(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            backend.readline()
            backend.send(build_set(self.SESSION, 2, 100))
            err = parse_err(backend.readline())
            self.assertEqual(err.code, "STEP_RANGE")
        finally:
            backend.close()

    def test_target_reached_includes_disable_confirmation(self) -> None:
        backend = self._started()
        try:
            sample = None
            seq, out = 1, 0
            for _ in range(300):
                backend.send(build_set(self.SESSION, seq, out))
                line = backend.readline()
                assert line is not None
                sample = parse_data(line)
                if sample.stop == "TARGET_REACHED":
                    break
                seq += 1
                out += 5
            self.assertIsNotNone(sample)
            assert sample is not None
            self.assertEqual(sample.stop, "TARGET_REACHED")
            self.assertTrue(sample.output_command_disabled)
            self.assertTrue(sample.hv_disable_feedback)
            self.assertGreaterEqual(sample.current_ua, 1000)
        finally:
            backend.close()

    def test_hv_feedback_failure_never_reports_target_reached(self) -> None:
        """反馈失败时模拟器不能生成两个关闭字段为 1 的成功 TARGET。"""
        backend = SimulatorV3Backend()
        backend.open()
        try:
            backend.send(build_hello("1122334455667788"))
            backend.readline()
            backend.send(build_status(backend.BOOT_ID, "2122232425262728"))
            status = parse_status(backend.readline())
            backend.send(build_start(
                backend.BOOT_ID, status.arm_token, self.SESSION,
                "1000", 1000, 1000, 5, 20, 5,
            ))
            parse_ok(backend.readline())
            backend.set_fault("hv_feedback_fail")

            backend.send(build_set(self.SESSION, 1, 1000))
            sample = parse_data(backend.readline())

            self.assertGreaterEqual(sample.current_ua, Decimal("1000"))
            self.assertIsNone(sample.stop)
        finally:
            backend.close()

    def test_status_silence_persists_until_fault_is_cleared(self) -> None:
        backend = self._started()
        try:
            backend.set_fault("status_silence")
            backend.send(build_status(backend.BOOT_ID, "3132333435363738"))
            self.assertIsNone(backend.readline())
            backend.send(build_status(backend.BOOT_ID, "4142434445464748"))
            self.assertIsNone(backend.readline())
            backend.set_fault("none")
            backend.send(build_status(backend.BOOT_ID, "5152535455565758"))
            self.assertIsNotNone(backend.readline())
        finally:
            backend.close()

    def test_bad_crc_fault_produces_unparsable_frame(self) -> None:
        backend = self._started()
        try:
            backend.set_fault("bad_crc")
            backend.send(build_set(self.SESSION, 1, 0))
            line = backend.readline()
            self.assertTrue(line.endswith("CRC=0000"))
            with self.assertRaises(ProtocolError):
                parse_data(line)
        finally:
            backend.close()

    def test_wrong_seq_fault(self) -> None:
        backend = self._started()
        try:
            backend.set_fault("wrong_seq")
            backend.send(build_set(self.SESSION, 1, 0))
            sample = parse_data(backend.readline())
            self.assertEqual(sample.seq, 2)
        finally:
            backend.close()

    def test_wrong_out_fault(self) -> None:
        backend = self._started()
        try:
            backend.set_fault("wrong_out")
            backend.send(build_set(self.SESSION, 1, 0))
            sample = parse_data(backend.readline())
            self.assertEqual(sample.out, 1)
        finally:
            backend.close()

    def test_event_comm_timeout_fault(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            backend.readline()
            backend.set_fault("event_comm_timeout")
            backend.send(build_set(self.SESSION, 2, 5))
            event = parse_event(backend.readline())
            self.assertEqual(event.code, "COMM_TIMEOUT")
        finally:
            backend.close()

    def test_reset_fault_changes_boot_id_and_emits_event(self) -> None:
        backend = self._started()
        try:
            backend.send(build_set(self.SESSION, 1, 0))
            backend.readline()
            backend.set_fault("reset")
            backend.send(build_set(self.SESSION, 2, 5))
            event = parse_event(backend.readline())
            self.assertEqual(event.code, "RESET")
            self.assertEqual(event.boot_id, "0000000000000002")
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
