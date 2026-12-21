"""应用设置读写:首次启动写默认,已存在则读取不覆盖。"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .paths import AppPaths, ensure_runtime_dirs, resolve_paths


DEFAULT_SETTINGS: dict[str, Any] = {
    "schema_version": 1,
    "mode": "真实串口",
    "port": "",
    "baud": "115200",
    "param_mode": "标准测试",
    "limit": "1000",
    "out_start": "0",
    "out_max": "10000",
    "step": "5",
    "axis_mode": "电流-电压",
    "sim_speed": False,
    "engineer_mode": True,
    "product_id": "",
    "batch_id": "",
    "sound": {
        "enabled": True,
        "connect": True,
        "start": True,
        "target": True,
        "hv_off": True,
        "safe": True,
        "warning": True,
        "fault": True,
        "fault_independent": True,
    },
    "ui": {
        "log_max_lines": 2000,
        "comm_max_lines": 1000,
        "digit_refresh_ms": 40,
        "chart_refresh_ms": 60,
        "window_geometry": "1280x800",
        "log_height": 220,
        "theme": "light",
    },
    "server": {
        "enabled": False,
        "base_url": "",
        "engineer_name": "",
        "api_key": "",
        "username": "",
        "display_name": "",
        "role": "",
        "auth_token": "",
        "remember_login": True,
        "auto_upload_simulator": True,
        "hide_simulator_in_share": False,
        "last_share_recipients": [],
        "device_code": "DEV-01",
    },
}


@dataclass
class SoundSettings:
    enabled: bool = True
    connect: bool = True
    start: bool = True
    target: bool = True
    hv_off: bool = True
    safe: bool = True
    warning: bool = True
    fault: bool = True
    fault_independent: bool = True


@dataclass
class UiSettings:
    log_max_lines: int = 2000
    comm_max_lines: int = 1000
    digit_refresh_ms: int = 40
    chart_refresh_ms: int = 60
    window_geometry: str = "1280x800"
    log_height: int = 220
    theme: str = "light"


@dataclass
class ServerSettings:
    enabled: bool = False
    base_url: str = ""
    engineer_name: str = ""
    api_key: str = ""
    username: str = ""
    display_name: str = ""
    role: str = ""
    auth_token: str = ""
    remember_login: bool = True
    auto_upload_simulator: bool = True
    hide_simulator_in_share: bool = False
    last_share_recipients: list[str] = field(default_factory=list)
    device_code: str = "DEV-01"


@dataclass
class AppSettings:
    schema_version: int = 1
    mode: str = "真实串口"
    port: str = ""
    baud: str = "115200"
    param_mode: str = "标准测试"
    limit: str = "1000"
    out_start: str = "0"
    out_max: str = "10000"
    step: str = "5"
    axis_mode: str = "电流-电压"
    sim_speed: bool = False
    engineer_mode: bool = True
    product_id: str = ""
    batch_id: str = ""
    sound: SoundSettings = field(default_factory=SoundSettings)
    ui: UiSettings = field(default_factory=UiSettings)
    server: ServerSettings = field(default_factory=ServerSettings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        merged = deepcopy(DEFAULT_SETTINGS)
        _deep_update(merged, data or {})
        sound = SoundSettings(**{
            k: merged["sound"].get(k, getattr(SoundSettings(), k))
            for k in SoundSettings().__dict__
        })
        defaults = UiSettings()
        ui_data = merged.get("ui") if isinstance(merged.get("ui"), dict) else {}
        ui = UiSettings(
            log_max_lines=_bounded_int(ui_data.get("log_max_lines"), defaults.log_max_lines, 200, 100000),
            comm_max_lines=_bounded_int(ui_data.get("comm_max_lines"), defaults.comm_max_lines, 100, 100000),
            digit_refresh_ms=_bounded_int(ui_data.get("digit_refresh_ms"), defaults.digit_refresh_ms, 20, 1000),
            chart_refresh_ms=_bounded_int(ui_data.get("chart_refresh_ms"), defaults.chart_refresh_ms, 40, 5000),
            window_geometry=_safe_geometry(ui_data.get("window_geometry"), defaults.window_geometry),
            log_height=_bounded_int(ui_data.get("log_height"), defaults.log_height, 80, 2000),
            theme=_safe_theme(ui_data.get("theme"), defaults.theme),
        )
        srv_defaults = ServerSettings()
        srv_data = merged.get("server") if isinstance(merged.get("server"), dict) else {}
        server = ServerSettings(
            enabled=bool(srv_data.get("enabled", srv_defaults.enabled)),
            base_url=str(srv_data.get("base_url", srv_defaults.base_url)).strip().rstrip("/"),
            engineer_name=str(srv_data.get("engineer_name", srv_defaults.engineer_name)).strip(),
            api_key=str(srv_data.get("api_key", srv_defaults.api_key)).strip(),
            username=str(srv_data.get("username", srv_defaults.username)).strip(),
            display_name=str(srv_data.get("display_name", srv_defaults.display_name)).strip(),
            role=str(srv_data.get("role", srv_defaults.role)).strip(),
            auth_token=str(srv_data.get("auth_token", srv_defaults.auth_token)).strip(),
            remember_login=bool(srv_data.get("remember_login", srv_defaults.remember_login)),
            auto_upload_simulator=bool(srv_data.get("auto_upload_simulator", srv_defaults.auto_upload_simulator)),
            hide_simulator_in_share=bool(srv_data.get("hide_simulator_in_share", srv_defaults.hide_simulator_in_share)),
            last_share_recipients=[
                str(x).strip()
                for x in (srv_data.get("last_share_recipients") or [])
                if str(x).strip()
            ][:20],
            device_code=str(srv_data.get("device_code", srv_defaults.device_code)).strip(),
        )
        return cls(
            schema_version=int(merged.get("schema_version", 1)),
            mode=str(merged.get("mode", "真实串口")),
            port=str(merged.get("port", "")),
            baud=str(merged.get("baud", "115200")),
            param_mode=str(merged.get("param_mode", "标准测试")),
            limit=str(merged.get("limit", "1000")),
            out_start=str(merged.get("out_start", "0")),
            out_max=str(merged.get("out_max", "10000")),
            step=str(merged.get("step", "5")),
            axis_mode=str(merged.get("axis_mode", "电流-电压")),
            sim_speed=bool(merged.get("sim_speed", False)),
            engineer_mode=bool(merged.get("engineer_mode", True)),
            product_id=str(merged.get("product_id", "")),
            batch_id=str(merged.get("batch_id", "")),
            sound=sound,
            ui=ui,
            server=server,
        )


def _deep_update(base: dict[str, Any], overlay: dict[str, Any]) -> None:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if minimum <= parsed <= maximum else default


def _safe_theme(value: Any, default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in ("light", "dark") else default


def _safe_geometry(value: Any, default: str) -> str:
    text = str(value or "")
    size = text.split("+", 1)[0]
    try:
        width, height = (int(part) for part in size.lower().split("x", 1))
    except (ValueError, TypeError):
        return default
    return text if 1024 <= width <= 10000 and 720 <= height <= 10000 else default


def load_settings(paths: AppPaths | None = None) -> AppSettings:
    p = ensure_runtime_dirs(paths or resolve_paths())
    path = p.app_config_path
    if not path.is_file():
        settings = AppSettings.from_dict(DEFAULT_SETTINGS)
        save_settings(settings, p)
        return settings
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("config root must be object")
        return AppSettings.from_dict(data)
    except Exception:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        quarantine = path.with_name(f"{path.name}.corrupt-{stamp}")
        try:
            path.replace(quarantine)
        except OSError:
            pass
        defaults = AppSettings.from_dict(DEFAULT_SETTINGS)
        try:
            save_settings(defaults, p)
        except OSError:
            pass
        return defaults


def save_settings(settings: AppSettings, paths: AppPaths | None = None) -> Path:
    p = ensure_runtime_dirs(paths or resolve_paths())
    path = p.app_config_path
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)
    return path
