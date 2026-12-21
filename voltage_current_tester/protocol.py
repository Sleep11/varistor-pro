from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Sample:
    voltage_v: float
    current_ua: float
    output: float | None = None
    stop_reason: str | None = None
    raw: str = ""


def build_start_command(limit_ua: float, step: float, interval_ms: int) -> str:
    return f"START,LIMIT={limit_ua:g},STEP={step:g},INTERVAL={interval_ms}"


def parse_data_line(line: str) -> Sample | None:
    text = line.strip()
    if not text.startswith("DATA"):
        return None

    fields: dict[str, str] = {}
    for part in text.split(",")[1:]:
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        fields[key.strip().upper()] = value.strip()

    if "V" not in fields or "I" not in fields:
        raise ValueError(f"DATA line missing V or I: {line!r}")

    output = float(fields["OUT"]) if "OUT" in fields else None
    stop_reason = fields.get("STOP")

    return Sample(
        voltage_v=float(fields["V"]),
        current_ua=float(fields["I"]),
        output=output,
        stop_reason=stop_reason,
        raw=text,
    )


def interpolate_current_at_voltage(
    samples: Iterable[Sample],
    target_voltage_v: float,
) -> float | None:
    measured = list(samples)
    if not measured:
        return None

    for left, right in zip(measured, measured[1:]):
        if left.voltage_v == target_voltage_v:
            return left.current_ua
        low = min(left.voltage_v, right.voltage_v)
        high = max(left.voltage_v, right.voltage_v)
        if low <= target_voltage_v <= high and right.voltage_v != left.voltage_v:
            ratio = (target_voltage_v - left.voltage_v) / (right.voltage_v - left.voltage_v)
            return left.current_ua + (right.current_ua - left.current_ua) * ratio

    if measured[-1].voltage_v == target_voltage_v:
        return measured[-1].current_ua

    return None


def interpolate_voltage_at_current(
    samples: Iterable[Sample],
    target_current_ua: float,
) -> float | None:
    measured = list(samples)
    if not measured:
        return None

    for sample in measured:
        if sample.current_ua == target_current_ua:
            return sample.voltage_v

    for left, right in zip(measured, measured[1:]):
        low = min(left.current_ua, right.current_ua)
        high = max(left.current_ua, right.current_ua)
        if low <= target_current_ua <= high and right.current_ua != left.current_ua:
            ratio = (target_current_ua - left.current_ua) / (right.current_ua - left.current_ua)
            return left.voltage_v + (right.voltage_v - left.voltage_v) * ratio

    return None


# ============================================================
# 协议 0.3(单步轮询)。契约来源:氧化锌电阻片高压测试程序升级方案.md §7。
# 0.2 旧协议保持在上方,仅用于历史/模拟回放,不得用于 0.3 真实硬件。
# ============================================================

import re
from decimal import Decimal
from typing import Mapping

PROTOCOL_VERSION = "0.3"
MAX_FRAME_LENGTH = 1024

HEX4_RE = re.compile(r"^[0-9A-F]{4}$")
HEX16_RE = re.compile(r"^[0-9A-F]{16}$")
HEX32_RE = re.compile(r"^[0-9A-F]{32}$")
SHA256_RE = re.compile(r"^[0-9A-F]{64}$")
U32_RE = re.compile(r"^(0|[1-9][0-9]*)$")
U32_POS_RE = re.compile(r"^[1-9][0-9]*$")
DECIMAL_RE = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
MSG_RE = re.compile(r"^[A-Z0-9_.:-]{0,64}$")
PROFILE_ID_RE = re.compile(r"^[A-Z0-9_.:-]{1,64}$")

