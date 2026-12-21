"""PC 单步协调器(协议 0.3),与 Tkinter 完全解耦,可脱离 UI 自动化测试。

契约来源:氧化锌电阻片高压测试程序升级方案.md §6.1-6.3(PC 状态机与核心不变量)。
UI 只负责:把用户操作转发为 request_* / send_* 调用,把 backend 读到的原始行
交给 on_line,周期性调用 poll() 检查 deadline,并通过 take_actions() 取走
要发送的命令。
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from .calculations import (
    MeasurementPoint,
    calculate_i75,
    calculate_u1ma,
    calculate_v75,
)
from .protocol import (
    PROTOCOL_VERSION,
    DataSample,
    EventInfo,
    FrameV3,
    HelloInfo,
    OkInfo,
    ProtocolError,
    build_disable_output,
    build_hello,
    build_set,
    build_start,
    build_status,
    build_stop,
    parse_data,
    parse_err,
    parse_event,
    parse_frame,
    parse_hello,
    parse_ok,
    parse_status,
)

# PC 控制状态(§6.1)
DISCONNECTED = "DISCONNECTED"
CONNECTED_UNVERIFIED = "CONNECTED_UNVERIFIED"
HANDSHAKING = "HANDSHAKING"
VERIFIED_IDLE = "VERIFIED_IDLE"
ARMING = "ARMING"
READY_TO_SEND = "READY_TO_SEND"
WAITING_DATA = "WAITING_DATA"
PROCESSING_DATA = "PROCESSING_DATA"
STOPPING = "STOPPING"
POST_TEST_MONITORING = "POST_TEST_MONITORING"
POST_TEST_SAFE = "POST_TEST_SAFE"
FAULTED = "FAULTED"

# 测量结果(§6.3)
NOT_STARTED = "NOT_STARTED"
ACTIVE = "ACTIVE"
VALID_COMPLETE = "VALID_COMPLETE"
MANUAL_TERMINATED = "MANUAL_TERMINATED"
INVALID_FAULT = "INVALID_FAULT"

# 设备安全状态(§6.3)
SAFETY_UNKNOWN = "UNKNOWN"
SAFETY_OUTPUT_ENABLED = "OUTPUT_ENABLED"
SAFETY_DISABLE_COMMANDED = "DISABLE_COMMANDED"
SAFETY_HV_DISABLE_CONFIRMED = "HV_DISABLE_CONFIRMED"
SAFETY_DISCHARGING = "DISCHARGING"
SAFETY_RESIDUAL_SAFE = "RESIDUAL_SAFE"

_ACTIVE_STATES = frozenset({ARMING, READY_TO_SEND, WAITING_DATA, PROCESSING_DATA, STOPPING})


@dataclass(frozen=True)
class CoordinatorConfig:
    """一次测试冻结的完整配置快照(§6.3 不变量 8)。"""

    hello_timeout_ms: int = 2000
    start_timeout_ms: int = 2000
    response_timeout_ms: int = 2000
    stop_ack_timeout_ms: int = 2000
    stop_retry_interval_ms: int = 200
    stop_max_attempts: int = 3
    command_watchdog_ms: int = 500
    pc_processing_budget_ms: int = 50
    settle_ms: int = 20
    sample_wait_ms: int = 5
    status_poll_interval_ms: int = 500
    status_timeout_ms: int = 1000
    status_max_attempts: int = 3
    limit: Decimal = Decimal("1000")
    out_start: int = 0
    out_max: int = 10000
    step: int = 5
    step_max: int = 5
    expected_device: str = "SIMULATOR"
    expected_firmware: str = "1.0.0"
    expected_device_serial: str = "SIM-001"
    expected_calibration_id: str = "SIMULATION"
    expected_downstream_profile_id: str = "SIM-DOWNSTREAM-V1"
    expected_downstream_profile_sha256: str = (
        "A1D6F1EE95A8C7961851F7D5B4ACF06315ED7E34C6F09FF5F509D11E233E2618"
    )


@dataclass
class Counters:
    """通信与错误统计(§3.1 目标 8)。"""

    send_count: int = 0
    recv_count: int = 0
    timeout_count: int = 0
    crc_error_count: int = 0
    format_error_count: int = 0
    session_mismatch_count: int = 0
    seq_mismatch_count: int = 0
    out_mismatch_count: int = 0
    sample_error_count: int = 0
    err_count: int = 0
    event_count: int = 0
    late_frame_count: int = 0


@dataclass(frozen=True)
class MeasurementResult:
    """一次测试的最终结果(§10.2)。"""

    result_state: str
    u1ma_v: Decimal | None
    v75_v: Decimal | None
    i75_ua: Decimal | None
    stop_reason: str | None = None


def _new_id() -> str:
    """生成 16 个大写十六进制字符的 64 bit 随机 ID。"""
    return secrets.token_hex(8).upper()


class TestCoordinator:
    """协议 0.3 单步轮询协调器。

    核心不变量(§6.3):
    1. 任意时刻最多一个未完成 SET;
    2. 只有 SEQ 和 OUT 都匹配才接受 DATA;
    3. DATA 未通过完整校验时不得发送下一个 SET;
    4. BELOW_RANGE 必须带 I_BOUND_UA >= 0,且只在 I_BOUND_UA < LIMIT 时可继续,不参与插值;
    5. I >= LIMIT 后不得发送更高的 OUT;
    6. 超时/断线/ERR/格式错误/SEQ 错误/OUT 错误后不得自动继续;
    7. 不承诺"已发送 STOP"等于"高压已关闭";
    9. 停止后迟到帧只计数,不改变结果。
    """

    def __init__(self, config: CoordinatorConfig | None = None, clock: Callable[[], int] | None = None) -> None:
        self.config = config or CoordinatorConfig()
        self._clock = clock or time.monotonic_ns
        self.state = DISCONNECTED
        self.result_state = NOT_STARTED
        self.safety = SAFETY_UNKNOWN
        self.counters = Counters()
        self.samples: list[DataSample] = []
        self.last_error: str | None = None
        self.final_result: MeasurementResult | None = None

        self._hello_id: str | None = None
        self._session: str | None = None
        self._boot_id: str | None = None
        self._device: str | None = None
        self._firmware: str | None = None
        self._arm_token: str | None = None
        self._in_flight: tuple[int, int] | None = None
        self._out: int | None = None
        self._expected_seq = 1
        self._last_sample_id = 0
        self._hello_deadline: int | None = None
        self._start_deadline: int | None = None
        self._response_deadline: int | None = None
        self._stop_action_id: str | None = None
        self._stop_attempts = 0
        self._stop_deadline: int | None = None
        self._stop_next_retry_at: int | None = None
        self._status_query_id: str | None = None
        self._status_deadline: int | None = None
        self._status_attempts = 0
        self._last_status_id = 0
        self._status_next_poll_at: int | None = None
        self._disable_action_id: str | None = None
        self._actions: list[str] = []

    # ---------- 输出 ----------

    def take_actions(self) -> list[str]:
        actions = self._actions
        self._actions = []
        return actions

    def _send(self, command: str) -> None:
        self._actions.append(command)
        self.counters.send_count += 1

    # ---------- 用户操作 ----------

    def connect(self) -> None:
        if self.state == DISCONNECTED:
            self.state = CONNECTED_UNVERIFIED
            self.safety = SAFETY_UNKNOWN

    def disconnect(self) -> None:
        if self.state in _ACTIVE_STATES and self.result_state == ACTIVE:
            self.result_state = INVALID_FAULT
        self.state = DISCONNECTED
        self.safety = SAFETY_UNKNOWN
        self._hello_id = None
        self._session = None
        self._in_flight = None
        self._stop_action_id = None
        self._status_query_id = None
        self._status_deadline = None
        self._status_attempts = 0
        self._disable_action_id = None

    def send_hello(self) -> None:
        if self.state != CONNECTED_UNVERIFIED:
            return
        self._hello_id = _new_id()
        self.state = HANDSHAKING
        self._hello_deadline = self._clock() + self.config.hello_timeout_ms * 1_000_000
        self._send(build_hello(self._hello_id))

    def request_new_test(self) -> None:
        """测试完成后开始新一轮:重新握手(§6.3 POST_TEST_SAFE/FAULTED -> HANDSHAKING)。"""
        if self.state not in (POST_TEST_SAFE, FAULTED):
            return
        # 清空旧 ARM_TOKEN,与首次连接一样等 STATUS 后再允许 START
        self._arm_token = None
        self._hello_id = _new_id()
        self.state = HANDSHAKING
        self._hello_deadline = self._clock() + self.config.hello_timeout_ms * 1_000_000
        self._send(build_hello(self._hello_id))

    def send_status_query(self) -> None:
        """发送 STATUS 查询(§7.6),用于取得 ARM_TOKEN 与残压安全证据。"""
        if self._boot_id is None or self._status_query_id is not None:
            return
        qid = _new_id()
        self._status_query_id = qid
        self._status_attempts += 1
        self._status_deadline = self._clock() + self.config.status_timeout_ms * 1_000_000
        self._send(build_status(self._boot_id, qid))

    def request_start(self, arm_token: str) -> None:
        if self.state != VERIFIED_IDLE or self._boot_id is None:
            return
        self._arm_token = arm_token
        self._session = _new_id()
        self.state = ARMING
        self.result_state = ACTIVE
        self.samples = []
        self.final_result = None
        self._expected_seq = 1
        self._last_sample_id = 0
        self._out = None
        self._in_flight = None
        self._start_deadline = self._clock() + self.config.start_timeout_ms * 1_000_000
        self.safety = SAFETY_OUTPUT_ENABLED
        cfg = self.config
        self._send(build_start(
            self._boot_id, arm_token, self._session, str(cfg.limit),
            cfg.out_start, cfg.out_max, cfg.step_max, cfg.settle_ms, cfg.sample_wait_ms,
        ))

    def send_next_set(self) -> None:
        """READY_TO_SEND 时计算并发送下一个 SET(§9 固定步长)。

        step <= 0 或 step > step_max 时不得发 SET,直接进入停止流程(last_error=STEP_RANGE);
        第一条 SET 仍必须 OUT == out_start。
        """
        if self.state != READY_TO_SEND or self._session is None:
            return
        step = self.config.step
        if step <= 0 or step > self.config.step_max:
            self._enter_stop_flow("STEP_RANGE")
            return
        next_out = self.config.out_start if self._out is None else self._out + step
        if next_out > self.config.out_max:
            self._enter_stop_flow("MAX_OUTPUT")
            return
        seq = self._expected_seq
        self._out = next_out
        self._in_flight = (seq, next_out)
        self.state = WAITING_DATA
        self.safety = SAFETY_OUTPUT_ENABLED
        self._response_deadline = self._clock() + self.config.response_timeout_ms * 1_000_000
        self._send(build_set(self._session, seq, next_out))

    def request_stop(self) -> None:
        """手动停止:进入有界 STOP 流程(§7.6)。"""
        if self.state not in _ACTIVE_STATES or self.state == STOPPING:
            return
        if self.result_state == ACTIVE:
            self.result_state = MANUAL_TERMINATED
        self._enter_stop_flow("MANUAL")

    def request_disable_output(self) -> None:
        """发送 DISABLE_OUTPUT 安全命令(§7.6)。

        任何可通信状态均可调用,幂等、无会话;只表示"关闭 EN、DAC 目标清零并
        保持禁止输出",不表示残压安全。
        """
        if self._boot_id is None or self._disable_action_id is not None:
            return
        self._disable_action_id = _new_id()
        self.safety = SAFETY_DISABLE_COMMANDED
        self._send(build_disable_output(self._boot_id, self._disable_action_id))

    # ---------- 输入 ----------

    def on_line(self, line: str) -> None:
        """收到 backend 读到的原始行。"""
        self.counters.recv_count += 1
        try:
            frame = parse_frame(line)
        except ProtocolError as exc:
            self._on_bad_frame(exc)
            return
        handler = getattr(self, f"_on_{frame.command}", None)
        if handler is None:
            self._on_bad_frame(ProtocolError("unsupported frame"))
            return
        handler(frame)

    def poll(self) -> None:
        """周期性 deadline 检查(UI 每次事件循环调用一次)。"""
        now = self._clock()
        if self._status_query_id is not None and self._status_deadline is not None \
                and now > self._status_deadline:
            self.counters.timeout_count += 1
            self._status_query_id = None
            self._status_deadline = None
            if self._status_attempts < self.config.status_max_attempts:
                self.send_status_query()
            else:
                self._status_attempts = 0
                self._fault("STATUS_TIMEOUT")
            return
        if self.state == HANDSHAKING and self._hello_deadline is not None and now > self._hello_deadline:
            self._fault("HELLO_TIMEOUT")
        elif self.state == ARMING and self._start_deadline is not None and now > self._start_deadline:
            self.counters.timeout_count += 1
            self._fault("START_TIMEOUT")
        elif self.state == WAITING_DATA and self._response_deadline is not None and now > self._response_deadline:
            self.counters.timeout_count += 1
            self._enter_stop_flow("RESPONSE_TIMEOUT")
        elif self.state == STOPPING:
            self._poll_stop(now)
        elif self.state == POST_TEST_MONITORING:
            self._poll_status(now)

    def _poll_status(self, now: int) -> None:
        """POST_TEST_MONITORING 中按间隔自动轮询 STATUS,直到残压安全(§7.6)。"""
        if self._status_query_id is not None:
            return  # 已有在途查询
        if self._status_next_poll_at is None or now >= self._status_next_poll_at:
            self.send_status_query()
            self._status_next_poll_at = now + self.config.status_poll_interval_ms * 1_000_000

    # ---------- 帧处理 ----------

    def _on_HELLO(self, frame: FrameV3) -> None:
        if self.state != HANDSHAKING:
            return
        try:
            hello = parse_hello(frame.raw)
        except ProtocolError as exc:
            self._fault(f"BAD_HELLO:{exc}")
            return
        if hello.hello_id != self._hello_id:
            self._fault("HELLO_ID_MISMATCH")
            return
        if hello.protocol != PROTOCOL_VERSION:
            self._fault("PROTOCOL_MISMATCH")
            return
        mismatches: list[str] = []
        expected = (
            ("DEVICE", hello.device, self.config.expected_device),
            ("FIRMWARE", hello.firmware, self.config.expected_firmware),
            ("DEVICE_SERIAL", hello.device_serial, self.config.expected_device_serial),
            ("CALIBRATION_ID", hello.calibration_id, self.config.expected_calibration_id),
            ("DOWNSTREAM_PROFILE_ID", hello.downstream_profile_id,
             self.config.expected_downstream_profile_id),
            ("DOWNSTREAM_PROFILE_SHA256", hello.downstream_profile_sha256,
             self.config.expected_downstream_profile_sha256),
            ("COMMAND_WATCHDOG_MS", hello.command_watchdog_ms,
             self.config.command_watchdog_ms),
        )
        for field_name, actual, wanted in expected:
            if actual != wanted:
                mismatches.append(field_name)
        if hello.state != "IDLE_SAFE" or hello.active_session != "NONE" \
                or not hello.output_command_disabled or not hello.hv_disable_feedback:
            mismatches.append("SAFE_IDLE_STATE")
        if mismatches:
            self._fault("PROFILE_MISMATCH:" + ",".join(mismatches))
            return
        self._boot_id = hello.boot_id
        self._device = hello.device
        self._firmware = hello.firmware
        self.state = VERIFIED_IDLE
        self.result_state = NOT_STARTED
        if hello.hv_disable_feedback:
            self.safety = SAFETY_HV_DISABLE_CONFIRMED

    def _on_OK(self, frame: FrameV3) -> None:
        try:
            ok = parse_ok(frame.raw)
        except ProtocolError as exc:
            if self.state in _ACTIVE_STATES:
                self._enter_stop_flow(f"BAD_OK:{exc}")
            return
        if ok.command == "DISABLE_OUTPUT":
            self._on_disable_output_ok(frame)
        elif self.state == ARMING and ok.command == "START":
            self._on_start_ok(frame)
        elif self.state == STOPPING and ok.command == "STOP":
            self._on_stop_ok(frame)
        elif self.state in _ACTIVE_STATES:
            self._enter_stop_flow(f"UNEXPECTED_OK:{ok.command}")

    def _on_start_ok(self, frame: FrameV3) -> None:
        try:
            ok = parse_ok(frame.raw)
        except ProtocolError as exc:
            self._fault(f"BAD_OK:{exc}")
            return
        if ok.command != "START":
            self._fault("UNEXPECTED_OK")
            return
        cfg = self.config
        try:
            echo_matches = (
                ok.fields.get("BOOT_ID") == self._boot_id
                and ok.fields.get("SESSION") == self._session
                and ok.fields.get("ARM_TOKEN") == self._arm_token
                and Decimal(ok.fields.get("LIMIT", "NaN")) == cfg.limit
                and int(ok.fields.get("OUT_START", "-1")) == cfg.out_start
                and int(ok.fields.get("OUT_MAX", "-1")) == cfg.out_max
                and int(ok.fields.get("STEP_MAX", "-1")) == cfg.step_max
                and int(ok.fields.get("SETTLE_MS", "-1")) == cfg.settle_ms
                and int(ok.fields.get("SAMPLE_WAIT_MS", "-1")) == cfg.sample_wait_ms
            )
        except (ValueError, ArithmeticError):
            echo_matches = False
        if not echo_matches:
            self._fault("START_OK_MISMATCH")
            return
        self.state = READY_TO_SEND

    def _on_DATA(self, frame: FrameV3) -> None:
        if self.state not in (WAITING_DATA,):
            self.counters.late_frame_count += 1
            return
        try:
            sample = parse_data(frame.raw)
        except ProtocolError as exc:
            self.counters.sample_error_count += 1
            self._enter_stop_flow(f"BAD_DATA:{exc}")
            return
        if sample.session != self._session:
            self.counters.session_mismatch_count += 1
            self._enter_stop_flow("SESSION_MISMATCH")
            return
        if self._in_flight is None or sample.seq != self._in_flight[0]:
            self.counters.seq_mismatch_count += 1
            self._enter_stop_flow("SEQ_MISMATCH")
            return
        if sample.out != self._in_flight[1]:
            self.counters.out_mismatch_count += 1
            self._enter_stop_flow("OUT_MISMATCH")
            return
        if sample.sample_id != self._last_sample_id + 1:
            self.counters.sample_error_count += 1
            self._enter_stop_flow("SAMPLE_ID_NOT_INCREMENTED")
            return
        if sample.v_status != "OK":
            self.counters.sample_error_count += 1
            self._enter_stop_flow(f"V_STATUS={sample.v_status}")
            return
        if sample.i_status not in ("OK", "BELOW_RANGE"):
            self.counters.sample_error_count += 1
            self._enter_stop_flow(f"I_STATUS={sample.i_status}")
            return
        if sample.stop == "TARGET_REACHED" and sample.current_ua < self.config.limit:
            self.counters.sample_error_count += 1
            self._enter_stop_flow("TARGET_REACHED_BELOW_LIMIT")
            return
        if sample.i_status == "BELOW_RANGE":
            if sample.i_bound_ua is None or sample.i_bound_ua >= self.config.limit:
                self._enter_stop_flow("BELOW_RANGE_BOUND_TOO_HIGH")
                return
        elif sample.current_ua >= self.config.limit:
            if sample.stop == "TARGET_REACHED":
                self._complete_test(sample)
                return
            self._enter_stop_flow("OVER_LIMIT_WITHOUT_TARGET_REACHED")
            return

        self.samples.append(sample)
        self._last_sample_id = sample.sample_id
        self._expected_seq += 1
        self.state = READY_TO_SEND

    def _on_STATUS(self, frame: FrameV3) -> None:
        try:
            status = parse_status(frame.raw)
        except ProtocolError as exc:
            if self.state in _ACTIVE_STATES:
                self._enter_stop_flow(f"BAD_STATUS:{exc}")
            return
        if status.boot_id != self._boot_id or status.query_id != self._status_query_id:
            return
        if status.status_id <= self._last_status_id:
            return
        if status.state == "IDLE_SAFE":
            if status.session is not None:
                return
        elif self._session is not None and status.session != self._session:
            return
        self._last_status_id = status.status_id
        self._status_query_id = None
        self._status_deadline = None
        self._status_attempts = 0
        if status.arm_token is not None:
            self._arm_token = status.arm_token
        if status.residual_safe:
            self.safety = SAFETY_RESIDUAL_SAFE
            if self.state == POST_TEST_MONITORING:
                self.state = POST_TEST_SAFE
        elif status.state == "DISCHARGING":
            self.safety = SAFETY_DISCHARGING

    def _on_EVENT(self, frame: FrameV3) -> None:
        self.counters.event_count += 1
        try:
            event = parse_event(frame.raw)
        except ProtocolError as exc:
            self.counters.format_error_count += 1
            self.last_error = f"BAD_EVENT:{exc}"
            if self.state in _ACTIVE_STATES:
                self._enter_stop_flow("BAD_EVENT")
            return
        self.last_error = f"EVENT:{event.code}"
        if self.state in _ACTIVE_STATES:
            self._enter_stop_flow(f"EVENT:{event.code}")

    def _on_ERR(self, frame: FrameV3) -> None:
        self.counters.err_count += 1
        try:
            err = parse_err(frame.raw)
        except ProtocolError as exc:
            self.counters.format_error_count += 1
            self.last_error = f"BAD_ERR:{exc}"
            if self.state in _ACTIVE_STATES:
                self._enter_stop_flow("BAD_ERR")
            return
        self.last_error = f"ERR:{err.code}"
        if self.state in _ACTIVE_STATES:
            self._enter_stop_flow(f"ERR:{err.code}")

    def _on_bad_frame(self, exc: ProtocolError) -> None:
        if "CRC" in str(exc):
            self.counters.crc_error_count += 1
        else:
            self.counters.format_error_count += 1
        self.last_error = f"BAD_FRAME:{exc}"
        if self.state in _ACTIVE_STATES:
            self._enter_stop_flow("BAD_FRAME")

    # ---------- 停止流程(§7.6 有界重试) ----------

    def _enter_stop_flow(self, reason: str) -> None:
        if self.state not in _ACTIVE_STATES:
            return
        entered = self.state != STOPPING
        if entered:
            self._stop_action_id = _new_id()
            self._stop_attempts = 0
            self._stop_deadline = self._clock() + self.config.stop_ack_timeout_ms * 1_000_000
            self.state = STOPPING
        if self.result_state == ACTIVE:
            self.result_state = INVALID_FAULT
        self.last_error = reason
        if entered:
            self._send_stop_once()

    def _send_stop_once(self) -> None:
        if self._session is None or self._stop_action_id is None:
            return
        if self._stop_attempts >= self.config.stop_max_attempts:
            return
        self._send(build_stop(self._session, self._stop_action_id))
        self._stop_attempts += 1
        self._stop_next_retry_at = self._clock() + self.config.stop_retry_interval_ms * 1_000_000

    def _poll_stop(self, now: int) -> None:
        if self._stop_deadline is not None and now > self._stop_deadline:
            self._fault("STOP_ACK_TIMEOUT")
            return
        if self._stop_next_retry_at is not None and now >= self._stop_next_retry_at \
                and self._stop_attempts < self.config.stop_max_attempts:
            self._send_stop_once()

    def _on_stop_ok(self, frame: FrameV3) -> None:
        try:
            ok = parse_ok(frame.raw)
        except ProtocolError:
            return
        if ok.command != "STOP":
            return
        if ok.fields.get("SESSION") != self._session or ok.fields.get("ACTION_ID") != self._stop_action_id:
            return
        if ok.fields.get("OUTPUT_COMMAND_DISABLED") != "1" \
                or ok.fields.get("HV_DISABLE_FEEDBACK") != "1":
            self.last_error = "STOP_DISABLE_NOT_CONFIRMED"
            self.safety = SAFETY_UNKNOWN
            self.request_disable_output()
            return
        self.state = POST_TEST_MONITORING
        self.safety = SAFETY_HV_DISABLE_CONFIRMED
        self._stop_action_id = None
        self._status_next_poll_at = 0  # 停止后同样进入残压轮询

    def _on_disable_output_ok(self, frame: FrameV3) -> None:
        """处理 DISABLE_OUTPUT 应答,只更新设备安全状态(§7.6)。"""
        try:
            ok = parse_ok(frame.raw)
        except ProtocolError:
            return
        if ok.command != "DISABLE_OUTPUT":
            return
        if ok.fields.get("BOOT_ID") != self._boot_id \
                or ok.fields.get("ACTION_ID") != self._disable_action_id:
            return
        self._disable_action_id = None
        if ok.fields.get("OUTPUT_COMMAND_DISABLED") == "1" \
                and ok.fields.get("HV_DISABLE_FEEDBACK") == "1":
            self.safety = SAFETY_HV_DISABLE_CONFIRMED
        else:
            self.last_error = "DISABLE_OUTPUT_NOT_CONFIRMED"
            self.safety = SAFETY_UNKNOWN

    # ---------- 结果 ----------

    def _complete_test(self, sample: DataSample) -> None:
        self.samples.append(sample)
        self._last_sample_id = sample.sample_id
        points = [
            MeasurementPoint(
                voltage_v=item.voltage_v, current_ua=item.current_ua, out=item.out,
                v_status=item.v_status, i_status=item.i_status,
            )
            for item in self.samples
        ]
        u1ma = calculate_u1ma(points, self.config.limit)
        v75 = calculate_v75(u1ma) if u1ma is not None else None
        i75 = calculate_i75(points, v75) if v75 is not None else None
        if u1ma is None:
            self.result_state = INVALID_FAULT
            self._enter_stop_flow("NO_VALID_U1MA")
            return
        self.result_state = VALID_COMPLETE
        self.safety = SAFETY_HV_DISABLE_CONFIRMED
        self.final_result = MeasurementResult(
            result_state=VALID_COMPLETE, u1ma_v=u1ma, v75_v=v75, i75_ua=i75,
            stop_reason="TARGET_REACHED",
        )
        self.state = POST_TEST_MONITORING
        self._status_next_poll_at = 0  # 立即开始残压 STATUS 轮询(§7.6)

    def _fault(self, reason: str) -> None:
        self.last_error = reason
        if self.result_state == ACTIVE:
            self.result_state = INVALID_FAULT
        self.state = FAULTED
        self.safety = SAFETY_UNKNOWN
        if self._boot_id is not None:
            self.request_disable_output()
