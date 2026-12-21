"""跨语言互操作测试：Python 上位机 TestCoordinator 直连编译后的 STM32 C99 网关固件。

验证上行协议 0.3（HELLO / STATUS / ARM_TOKEN / START / SET / DATA / TARGET_REACHED /
SAFETY_TRIP）在 Python 端与 C99 固件端字节级完全兼容，且纯 Decimal 插值可得出精确的
U1mA / 0.75U1mA / I75 / 非线性系数 α。
"""

from __future__ import annotations

import shutil
import subprocess
import unittest
from decimal import Decimal
from pathlib import Path

from voltage_current_tester.calculations import calculate_alpha, calculate_u01ma
from voltage_current_tester.coordinator import (
    INVALID_FAULT,
    POST_TEST_MONITORING,
    POST_TEST_SAFE,
    READY_TO_SEND,
    VALID_COMPLETE,
    VERIFIED_IDLE,
    CoordinatorConfig,
    TestCoordinator,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FW_DIR = PROJECT_ROOT / "firmware" / "stm32_gateway"
SIM_BIN = FW_DIR / "build" / ("gateway_stdio_sim.exe" if shutil.which("gcc") else "gateway_stdio_sim")


def _ensure_sim_binary() -> Path | None:
    if SIM_BIN.is_file():
        return SIM_BIN
    gcc = shutil.which("gcc")
    if not gcc:
        return None
    build_dir = FW_DIR / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        gcc, "-std=c99", "-Wall", "-Wextra", "-Werror", "-O2",
        f"-I{FW_DIR / 'include'}",
        str(FW_DIR / "src" / "protocol_v3.c"),
        str(FW_DIR / "src" / "modbus_rtu.c"),
        str(FW_DIR / "src" / "gateway_fsm.c"),
        str(FW_DIR / "tests" / "gateway_stdio_sim.c"),
        "-o", str(SIM_BIN), "-lm",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return SIM_BIN if res.returncode == 0 and SIM_BIN.is_file() else None


class Stm32GatewayInteropTest(unittest.TestCase):
    def _make_config(self) -> CoordinatorConfig:
        return CoordinatorConfig(
            limit=Decimal("1000"),
            out_start=0,
            out_max=1200,
            step=20,
            step_max=20,
            settle_ms=5,
            sample_wait_ms=2,
            command_watchdog_ms=500,
            expected_device="STM32-GW-HOST",
            expected_firmware="0.3.0",
            expected_device_serial="STM32-001",
            expected_calibration_id="CAL-2026-01",
            expected_downstream_profile_id="HYBRID-DAC16-MB38400-V1",
            expected_downstream_profile_sha256=(
                "0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF"
            ),
        )

    def _drive_pending(self, coord: TestCoordinator, proc: subprocess.Popen[str]) -> None:
        assert proc.stdin is not None and proc.stdout is not None
        for cmd in coord.take_actions():
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()
            resp = proc.stdout.readline()
            self.assertTrue(resp, f"C gateway closed stdout after command: {cmd}")
            coord.on_line(resp.strip())

    def _close_proc(self, proc: subprocess.Popen[str]) -> None:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)

    def test_python_coordinator_completes_full_run_against_c99_gateway(self) -> None:
        bin_path = _ensure_sim_binary()
        if bin_path is None:
            self.skipTest("GCC 不可用，跳过 C99 固件跨语言联调测试")

        proc = subprocess.Popen(
            [str(bin_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="ascii",
        )
        try:
            coord = TestCoordinator(self._make_config())
            coord.connect()
            coord.send_hello()
            self._drive_pending(coord, proc)
            self.assertEqual(coord.state, VERIFIED_IDLE)

            coord.send_status_query()
            self._drive_pending(coord, proc)
            self.assertIsNotNone(coord._arm_token)

            coord.request_start(coord._arm_token)
            self._drive_pending(coord, proc)
            self.assertEqual(coord.state, READY_TO_SEND)

            for _ in range(80):
                if coord.state != READY_TO_SEND:
                    break
                coord.send_next_set()
                self._drive_pending(coord, proc)

            self.assertIn(coord.state, (POST_TEST_MONITORING, POST_TEST_SAFE))
            if coord.state == POST_TEST_MONITORING:
                coord.send_status_query()
                self._drive_pending(coord, proc)

            self.assertEqual(coord.state, POST_TEST_SAFE)
            self.assertEqual(coord.result_state, VALID_COMPLETE)
            assert coord.final_result is not None
            assert coord.final_result.u1ma_v is not None
            assert coord.final_result.i75_ua is not None
            self.assertAlmostEqual(float(coord.final_result.u1ma_v), 5000.0, delta=15.0)
            self.assertAlmostEqual(float(coord.final_result.i75_ua), 3.0, delta=0.5)

            u01 = calculate_u01ma(coord.samples)
            alpha = calculate_alpha(coord.final_result.u1ma_v, u01)
            self.assertIsNotNone(u01)
            self.assertIsNotNone(alpha)
            assert alpha is not None
            self.assertGreater(float(alpha), 25.0)
        finally:
            self._close_proc(proc)

    def test_c99_gateway_hardware_interlock_fault_trips_python_coordinator(self) -> None:
        bin_path = _ensure_sim_binary()
        if bin_path is None:
            self.skipTest("GCC 不可用，跳过 C99 固件跨语言联调测试")

        proc = subprocess.Popen(
            [str(bin_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="ascii",
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            coord = TestCoordinator(self._make_config())
            coord.connect()
            coord.send_hello()
            self._drive_pending(coord, proc)
            coord.send_status_query()
            self._drive_pending(coord, proc)
            coord.request_start(coord._arm_token)
            self._drive_pending(coord, proc)
            coord.send_next_set()
            self._drive_pending(coord, proc)

            # 注入硬件门盖联锁断开故障
            proc.stdin.write("#FAULT_OPEN_DOOR\n")
            proc.stdin.flush()
            ev_line = proc.stdout.readline().strip()
            self.assertIn("EVENT,", ev_line)
            self.assertIn("CODE=SAFETY_TRIP", ev_line)
            coord.on_line(ev_line)
            self.assertEqual(coord.result_state, INVALID_FAULT)
            assert coord.final_result is None or coord.final_result.u1ma_v is None
        finally:
            self._close_proc(proc)


if __name__ == "__main__":
    unittest.main()
