"""一键导出诊断包(版本/配置/最近日志,不含敏感令牌与密钥)。"""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import AppPaths, ensure_runtime_dirs, resolve_paths
from .sensitivity import redact_sensitive_text, sanitize_app_config_json_text
from .version import version_dict


def export_diagnostics_bundle(
    dest_path: str | Path,
    *,
    paths: AppPaths | None = None,
    extra: dict[str, Any] | None = None,
    recent_log_text: str = "",
    recent_comm_text: str = "",
    last_error: str = "",
) -> Path:
    p = ensure_runtime_dirs(paths or resolve_paths())
    out = Path(dest_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    meta = {
        "exported_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": version_dict(),
        "portable": p.portable,
        "paths": {
            "app_root": str(p.app_root),
            "config_dir": str(p.config_dir),
            "logs_dir": str(p.logs_dir),
            "results_dir": str(p.results_dir),
        },
        "last_error": redact_sensitive_text(last_error or ""),
        "extra": extra or {},
    }

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("version.json", json.dumps(meta["version"], ensure_ascii=False, indent=2) + "\n")
        zf.writestr("diagnostics_meta.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
        if p.app_config_path.is_file():
            raw_cfg = p.app_config_path.read_text(encoding="utf-8")
            zf.writestr("config/app.sanitized.json", sanitize_app_config_json_text(raw_cfg))
        if recent_log_text:
            zf.writestr("logs/ui_recent.log", redact_sensitive_text(recent_log_text))
        if recent_comm_text:
            # 截断通信日志,避免过大；写入前脱敏 ARM_TOKEN 等
            zf.writestr(
                "logs/comm_recent.log",
                redact_sensitive_text(recent_comm_text[-200_000:]),
            )
        for sub in ("app", "serial", "fault", "audit"):
            log_dir = p.logs_dir / sub
            if not log_dir.is_dir():
                continue
            files = sorted(log_dir.glob("*.log"), key=lambda x: x.stat().st_mtime, reverse=True)
            for f in files[:3]:
                try:
                    text = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                zf.writestr(f"logs/{sub}/{f.name}", redact_sensitive_text(text))

    return out
