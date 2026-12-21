import unittest
from decimal import Decimal

from voltage_current_tester.backends import SimulatorV3Backend
from voltage_current_tester.coordinator import (
    ARMING,
    DISCONNECTED,
    FAULTED,
    HANDSHAKING,
    INVALID_FAULT,
    MANUAL_TERMINATED,
    POST_TEST_MONITORING,
    READY_TO_SEND,
    VALID_COMPLETE,
    VERIFIED_IDLE,
    WAITING_DATA,
    CoordinatorConfig,
    TestCoordinator,
)
from voltage_current_tester.protocol import build_set, build_start, build_stop, build_frame, build_hello


class FakeClock:
    def __init__(self) -> None:
        self.now = 0

    def advance(self, ms: int) -> None:
        self.now += ms * 1_000_000

    def clock(self) -> int:
        return self.now


def pump(coordinator: TestCoordinator, backend: SimulatorV3Backend) -> None:
    """协调器取走动作发给模拟器,再把模拟器响应全部送回协调器。"""
    for command in coordinator.take_actions():
        backend.send(command)
    while True:
        line = backend.readline()
        if line is None:
            break
        coordinator.on_line(line)


def handshake(coordinator: TestCoordinator, backend: SimulatorV3Backend) -> None:
    coordinator.connect()
    coordinator.send_hello()
    pump(coordinator, backend)
    assert coordinator.state == VERIFIED_IDLE


