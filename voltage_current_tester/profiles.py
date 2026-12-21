"""Hardware Profile(协议 0.3):模拟器固定向量与校验(升级方案 §8.2)。

阶段 C 先提供模拟器 Profile 数据与轻量校验;真实硬件 Profile(JSON 文件、
SHA-256 快照、授权门禁)在阶段 D/E 按升级方案 §8.3 Schema v1 落地。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .coordinator import CoordinatorConfig

# 协议固定向量中的模拟下行 Profile(升级方案 §8.2):
# 精确 UTF-8 字节 {"profile_id":"SIM-DOWNSTREAM-V1"} 的 SHA-256。
DOWNSTREAM_PROFILE_ID = "SIM-DOWNSTREAM-V1"
DOWNSTREAM_PROFILE_SHA256 = "A1D6F1EE95A8C7961851F7D5B4ACF06315ED7E34C6F09FF5F509D11E233E2618"

SIMULATOR_DEVICE = "SIMULATOR"
SIMULATOR_FIRMWARE = "1.0.0"
SIMULATOR_BOOT_ID = "0000000000000001"
SIMULATOR_SERIAL = "SIM-001"
SIMULATOR_CALIBRATION_ID = "SIMULATION"


@dataclass(frozen=True)
class SimulatorProfile:
    """模拟器 Profile:HELLO 交叉字段的预期值与默认测试参数。"""

    profile_id: str = "simulator-v1"
    schema_version: int = 1
    simulation_only: bool = True
    protocol_version: str = "0.3"
    downstream_profile_id: str = DOWNSTREAM_PROFILE_ID
    downstream_profile_sha256: str = DOWNSTREAM_PROFILE_SHA256
    default_config: CoordinatorConfig = CoordinatorConfig(
        limit=Decimal("1000"),
        out_start=0,
        out_max=10000,
        step=5,
        step_max=5,
        settle_ms=20,
        sample_wait_ms=5,
        hello_timeout_ms=2000,
        start_timeout_ms=2000,
        response_timeout_ms=2000,
        stop_ack_timeout_ms=2000,
        stop_max_attempts=3,
    )


DEFAULT_SIMULATOR_PROFILE = SimulatorProfile()


def validate_simulator_hello_matching(
    actual_downstream_id: str,
    actual_downstream_sha256: str,
    actual_protocol: str,
) -> list[str]:
    """校验 HELLO 返回值与模拟器 Profile 的预期是否一致(§7.3)。

    返回不一致项列表;为空表示全部匹配。
    """
    mismatches: list[str] = []
    if actual_downstream_id != DOWNSTREAM_PROFILE_ID:
        mismatches.append(f"downstream_profile_id: {actual_downstream_id!r}")
    if actual_downstream_sha256 != DOWNSTREAM_PROFILE_SHA256:
        mismatches.append(f"downstream_profile_sha256: {actual_downstream_sha256!r}")
    if actual_protocol != "0.3":
        mismatches.append(f"protocol: {actual_protocol!r}")
    return mismatches
