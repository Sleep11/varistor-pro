"""敏感字段脱敏：协议帧、通信日志、诊断配置与磁盘日志。"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any, Mapping

_SENSITIVE_ASSIGN = re.compile(
    r"(?i)\b(?P<key>ARM_TOKEN|auth_token|api_key|password)\s*=\s*(?P<val>[^\s,;\"']+)"
)
_SENSITIVE_JSONISH = re.compile(
    r'(?i)("(?P<key>auth_token|api_key|password|ARM_TOKEN)"\s*:\s*")(?P<val>[^"]*)(")'
)
_BEARER_INLINE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")


def redact_sensitive_text(text: str, *, placeholder: str = "***") -> str:
    """掩码文本中的 ARM_TOKEN / auth_token / api_key / Bearer / password。"""
    if not text:
        return text

    def _assign(match: re.Match[str]) -> str:
        return f"{match.group('key')}={placeholder}"

    def _jsonish(match: re.Match[str]) -> str:
        return f'{match.group(1)}{placeholder}{match.group(4)}'

    out = _SENSITIVE_ASSIGN.sub(_assign, text)
    out = _SENSITIVE_JSONISH.sub(_jsonish, out)
    out = _BEARER_INLINE.sub(f"Bearer {placeholder}", out)
    return out


def redact_sensitive_frame(line: str) -> str:
    """协议 0.3 / 通信调试行脱敏（保留命令与非敏感字段）。"""
    return redact_sensitive_text(line)


def sanitize_app_config(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """导出诊断包用的配置副本：剥离 server.auth_token / api_key。"""
    cfg = deepcopy(dict(data or {}))
    server = cfg.get("server")
    if isinstance(server, dict):
        for key in ("auth_token", "api_key", "password"):
            if key in server and server[key]:
                server[key] = "***"
    for key in ("auth_token", "api_key", "password"):
        if key in cfg and cfg[key]:
            cfg[key] = "***"
    return cfg


def sanitize_app_config_json_text(raw: str) -> str:
    """将 app.json 文本脱敏后写回 JSON。"""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return redact_sensitive_text(raw)
    if not isinstance(data, dict):
        return redact_sensitive_text(raw)
    return json.dumps(sanitize_app_config(data), ensure_ascii=False, indent=2) + "\n"