MCU_STATES = frozenset(
    {"BOOT_SAFE", "IDLE_SAFE", "ARMED", "EXECUTING", "HOLDING",
     "OUTPUT_INHIBITED", "DISCHARGING", "FAULT_LOCKED"}
)
V_STATUS_VALUES = frozenset(
    {"OK", "OVER_RANGE", "DISCONNECTED", "SATURATED", "STALE", "UNCALIBRATED", "FAULT"}
)
I_STATUS_VALUES = V_STATUS_VALUES | {"BELOW_RANGE"}
RESIDUAL_STATUS_VALUES = frozenset({"OK", "UNCALIBRATED", "DISCONNECTED", "STALE", "FAULT"})
ERR_CODES = frozenset(
    {"BAD_CRC", "BAD_FRAME", "INVALID_PARAM", "BUSY", "SESSION_MISMATCH", "SEQ_MISMATCH",
     "SEQ_CONFLICT", "OUT_RANGE", "STEP_RANGE", "SENSOR_FAULT", "STATE_ERROR"}
)


class ProtocolError(ValueError):
    """协议 0.3 严格解析或校验失败。"""


def crc16_ccitt_false(data: bytes) -> int:
    """CRC-16/CCITT-FALSE:多项式 0x1021、初值 0xFFFF、RefIn/RefOut=false、XorOut=0x0000。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def build_frame(command: str, fields: Mapping[str, str]) -> str:
    """构造协议 0.3 帧,自动追加 CRC=HHHH。"""
    body = ",".join([command] + [f"{key}={value}" for key, value in fields.items()])
    crc = crc16_ccitt_false(body.encode("ascii"))
    return f"{body},CRC={crc:04X}"


@dataclass(frozen=True)
class FrameV3:
    command: str
    fields: Mapping[str, str]
    raw: str


def parse_frame(line: str) -> FrameV3:
    """严格解析完整协议 0.3 行:长度、ASCII、CRC、命令与字段结构。"""
    if len(line) > MAX_FRAME_LENGTH:
        raise ProtocolError("frame exceeds 1024 bytes")
    if not line.isascii():
        raise ProtocolError("non-ascii frame")
    text = line[:-1] if line.endswith("\r") else line
    marker = ",CRC="
    index = text.rfind(marker)
    if index < 0:
        raise ProtocolError("missing CRC field")
    body = text[:index]
    crc_text = text[index + len(marker):]
    if not HEX4_RE.fullmatch(crc_text):
        raise ProtocolError("invalid CRC value")
    if crc16_ccitt_false(body.encode("ascii")) != int(crc_text, 16):
        raise ProtocolError("CRC mismatch")
    parts = body.split(",")
    command = parts[0]
    if not command or command != command.upper():
        raise ProtocolError("invalid command name")
    fields: dict[str, str] = {}
    for part in parts[1:]:
        if "=" not in part:
            raise ProtocolError("field without '='")
        key, _, value = part.partition("=")
        if not key or key != key.upper():
            raise ProtocolError("invalid field name")
        if key in fields:
            raise ProtocolError(f"duplicate field {key}")
        if value == "":
            raise ProtocolError(f"empty field {key}")
        fields[key] = value
    return FrameV3(command=command, fields=fields, raw=text)


def _require(fields: Mapping[str, str], required: tuple[str, ...], command: str) -> None:
    missing = [key for key in required if key not in fields]
    if missing:
        raise ProtocolError(f"{command} missing required fields: {missing}")


def _reject_unknown(fields: Mapping[str, str], allowed: set[str], command: str) -> None:
    extra = [key for key in fields if key not in allowed]
    if extra:
        raise ProtocolError(f"{command} unknown fields: {extra}")


def _check_hex16(value: str, field: str) -> str:
    if not HEX16_RE.fullmatch(value):
        raise ProtocolError(f"invalid {field}: {value!r}")
    return value


def _check_hex32(value: str, field: str) -> str:
    if not HEX32_RE.fullmatch(value):
        raise ProtocolError(f"invalid {field}: {value!r}")
    return value


def _check_sha256(value: str, field: str) -> str:
    if not SHA256_RE.fullmatch(value):
        raise ProtocolError(f"invalid {field}: {value!r}")
    return value


def _check_profile_id(value: str) -> str:
    if not PROFILE_ID_RE.fullmatch(value):
        raise ProtocolError(f"invalid DOWNSTREAM_PROFILE_ID: {value!r}")
    return value


def _check_u32(value: str, field: str) -> int:
    if not U32_POS_RE.fullmatch(value) or int(value) > 0xFFFFFFFF:
        raise ProtocolError(f"invalid {field}: {value!r}")
    return int(value)


def _check_uint(value: str, field: str) -> int:
    if not U32_RE.fullmatch(value) or int(value) > 0xFFFFFFFF:
        raise ProtocolError(f"invalid {field}: {value!r}")
    return int(value)


def _check_decimal(value: str, field: str) -> Decimal:
    if not DECIMAL_RE.fullmatch(value):
        raise ProtocolError(f"invalid {field}: {value!r}")
    number = Decimal(value)
    if not number.is_finite():
        raise ProtocolError(f"non-finite {field}: {value!r}")
    return number


def _check_bool01(value: str, field: str) -> bool:
    if value not in ("0", "1"):
        raise ProtocolError(f"invalid {field}: {value!r}")
    return value == "1"


def _check_enum(value: str, allowed: frozenset[str], field: str) -> str:
    if value not in allowed:
        raise ProtocolError(f"invalid {field}: {value!r}")
    return value


def _check_msg(value: str) -> str:
    if not MSG_RE.fullmatch(value):
        raise ProtocolError(f"invalid MSG: {value!r}")
    return value


def build_hello(hello_id: str) -> str:
    return build_frame("HELLO", {"HELLO_ID": _check_hex16(hello_id, "HELLO_ID")})


def build_start(
    boot_id: str,
    arm_token: str,
    session: str,
    limit: str | Decimal,
    out_start: int,
    out_max: int,
    step_max: int,
    settle_ms: int,
    sample_wait_ms: int,
) -> str:
    limit_text = str(limit) if isinstance(limit, Decimal) else str(Decimal(limit))
    return build_frame("START", {
        "BOOT_ID": _check_hex16(boot_id, "BOOT_ID"),
        "ARM_TOKEN": _check_hex32(arm_token, "ARM_TOKEN"),
        "SESSION": _check_hex16(session, "SESSION"),
        "LIMIT": _check_decimal(limit_text, "LIMIT"),
        "OUT_START": str(int(out_start)),
        "OUT_MAX": str(int(out_max)),
        "STEP_MAX": str(int(step_max)),
        "SETTLE_MS": str(int(settle_ms)),
        "SAMPLE_WAIT_MS": str(int(sample_wait_ms)),
    })


def build_set(session: str, seq: int, out: int) -> str:
    return build_frame("SET", {
        "SESSION": _check_hex16(session, "SESSION"),
        "SEQ": str(int(seq)),
        "OUT": str(int(out)),
    })


def build_stop(session: str, action_id: str) -> str:
    return build_frame("STOP", {
        "SESSION": _check_hex16(session, "SESSION"),
        "ACTION_ID": _check_hex16(action_id, "ACTION_ID"),
    })


def build_disable_output(boot_id: str, action_id: str) -> str:
    return build_frame("DISABLE_OUTPUT", {
        "BOOT_ID": _check_hex16(boot_id, "BOOT_ID"),
        "ACTION_ID": _check_hex16(action_id, "ACTION_ID"),
    })


def build_status(boot_id: str, query_id: str) -> str:
    return build_frame("STATUS", {
        "BOOT_ID": _check_hex16(boot_id, "BOOT_ID"),
        "QUERY_ID": _check_hex16(query_id, "QUERY_ID"),
    })


@dataclass(frozen=True)
class HelloInfo:
    hello_id: str
    protocol: str
    device: str
    firmware: str
    boot_id: str
    device_serial: str
    calibration_id: str
    downstream_profile_id: str
    downstream_profile_sha256: str
    command_watchdog_ms: int
    state: str
    active_session: str
    output_command_disabled: bool
    hv_disable_feedback: bool
    raw: str


HELLO_REQUIRED = (
    "HELLO_ID", "PROTOCOL", "DEVICE", "FIRMWARE", "BOOT_ID", "DEVICE_SERIAL",
    "CALIBRATION_ID", "DOWNSTREAM_PROFILE_ID", "DOWNSTREAM_PROFILE_SHA256",
    "COMMAND_WATCHDOG_MS", "STATE", "ACTIVE_SESSION",
    "OUTPUT_COMMAND_DISABLED", "HV_DISABLE_FEEDBACK",
)


def parse_hello(line: str) -> HelloInfo:
    frame = parse_frame(line)
    if frame.command != "HELLO":
        raise ProtocolError("expected HELLO frame")
    fields = frame.fields
    _require(fields, HELLO_REQUIRED, "HELLO")
    _reject_unknown(fields, set(HELLO_REQUIRED), "HELLO")
    info = HelloInfo(
        hello_id=_check_hex16(fields["HELLO_ID"], "HELLO_ID"),
        protocol=fields["PROTOCOL"],
        device=fields["DEVICE"],
        firmware=fields["FIRMWARE"],
        boot_id=_check_hex16(fields["BOOT_ID"], "BOOT_ID"),
        device_serial=fields["DEVICE_SERIAL"],
        calibration_id=fields["CALIBRATION_ID"],
        downstream_profile_id=_check_profile_id(fields["DOWNSTREAM_PROFILE_ID"]),
        downstream_profile_sha256=_check_sha256(fields["DOWNSTREAM_PROFILE_SHA256"], "DOWNSTREAM_PROFILE_SHA256"),
        command_watchdog_ms=_check_u32(fields["COMMAND_WATCHDOG_MS"], "COMMAND_WATCHDOG_MS"),
        state=_check_enum(fields["STATE"], MCU_STATES, "STATE"),
        active_session=fields["ACTIVE_SESSION"],
        output_command_disabled=_check_bool01(fields["OUTPUT_COMMAND_DISABLED"], "OUTPUT_COMMAND_DISABLED"),
        hv_disable_feedback=_check_bool01(fields["HV_DISABLE_FEEDBACK"], "HV_DISABLE_FEEDBACK"),
        raw=frame.raw,
    )
    if info.active_session != "NONE":
        _check_hex16(info.active_session, "ACTIVE_SESSION")
        if info.state == "IDLE_SAFE":
            raise ProtocolError("IDLE_SAFE must not carry an active session")
    if info.state in ("ARMED", "EXECUTING", "HOLDING") and info.active_session == "NONE":
        raise ProtocolError("active MCU state requires a session")
    if info.state == "IDLE_SAFE" and not (info.output_command_disabled and info.hv_disable_feedback):
        raise ProtocolError("IDLE_SAFE requires both disable fields to be 1")
    if info.hv_disable_feedback and not info.output_command_disabled:
        raise ProtocolError("HV_DISABLE_FEEDBACK=1 implies OUTPUT_COMMAND_DISABLED=1")
    return info


@dataclass(frozen=True)
class OkInfo:
    command: str
    fields: Mapping[str, str]
    raw: str


OK_REQUIRED_BY_COMMAND: dict[str, tuple[str, ...]] = {
    "START": ("COMMAND", "BOOT_ID", "ARM_TOKEN", "SESSION", "LIMIT", "OUT_START",
              "OUT_MAX", "STEP_MAX", "SETTLE_MS", "SAMPLE_WAIT_MS"),
    "STOP": ("COMMAND", "SESSION", "ACTION_ID", "OUTPUT_COMMAND_DISABLED",
             "HV_DISABLE_FEEDBACK", "STATE"),
    "DISABLE_OUTPUT": ("COMMAND", "BOOT_ID", "ACTION_ID", "OUTPUT_COMMAND_DISABLED",
                       "HV_DISABLE_FEEDBACK", "STATE"),
}
OK_OPTIONAL_BY_COMMAND: dict[str, tuple[str, ...]] = {
    "START": (),
    "STOP": (),
    "DISABLE_OUTPUT": ("SESSION",),
}


def parse_ok(line: str) -> OkInfo:
    frame = parse_frame(line)
    if frame.command != "OK":
        raise ProtocolError("expected OK frame")
    fields = frame.fields
    _require(fields, ("COMMAND",), "OK")
    command = fields["COMMAND"]
    if command not in OK_REQUIRED_BY_COMMAND:
        raise ProtocolError(f"unknown OK command: {command}")
    _require(fields, OK_REQUIRED_BY_COMMAND[command], f"OK:{command}")
    _reject_unknown(fields, set(OK_REQUIRED_BY_COMMAND[command]) | set(OK_OPTIONAL_BY_COMMAND[command]), f"OK:{command}")
    if command in ("STOP", "DISABLE_OUTPUT"):
        _check_bool01(fields["OUTPUT_COMMAND_DISABLED"], "OUTPUT_COMMAND_DISABLED")
        _check_bool01(fields["HV_DISABLE_FEEDBACK"], "HV_DISABLE_FEEDBACK")
        _check_enum(fields["STATE"], MCU_STATES, "STATE")
    if command == "START":
        _check_hex16(fields["BOOT_ID"], "BOOT_ID")
        _check_hex32(fields["ARM_TOKEN"], "ARM_TOKEN")
        _check_hex16(fields["SESSION"], "SESSION")
        _check_decimal(fields["LIMIT"], "LIMIT")
        _check_uint(fields["OUT_START"], "OUT_START")
        _check_uint(fields["OUT_MAX"], "OUT_MAX")
        _check_uint(fields["STEP_MAX"], "STEP_MAX")
        _check_uint(fields["SETTLE_MS"], "SETTLE_MS")
        _check_uint(fields["SAMPLE_WAIT_MS"], "SAMPLE_WAIT_MS")
    return OkInfo(command=command, fields=fields, raw=frame.raw)


@dataclass(frozen=True)
class DataSample:
    session: str
    seq: int
    out: int
    voltage_v: Decimal
    current_ua: Decimal
    v_status: str
    i_status: str
    sample_id: int
    i_bound_ua: Decimal | None
    stop: str | None
    output_command_disabled: bool | None
    hv_disable_feedback: bool | None
    raw: str


DATA_REQUIRED = ("SESSION", "SEQ", "OUT", "V", "I", "V_STATUS", "I_STATUS", "SAMPLE_ID")
DATA_ALLOWED = set(DATA_REQUIRED) | {"I_BOUND_UA", "STOP", "OUTPUT_COMMAND_DISABLED", "HV_DISABLE_FEEDBACK"}


def parse_data(line: str) -> DataSample:
    frame = parse_frame(line)
    if frame.command != "DATA":
        raise ProtocolError("expected DATA frame")
    fields = frame.fields
    _require(fields, DATA_REQUIRED, "DATA")
    _reject_unknown(fields, DATA_ALLOWED, "DATA")
    session = _check_hex16(fields["SESSION"], "SESSION")
    seq = _check_u32(fields["SEQ"], "SEQ")
    out = _check_uint(fields["OUT"], "OUT")
    voltage_v = _check_decimal(fields["V"], "V")
    current_ua = _check_decimal(fields["I"], "I")
    if voltage_v < 0 or current_ua < 0:
        raise ProtocolError("V and I must be non-negative")
    v_status = _check_enum(fields["V_STATUS"], V_STATUS_VALUES, "V_STATUS")
    i_status = _check_enum(fields["I_STATUS"], I_STATUS_VALUES, "I_STATUS")
    sample_id = _check_u32(fields["SAMPLE_ID"], "SAMPLE_ID")
    i_bound_ua: Decimal | None = None
    if i_status == "BELOW_RANGE" and "I_BOUND_UA" not in fields:
        raise ProtocolError("BELOW_RANGE requires I_BOUND_UA")
    if "I_BOUND_UA" in fields:
        if i_status != "BELOW_RANGE":
            raise ProtocolError("I_BOUND_UA requires I_STATUS=BELOW_RANGE")
        i_bound_ua = _check_decimal(fields["I_BOUND_UA"], "I_BOUND_UA")
        if i_bound_ua < 0:
            raise ProtocolError("I_BOUND_UA must be non-negative")
    stop: str | None = None
    output_command_disabled: bool | None = None
    hv_disable_feedback: bool | None = None
    if "STOP" in fields:
        if fields["STOP"] != "TARGET_REACHED":
            raise ProtocolError("DATA STOP must be TARGET_REACHED")
        stop = "TARGET_REACHED"
        if "OUTPUT_COMMAND_DISABLED" not in fields or "HV_DISABLE_FEEDBACK" not in fields:
            raise ProtocolError("TARGET_REACHED requires both disable fields")
        output_command_disabled = _check_bool01(fields["OUTPUT_COMMAND_DISABLED"], "OUTPUT_COMMAND_DISABLED")
        hv_disable_feedback = _check_bool01(fields["HV_DISABLE_FEEDBACK"], "HV_DISABLE_FEEDBACK")
        if not (output_command_disabled and hv_disable_feedback):
            raise ProtocolError("TARGET_REACHED requires OUTPUT_COMMAND_DISABLED=1 and HV_DISABLE_FEEDBACK=1")
        if i_status != "OK":
            raise ProtocolError("TARGET_REACHED requires I_STATUS=OK")
    else:
        if "OUTPUT_COMMAND_DISABLED" in fields or "HV_DISABLE_FEEDBACK" in fields:
            raise ProtocolError("disable fields without STOP")
    return DataSample(
        session=session, seq=seq, out=out, voltage_v=voltage_v, current_ua=current_ua,
        v_status=v_status, i_status=i_status, sample_id=sample_id, i_bound_ua=i_bound_ua,
        stop=stop, output_command_disabled=output_command_disabled,
        hv_disable_feedback=hv_disable_feedback, raw=frame.raw,
    )


@dataclass(frozen=True)
class StatusInfo:
    boot_id: str
    query_id: str
    status_id: int
    state: str
    output_command_disabled: bool
    hv_disable_feedback: bool
    residual_v: Decimal
    residual_status: str
    residual_safe: bool
    session: str | None
    arm_token: str | None
    raw: str


STATUS_REQUIRED = (
    "BOOT_ID", "QUERY_ID", "STATUS_ID", "STATE", "OUTPUT_COMMAND_DISABLED",
    "HV_DISABLE_FEEDBACK", "RESIDUAL_V", "RESIDUAL_STATUS", "RESIDUAL_SAFE",
)
STATUS_ALLOWED = set(STATUS_REQUIRED) | {"SESSION", "ARM_TOKEN"}


def parse_status(line: str) -> StatusInfo:
    frame = parse_frame(line)
    if frame.command != "STATUS":
        raise ProtocolError("expected STATUS frame")
    fields = frame.fields
    _require(fields, STATUS_REQUIRED, "STATUS")
    _reject_unknown(fields, STATUS_ALLOWED, "STATUS")
    boot_id = _check_hex16(fields["BOOT_ID"], "BOOT_ID")
    query_id = _check_hex16(fields["QUERY_ID"], "QUERY_ID")
    status_id = _check_u32(fields["STATUS_ID"], "STATUS_ID")
    state = _check_enum(fields["STATE"], MCU_STATES, "STATE")
    output_command_disabled = _check_bool01(fields["OUTPUT_COMMAND_DISABLED"], "OUTPUT_COMMAND_DISABLED")
    hv_disable_feedback = _check_bool01(fields["HV_DISABLE_FEEDBACK"], "HV_DISABLE_FEEDBACK")
    residual_v = _check_decimal(fields["RESIDUAL_V"], "RESIDUAL_V")
    residual_status = _check_enum(fields["RESIDUAL_STATUS"], RESIDUAL_STATUS_VALUES, "RESIDUAL_STATUS")
    residual_safe = _check_bool01(fields["RESIDUAL_SAFE"], "RESIDUAL_SAFE")
    session = _check_hex16(fields["SESSION"], "SESSION") if "SESSION" in fields else None
    arm_token = _check_hex32(fields["ARM_TOKEN"], "ARM_TOKEN") if "ARM_TOKEN" in fields else None
    safe = state == "IDLE_SAFE" and output_command_disabled and hv_disable_feedback \
        and residual_status == "OK" and residual_safe
    if arm_token is not None and not safe:
        raise ProtocolError("ARM_TOKEN only allowed when all safety conditions hold")
    if residual_safe and not safe:
        raise ProtocolError("RESIDUAL_SAFE=1 requires state/disable/residual conditions")
    return StatusInfo(
        boot_id=boot_id, query_id=query_id, status_id=status_id, state=state,
        output_command_disabled=output_command_disabled,
        hv_disable_feedback=hv_disable_feedback, residual_v=residual_v,
        residual_status=residual_status, residual_safe=residual_safe,
        session=session, arm_token=arm_token, raw=frame.raw,
    )


@dataclass(frozen=True)
class EventInfo:
    boot_id: str
    code: str
    state: str
    output_command_disabled: bool
    hv_disable_feedback: bool
    session: str | None
    residual_v: Decimal | None
    residual_status: str | None
    residual_safe: bool | None
    raw: str


EVENT_REQUIRED = ("BOOT_ID", "CODE", "STATE", "OUTPUT_COMMAND_DISABLED", "HV_DISABLE_FEEDBACK")
EVENT_ALLOWED = set(EVENT_REQUIRED) | {"SESSION", "RESIDUAL_V", "RESIDUAL_STATUS", "RESIDUAL_SAFE"}
RESIDUAL_FIELDS = ("RESIDUAL_V", "RESIDUAL_STATUS", "RESIDUAL_SAFE")


def parse_event(line: str) -> EventInfo:
    frame = parse_frame(line)
    if frame.command != "EVENT":
        raise ProtocolError("expected EVENT frame")
    fields = frame.fields
    _require(fields, EVENT_REQUIRED, "EVENT")
    _reject_unknown(fields, EVENT_ALLOWED, "EVENT")
    boot_id = _check_hex16(fields["BOOT_ID"], "BOOT_ID")
    code = fields["CODE"]
    if not MSG_RE.fullmatch(code):
        raise ProtocolError(f"invalid EVENT CODE: {code!r}")
    state = _check_enum(fields["STATE"], MCU_STATES, "STATE")
    output_command_disabled = _check_bool01(fields["OUTPUT_COMMAND_DISABLED"], "OUTPUT_COMMAND_DISABLED")
    hv_disable_feedback = _check_bool01(fields["HV_DISABLE_FEEDBACK"], "HV_DISABLE_FEEDBACK")
    session = _check_hex16(fields["SESSION"], "SESSION") if "SESSION" in fields else None
    present = [key for key in RESIDUAL_FIELDS if key in fields]
    if present and len(present) != len(RESIDUAL_FIELDS):
        raise ProtocolError("residual fields must appear as a group")
    residual_v: Decimal | None = None
    residual_status: str | None = None
    residual_safe: bool | None = None
    if len(present) == len(RESIDUAL_FIELDS):
        residual_v = _check_decimal(fields["RESIDUAL_V"], "RESIDUAL_V")
        residual_status = _check_enum(fields["RESIDUAL_STATUS"], RESIDUAL_STATUS_VALUES, "RESIDUAL_STATUS")
        residual_safe = _check_bool01(fields["RESIDUAL_SAFE"], "RESIDUAL_SAFE")
    return EventInfo(
        boot_id=boot_id, code=code, state=state,
        output_command_disabled=output_command_disabled,
        hv_disable_feedback=hv_disable_feedback, session=session,
        residual_v=residual_v, residual_status=residual_status,
        residual_safe=residual_safe, raw=frame.raw,
    )


@dataclass(frozen=True)
class ErrInfo:
    code: str
    boot_id: str | None
    session: str | None
    msg: str | None
    raw: str


def parse_err(line: str) -> ErrInfo:
    frame = parse_frame(line)
    if frame.command != "ERR":
        raise ProtocolError("expected ERR frame")
    fields = frame.fields
    _require(fields, ("CODE",), "ERR")
    _reject_unknown(fields, {"CODE", "BOOT_ID", "SESSION", "MSG"}, "ERR")
    code = fields["CODE"]
    if code not in ERR_CODES:
        raise ProtocolError(f"unknown ERR code: {code}")
    boot_id = _check_hex16(fields["BOOT_ID"], "BOOT_ID") if "BOOT_ID" in fields else None
    session = _check_hex16(fields["SESSION"], "SESSION") if "SESSION" in fields else None
    msg = _check_msg(fields["MSG"]) if "MSG" in fields else None
    return ErrInfo(code=code, boot_id=boot_id, session=session, msg=msg, raw=frame.raw)
