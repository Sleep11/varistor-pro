from __future__ import annotations

import math
import queue
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .protocol import PROTOCOL_VERSION, ProtocolError, build_frame, parse_frame


try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str


class BackendError(RuntimeError):
    pass


class BaseBackend:
    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def send(self, command: str) -> None:
        raise NotImplementedError

    def readline(self) -> str | None:
        raise NotImplementedError

    def clear_input(self) -> None:
        pass


def list_serial_ports() -> list[PortInfo]:
    if list_ports is None:
        return []
    return [PortInfo(port.device, port.description) for port in list_ports.comports()]


class SerialBackend(BaseBackend):
    def __init__(
        self, port: str, baudrate: int, *, timeout: float = 0.05,
        write_timeout: float = 1.0,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.write_timeout = write_timeout
        self._serial = None

    def open(self) -> None:
        if serial is None:
            raise BackendError("pyserial is not installed. Run: python -m pip install -r requirements.txt")
        self._serial = serial.Serial(
            self.port, self.baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=self.timeout,
            write_timeout=self.write_timeout,
        )

    def close(self) -> None:
        if self._serial is not None:
            self._serial.close()
            self._serial = None

    def send(self, command: str) -> None:
        if self._serial is None:
            raise BackendError("Serial port is not open")
        payload = command.strip() + "\n"
        self._serial.write(payload.encode("ascii"))

    def readline(self) -> str | None:
        if self._serial is None:
            return None
        data = self._serial.readline()
        if not data:
            return None
        return data.decode("ascii", errors="replace").strip()

    def clear_input(self) -> None:
        if self._serial is not None:
            self._serial.reset_input_buffer()


class SimulatorBackend(BaseBackend):
    MODEL_U1MA_VOLTAGE = 5000.0
    MODEL_U1MA_CURRENT_UA = 1000.0
    MODEL_75_PERCENT_CURRENT_UA = 3.0
    VOLTAGE_PER_OUTPUT_STEP = 10.0
    MAX_MODEL_VOLTAGE = 6000.0
    NONLINEAR_EXPONENT = math.log(MODEL_75_PERCENT_CURRENT_UA / MODEL_U1MA_CURRENT_UA) / math.log(0.75)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._opened = False
        self._running = False
        self._voltage = 0.0
        self._output = 0.0
        self._limit_ua = 1000.0
        self._step = 5.0
        self._interval_ms = 50
        self._last_emit = 0.0
        self._stop_sent = False

    def open(self) -> None:
        with self._lock:
            self._opened = True
            self._last_emit = time.monotonic()

    def close(self) -> None:
        with self._lock:
            self._opened = False
            self._running = False

    def send(self, command: str) -> None:
        parts = [part.strip() for part in command.strip().split(",") if part.strip()]
        if not parts:
            return
        name = parts[0].upper()
        kv = {}
        for part in parts[1:]:
            if "=" in part:
                key, value = part.split("=", 1)
                kv[key.upper()] = value

        with self._lock:
            if name == "START":
                self._limit_ua = float(kv.get("LIMIT", self._limit_ua))
                self._step = float(kv.get("STEP", self._step))
                self._interval_ms = int(float(kv.get("INTERVAL", self._interval_ms)))
                self._running = True
                self._stop_sent = False
                self._voltage = 0.0
                self._output = 0.0
                self._last_emit = 0.0
            elif name in {"STOP", "ZERO"}:
                self._running = False
                self._output = 0.0
                if name == "ZERO":
                    self._voltage = 0.0

    def readline(self) -> str | None:
        with self._lock:
            if not self._opened or not self._running:
                return None

            now = time.monotonic()
            interval_s = max(self._interval_ms, 10) / 1000.0
            if self._last_emit and now - self._last_emit < interval_s:
                return None
            self._last_emit = now

            self._output += self._step
            self._voltage = min(
                self._voltage + self._step * self.VOLTAGE_PER_OUTPUT_STEP,
                self.MAX_MODEL_VOLTAGE,
            )
            current = self._simulate_current(self._voltage)

            stop_reason = None
            if current >= self._limit_ua:
                stop_reason = "OVER_CURRENT"
                self._running = False
                self._stop_sent = True

            suffix = f",STOP={stop_reason}" if stop_reason else ""
            return f"DATA,V={self._voltage:.2f},I={current:.2f},OUT={self._output:.0f}{suffix}"

    @classmethod
    def _simulate_current(cls, voltage: float) -> float:
        if voltage <= 0:
            return 0.0
        ratio = voltage / cls.MODEL_U1MA_VOLTAGE
        return cls.MODEL_U1MA_CURRENT_UA * ratio**cls.NONLINEAR_EXPONENT


class SimulatorV3Backend(BaseBackend):
    """协议 0.3 单步模拟 MCU(阶段 A)。

    - 本地状态机:BOOT_SAFE -> IDLE_SAFE -> ARMED -> EXECUTING/HOLDING
      -> DISCHARGING -> IDLE_SAFE(残压安全后);FAULT_LOCKED 预留故障锁存。
    - 一条 SET 只产出一条关联 DATA;最近一条 SET 的完全重复请求只回缓存,
      不产生新采样或新编号。
    - 达到测试 LIMIT 时先本地"关断"(EN 关闭 / DAC 目标清零语义),再回
      STOP=TARGET_REACHED + OUTPUT_COMMAND_DISABLED=1 + HV_DISABLE_FEEDBACK=1。
    - 故障注入:set_fault() 一次性注入,下一条命令处理时生效后自动清除。
    """

    DEVICE = "SIMULATOR"
    FIRMWARE = "1.0.0"
    BOOT_ID = "0000000000000001"
    DEVICE_SERIAL = "SIM-001"
    CALIBRATION_ID = "SIMULATION"
    DOWNSTREAM_PROFILE_ID = "SIM-DOWNSTREAM-V1"
    DOWNSTREAM_PROFILE_SHA256 = "A1D6F1EE95A8C7961851F7D5B4ACF06315ED7E34C6F09FF5F509D11E233E2618"
    COMMAND_WATCHDOG_MS = 500
    ARM_TOKEN = "3132333435363738393A3B3C3D3E3F40"

    VOLTAGE_PER_OUTPUT = 5.0
    MODEL_U1MA_VOLTAGE = 5000.0
    MODEL_U1MA_CURRENT_UA = 1000.0
    MODEL_75_PERCENT_CURRENT_UA = 3.0
    NONLINEAR_EXPONENT = math.log(MODEL_75_PERCENT_CURRENT_UA / MODEL_U1MA_CURRENT_UA) / math.log(0.75)

    def __init__(self) -> None:
        self._lines: queue.Queue[str] = queue.Queue()
        self._opened = False
        self.state = "BOOT_SAFE"
        self.session: str | None = None
        self._session_active = False
        self.limit = Decimal("1000")
        self.out_start = 0
        self.out_max = 10000
        self.step_max = 5
        self._out = 0
        self._seq = 0
        self._sample_id = 0
        self._status_id = 0
        self._discharged = False
        self._last_set: tuple[str, int, int] | None = None
        self._last_data: str | None = None
        self.fault: str | None = None
        self.simulate_delay = False  # 为 True 时按 SETTLE_MS+SAMPLE_WAIT_MS 真实延时
        self._settle_ms = 20
        self._sample_wait_ms = 5
        self._pending_hv_fail = False
        self._force_residual_unsafe = False
        self._persistent_faults: set[str] = set()

    def open(self) -> None:
        self._opened = True
        self.state = "IDLE_SAFE"

    def close(self) -> None:
        self._opened = False

    def clear_input(self) -> None:
        while True:
            try:
                self._lines.get_nowait()
            except queue.Empty:
                break

    def set_fault(self, fault: str) -> None:
        """注入一次性故障:bad_crc / no_response / wrong_session / wrong_seq /
        wrong_out / sensor_fault / below_range / missing_target_confirm /
        event_comm_timeout / reset / out_range / step_range / state_error /
        over_range / residual_unsafe / hv_feedback_fail。
        """
        if fault == "none":
            self.fault = None
            self._persistent_faults.clear()
            return
        if fault in ("status_silence", "residual_unsafe_persistent"):
            self._persistent_faults.add(fault)
            return
        if fault == "residual_unsafe":
            self._force_residual_unsafe = True
        self.fault = fault

    def send(self, command: str) -> None:
        if not self._opened:
            return
        try:
            frame = parse_frame(command)
        except ProtocolError as exc:
            code = "BAD_CRC" if "CRC" in str(exc) else "BAD_FRAME"
            self._put(build_frame("ERR", {"CODE": code, "MSG": "BAD_FRAME"}))
            return
        handler = getattr(self, f"_on_{frame.command}", None)
        if handler is None:
            self._put(self._err("BAD_FRAME", "UNKNOWN_COMMAND"))
            return
        handler(frame)

    def readline(self) -> str | None:
        try:
            return self._lines.get_nowait()
        except queue.Empty:
            return None

    def _put(self, line: str) -> None:
        if self._opened:
            self._lines.put(line)

    def _err(self, code: str, msg: str | None = None) -> str:
        fields: dict[str, str] = {"CODE": code}
        if msg is not None:
            fields["MSG"] = msg
        elif self._session_active and self.session is not None and code not in ("BAD_CRC", "BAD_FRAME"):
            fields["SESSION"] = self.session
        return build_frame("ERR", fields)

    def _on_HELLO(self, frame) -> None:
        hello_id = frame.fields.get("HELLO_ID", "")
        disable = "1" if self.state not in ("ARMED", "EXECUTING", "HOLDING") else "0"
        self._put(build_frame("HELLO", {
            "HELLO_ID": hello_id,
            "PROTOCOL": PROTOCOL_VERSION,
            "DEVICE": self.DEVICE,
            "FIRMWARE": self.FIRMWARE,
            "BOOT_ID": self.BOOT_ID,
            "DEVICE_SERIAL": self.DEVICE_SERIAL,
            "CALIBRATION_ID": self.CALIBRATION_ID,
            "DOWNSTREAM_PROFILE_ID": self.DOWNSTREAM_PROFILE_ID,
            "DOWNSTREAM_PROFILE_SHA256": self.DOWNSTREAM_PROFILE_SHA256,
            "COMMAND_WATCHDOG_MS": str(self.COMMAND_WATCHDOG_MS),
            "STATE": self.state,
            "ACTIVE_SESSION": self.session if self._session_active else "NONE",
            "OUTPUT_COMMAND_DISABLED": disable,
            "HV_DISABLE_FEEDBACK": disable,
        }))

    def _on_START(self, frame) -> None:
        fields = frame.fields
        if self.state != "IDLE_SAFE":
            self._put(self._err("BUSY" if self._session_active else "STATE_ERROR"))
            return
        if fields.get("BOOT_ID") != self.BOOT_ID or fields.get("ARM_TOKEN") != self.ARM_TOKEN:
            self._put(self._err("INVALID_PARAM", "BOOT_OR_ARM_TOKEN"))
            return
        session = fields.get("SESSION")
        if session is None:
            self._put(self._err("BAD_FRAME", "SESSION"))
            return
        try:
            limit = Decimal(fields["LIMIT"])
            out_start = int(fields["OUT_START"])
            out_max = int(fields["OUT_MAX"])
            step_max = int(fields["STEP_MAX"])
        except (KeyError, ValueError, InvalidOperation):
            self._put(self._err("INVALID_PARAM", "PARAMS"))
            return
        if not (limit > 0 and 0 <= out_start <= out_max and step_max > 0):
            self._put(self._err("INVALID_PARAM", "PARAMS"))
            return
        self.session = session
        self._session_active = True
        self.limit = limit
        self.out_start = out_start
        self.out_max = out_max
        self.step_max = step_max
        try:
            self._settle_ms = int(fields.get("SETTLE_MS", "20"))
            self._sample_wait_ms = int(fields.get("SAMPLE_WAIT_MS", "5"))
        except ValueError:
            self._settle_ms = 20
            self._sample_wait_ms = 5
        self._out = out_start
        self._seq = 0
        self._sample_id = 0
        self._discharged = False
        self._last_set = None
        self._last_data = None
        self.state = "ARMED"
        self._put(build_frame("OK", {
            "COMMAND": "START",
            "BOOT_ID": self.BOOT_ID,
            "ARM_TOKEN": self.ARM_TOKEN,
            "SESSION": session,
            "LIMIT": fields["LIMIT"],
            "OUT_START": fields["OUT_START"],
            "OUT_MAX": fields["OUT_MAX"],
            "STEP_MAX": fields["STEP_MAX"],
            "SETTLE_MS": fields.get("SETTLE_MS", "20"),
            "SAMPLE_WAIT_MS": fields.get("SAMPLE_WAIT_MS", "5"),
        }))

    def _on_SET(self, frame) -> None:
        fields = frame.fields
        if self.state not in ("ARMED", "EXECUTING", "HOLDING"):
            self._put(self._err("STATE_ERROR"))
            return
        if not self._session_active or fields.get("SESSION") != self.session:
            self._put(self._err("SESSION_MISMATCH"))
            return
        try:
            seq = int(fields["SEQ"])
            out = int(fields["OUT"])
        except (KeyError, ValueError):
            self._put(self._err("BAD_FRAME", "SEQ_OUT"))
            return
        expected = self._seq + 1
        if seq == self._seq and self._last_set == (self.session, seq, out):
            self._put(self._last_data or "")
            return
        if seq != expected:
            conflict = self._last_set is not None and self._last_set[1] == seq and self._last_set[2] != out
            self._put(self._err("SEQ_CONFLICT" if conflict else "SEQ_MISMATCH"))
            return
        if expected == 1:
            if out != self.out_start:
                self._put(self._err("OUT_RANGE"))
                return
        else:
            delta = out - self._out
            if delta <= 0 or delta > self.step_max:
                self._put(self._err("STEP_RANGE"))
                return
        if out > self.out_max:
            self._put(self._err("OUT_RANGE"))
            return

        fault = self.fault
        self.fault = None
        if fault == "no_response":
            return
        forced_err = {"out_range": "OUT_RANGE", "step_range": "STEP_RANGE",
                      "state_error": "STATE_ERROR"}.get(fault)
        if forced_err is not None:
            self._put(self._err(forced_err))
            return
        if fault == "reset":
            self.BOOT_ID = "0000000000000002"
            self.state = "BOOT_SAFE"
            self._session_active = False
            self.session = None
            self._put(build_frame("EVENT", {
                "BOOT_ID": self.BOOT_ID, "CODE": "RESET", "STATE": "BOOT_SAFE",
                "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
            }))
            return

        # 模拟真实时序:输出建立(SETTLE)+采样(SAMPLE_WAIT),仅当开关开启时生效
        if self.simulate_delay:
            time.sleep((self._settle_ms + self._sample_wait_ms) / 1000.0)

        self._out = out
        self._seq = seq
        voltage = self._out * self.VOLTAGE_PER_OUTPUT
        current = self._simulate_current(voltage)
        self._sample_id += 1
        reached = current >= float(self.limit)

        if fault == "event_comm_timeout":
            self.state = "DISCHARGING"
            self._discharged = False
            self._put(build_frame("EVENT", {
                "BOOT_ID": self.BOOT_ID, "SESSION": self.session, "CODE": "COMM_TIMEOUT",
                "STATE": "DISCHARGING", "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
                "RESIDUAL_V": "120.0", "RESIDUAL_STATUS": "OK", "RESIDUAL_SAFE": "0",
            }))
            return

        resp_session = "FEDCBA9876543210" if fault == "wrong_session" else self.session
        resp_seq = seq + 1 if fault == "wrong_seq" else seq
        resp_out = out + 1 if fault == "wrong_out" else out
        v_status = "FAULT" if fault == "sensor_fault" else "OK"
        if fault == "over_range":
            i_status = "OVER_RANGE"
            i_bound = None
            current = float(self.limit) * 2
        elif fault == "below_range":
            i_status = "BELOW_RANGE"
            i_bound = f"{float(self.limit) - 1:.1f}"
        else:
            i_status = "OK"
            i_bound = None
        stop: str | None = None
        if reached and fault not in ("missing_target_confirm", "hv_feedback_fail"):
            stop = "TARGET_REACHED"
            self.state = "DISCHARGING"
            self._discharged = False
            self._pending_hv_fail = False
        elif reached and fault == "hv_feedback_fail":
            # MCU 只有确认本地关断后才能报告 TARGET_REACHED。反馈失败时返回
            # 无 STOP 的超限 DATA，让 PC 进入 OVER_LIMIT_WITHOUT_TARGET_REACHED。
            self.state = "DISCHARGING"
            self._discharged = False
            self._pending_hv_fail = True
        else:
            self.state = "HOLDING"
            self._pending_hv_fail = False

        data = self._data(resp_seq, resp_out, voltage, current, self._sample_id,
                          stop=stop, session=resp_session, v_status=v_status,
                          i_status=i_status, i_bound=i_bound)
        if fault == "bad_crc":
            data = data[:-4] + "0000"
        self._last_set = (self.session, seq, out)
        self._last_data = data
        self._put(data)

    def _on_STOP(self, frame) -> None:
        fields = frame.fields
        if not self._session_active or fields.get("SESSION") != self.session:
            self._put(self._err("SESSION_MISMATCH"))
            return
        if self.state == "BOOT_SAFE":
            self._put(self._err("STATE_ERROR"))
            return
        action_id = fields.get("ACTION_ID", "")
        self.state = "DISCHARGING"
        self._discharged = False
        hv_ok = "0" if self._pending_hv_fail or self.fault == "hv_feedback_fail" else "1"
        if self.fault == "hv_feedback_fail":
            self.fault = None
        self._put(build_frame("OK", {
            "COMMAND": "STOP", "SESSION": self.session, "ACTION_ID": action_id,
            "OUTPUT_COMMAND_DISABLED": hv_ok, "HV_DISABLE_FEEDBACK": hv_ok, "STATE": "DISCHARGING",
        }))

    def _on_DISABLE_OUTPUT(self, frame) -> None:
        fields = frame.fields
        if fields.get("BOOT_ID") != self.BOOT_ID:
            self._put(self._err("INVALID_PARAM", "BOOT_ID"))
            return
        action_id = fields.get("ACTION_ID", "")
        self.state = "DISCHARGING"
        self._discharged = False
        hv_ok = "0" if self._pending_hv_fail or self.fault == "hv_feedback_fail" else "1"
        if self.fault == "hv_feedback_fail":
            self.fault = None
        self._put(build_frame("OK", {
            "COMMAND": "DISABLE_OUTPUT", "BOOT_ID": self.BOOT_ID, "ACTION_ID": action_id,
            "OUTPUT_COMMAND_DISABLED": hv_ok, "HV_DISABLE_FEEDBACK": hv_ok, "STATE": "DISCHARGING",
        }))

    def _on_STATUS(self, frame) -> None:
        fields = frame.fields
        if fields.get("BOOT_ID") != self.BOOT_ID:
            self._put(self._err("INVALID_PARAM", "BOOT_ID"))
            return
        if "status_silence" in self._persistent_faults:
            return
        if self.fault == "no_response":
            self.fault = None
            return
        query_id = fields.get("QUERY_ID", "")
        self._status_id += 1
        resp = {
            "BOOT_ID": self.BOOT_ID, "QUERY_ID": query_id,
            "STATUS_ID": str(self._status_id), "STATE": self.state,
            "OUTPUT_COMMAND_DISABLED": "1", "HV_DISABLE_FEEDBACK": "1",
            "RESIDUAL_V": "0.0", "RESIDUAL_STATUS": "OK", "RESIDUAL_SAFE": "0",
        }
        if self._pending_hv_fail:
            resp["OUTPUT_COMMAND_DISABLED"] = "0"
            resp["HV_DISABLE_FEEDBACK"] = "0"
        if self._session_active:
            resp["SESSION"] = self.session
        if self._force_residual_unsafe or "residual_unsafe_persistent" in self._persistent_faults:
            resp["RESIDUAL_V"] = "220.0"
            resp["RESIDUAL_SAFE"] = "0"
            resp["STATE"] = "DISCHARGING"
            self._force_residual_unsafe = False
            self._put(build_frame("STATUS", resp))
            return
        if self.state == "IDLE_SAFE":
            resp["RESIDUAL_SAFE"] = "1"
            resp["ARM_TOKEN"] = self.ARM_TOKEN
        elif self.state == "DISCHARGING":
            if not self._discharged:
                resp["RESIDUAL_V"] = "120.0"
                resp["RESIDUAL_SAFE"] = "0"
                self._discharged = True
            else:
                self.state = "IDLE_SAFE"
                self._session_active = False
                self.session = None
                self._pending_hv_fail = False
                resp.pop("SESSION", None)
                resp["STATE"] = "IDLE_SAFE"
                resp["RESIDUAL_V"] = "0.0"
                resp["RESIDUAL_SAFE"] = "1"
                resp["ARM_TOKEN"] = self.ARM_TOKEN
        self._put(build_frame("STATUS", resp))

    def _data(
        self,
        seq: int,
        out: int,
        voltage: float,
        current: float,
        sample_id: int,
        stop: str | None,
        session: str | None = None,
        v_status: str = "OK",
        i_status: str = "OK",
        i_bound: str | None = None,
    ) -> str:
        fields: dict[str, str] = {
            "SESSION": session if session is not None else self.session,
            "SEQ": str(seq),
            "OUT": str(out),
            "V": f"{voltage:.1f}",
            "I": f"{current:.1f}",
            "V_STATUS": v_status,
            "I_STATUS": i_status,
            "SAMPLE_ID": str(sample_id),
        }
        if i_bound is not None:
            fields["I_BOUND_UA"] = i_bound
        if stop:
            fields["STOP"] = stop
            fields["OUTPUT_COMMAND_DISABLED"] = "1"
            fields["HV_DISABLE_FEEDBACK"] = "1"
        return build_frame("DATA", fields)

    @classmethod
    def _simulate_current(cls, voltage: float) -> float:
        if voltage <= 0:
            return 0.0
        ratio = voltage / cls.MODEL_U1MA_VOLTAGE
        return cls.MODEL_U1MA_CURRENT_UA * ratio**cls.NONLINEAR_EXPONENT
