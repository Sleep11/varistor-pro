"""Redis 7 连接池、会话令牌缓存、业务统计缓存与幂等防重锁。"""

from __future__ import annotations

import json
from typing import Any

import redis

from .config import settings

redis_pool = redis.ConnectionPool(
    host=settings.redis_host,
    port=settings.redis_port,
    db=settings.redis_db,
    password=settings.redis_password or None,
    decode_responses=True,
    max_connections=50,
    socket_connect_timeout=3,
    socket_timeout=3,
)

redis_client = redis.Redis(connection_pool=redis_pool)

KEY_SESSION_PREFIX = "hv:session:"
KEY_DASHBOARD_CACHE = "hv:cache:dashboard"
KEY_ENGINEERS_CACHE = "hv:cache:engineers"
KEY_IDEMPOTENCY_PREFIX = "hv:idem:"
KEY_RATELIMIT_PREFIX = "hv:rl:"
KEY_SSO_TICKET_PREFIX = "hv:sso:"


def check_redis_health() -> tuple[bool, dict[str, Any]]:
    try:
        pong = redis_client.ping()
        info = redis_client.info("memory")
        return bool(pong), {
            "status": "ok" if pong else "fail",
            "used_memory_human": info.get("used_memory_human", "-"),
        }
    except Exception as exc:
        return False, {"status": "error", "error": str(exc)}


def cache_get_json(key: str) -> Any | None:
    try:
        raw = redis_client.get(key)
        return json.loads(raw) if raw else None
    except Exception:
        return None


def cache_set_json(key: str, payload: Any, ttl_seconds: int = 60) -> None:
    try:
        redis_client.setex(key, ttl_seconds, json.dumps(payload, ensure_ascii=False, default=str))
    except Exception:
        pass


def invalidate_caches(*keys: str) -> None:
    if not keys:
        return
    try:
        redis_client.delete(*keys)
    except Exception:
        pass


def acquire_idempotency_lock(scope: str, uid: str, ttl_seconds: int = 15) -> bool:
    """短时分布式幂等锁，防止桌面端并发重传同一 record_uid / share_uid。"""
    try:
        return bool(redis_client.set(f"{KEY_IDEMPOTENCY_PREFIX}{scope}:{uid}", "1", nx=True, ex=ttl_seconds))
    except Exception:
        return True


def release_idempotency_lock(scope: str, uid: str) -> None:
    try:
        redis_client.delete(f"{KEY_IDEMPOTENCY_PREFIX}{scope}:{uid}")
    except Exception:
        pass


def store_session_token(token: str, user_payload: dict[str, Any], ttl_seconds: int | None = None) -> None:
    ttl = ttl_seconds or settings.token_ttl_seconds
    redis_client.setex(f"{KEY_SESSION_PREFIX}{token}", ttl, json.dumps(user_payload, ensure_ascii=False))


def get_session_token(token: str) -> dict[str, Any] | None:
    raw = redis_client.get(f"{KEY_SESSION_PREFIX}{token}")
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def delete_session_token(token: str) -> None:
    try:
        redis_client.delete(f"{KEY_SESSION_PREFIX}{token}")
    except Exception:
        pass


def check_login_rate_limit(client_ip: str, username: str, *, max_attempts: int = 10) -> tuple[bool, int]:
    """检查登录失败次数是否触发限流。返回 (是否允许登录, 剩余锁定秒数)。"""
    key = f"{KEY_RATELIMIT_PREFIX}login:{client_ip}:{username.lower()}"
    try:
        cnt = int(redis_client.get(key) or 0)
        if cnt >= max_attempts:
            ttl = int(redis_client.ttl(key) or 300)
            return False, max(1, ttl)
        return True, 0
    except Exception:
        return True, 0


def record_login_failure(client_ip: str, username: str, *, window_seconds: int = 300) -> int:
    key = f"{KEY_RATELIMIT_PREFIX}login:{client_ip}:{username.lower()}"
    try:
        pipe = redis_client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_seconds)
        res = pipe.execute()
        return int(res[0])
    except Exception:
        return 0


def clear_login_failures(client_ip: str, username: str) -> None:
    key = f"{KEY_RATELIMIT_PREFIX}login:{client_ip}:{username.lower()}"
    try:
        redis_client.delete(key)
    except Exception:
        pass


def store_sso_ticket(ticket: str, user_payload: dict[str, Any], ttl_seconds: int = 30) -> None:
    """存储 30 秒一次性免登交换票据（用于桌面端「我的数据」免密打开独立网页会话）。"""
    redis_client.setex(
        f"{KEY_SSO_TICKET_PREFIX}{ticket}",
        ttl_seconds,
        json.dumps(user_payload, ensure_ascii=False),
    )


def consume_sso_ticket(ticket: str) -> dict[str, Any] | None:
    """原子读取并立刻销毁一次性票据，保证单次有效、无法重放。"""
    key = f"{KEY_SSO_TICKET_PREFIX}{ticket}"
    try:
        raw = redis_client.getdel(key)
    except Exception:
        raw = redis_client.get(key)
        if raw:
            try:
                redis_client.delete(key)
            except Exception:
                pass
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None