class CoordinatorTest(unittest.TestCase):
    """PC 协调器:端到端成功流程与各类故障路径(§14.2)。"""

    def _coordinator(self) -> tuple[TestCoordinator, SimulatorV3Backend, FakeClock]:
        clock = FakeClock()
        coordinator = TestCoordinator(CoordinatorConfig(), clock=clock.clock)
        backend = SimulatorV3Backend()
        backend.open()
        return coordinator, backend, clock

    def _start_and_wait_for_data(
        self, coordinator: TestCoordinator, backend: SimulatorV3Backend
    ) -> tuple[int, int]:
        handshake(coordinator, backend)
        coordinator.send_status_query()
        pump(coordinator, backend)
        coordinator.request_start(coordinator._arm_token)
        pump(coordinator, backend)
        coordinator.send_next_set()
        coordinator.take_actions()
        self.assertEqual(coordinator.state, WAITING_DATA)
        assert coordinator._in_flight is not None
        return coordinator._in_flight

    def test_target_reached_below_limit_never_sends_higher_set(self) -> None:
        """低于 LIMIT 的伪 TARGET_REACHED 必须终止，不能落回继续 SET 分支。"""
        coordinator, backend, _ = self._coordinator()
        try:
            seq, out = self._start_and_wait_for_data(coordinator, backend)
            frame = build_frame("DATA", {
                "SESSION": coordinator._session, "SEQ": str(seq), "OUT": str(out),
                "V": "4995.0", "I": "999.0", "V_STATUS": "OK", "I_STATUS": "OK",
                "SAMPLE_ID": "1", "STOP": "TARGET_REACHED",
                "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
            })

            coordinator.on_line(frame)
            coordinator.send_next_set()
            actions = coordinator.take_actions()

            self.assertNotEqual(coordinator.state, READY_TO_SEND)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
            self.assertFalse(any(action.startswith("SET,") for action in actions))
        finally:
            backend.close()

    def test_voltage_fault_stops_instead_of_sending_next_set(self) -> None:
        """电压通道故障的数据不能作为低电流有效点推进升压。"""
        coordinator, backend, _ = self._coordinator()
        try:
            seq, out = self._start_and_wait_for_data(coordinator, backend)
            frame = build_frame("DATA", {
                "SESSION": coordinator._session, "SEQ": str(seq), "OUT": str(out),
                "V": "0.0", "I": "1.0", "V_STATUS": "FAULT", "I_STATUS": "OK",
                "SAMPLE_ID": "1",
            })

            coordinator.on_line(frame)
            coordinator.send_next_set()
            actions = coordinator.take_actions()

            self.assertEqual(coordinator.result_state, INVALID_FAULT)
            self.assertFalse(any(action.startswith("SET,") for action in actions))
        finally:
            backend.close()

    def test_semantically_invalid_event_is_fail_safe_during_measurement(self) -> None:
        """CRC 正确但 EVENT 语义非法时，活动测试不能静默停留在 WAITING_DATA。"""
        coordinator, backend, _ = self._coordinator()
        try:
            self._start_and_wait_for_data(coordinator, backend)
            malformed = build_frame("EVENT", {
                "BOOT_ID": backend.BOOT_ID, "CODE": "SAFETY_TRIP", "STATE": "DISCHARGING",
                "OUTPUT_COMMAND_DISABLED": "1",
                # 故意缺少 HV_DISABLE_FEEDBACK；frame/CRC 合法，EVENT 语义非法。
            })

            coordinator.on_line(malformed)
            actions = coordinator.take_actions()

            self.assertEqual(coordinator.result_state, INVALID_FAULT)
            self.assertNotEqual(coordinator.state, WAITING_DATA)
            self.assertTrue(any(action.startswith("STOP,") for action in actions))
        finally:
            backend.close()

    def test_unapproved_hello_is_rejected(self) -> None:
        """HELLO 的设备/Profile/标定/watchdog 任一不匹配都不能进入 VERIFIED_IDLE。"""
        coordinator, backend, _ = self._coordinator()
        try:
            coordinator.connect()
            coordinator.send_hello()
            coordinator.take_actions()
            hello = build_frame("HELLO", {
                "HELLO_ID": coordinator._hello_id,
                "PROTOCOL": "0.3", "DEVICE": "UNAPPROVED", "FIRMWARE": "9.9.9",
                "BOOT_ID": backend.BOOT_ID, "DEVICE_SERIAL": "UNKNOWN",
                "CALIBRATION_ID": "UNVERIFIED",
                "DOWNSTREAM_PROFILE_ID": "UNKNOWN-PROFILE",
                "DOWNSTREAM_PROFILE_SHA256": "0" * 64,
                "COMMAND_WATCHDOG_MS": "1", "STATE": "IDLE_SAFE",
                "ACTIVE_SESSION": "NONE", "OUTPUT_COMMAND_DISABLED": "1",
                "HV_DISABLE_FEEDBACK": "1",
            })

            coordinator.on_line(hello)

            self.assertEqual(coordinator.state, FAULTED)
            self.assertIn("PROFILE", coordinator.last_error or "")
        finally:
            backend.close()

    def test_start_ok_must_echo_all_frozen_parameters(self) -> None:
        """MCU 静默改写 LIMIT/OUT/STEP/时序时 PC 必须拒绝进入 READY。"""
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            coordinator.take_actions()
            bad_ok = build_frame("OK", {
                "COMMAND": "START", "BOOT_ID": coordinator._boot_id,
                "ARM_TOKEN": coordinator._arm_token, "SESSION": coordinator._session,
                "LIMIT": "999", "OUT_START": str(coordinator.config.out_start),
                "OUT_MAX": str(coordinator.config.out_max),
                "STEP_MAX": str(coordinator.config.step_max),
                "SETTLE_MS": str(coordinator.config.settle_ms),
                "SAMPLE_WAIT_MS": str(coordinator.config.sample_wait_ms),
            })

            coordinator.on_line(bad_ok)

            self.assertNotEqual(coordinator.state, READY_TO_SEND)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
        finally:
            backend.close()

    def test_wrong_status_query_id_cannot_grant_arm_token(self) -> None:
        """CRC 合法的旧 STATUS 不能为当前连接授予安全状态或 ARM_TOKEN。"""
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            expected_query_id = coordinator._status_query_id
            status = build_frame("STATUS", {
                "BOOT_ID": backend.BOOT_ID, "QUERY_ID": "FFFFFFFFFFFFFFFF",
                "STATUS_ID": "1", "STATE": "IDLE_SAFE",
                "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
                "RESIDUAL_V": "0.0", "RESIDUAL_STATUS": "OK", "RESIDUAL_SAFE": "1",
                "ARM_TOKEN": backend.ARM_TOKEN,
            })

            coordinator.on_line(status)

            self.assertEqual(coordinator._status_query_id, expected_query_id)
            self.assertIsNone(coordinator._arm_token)
            self.assertNotEqual(coordinator.safety, "RESIDUAL_SAFE")
        finally:
            backend.close()

    def test_status_timeout_retries_instead_of_sticking_forever(self) -> None:
        """STATUS 无响应时必须释放旧查询并重试，不能永久卡住 in-flight。"""
        coordinator, backend, clock = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            first_query = coordinator._status_query_id
            coordinator.take_actions()

            clock.advance(coordinator.config.status_timeout_ms + 1)
            coordinator.poll()
            actions = coordinator.take_actions()

            self.assertNotEqual(coordinator._status_query_id, first_query)
            self.assertTrue(any(action.startswith("STATUS,") for action in actions))
            self.assertEqual(coordinator.counters.timeout_count, 1)
        finally:
            backend.close()

    def test_stop_ack_requires_both_disable_confirmations(self) -> None:
        """STOP ACK 的任一关闭反馈为 0 都不能标记为高压已关闭。"""
        coordinator, backend, _ = self._coordinator()
        try:
            self._start_and_wait_for_data(coordinator, backend)
            coordinator.request_stop()
            coordinator.take_actions()
            bad_ack = build_frame("OK", {
                "COMMAND": "STOP", "SESSION": coordinator._session,
                "ACTION_ID": coordinator._stop_action_id,
                "OUTPUT_COMMAND_DISABLED": "0", "HV_DISABLE_FEEDBACK": "0",
                "STATE": "DISCHARGING",
            })

            coordinator.on_line(bad_ack)

            self.assertNotEqual(coordinator.state, POST_TEST_MONITORING)
            self.assertNotEqual(coordinator.safety, "HV_DISABLE_CONFIRMED")
        finally:
            backend.close()

    def test_disable_ack_is_processed_while_stop_flow_is_active(self) -> None:
        """STOP 反馈失败后补发的 DISABLE ACK 不能因仍处于 STOPPING 被忽略。"""
        coordinator, backend, _ = self._coordinator()
        try:
            self._start_and_wait_for_data(coordinator, backend)
            coordinator.request_stop()
            coordinator.take_actions()
            coordinator.on_line(build_frame("OK", {
                "COMMAND": "STOP", "SESSION": coordinator._session,
                "ACTION_ID": coordinator._stop_action_id,
                "OUTPUT_COMMAND_DISABLED": "0", "HV_DISABLE_FEEDBACK": "0",
                "STATE": "DISCHARGING",
            }))
            disable_action_id = coordinator._disable_action_id
            self.assertIsNotNone(disable_action_id)

            coordinator.on_line(build_frame("OK", {
                "COMMAND": "DISABLE_OUTPUT", "BOOT_ID": coordinator._boot_id,
                "ACTION_ID": disable_action_id,
                "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
                "STATE": "DISCHARGING",
            }))

            self.assertEqual(coordinator.safety, "HV_DISABLE_CONFIRMED")
            self.assertIsNone(coordinator._disable_action_id)
        finally:
            backend.close()

    def test_duplicate_manual_stop_does_not_consume_retry_budget(self) -> None:
        """重复点击停止复用同一个在途 STOP，不立即消耗 timeout 重试次数。"""
        coordinator, backend, _ = self._coordinator()
        try:
            self._start_and_wait_for_data(coordinator, backend)
            coordinator.request_stop()
            first_actions = coordinator.take_actions()
            first_attempts = coordinator._stop_attempts
            coordinator.request_stop()
            second_actions = coordinator.take_actions()

            self.assertEqual(len([a for a in first_actions if a.startswith("STOP,")]), 1)
            self.assertEqual(second_actions, [])
            self.assertEqual(coordinator._stop_attempts, first_attempts)
        finally:
            backend.close()

    def test_start_timeout_queues_emergency_disable(self) -> None:
        """START 可能已被 MCU 执行，PC 超时后必须发幂等关断命令。"""
        coordinator, backend, clock = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            coordinator.take_actions()

            clock.advance(coordinator.config.start_timeout_ms + 1)
            coordinator.poll()
            actions = coordinator.take_actions()

            self.assertEqual(coordinator.state, FAULTED)
            self.assertTrue(any(action.startswith("DISABLE_OUTPUT,") for action in actions))
        finally:
            backend.close()

    def test_full_success_flow_produces_valid_complete(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            self.assertEqual(coordinator.state, READY_TO_SEND)

            for _ in range(300):
                coordinator.send_next_set()
                pump(coordinator, backend)
                if coordinator.result_state == VALID_COMPLETE:
                    break
            self.assertEqual(coordinator.result_state, VALID_COMPLETE)
            self.assertEqual(coordinator.state, POST_TEST_MONITORING)
            self.assertIsNotNone(coordinator.final_result)
            assert coordinator.final_result is not None
            self.assertAlmostEqual(coordinator.final_result.u1ma_v, Decimal("5000"), delta=Decimal("50"))
        finally:
            backend.close()

    def test_manual_stop_is_manual_terminated(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            pump(coordinator, backend)
            self.assertEqual(coordinator.state, READY_TO_SEND)

            coordinator.request_stop()
            pump(coordinator, backend)

            self.assertEqual(coordinator.result_state, MANUAL_TERMINATED)
            self.assertIn(coordinator.state, (POST_TEST_MONITORING,))
        finally:
            backend.close()

    def test_response_timeout_enters_stop_flow_and_stop_ack_succeeds(self) -> None:
        coordinator, backend, clock = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            # 不送回 DATA,直接超时
            clock.advance(coordinator.config.response_timeout_ms + 1)
            coordinator.poll()
            self.assertEqual(coordinator.state, "STOPPING")
            self.assertEqual(coordinator.counters.timeout_count, 1)
            actions = coordinator.take_actions()
            self.assertTrue(any(action.startswith("STOP,") for action in actions))
            # 手动发送 STOP 并处理模拟器 ACK
            for command in actions:
                backend.send(command)
            while True:
                line = backend.readline()
                if line is None:
                    break
                coordinator.on_line(line)
            self.assertEqual(coordinator.state, POST_TEST_MONITORING)
        finally:
            backend.close()

    def test_hello_timeout_faults(self) -> None:
        coordinator, backend, clock = self._coordinator()
        try:
            coordinator.connect()
            coordinator.send_hello()
            clock.advance(coordinator.config.hello_timeout_ms + 1)
            coordinator.poll()
            self.assertEqual(coordinator.state, FAULTED)
            self.assertEqual(coordinator.last_error, "HELLO_TIMEOUT")
        finally:
            backend.close()

    def test_start_timeout_faults_without_resending_start(self) -> None:
        coordinator, backend, clock = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            sent = coordinator.take_actions()
            self.assertEqual(sent[0].startswith("START,"), True)
            clock.advance(coordinator.config.start_timeout_ms + 1)
            coordinator.poll()
            self.assertEqual(coordinator.state, FAULTED)
            self.assertEqual(coordinator.last_error, "START_TIMEOUT")
            actions = coordinator.take_actions()
            self.assertFalse(any(action.startswith("START,") for action in actions))
            self.assertTrue(any(action.startswith("DISABLE_OUTPUT,") for action in actions))
        finally:
            backend.close()

    def test_bad_crc_increments_counter_and_stops(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            coordinator.take_actions()
            # 坏 CRC 的 DATA
            coordinator.on_line(
                "DATA,SESSION=AAAAAAAAAAAAAAAA,SEQ=1,OUT=0,V=1.0,I=1.0,"
                "V_STATUS=OK,I_STATUS=OK,SAMPLE_ID=1,CRC=0000"
            )
            self.assertEqual(coordinator.counters.crc_error_count, 1)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
        finally:
            backend.close()

    def test_seq_mismatch_is_rejected(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            coordinator.take_actions()
            # 构造 SEQ 与在途请求不一致但 CRC 合法的 DATA
            wrong = build_frame("DATA", {
                "SESSION": coordinator._session, "SEQ": "99", "OUT": "0",
                "V": "1.0", "I": "1.0", "V_STATUS": "OK", "I_STATUS": "OK", "SAMPLE_ID": "1",
            })
            coordinator.on_line(wrong)
            self.assertEqual(coordinator.counters.seq_mismatch_count, 1)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
        finally:
            backend.close()

    def test_session_mismatch_is_rejected(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            coordinator.take_actions()
            wrong = build_frame("DATA", {
                "SESSION": "FEDCBA9876543210", "SEQ": "1", "OUT": "0",
                "V": "1.0", "I": "1.0", "V_STATUS": "OK", "I_STATUS": "OK", "SAMPLE_ID": "1",
            })
            coordinator.on_line(wrong)
            self.assertEqual(coordinator.counters.session_mismatch_count, 1)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
        finally:
            backend.close()

    def test_late_data_after_stop_does_not_change_result(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.request_stop()
            pump(coordinator, backend)
            result_before = coordinator.result_state

            late = build_frame("DATA", {
                "SESSION": coordinator._session, "SEQ": "1", "OUT": "0",
                "V": "1.0", "I": "1.0", "V_STATUS": "OK", "I_STATUS": "OK", "SAMPLE_ID": "1",
            })
            coordinator.on_line(late)

            self.assertEqual(coordinator.result_state, result_before)
            self.assertEqual(coordinator.counters.late_frame_count, 1)
        finally:
            backend.close()

    def test_stop_retry_is_bounded_by_stop_max_attempts(self) -> None:
        coordinator, backend, clock = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            clock.advance(coordinator.config.response_timeout_ms + 1)
            coordinator.poll()  # 进入 STOPPING 并发送第 1 次 STOP
            coordinator.take_actions()
            # 模拟器不回 ACK,手动推进直到 stop 总期限
            attempts = 1
            for _ in range(15):
                clock.advance(coordinator.config.stop_retry_interval_ms)
                coordinator.poll()
                attempts += len([
                    action for action in coordinator.take_actions()
                    if action.startswith("STOP,")
                ])
                if coordinator.state == FAULTED:
                    break
            self.assertLessEqual(attempts, coordinator.config.stop_max_attempts)
            self.assertEqual(coordinator.state, FAULTED)
        finally:
            backend.close()

    def test_event_terminates_test(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            coordinator.take_actions()
            event = build_frame("EVENT", {
                "BOOT_ID": backend.BOOT_ID, "SESSION": coordinator._session, "CODE": "SAFETY_TRIP",
                "STATE": "DISCHARGING", "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
            })
            coordinator.on_line(event)
            self.assertEqual(coordinator.counters.event_count, 1)
            self.assertEqual(coordinator.result_state, INVALID_FAULT)
        finally:
            backend.close()

    def test_step_above_step_max_stops_without_set(self) -> None:
        for bad_step in (0, -5, 20):
            clock = FakeClock()
            coordinator = TestCoordinator(
                CoordinatorConfig(step=bad_step, step_max=5), clock=clock.clock,
            )
            backend = SimulatorV3Backend()
            backend.open()
            try:
                handshake(coordinator, backend)
                coordinator.send_status_query()
                pump(coordinator, backend)
                coordinator.request_start(coordinator._arm_token)
                pump(coordinator, backend)
                self.assertEqual(coordinator.state, READY_TO_SEND)
                coordinator.send_next_set()
                actions = coordinator.take_actions()
                self.assertTrue(actions)
                self.assertTrue(all(not action.startswith("SET,") for action in actions))
                self.assertTrue(any(action.startswith("STOP,") for action in actions))
                self.assertEqual(coordinator.last_error, "STEP_RANGE")
            finally:
                backend.close()

    def test_below_range_continues_without_interpolation(self) -> None:
        coordinator, backend, _ = self._coordinator()
        try:
            handshake(coordinator, backend)
            coordinator.send_status_query()
            pump(coordinator, backend)
            coordinator.request_start(coordinator._arm_token)
            pump(coordinator, backend)
            coordinator.send_next_set()
            coordinator.take_actions()
            below = build_frame("DATA", {
                "SESSION": coordinator._session, "SEQ": "1", "OUT": "0",
                "V": "1.0", "I": "1.0", "V_STATUS": "OK", "I_STATUS": "BELOW_RANGE",
                "SAMPLE_ID": "1", "I_BOUND_UA": "500.0",
            })
            coordinator.on_line(below)
            self.assertEqual(coordinator.state, READY_TO_SEND)
            # BELOW_RANGE 点保留在样本记录,但 is_valid_point 排除其参与插值
            self.assertEqual(len(coordinator.samples), 1)
        finally:
            backend.close()

    def test_request_new_test_clears_arm_token(self) -> None:
        """新一轮握手前清空 ARM_TOKEN,需 STATUS 后再 START(与首次一致)。"""
        from voltage_current_tester.coordinator import POST_TEST_SAFE

        clock = FakeClock()
        coordinator = TestCoordinator(CoordinatorConfig(), clock=clock.clock)
        backend = SimulatorV3Backend()
        try:
            backend.open()
            coordinator.connect()
            coordinator.send_hello()
            pump(coordinator, backend)
            self.assertEqual(coordinator.state, VERIFIED_IDLE)
            coordinator.send_status_query()
            pump(coordinator, backend)
            self.assertIsNotNone(coordinator._arm_token)
            # 人为进入 POST_TEST_SAFE 以测 request_new_test
            coordinator.state = POST_TEST_SAFE
            coordinator.safety = "RESIDUAL_SAFE"
            old_token = coordinator._arm_token
            coordinator.request_new_test()
            self.assertEqual(coordinator.state, HANDSHAKING)
            self.assertIsNone(coordinator._arm_token)
            pump(coordinator, backend)
            self.assertEqual(coordinator.state, VERIFIED_IDLE)
            self.assertIsNone(coordinator._arm_token)  # 仍需 STATUS
            coordinator.send_status_query()
            pump(coordinator, backend)
            self.assertIsNotNone(coordinator._arm_token)
            self.assertNotEqual(coordinator._arm_token, "")
            # token 可相同(同 boot),但路径上必须重新取得
            _ = old_token
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
