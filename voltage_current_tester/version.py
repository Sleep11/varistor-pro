"""软件版本与构建信息(V3.1)。"""

from __future__ import annotations

import sys

APP_NAME = "VaristorPro · 氧化锌压敏电阻 U1mA 智能测试系统"
APP_NAME_SHORT = "VaristorPro"
SOFTWARE_VERSION = "3.1.0"
BUILD_DATE = "2026-11-24"
PROTOCOL_DISPLAY = "0.3"


def about_text(*, python_version: str | None = None) -> str:
    py = python_version or f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    return (
        f"{APP_NAME}\n\n"
        f"软件版本：{SOFTWARE_VERSION}\n"
        f"构建日期：{BUILD_DATE}\n"
        f"协议版本：{PROTOCOL_DISPLAY}\n"
        f"Python：{py}\n"
    )


def version_dict() -> dict[str, str]:
    return {
        "app_name": APP_NAME,
        "software_version": SOFTWARE_VERSION,
        "build_date": BUILD_DATE,
        "protocol_version": PROTOCOL_DISPLAY,
        "python_version": (
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        ),
    }
