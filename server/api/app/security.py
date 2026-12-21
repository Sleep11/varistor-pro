"""密码哈希、Redis Bearer Token 鉴权、桌面端 API Key 识别与审计记录。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any
from urllib.parse import unquote

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import AuditLog, Engineer
from .redis_client import get_session_token

PBKDF2_ITERATIONS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_s, salt, digest_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iters = int(iter_s)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iters)
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def issue_token() -> str:
    return secrets.token_urlsafe(36)


def resolve_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip[:64]
    return (request.client.host if request.client else "")[:64]


def write_audit(
    db: Session,
    *,
    actor: Engineer | None,
    action: str,
    resource_type: str,
    resource_id: str = "",
    client_ip: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_engineer_id=actor.id if actor else None,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id or "")[:64],
            client_ip=client_ip[:64],
            detail_json=detail,
        )
    )


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def get_current_user_optional(
    authorization: str | None = Header(default=None),
    x_desktop_api_key: str | None = Header(default=None, alias="X-Desktop-Api-Key"),
    x_engineer_name: str | None = Header(default=None, alias="X-Engineer-Name"),
    db: Session = Depends(get_db),
) -> Engineer | None:
    """支持网页端 Bearer Token 或桌面端预共享 X-Desktop-Api-Key 身份认证。"""
    token = _extract_bearer(authorization)
    if token:
        sess = get_session_token(token)
        if not sess:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期，请重新登录")
        eng = db.get(Engineer, int(sess["id"]))
        if eng is None or not eng.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不存在或已停用")
        return eng

    if x_desktop_api_key and settings.desktop_api_key and hmac.compare_digest(
        x_desktop_api_key.strip(), settings.desktop_api_key
    ):
        target_name = unquote((x_engineer_name or "").strip()).strip()
        if target_name and target_name != "我自己":
            eng = db.scalar(
                select(Engineer).where(
                    (Engineer.display_name == target_name) | (Engineer.username == target_name),
                    Engineer.is_active == 1,
                )
            )
            if eng:
                return eng
        # 默认映射到第一位启用工程师（如张工）或管理员
        eng = db.scalar(
            select(Engineer).where(Engineer.role == "ENGINEER", Engineer.is_active == 1).order_by(Engineer.id.asc())
        ) or db.scalar(select(Engineer).where(Engineer.is_active == 1).order_by(Engineer.id.asc()))
        return eng

    return None


def require_auth(user: Engineer | None = Depends(get_current_user_optional)) -> Engineer:
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录或提供有效的客户端密钥")
    return user


def require_admin(user: Engineer = Depends(require_auth)) -> Engineer:
    if user.role != "ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return user
