"""HV-VI-Tector 协作总后台 FastAPI 主应用与全部 REST API v1 路由。"""

from __future__ import annotations

import math
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from sqlalchemy import and_, case, desc, func, or_, select, text
from sqlalchemy.orm import Session, joinedload, selectinload

from .config import settings
from .database import Base, SessionLocal, check_db_health, engine, get_db
from .models import (
    AppRelease,
    AuditLog,
    Engineer,
    FeedbackItem,
    ProductSpec,
    RecordNoteHistory,
    RecordShare,
    TestDevice,
    TestRecord,
    TestRecordCurve,
)
from .redis_client import (
    KEY_DASHBOARD_CACHE,
    KEY_ENGINEERS_CACHE,
    acquire_idempotency_lock,
    cache_get_json,
    cache_set_json,
    check_login_rate_limit,
    check_redis_health,
    clear_login_failures,
    consume_sso_ticket,
    delete_session_token,
    invalidate_caches,
    record_login_failure,
    release_idempotency_lock,
    store_session_token,
    store_sso_ticket,
)
from .schemas import (
    BatchShareCreateRequest,
    ChangePasswordRequest,
    DeviceCreateRequest,
    DeviceUpdateRequest,
    EngineerCreateRequest,
    EngineerUpdateRequest,
    FeedbackCreateRequest,
    FeedbackUpdateRequest,
    LoginRequest,
    ProductSpecCreateRequest,
    ProductSpecUpdateRequest,
    RecordNoteUpdateRequest,
    ReleaseCreateRequest,
    ShareCreateRequest,
    ShareStatusUpdateRequest,
    SsoExchangeRequest,
    TestRecordUpsertRequest,
)
from .security import (
    _extract_bearer,
    get_current_user_optional,
    hash_password,
    issue_token,
    require_admin,
    require_auth,
    resolve_client_ip,
    verify_password,
    write_audit,
)
from .services.alpha_calc import resolve_u01ma_and_alpha
from .services.export_service import build_record_excel_bytes, build_records_csv_bytes
from .services.time_sync import server_clock


def _now_local() -> datetime:
    return server_clock.now_local()


def _fmt_dt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def _dec_to_float(val: Decimal | None) -> float | None:
    return None if val is None else float(val)


def _parse_tested_at(raw: str | None) -> datetime:
    if not raw:
        return _now_local()
    text = str(raw).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return _now_local()


def _parse_semver(ver: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in str(ver or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    return tuple(nums or [0])


def _parse_date_opt(raw: str | None) -> date | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _ensure_schema_migrations() -> None:
    """幂等增量迁移：安全补齐 test_devices 表及 test_records 的 u01ma_v / alpha_val / device_id 列与索引外键。"""
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        cols = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'test_records'"
                )
            ).all()
        }
        if "u01ma_v" not in cols:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD COLUMN u01ma_v DECIMAL(12, 4) NULL DEFAULT NULL "
                    "COMMENT '0.1mA(100uA)插值电压(V)' AFTER u1ma_v"
                )
            )
        if "alpha_val" not in cols:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD COLUMN alpha_val DECIMAL(10, 4) NULL DEFAULT NULL "
                    "COMMENT '非线性系数 alpha = 1 / log10(U1mA / U0.1mA)' AFTER u01ma_v"
                )
            )
        if "device_id" not in cols:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD COLUMN device_id BIGINT UNSIGNED NULL DEFAULT NULL "
                    "COMMENT '测试机台设备ID' AFTER i75_ua"
                )
            )

        idxs = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'test_records'"
                )
            ).all()
        }
        if "idx_records_device_date" not in idxs:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD INDEX idx_records_device_date (device_id, tested_date, is_deleted)"
                )
            )
        if "idx_records_batch_date" not in idxs:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD INDEX idx_records_batch_date (batch_id, tested_date, is_deleted)"
                )
            )
        if "idx_records_mode_state_time" not in idxs:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD INDEX idx_records_mode_state_time (is_deleted, run_mode, result_state, tested_at)"
                )
            )

        dev_idxs = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'test_devices'"
                )
            ).all()
        }
        if "idx_devices_status_calib" not in dev_idxs:
            conn.execute(
                text(
                    "ALTER TABLE test_devices "
                    "ADD INDEX idx_devices_status_calib (status, next_calib_date)"
                )
            )
        conn.execute(
            text(
                "ALTER TABLE test_devices "
                "MODIFY COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, "
                "COMMENT='测试机台设备台账与校准周期表'"
            )
        )

        spec_cols = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'product_specs'"
                )
            ).all()
        }
        if "alpha_min" not in spec_cols:
            conn.execute(
                text(
                    "ALTER TABLE product_specs "
                    "ADD COLUMN alpha_min DECIMAL(8, 4) NULL DEFAULT NULL "
                    "COMMENT '非线性系数 alpha 合格下限' AFTER i75_max_ua"
                )
            )
        spec_idxs = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'product_specs'"
                )
            ).all()
        }
        if "idx_specs_active_prefix" not in spec_idxs:
            conn.execute(
                text(
                    "ALTER TABLE product_specs "
                    "ADD INDEX idx_specs_active_prefix (is_active, product_prefix)"
                )
            )
        conn.execute(
            text(
                "ALTER TABLE product_specs "
                "MODIFY COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, "
                "COMMENT='氧化锌电阻片产品工艺规格上下限表'"
            )
        )

        fks = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT CONSTRAINT_NAME FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'test_records' "
                    "AND REFERENCED_TABLE_NAME IS NOT NULL"
                )
            ).all()
        }
        if "fk_records_device" not in fks:
            conn.execute(
                text(
                    "ALTER TABLE test_records "
                    "ADD CONSTRAINT fk_records_device "
                    "FOREIGN KEY (device_id) REFERENCES test_devices(id) "
                    "ON DELETE SET NULL ON UPDATE CASCADE"
                )
            )

        fb_cols = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'feedback_items'"
                )
            ).all()
        }
        if "attachment_data" not in fb_cols:
            conn.execute(
                text(
                    "ALTER TABLE feedback_items "
                    "ADD COLUMN attachment_data MEDIUMTEXT NULL "
                    "COMMENT '可选现场截图附件(Base64 DataURL)' AFTER session_summary_json"
                )
            )


def _seed_defaults() -> None:
    """幂等初始化表结构、增量迁移、默认账号、设备台账、规格模板与版本信息。"""
    _ensure_schema_migrations()
    db = SessionLocal()
    try:
        existing_cnt = db.scalar(select(func.count(Engineer.id))) or 0
        if existing_cnt == 0:
            admin_pwd = (settings.admin_init_password or "").strip()
            eng_pwd = (settings.engineer_init_password or "").strip()
            if not admin_pwd or admin_pwd.startswith("CHANGE_ME"):
                raise RuntimeError(
                    "首次初始化空库前，必须在环境变量 / .env 中设置强密码 ADMIN_INIT_PASSWORD（不可留空或保留 CHANGE_ME 占位符）。"
                )
            admin_hash = hash_password(admin_pwd)
            seed_users = [
                Engineer(
                    emp_code="ADM001",
                    username="admin",
                    display_name="系统管理员",
                    password_hash=admin_hash,
                    role="ADMIN",
                    department="测试中心管理组",
                    email="admin@hv-tector.local",
                ),
            ]
            if eng_pwd and not eng_pwd.startswith("CHANGE_ME"):
                eng_hash = hash_password(eng_pwd)
                seed_users.extend([
                    Engineer(
                        emp_code="ENG001",
                        username="zhanggong",
                        display_name="张工",
                        password_hash=eng_hash,
                        role="ENGINEER",
                        department="高压测试组",
                        email="zhanggong@hv-tector.local",
                    ),
                    Engineer(
                        emp_code="ENG002",
                        username="ligong",
                        display_name="李工",
                        password_hash=eng_hash,
                        role="ENGINEER",
                        department="高压测试组",
                        email="ligong@hv-tector.local",
                    ),
                    Engineer(
                        emp_code="ENG003",
                        username="wanggong",
                        display_name="王工",
                        password_hash=eng_hash,
                        role="ENGINEER",
                        department="工艺质检组",
                        email="wanggong@hv-tector.local",
                    ),
                    Engineer(
                        emp_code="ENG004",
                        username="zhaogong",
                        display_name="赵工",
                        password_hash=eng_hash,
                        role="ENGINEER",
                        department="工艺质检组",
                        email="zhaogong@hv-tector.local",
                    ),
                ])
            db.add_all(seed_users)
            db.commit()

        rel_cnt = db.scalar(select(func.count(AppRelease.id))) or 0
        if rel_cnt == 0:
            db.add(
                AppRelease(
                    version="3.1.0",
                    protocol_version="0.3",
                    channel="stable",
                    force_update=0,
                    download_url="",
                    sha256="",
                    changelog=(
                        "HV-VI-Tector V3.1.0 正式版：\n"
                        "1. PySide6 + pyqtgraph Fluent 浅色/深色双主题工作台；\n"
                        "2. 协议 0.3 单步轮询与纯 Decimal U1mA/I75 插值；\n"
                        "3. 内置三栏「分享数据」工作台、数据备注独立关联与多维检索；\n"
                        "4. 支持对接 Docker 协作总后台（MySQL 8.0 + Redis 7）。"
                    ),
                    is_active=1,
                    published_at=_now_local(),
                )
            )
            db.commit()

        spec_cnt = db.scalar(select(func.count(ProductSpec.id))) or 0
        if spec_cnt == 0:
            db.add_all([
                ProductSpec(
                    spec_code="ZN-420V",
                    product_prefix="ZN-420",
                    u1ma_min_v=Decimal("400.0000"),
                    u1ma_max_v=Decimal("440.0000"),
                    i75_max_ua=Decimal("25.0000"),
                    description="常规 420V 压敏电阻片标准工艺窗口",
                    is_active=1,
                ),
                ProductSpec(
                    spec_code="ZN-5000V",
                    product_prefix="ZN-5K",
                    u1ma_min_v=Decimal("4750.0000"),
                    u1ma_max_v=Decimal("5250.0000"),
                    i75_max_ua=Decimal("50.0000"),
                    description="高压 5kV 氧化锌电阻片标准工艺窗口",
                    is_active=1,
                ),
            ])
            db.commit()

        dev_cnt = db.scalar(select(func.count(TestDevice.id))) or 0
        if dev_cnt == 0:
            zhang = db.scalar(select(Engineer).where(Engineer.username == "zhanggong"))
            li = db.scalar(select(Engineer).where(Engineer.username == "ligong"))
            today = date.today()
            db.add_all([
                TestDevice(
                    device_code="DEV-01",
                    device_name="1号高压直流源测试台",
                    model="HV-10kV-01",
                    serial_no="SN-HV2026001",
                    firmware_version="0.3.0",
                    location="高压测试实验室 A1 工位",
                    owner_engineer_id=zhang.id if zhang else None,
                    last_calib_date=today - timedelta(days=30),
                    next_calib_date=today + timedelta(days=335),
                    calib_cert_no="CAL-2026-0101",
                    status="ACTIVE",
                    note="主力标准 U1mA 氧化锌压敏测试台",
                ),
                TestDevice(
                    device_code="DEV-02",
                    device_name="2号高压复测台",
                    model="HV-10kV-02",
                    serial_no="SN-HV2026002",
                    firmware_version="0.3.0",
                    location="工艺质检室 B2 工位",
                    owner_engineer_id=li.id if li else None,
                    last_calib_date=today - timedelta(days=340),
                    next_calib_date=today + timedelta(days=25),
                    calib_cert_no="CAL-2025-1215",
                    status="ACTIVE",
                    note="用于异常片复测与批次抽检对照",
                ),
            ])
            db.commit()

        # 回填历史记录中缺失的 U0.1mA 与非线性系数 α
        need_backfill = (
            db.scalars(
                select(TestRecord)
                .options(joinedload(TestRecord.curve))
                .where(
                    TestRecord.is_deleted == 0,
                    TestRecord.u1ma_v.is_not(None),
                    TestRecord.alpha_val.is_(None),
                )
                .limit(500)
            ).all()
        )
        changed = False
        for rec in need_backfill:
            pts = rec.curve.samples_json if rec.curve and rec.curve.samples_json else []
            if not pts:
                continue
            u01, alp = resolve_u01ma_and_alpha(
                u1ma_v=rec.u1ma_v,
                samples=pts,
                provided_u01ma=rec.u01ma_v,
                provided_alpha=rec.alpha_val,
            )
            if u01 is not None or alp is not None:
                rec.u01ma_v = u01
                rec.alpha_val = alp
                changed = True
        if changed:
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _seed_defaults()
    server_clock.start_background(interval_seconds=600)
    try:
        yield
    finally:
        server_clock.stop_background()


app = FastAPI(
    title="VaristorPro 协作总后台 API",
    version="3.1.0",
    description="VaristorPro 氧化锌压敏电阻 U1mA 智能测试数据归档、质量分析、机台台账、团队分享与版本管理总后台",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _serialize_engineer(e: Engineer) -> dict[str, Any]:
    return {
        "id": e.id,
        "emp_code": e.emp_code,
        "username": e.username,
        "display_name": e.display_name,
        "role": e.role,
        "department": e.department,
        "email": e.email or "",
        "phone": e.phone or "",
        "is_active": bool(e.is_active),
        "last_login_at": _fmt_dt(e.last_login_at),
        "created_at": _fmt_dt(e.created_at),
    }


def _serialize_record_summary(r: TestRecord, shared_targets: list[str] | None = None) -> dict[str, Any]:
    dev = getattr(r, "device", None)
    return {
        "id": r.id,
        "record_uid": r.record_uid,
        "owner_id": r.owner_engineer_id,
        "owner_name": r.owner.display_name if r.owner else "-",
        "device_id": r.device_id,
        "device_code": dev.device_code if dev else "",
        "device_name": dev.device_name if dev else "",
        "product_id": r.product_id,
        "batch_id": r.batch_id,
        "note": r.note,
        "u1ma_v": _dec_to_float(r.u1ma_v),
        "u01ma_v": _dec_to_float(r.u01ma_v),
        "alpha_val": _dec_to_float(r.alpha_val),
        "v75_v": _dec_to_float(r.v75_v),
        "i75_ua": _dec_to_float(r.i75_ua),
        "limit_ua": float(r.limit_ua),
        "standard_run": bool(r.standard_run),
        "result_state": r.result_state,
        "result_display": r.result_display,
        "stop_reason": r.stop_reason,
        "safety_state": r.safety_state,
        "session_code": r.session_code,
        "protocol_version": r.protocol_version,
        "software_version": r.software_version,
        "run_mode": r.run_mode,
        "axis_mode": r.axis_mode,
        "sample_count": r.sample_count,
        "uploaded_to_hub": bool(r.uploaded_to_hub),
        "shared_to": shared_targets if shared_targets is not None else [],
        "tested_at": _fmt_dt(r.tested_at),
        "tested_date": r.tested_date.strftime("%Y-%m-%d"),
        "created_at": _fmt_dt(r.created_at),
    }


def _find_record_by_key(db: Session, record_key: str, *, with_curve: bool = False) -> TestRecord | None:
    opts = [joinedload(TestRecord.owner), joinedload(TestRecord.device)]
    if with_curve:
        opts.extend([
            joinedload(TestRecord.curve),
            selectinload(TestRecord.shares).joinedload(RecordShare.sender),
            selectinload(TestRecord.shares).joinedload(RecordShare.recipient),
            selectinload(TestRecord.note_history).joinedload(RecordNoteHistory.editor),
        ])
    key = str(record_key or "").strip()
    cond = (
        or_(TestRecord.id == int(key), TestRecord.record_uid == key)
        if key.isdigit()
        else (TestRecord.record_uid == key)
    )
    return db.scalar(select(TestRecord).options(*opts).where(cond, TestRecord.is_deleted == 0))


# ============================================================================
# 1. 健康检查
# ============================================================================
@app.get("/api/v1/health")
def health_check() -> dict[str, Any]:
    db_ok, db_msg = check_db_health()
    redis_ok, redis_info = check_redis_health()
    ntp = server_clock.snapshot()
    return {
        "status": "ok" if (db_ok and redis_ok) else "degraded",
        "service": "hv-vi-tector-hub",
        "version": "3.1.0",
        "protocol_version": "0.3",
        "mysql": {"ok": db_ok, "detail": db_msg},
        "redis": {"ok": redis_ok, **redis_info},
        "ntp": {
            "synced": ntp["ntp_synced"],
            "source": ntp["ntp_source"],
            "offset_ms": ntp["offset_ms"],
            "rtt_ms": ntp["rtt_ms"],
            "synced_at": ntp["synced_at"],
        },
        "server_time": ntp["server_time"],
    }


@app.get("/api/v1/time")
def get_authoritative_time() -> dict[str, Any]:
    """返回基于阿里云/腾讯云 14 台 NTP 节点校准的服务端权威时间（供内网无外网桌面端对时）。"""
    return server_clock.snapshot()


@app.post("/api/v1/time/sync")
def trigger_server_time_sync(_user: Engineer = Depends(require_auth)) -> dict[str, Any]:
    """手动触发服务端立刻向 14 台阿里/腾讯 NTP 节点重对时。"""
    return server_clock.sync_now()


# ============================================================================
# 2. 认证与会话（Redis 令牌）
# ============================================================================
@app.post("/api/v1/auth/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    uname = payload.username.strip()
    client_ip = resolve_client_ip(request)
    allowed, wait_sec = check_login_rate_limit(client_ip, uname)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"密码连续错误次数过多，请 {wait_sec} 秒后再试",
        )

    eng = db.scalar(
        select(Engineer).where(
            or_(Engineer.username == uname, Engineer.emp_code == uname)
        )
    )
    if eng is None or not eng.is_active or not verify_password(payload.password, eng.password_hash):
        fails = record_login_failure(client_ip, uname)
        write_audit(
            db,
            actor=eng if (eng is not None and eng.is_active) else None,
            action="LOGIN_FAILED",
            resource_type="auth",
            resource_id=uname[:64],
            client_ip=client_ip,
            detail={"attempts": fails},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号或密码错误")

    clear_login_failures(client_ip, uname)
    token = issue_token()
    eng.last_login_at = _now_local()
    write_audit(
        db,
        actor=eng,
        action="LOGIN",
        resource_type="auth",
        resource_id=eng.username,
        client_ip=client_ip,
    )
    db.commit()

    user_data = _serialize_engineer(eng)
    store_session_token(token, {"id": eng.id, "username": eng.username, "role": eng.role})
    return {"token": token, "expires_in": settings.token_ttl_seconds, "user": user_data}


@app.get("/api/v1/auth/me")
def auth_me(user: Engineer = Depends(require_auth)) -> dict[str, Any]:
    return {"user": _serialize_engineer(user)}


@app.post("/api/v1/auth/logout")
def logout(request: Request, user: Engineer = Depends(require_auth)) -> dict[str, Any]:
    token = _extract_bearer(request.headers.get("authorization"))
    if token:
        delete_session_token(token)
    return {"ok": True}


@app.post("/api/v1/auth/sso-ticket")
def issue_sso_ticket(
    user: Engineer = Depends(require_auth),
) -> dict[str, Any]:
    """为已登录的桌面客户端签发 30 秒一次性免登票据，用于无缝打开独立网页后台会话。"""
    ticket = issue_token()
    store_sso_ticket(ticket, {"id": user.id, "username": user.username, "role": user.role}, ttl_seconds=30)
    return {"ticket": ticket, "expires_in": 30}


@app.post("/api/v1/auth/sso-exchange")
def exchange_sso_ticket(
    payload: SsoExchangeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """网页端用一次性票据换取独立浏览器会话 Token（与桌面端会话互不干扰）。"""
    sess = consume_sso_ticket(payload.ticket.strip())
    if not sess:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="免登票据已过期或已使用，请手动登录")
    eng = db.get(Engineer, int(sess["id"]))
    if eng is None or not eng.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不存在或已停用")
    web_token = issue_token()
    eng.last_login_at = _now_local()
    write_audit(
        db,
        actor=eng,
        action="SSO_LOGIN",
        resource_type="auth",
        resource_id=eng.username,
        client_ip=resolve_client_ip(request),
    )
    db.commit()
    store_session_token(web_token, {"id": eng.id, "username": eng.username, "role": eng.role})
    return {"token": web_token, "expires_in": settings.token_ttl_seconds, "user": _serialize_engineer(eng)}


@app.post("/api/v1/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    user.password_hash = hash_password(payload.new_password)
    write_audit(
        db,
        actor=user,
        action="CHANGE_PASSWORD",
        resource_type="engineer",
        resource_id=str(user.id),
        client_ip=resolve_client_ip(request),
    )
    db.commit()
    return {"ok": True}


# ============================================================================
# 3. 总览仪表盘（Redis 缓存 30s + 写操作主动失效）
# ============================================================================
@app.get("/api/v1/dashboard")
def get_dashboard(
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cached = cache_get_json(KEY_DASHBOARD_CACHE)
    if cached is not None:
        cached["from_cache"] = True
        return cached

    today = date.today()
    start_90d = today - timedelta(days=89)

    total_records = db.scalar(select(func.count(TestRecord.id)).where(TestRecord.is_deleted == 0)) or 0
    valid_records = (
        db.scalar(
            select(func.count(TestRecord.id)).where(TestRecord.is_deleted == 0, TestRecord.result_state == "VALID")
        )
        or 0
    )
    today_records = (
        db.scalar(
            select(func.count(TestRecord.id)).where(TestRecord.is_deleted == 0, TestRecord.tested_date == today)
        )
        or 0
    )
    hub_records = (
        db.scalar(
            select(func.count(TestRecord.id)).where(TestRecord.is_deleted == 0, TestRecord.uploaded_to_hub == 1)
        )
        or 0
    )
    real_serial_records = (
        db.scalar(
            select(func.count(TestRecord.id)).where(TestRecord.is_deleted == 0, TestRecord.run_mode == "真实串口")
        )
        or 0
    )
    total_shares = db.scalar(select(func.count(RecordShare.id))) or 0
    open_feedbacks = (
        db.scalar(select(func.count(FeedbackItem.id)).where(FeedbackItem.status.in_(["OPEN", "IN_REVIEW"]))) or 0
    )
    active_engineers = db.scalar(select(func.count(Engineer.id)).where(Engineer.is_active == 1)) or 0
    active_devices = (
        db.scalar(select(func.count(TestDevice.id)).where(TestDevice.status != "RETIRED")) or 0
    )
    calib_alert_devices = (
        db.scalar(
            select(func.count(TestDevice.id)).where(
                TestDevice.status != "RETIRED",
                TestDevice.next_calib_date.is_not(None),
                TestDevice.next_calib_date <= today + timedelta(days=30),
            )
        )
        or 0
    )

    trend_rows = db.execute(
        select(
            TestRecord.tested_date,
            func.count(TestRecord.id).label("total"),
            func.sum(case((TestRecord.result_state == "VALID", 1), else_=0)).label("valid"),
            func.avg(case((TestRecord.result_state == "VALID", TestRecord.u1ma_v), else_=None)).label("u1ma_avg"),
            func.avg(case((TestRecord.result_state == "VALID", TestRecord.i75_ua), else_=None)).label("i75_avg"),
        )
        .where(TestRecord.is_deleted == 0, TestRecord.tested_date >= start_90d)
        .group_by(TestRecord.tested_date)
        .order_by(TestRecord.tested_date.asc())
    ).all()
    trend_map = {
        row.tested_date.strftime("%Y-%m-%d"): (
            int(row.total),
            int(row.valid or 0),
            round(float(row.u1ma_avg), 1) if row.u1ma_avg is not None else None,
            round(float(row.i75_avg), 2) if row.i75_avg is not None else None,
        )
        for row in trend_rows
    }
    trend_90d = []
    for i in range(90):
        d_str = (start_90d + timedelta(days=i)).strftime("%Y-%m-%d")
        tot, val, u_avg, i_avg = trend_map.get(d_str, (0, 0, None, None))
        inv = max(0, tot - val)
        trend_90d.append({
            "date": d_str,
            "total": tot,
            "valid": val,
            "invalid": inv,
            "valid_rate": round((val / tot) * 100, 1) if tot > 0 else None,
            "u1ma_avg": u_avg,
            "i75_avg": i_avg,
        })
    trend_14d = trend_90d[-14:]

    recent_recs = (
        db.scalars(
            select(TestRecord)
            .options(joinedload(TestRecord.owner), joinedload(TestRecord.device))
            .where(TestRecord.is_deleted == 0)
            .order_by(desc(TestRecord.tested_at), desc(TestRecord.id))
            .limit(8)
        ).all()
    )
    recent_fbs = (
        db.scalars(
            select(FeedbackItem)
            .options(joinedload(FeedbackItem.submitter))
            .order_by(desc(FeedbackItem.created_at))
            .limit(6)
        ).all()
    )

    payload = {
        "from_cache": False,
        "kpi": {
            "total_records": total_records,
            "valid_records": valid_records,
            "valid_rate": round((valid_records / total_records) * 100, 1) if total_records else 0.0,
            "today_records": today_records,
            "hub_records": hub_records,
            "real_serial_records": real_serial_records,
            "simulator_records": max(0, total_records - real_serial_records),
            "total_shares": total_shares,
            "open_feedbacks": open_feedbacks,
            "active_engineers": active_engineers,
            "active_devices": active_devices,
            "calib_alert_devices": calib_alert_devices,
        },
        "trend_14d": trend_14d,
        "trend_90d": trend_90d,
        "recent_records": [_serialize_record_summary(r) for r in recent_recs],
        "recent_feedbacks": [
            {
                "id": f.id,
                "feedback_uid": f.feedback_uid,
                "category": f.category,
                "status": f.status,
                "tags": f.tags_json or [],
                "content": f.content[:120],
                "submitter_name": f.submitter.display_name if f.submitter else "匿名",
                "created_at": _fmt_dt(f.created_at),
            }
            for f in recent_fbs
        ],
    }
    cache_set_json(KEY_DASHBOARD_CACHE, payload, ttl_seconds=30)
    return payload


# ============================================================================
# 4. 工程师名单管理
# ============================================================================
@app.get("/api/v1/engineers")
def list_engineers(
    include_inactive: bool = Query(default=False),
    user: Engineer | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not include_inactive:
        cached = cache_get_json(KEY_ENGINEERS_CACHE)
        if cached is not None:
            return {"items": cached, "from_cache": True}

    stmt = select(Engineer).order_by(Engineer.id.asc())
    if not include_inactive or (user is None or user.role != "ADMIN"):
        stmt = stmt.where(Engineer.is_active == 1)
    items = [_serialize_engineer(e) for e in db.scalars(stmt).all()]
    if not include_inactive:
        cache_set_json(KEY_ENGINEERS_CACHE, items, ttl_seconds=60)
    return {"items": items, "from_cache": False}


@app.post("/api/v1/engineers", status_code=201)
def create_engineer(
    payload: EngineerCreateRequest,
    request: Request,
    admin: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    dup = db.scalar(
        select(Engineer).where(
            or_(Engineer.emp_code == payload.emp_code.strip(), Engineer.username == payload.username.strip())
        )
    )
    if dup is not None:
        raise HTTPException(status_code=409, detail="工号或登录账号已存在")
    eng = Engineer(
        emp_code=payload.emp_code.strip(),
        username=payload.username.strip(),
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password),
        role=payload.role,
        department=payload.department.strip() or "高压测试组",
        email=(payload.email or "").strip() or None,
        phone=(payload.phone or "").strip() or None,
        is_active=1,
    )
    db.add(eng)
    db.flush()
    write_audit(
        db,
        actor=admin,
        action="MANAGE_ENGINEER",
        resource_type="engineer",
        resource_id=str(eng.id),
        client_ip=resolve_client_ip(request),
        detail={"op": "create", "username": eng.username, "role": eng.role},
    )
    db.commit()
    invalidate_caches(KEY_ENGINEERS_CACHE, KEY_DASHBOARD_CACHE)
    return {"item": _serialize_engineer(eng)}


@app.patch("/api/v1/engineers/{engineer_id}")
def update_engineer(
    engineer_id: int,
    payload: EngineerUpdateRequest,
    request: Request,
    admin: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    eng = db.get(Engineer, engineer_id)
    if eng is None:
        raise HTTPException(status_code=404, detail="工程师不存在")
    if payload.display_name is not None:
        eng.display_name = payload.display_name.strip()
    if payload.role is not None:
        eng.role = payload.role
    if payload.department is not None:
        eng.department = payload.department.strip()
    if payload.email is not None:
        eng.email = payload.email.strip() or None
    if payload.phone is not None:
        eng.phone = payload.phone.strip() or None
    if payload.is_active is not None:
        if eng.id == admin.id and not payload.is_active:
            raise HTTPException(status_code=400, detail="不能停用当前登录管理员账号")
        eng.is_active = 1 if payload.is_active else 0
    if payload.reset_password:
        eng.password_hash = hash_password(payload.reset_password)
    write_audit(
        db,
        actor=admin,
        action="MANAGE_ENGINEER",
        resource_type="engineer",
        resource_id=str(eng.id),
        client_ip=resolve_client_ip(request),
        detail={"op": "update", "is_active": bool(eng.is_active), "role": eng.role},
    )
    db.commit()
    invalidate_caches(KEY_ENGINEERS_CACHE, KEY_DASHBOARD_CACHE)
    return {"item": _serialize_engineer(eng)}


# ============================================================================
# 5. 测试记录上传 / 查询 / 备注 / 导出（含 Redis 幂等防重）
# ============================================================================
def _apply_record_filters(
    stmt,
    *,
    user: Engineer,
    scope: str,
    person: str,
    keyword: str,
    date_preset: str,
    date_from: str,
    date_to: str,
    result_state: str,
    run_mode: str,
    exclude_simulator: bool = False,
    device_id: int | None = None,
    db: Session,
):
    stmt = stmt.where(TestRecord.is_deleted == 0)

    if scope == "mine":
        stmt = stmt.where(TestRecord.owner_engineer_id == user.id)
    elif scope == "hub":
        stmt = stmt.where(TestRecord.uploaded_to_hub == 1)
    elif scope == "received":
        shared_ids = select(RecordShare.record_id).where(
            or_(
                RecordShare.recipient_engineer_id == user.id,
                RecordShare.target_type == "ALL_COLLEAGUES",
            )
        )
        stmt = stmt.where(TestRecord.id.in_(shared_ids))
    elif scope == "person" and person:
        p = person.strip()
        if p == "总后台":
            stmt = stmt.where(TestRecord.uploaded_to_hub == 1)
        elif p == "全部同事":
            shared_ids = select(RecordShare.record_id).where(
                RecordShare.target_type.in_(["ENGINEER", "ALL_COLLEAGUES"])
            )
            stmt = stmt.where(TestRecord.id.in_(shared_ids))
        elif p == "我自己":
            stmt = stmt.where(TestRecord.owner_engineer_id == user.id)
        else:
            target = db.scalar(select(Engineer).where(or_(Engineer.display_name == p, Engineer.username == p)))
            if target:
                shared_ids = select(RecordShare.record_id).where(
                    or_(
                        RecordShare.recipient_engineer_id == target.id,
                        RecordShare.target_type == "ALL_COLLEAGUES",
                    )
                )
                stmt = stmt.where(or_(TestRecord.owner_engineer_id == target.id, TestRecord.id.in_(shared_ids)))
            else:
                stmt = stmt.where(TestRecord.id == 0)

    today = date.today()
    if date_preset == "today":
        stmt = stmt.where(TestRecord.tested_date == today)
    elif date_preset == "7d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=6))
    elif date_preset == "30d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=29))
    elif date_preset == "90d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=89))

    if date_from:
        try:
            stmt = stmt.where(TestRecord.tested_date >= date.fromisoformat(date_from[:10]))
        except ValueError:
            pass
    if date_to:
        try:
            stmt = stmt.where(TestRecord.tested_date <= date.fromisoformat(date_to[:10]))
        except ValueError:
            pass

    if result_state:
        stmt = stmt.where(TestRecord.result_state == result_state.strip())
    if run_mode:
        stmt = stmt.where(TestRecord.run_mode == run_mode.strip())
    elif exclude_simulator:
        stmt = stmt.where(TestRecord.run_mode != "模拟器")
    if device_id is not None:
        stmt = stmt.where(TestRecord.device_id == device_id)

    kw = keyword.strip()
    if kw:
        like = f"%{kw}%"
        stmt = stmt.where(
            or_(
                TestRecord.product_id.like(like),
                TestRecord.batch_id.like(like),
                TestRecord.note.like(like),
                TestRecord.record_uid.like(like),
                TestRecord.session_code.like(like),
                TestRecord.result_display.like(like),
            )
        )
    return stmt


@app.get("/api/v1/records")
def list_records(
    scope: str = Query(default="all", pattern="^(all|hub|mine|received|person)$"),
    person: str = Query(default=""),
    keyword: str = Query(default=""),
    date_preset: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    result_state: str = Query(default=""),
    run_mode: str = Query(default=""),
    exclude_simulator: bool = Query(default=False),
    device_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    base_stmt = _apply_record_filters(
        select(TestRecord),
        user=user,
        scope=scope,
        person=person,
        keyword=keyword,
        date_preset=date_preset,
        date_from=date_from,
        date_to=date_to,
        result_state=result_state,
        run_mode=run_mode,
        exclude_simulator=exclude_simulator,
        device_id=device_id,
        db=db,
    )
    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    rows = (
        db.scalars(
            base_stmt.options(
                joinedload(TestRecord.owner),
                joinedload(TestRecord.device),
                selectinload(TestRecord.shares).joinedload(RecordShare.recipient),
            )
            .order_by(desc(TestRecord.tested_at), desc(TestRecord.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    items = []
    for r in rows:
        targets: list[str] = []
        for s in r.shares:
            if s.target_type == "ALL_COLLEAGUES" and "全部同事" not in targets:
                targets.append("全部同事")
            elif s.target_type == "ENGINEER" and s.recipient and s.recipient.display_name not in targets:
                targets.append(s.recipient.display_name)
        items.append(_serialize_record_summary(r, shared_targets=targets))

    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.post("/api/v1/records", status_code=201)
def upsert_record(
    payload: TestRecordUpsertRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    uid = (payload.record_uid or "").strip() or uuid.uuid4().hex[:12].upper()
    if not acquire_idempotency_lock("record", uid, ttl_seconds=10):
        raise HTTPException(status_code=409, detail="同一记录正在同步中，请稍后重试")

    try:
        owner = user
        if payload.owner_name and payload.owner_name.strip() not in ("", "我自己"):
            found = db.scalar(
                select(Engineer).where(
                    or_(
                        Engineer.display_name == payload.owner_name.strip(),
                        Engineer.username == payload.owner_name.strip(),
                    ),
                    Engineer.is_active == 1,
                )
            )
            if found:
                owner = found

        tested_at = _parse_tested_at(payload.tested_at)
        existing = db.scalar(select(TestRecord).options(joinedload(TestRecord.curve)).where(TestRecord.record_uid == uid))

        samples = payload.samples or []
        max_v = max((Decimal(str(pt[0])) for pt in samples if len(pt) >= 2), default=None)
        max_i = max((Decimal(str(pt[1])) for pt in samples if len(pt) >= 2), default=None)
        sample_cnt = payload.sample_count or len(samples)

        # 解析或自动登记测试机台
        resolved_device_id: int | None = None
        dev_code = (payload.device_code or "").strip()
        if dev_code:
            dev_obj = db.scalar(select(TestDevice).where(TestDevice.device_code == dev_code))
            if dev_obj is None:
                dev_obj = TestDevice(
                    device_code=dev_code,
                    device_name=(payload.device_name or "").strip() or f"测试机台 {dev_code}",
                    owner_engineer_id=owner.id,
                    status="ACTIVE",
                    note="客户端上传记录时自动建档",
                )
                db.add(dev_obj)
                db.flush()
            resolved_device_id = dev_obj.id

        # 纯 Decimal 精确解析或回补 U0.1mA 与非线性系数 α
        curve_pts = samples if samples else (existing.curve.samples_json if existing and existing.curve else [])
        resolved_u01ma, resolved_alpha = resolve_u01ma_and_alpha(
            u1ma_v=payload.u1ma_v,
            samples=curve_pts,
            provided_u01ma=payload.u01ma_v,
            provided_alpha=payload.alpha_val,
        )

        if existing is not None:
            if user.role != "ADMIN" and existing.owner_engineer_id != user.id:
                raise HTTPException(status_code=403, detail="仅记录归属人或管理员可更新该测试记录")
            existing.product_id = payload.product_id.strip()
            existing.batch_id = payload.batch_id.strip()
            if payload.note.strip() != existing.note:
                db.add(
                    RecordNoteHistory(
                        record_id=existing.id,
                        editor_engineer_id=user.id,
                        old_note=existing.note,
                        new_note=payload.note.strip(),
                    )
                )
                existing.note = payload.note.strip()
            existing.u1ma_v = payload.u1ma_v
            existing.u01ma_v = resolved_u01ma
            existing.alpha_val = resolved_alpha
            existing.v75_v = payload.v75_v
            existing.i75_ua = payload.i75_ua
            if resolved_device_id is not None:
                existing.device_id = resolved_device_id
            existing.limit_ua = payload.limit_ua
            existing.standard_run = 1 if payload.standard_run else 0
            existing.result_state = payload.result_state.strip() or "INVALID"
            existing.result_display = payload.result_display.strip()
            existing.stop_reason = payload.stop_reason.strip()
            existing.safety_state = payload.safety_state.strip()
            existing.session_code = payload.session_code.strip() or "-"
            existing.protocol_version = payload.protocol_version.strip() or "0.3"
            existing.software_version = payload.software_version.strip() or "3.1.0"
            existing.run_mode = payload.run_mode.strip() or "真实串口"
            existing.axis_mode = payload.axis_mode.strip() or "电流-电压"
            existing.sample_count = sample_cnt
            if payload.uploaded_to_hub:
                existing.uploaded_to_hub = 1
            existing.is_deleted = 0
            if samples:
                if existing.curve is None:
                    db.add(
                        TestRecordCurve(
                            record_id=existing.id,
                            point_count=len(samples),
                            max_voltage_v=max_v,
                            max_current_ua=max_i,
                            samples_json=samples,
                        )
                    )
                else:
                    existing.curve.point_count = len(samples)
                    existing.curve.max_voltage_v = max_v
                    existing.curve.max_current_ua = max_i
                    existing.curve.samples_json = samples
            rec = existing
            op = "update"
        else:
            rec = TestRecord(
                record_uid=uid,
                owner_engineer_id=owner.id,
                product_id=payload.product_id.strip(),
                batch_id=payload.batch_id.strip(),
                note=payload.note.strip(),
                u1ma_v=payload.u1ma_v,
                u01ma_v=resolved_u01ma,
                alpha_val=resolved_alpha,
                v75_v=payload.v75_v,
                i75_ua=payload.i75_ua,
                device_id=resolved_device_id,
                limit_ua=payload.limit_ua,
                standard_run=1 if payload.standard_run else 0,
                result_state=payload.result_state.strip() or "INVALID",
                result_display=payload.result_display.strip(),
                stop_reason=payload.stop_reason.strip(),
                safety_state=payload.safety_state.strip(),
                session_code=payload.session_code.strip() or "-",
                protocol_version=payload.protocol_version.strip() or "0.3",
                software_version=payload.software_version.strip() or "3.1.0",
                run_mode=payload.run_mode.strip() or "真实串口",
                axis_mode=payload.axis_mode.strip() or "电流-电压",
                sample_count=sample_cnt,
                uploaded_to_hub=1 if payload.uploaded_to_hub else 0,
                tested_at=tested_at,
                tested_date=tested_at.date(),
            )
            db.add(rec)
            db.flush()
            db.add(
                TestRecordCurve(
                    record_id=rec.id,
                    point_count=len(samples),
                    max_voltage_v=max_v,
                    max_current_ua=max_i,
                    samples_json=samples,
                )
            )
            op = "create"

        write_audit(
            db,
            actor=user,
            action="UPLOAD_RECORD",
            resource_type="test_record",
            resource_id=rec.record_uid,
            client_ip=resolve_client_ip(request),
            detail={"op": op, "product_id": rec.product_id, "batch_id": rec.batch_id, "run_mode": rec.run_mode},
        )
        db.commit()
        db.refresh(rec)
        rec = _find_record_by_key(db, str(rec.id))
        invalidate_caches(KEY_DASHBOARD_CACHE)
        return {"op": op, "item": _serialize_record_summary(rec)}
    finally:
        release_idempotency_lock("record", uid)


@app.get("/api/v1/records/export/csv")
def export_records_csv(
    request: Request,
    scope: str = Query(default="mine", pattern="^(all|hub|mine|received|person)$"),
    person: str = Query(default=""),
    keyword: str = Query(default=""),
    date_preset: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    result_state: str = Query(default=""),
    run_mode: str = Query(default=""),
    exclude_simulator: bool = Query(default=False),
    device_id: int | None = Query(default=None),
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Response:
    stmt = _apply_record_filters(
        select(TestRecord).options(joinedload(TestRecord.owner), joinedload(TestRecord.device)),
        user=user,
        scope=scope,
        person=person,
        keyword=keyword,
        date_preset=date_preset,
        date_from=date_from,
        date_to=date_to,
        result_state=result_state,
        run_mode=run_mode,
        exclude_simulator=exclude_simulator,
        device_id=device_id,
        db=db,
    )
    rows = db.scalars(stmt.order_by(desc(TestRecord.tested_at)).limit(5000)).all()
    write_audit(
        db,
        actor=user,
        action="EXPORT_DATA",
        resource_type="test_record_csv",
        resource_id=scope,
        client_ip=resolve_client_ip(request),
        detail={"count": len(rows)},
    )
    db.commit()
    csv_bytes = build_records_csv_bytes(rows)
    fname = f"U1mA测试记录_{scope}_{_now_local().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@app.get("/api/v1/records/{record_key}")
def get_record_detail(
    record_key: str,
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rec = _find_record_by_key(db, record_key, with_curve=True)
    if rec is None:
        raise HTTPException(status_code=404, detail="测试记录不存在")

    shared_targets: list[str] = []
    shares_out: list[dict[str, Any]] = []
    for s in sorted(rec.shares, key=lambda x: x.created_at, reverse=True):
        target_label = (
            "总后台"
            if s.target_type == "HUB"
            else ("全部同事" if s.target_type == "ALL_COLLEAGUES" else (s.recipient.display_name if s.recipient else "-"))
        )
        if s.target_type != "HUB" and target_label not in shared_targets:
            shared_targets.append(target_label)
        shares_out.append({
            "id": s.id,
            "share_uid": s.share_uid,
            "sender_name": s.sender.display_name if s.sender else "-",
            "target_type": s.target_type,
            "target_label": target_label,
            "share_note": s.share_note,
            "read_status": s.read_status,
            "created_at": _fmt_dt(s.created_at),
        })

    data = _serialize_record_summary(rec, shared_targets=shared_targets)
    data["samples"] = rec.curve.samples_json if rec.curve else []
    data["max_voltage_v"] = _dec_to_float(rec.curve.max_voltage_v) if rec.curve else None
    data["max_current_ua"] = _dec_to_float(rec.curve.max_current_ua) if rec.curve else None
    data["shares"] = shares_out
    data["note_history"] = [
        {
            "id": h.id,
            "editor_name": h.editor.display_name if h.editor else "-",
            "old_note": h.old_note,
            "new_note": h.new_note,
            "created_at": _fmt_dt(h.created_at),
        }
        for h in sorted(rec.note_history, key=lambda x: x.created_at, reverse=True)
    ]
    return {"item": data}


@app.patch("/api/v1/records/{record_key}/note")
def update_record_note(
    record_key: str,
    payload: RecordNoteUpdateRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rec = _find_record_by_key(db, record_key)
    if rec is None:
        raise HTTPException(status_code=404, detail="测试记录不存在")
    if user.role != "ADMIN" and rec.owner_engineer_id != user.id:
        raise HTTPException(status_code=403, detail="仅记录归属人或管理员可修改备注")
    new_note = payload.note.strip()
    old_note = rec.note
    if new_note != old_note:
        rec.note = new_note
        db.add(
            RecordNoteHistory(
                record_id=rec.id,
                editor_engineer_id=user.id,
                old_note=old_note,
                new_note=new_note,
            )
        )
        write_audit(
            db,
            actor=user,
            action="UPDATE_NOTE",
            resource_type="test_record",
            resource_id=rec.record_uid,
            client_ip=resolve_client_ip(request),
            detail={"old_note": old_note[:120], "new_note": new_note[:120]},
        )
        db.commit()
    return {"item": _serialize_record_summary(rec)}


@app.delete("/api/v1/records/{record_key}")
def delete_record(
    record_key: str,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rec = _find_record_by_key(db, record_key)
    if rec is None:
        raise HTTPException(status_code=404, detail="测试记录不存在")
    if user.role != "ADMIN" and rec.owner_engineer_id != user.id:
        raise HTTPException(status_code=403, detail="仅记录归属人或管理员可删除")
    rec.is_deleted = 1
    write_audit(
        db,
        actor=user,
        action="DELETE_RECORD",
        resource_type="test_record",
        resource_id=rec.record_uid,
        client_ip=resolve_client_ip(request),
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {"ok": True}


@app.get("/api/v1/records/{record_key}/export/excel")
def export_record_excel(
    record_key: str,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Response:
    rec = _find_record_by_key(db, record_key, with_curve=True)
    if rec is None:
        raise HTTPException(status_code=404, detail="测试记录不存在")
    content = build_record_excel_bytes(rec)
    write_audit(
        db,
        actor=user,
        action="EXPORT_DATA",
        resource_type="test_record_excel",
        resource_id=rec.record_uid,
        client_ip=resolve_client_ip(request),
    )
    db.commit()
    pid = (rec.product_id or rec.record_uid).replace("/", "_").replace("\\", "_")
    fname = f"U1mA测试数据_{pid}_{rec.tested_at.strftime('%Y%m%d_%H%M%S')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


# ============================================================================
# 6. 分享流转中心
# ============================================================================
@app.get("/api/v1/shares")
def list_shares(
    direction: str = Query(default="all", pattern="^(all|sent|received|hub)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(RecordShare)
        .join(TestRecord, RecordShare.record_id == TestRecord.id)
        .where(TestRecord.is_deleted == 0)
    )
    if direction == "sent":
        stmt = stmt.where(RecordShare.sender_engineer_id == user.id)
    elif direction == "received":
        stmt = stmt.where(
            or_(
                RecordShare.recipient_engineer_id == user.id,
                RecordShare.target_type == "ALL_COLLEAGUES",
            )
        )
    elif direction == "hub":
        stmt = stmt.where(RecordShare.target_type == "HUB")

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        db.scalars(
            stmt.options(
                joinedload(RecordShare.record).joinedload(TestRecord.owner),
                joinedload(RecordShare.sender),
                joinedload(RecordShare.recipient),
            )
            .order_by(desc(RecordShare.created_at), desc(RecordShare.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )

    items = []
    for s in rows:
        target_label = (
            "总后台"
            if s.target_type == "HUB"
            else ("全部同事" if s.target_type == "ALL_COLLEAGUES" else (s.recipient.display_name if s.recipient else "-"))
        )
        items.append({
            "id": s.id,
            "share_uid": s.share_uid,
            "record_id": s.record_id,
            "record_uid": s.record.record_uid if s.record else "",
            "product_id": s.record.product_id if s.record else "",
            "batch_id": s.record.batch_id if s.record else "",
            "u1ma_v": _dec_to_float(s.record.u1ma_v) if s.record else None,
            "i75_ua": _dec_to_float(s.record.i75_ua) if s.record else None,
            "result_display": s.record.result_display if s.record else "",
            "sender_name": s.sender.display_name if s.sender else "-",
            "target_type": s.target_type,
            "target_label": target_label,
            "share_note": s.share_note,
            "read_status": s.read_status,
            "read_at": _fmt_dt(s.read_at),
            "created_at": _fmt_dt(s.created_at),
        })
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.post("/api/v1/shares", status_code=201)
def create_share(
    payload: ShareCreateRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    key = str(payload.record_id) if payload.record_id is not None else (payload.record_uid or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="必须提供 record_id 或 record_uid")
    rec = _find_record_by_key(db, key)
    if rec is None:
        raise HTTPException(status_code=404, detail="目标测试记录不存在，请先同步测试记录")

    # 兼容旧调用：仅当未传 share_note 且显式传了 note 时才更新工艺备注；推荐传 share_note 避免污染记录备注
    if payload.share_note is None and payload.note is not None:
        clean_note = payload.note.strip()
        if clean_note != rec.note:
            db.add(
                RecordNoteHistory(
                    record_id=rec.id,
                    editor_engineer_id=user.id,
                    old_note=rec.note,
                    new_note=clean_note,
                )
            )
            rec.note = clean_note
    effective_share_note = (
        payload.share_note.strip()
        if payload.share_note is not None
        else (payload.note.strip() if payload.note is not None else rec.note)
    )

    created_shares: list[RecordShare] = []
    base_uid = (payload.share_uid or "").strip() or uuid.uuid4().hex[:12].upper()

    if payload.share_to_engineer and payload.recipient.strip() and payload.recipient.strip() != "我自己":
        recip_text = payload.recipient.strip()
        if recip_text == "全部同事":
            target_type = "ALL_COLLEAGUES"
            recip_id = None
        else:
            recip_eng = db.scalar(
                select(Engineer).where(
                    or_(Engineer.display_name == recip_text, Engineer.username == recip_text),
                    Engineer.is_active == 1,
                )
            )
            if recip_eng is None:
                raise HTTPException(status_code=404, detail=f"未找到工程师：{recip_text}")
            target_type = "ENGINEER"
            recip_id = recip_eng.id

        if db.scalar(select(RecordShare).where(RecordShare.share_uid == base_uid)) is None:
            s = RecordShare(
                share_uid=base_uid,
                record_id=rec.id,
                sender_engineer_id=user.id,
                target_type=target_type,
                recipient_engineer_id=recip_id,
                share_note=effective_share_note,
            )
            db.add(s)
            created_shares.append(s)

    if payload.upload_to_hub:
        rec.uploaded_to_hub = 1
        hub_uid = f"{base_uid}-HUB"[:36]
        if db.scalar(select(RecordShare).where(RecordShare.share_uid == hub_uid)) is None:
            s_hub = RecordShare(
                share_uid=hub_uid,
                record_id=rec.id,
                sender_engineer_id=user.id,
                target_type="HUB",
                recipient_engineer_id=None,
                share_note=effective_share_note,
                read_status="READ",
                read_at=_now_local(),
            )
            db.add(s_hub)
            created_shares.append(s_hub)

    if not created_shares and not payload.upload_to_hub:
        raise HTTPException(status_code=400, detail="请至少选择一位同事或勾选上传总后台")

    write_audit(
        db,
        actor=user,
        action="SHARE_RECORD",
        resource_type="record_share",
        resource_id=rec.record_uid,
        client_ip=resolve_client_ip(request),
        detail={"recipient": payload.recipient, "upload_to_hub": payload.upload_to_hub},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {
        "ok": True,
        "record_uid": rec.record_uid,
        "created_count": len(created_shares),
        "share_uids": [s.share_uid for s in created_shares],
    }


@app.get("/api/v1/shares/unread-count")
def get_unread_share_count(
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cnt = (
        db.scalar(
            select(func.count(RecordShare.id))
            .join(TestRecord, RecordShare.record_id == TestRecord.id)
            .where(
                TestRecord.is_deleted == 0,
                RecordShare.read_status == "UNREAD",
                RecordShare.sender_engineer_id != user.id,
                or_(
                    RecordShare.recipient_engineer_id == user.id,
                    RecordShare.target_type == "ALL_COLLEAGUES",
                ),
            )
        )
        or 0
    )
    return {"unread_count": int(cnt)}


@app.post("/api/v1/shares/batch", status_code=201)
def create_batch_shares(
    payload: BatchShareCreateRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """批量多记录 × 多接收人分享（附言仅写入 share_note，绝不覆盖原记录工艺备注）。"""
    clean_uids = [str(u).strip() for u in payload.record_uids if str(u).strip()]
    clean_recips = [str(r).strip() for r in payload.recipients if str(r).strip() and str(r).strip() != "我自己"]
    if not clean_recips and not payload.upload_to_hub:
        raise HTTPException(status_code=400, detail="请至少选择一位同事或勾选上传总后台")

    # 预先解析目标工程师，避免循环中重复查库
    resolved_targets: list[tuple[str, int | None, str]] = []
    seen_targets: set[tuple[str, int | None]] = set()
    for r_name in clean_recips:
        if r_name == "全部同事":
            key = ("ALL_COLLEAGUES", None)
            if key not in seen_targets:
                seen_targets.add(key)
                resolved_targets.append(("ALL_COLLEAGUES", None, "全部同事"))
        else:
            eng = db.scalar(
                select(Engineer).where(
                    or_(Engineer.display_name == r_name, Engineer.username == r_name),
                    Engineer.is_active == 1,
                )
            )
            if eng is None:
                raise HTTPException(status_code=404, detail=f"未找到工程师：{r_name}")
            if eng.id == user.id:
                continue
            key = ("ENGINEER", eng.id)
            if key not in seen_targets:
                seen_targets.add(key)
                resolved_targets.append(("ENGINEER", eng.id, eng.display_name))

    share_note = payload.share_note.strip()
    created_count = 0
    processed_records: list[str] = []
    for uid in clean_uids:
        rec = _find_record_by_key(db, uid)
        if rec is None:
            continue
        processed_records.append(rec.record_uid)
        for t_type, recip_id, _label in resolved_targets:
            db.add(
                RecordShare(
                    share_uid=uuid.uuid4().hex[:12].upper(),
                    record_id=rec.id,
                    sender_engineer_id=user.id,
                    target_type=t_type,
                    recipient_engineer_id=recip_id,
                    share_note=share_note,
                )
            )
            created_count += 1
        if payload.upload_to_hub:
            rec.uploaded_to_hub = 1
            db.add(
                RecordShare(
                    share_uid=uuid.uuid4().hex[:12].upper(),
                    record_id=rec.id,
                    sender_engineer_id=user.id,
                    target_type="HUB",
                    recipient_engineer_id=None,
                    share_note=share_note,
                    read_status="READ",
                    read_at=_now_local(),
                )
            )
            created_count += 1

    if not processed_records:
        raise HTTPException(status_code=404, detail="未找到任何有效的测试记录")

    write_audit(
        db,
        actor=user,
        action="BATCH_SHARE_RECORD",
        resource_type="record_share",
        resource_id=f"batch:{len(processed_records)}",
        client_ip=resolve_client_ip(request),
        detail={
            "records": processed_records[:20],
            "recipients": [x[2] for x in resolved_targets],
            "upload_to_hub": payload.upload_to_hub,
            "created_count": created_count,
        },
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {
        "ok": True,
        "processed_records": len(processed_records),
        "created_count": created_count,
    }


@app.patch("/api/v1/shares/{share_id}/status")
def update_share_status(
    share_id: int,
    payload: ShareStatusUpdateRequest,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    s = db.get(RecordShare, share_id)
    if s is None:
        raise HTTPException(status_code=404, detail="分享记录不存在")
    allowed = (
        user.role == "ADMIN"
        or s.recipient_engineer_id == user.id
        or s.sender_engineer_id == user.id
        or s.target_type == "ALL_COLLEAGUES"
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="仅接收方、发送方或管理员可更新分享已读状态")
    s.read_status = payload.read_status
    s.read_at = _now_local() if payload.read_status != "UNREAD" else None
    db.commit()
    return {"ok": True, "id": s.id, "read_status": s.read_status, "read_at": _fmt_dt(s.read_at)}


# ============================================================================
# 7. 反馈与建议（数据工程反馈 + 软件意见建议）
# ============================================================================
@app.get("/api/v1/feedback")
def list_feedback(
    category: str = Query(default=""),
    status_filter: str = Query(default="", alias="status"),
    keyword: str = Query(default=""),
    mine_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(FeedbackItem)
    if mine_only:
        stmt = stmt.where(FeedbackItem.submitter_engineer_id == user.id)
    if category:
        stmt = stmt.where(FeedbackItem.category == category.strip())
    if status_filter:
        stmt = stmt.where(FeedbackItem.status == status_filter.strip())
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                FeedbackItem.content.like(like),
                FeedbackItem.contact.like(like),
                FeedbackItem.feedback_uid.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        db.scalars(
            stmt.options(
                joinedload(FeedbackItem.submitter),
                joinedload(FeedbackItem.handler),
                joinedload(FeedbackItem.record),
            )
            .order_by(desc(FeedbackItem.created_at), desc(FeedbackItem.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    items = [
        {
            "id": f.id,
            "feedback_uid": f.feedback_uid,
            "category": f.category,
            "record_id": f.record_id,
            "record_uid": f.record.record_uid if f.record else None,
            "submitter_name": f.submitter.display_name if f.submitter else "客户端提交",
            "tags": f.tags_json or [],
            "content": f.content,
            "contact": f.contact,
            "session_summary": f.session_summary_json,
            "has_attachment": bool(f.attachment_data),
            "attachment_data": f.attachment_data or "",
            "status": f.status,
            "handler_name": f.handler.display_name if f.handler else None,
            "reply_note": f.reply_note or "",
            "resolved_at": _fmt_dt(f.resolved_at),
            "created_at": _fmt_dt(f.created_at),
        }
        for f in rows
    ]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.post("/api/v1/feedback", status_code=201)
def create_feedback(
    payload: FeedbackCreateRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    uid = (payload.feedback_uid or "").strip() or uuid.uuid4().hex[:12].upper()
    existing = db.scalar(select(FeedbackItem).where(FeedbackItem.feedback_uid == uid))
    if existing is not None:
        return {"ok": True, "id": existing.id, "feedback_uid": existing.feedback_uid, "deduplicated": True}

    linked_record_id = None
    if payload.record_id is not None:
        rec = _find_record_by_key(db, str(payload.record_id))
        linked_record_id = rec.id if rec else None
    elif payload.record_uid:
        rec = _find_record_by_key(db, payload.record_uid)
        linked_record_id = rec.id if rec else None

    att = (payload.attachment_data or "").strip()
    if att and not att.startswith(("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")):
        raise HTTPException(status_code=400, detail="仅支持 PNG / JPEG / WebP 截图附件")

    fb = FeedbackItem(
        feedback_uid=uid,
        category=payload.category,
        record_id=linked_record_id,
        submitter_engineer_id=user.id,
        tags_json=[str(t).strip() for t in payload.tags if str(t).strip()],
        content=payload.content.strip(),
        contact=payload.contact.strip(),
        session_summary_json=payload.session_summary,
        attachment_data=att or None,
        status="OPEN",
    )
    db.add(fb)
    db.flush()
    write_audit(
        db,
        actor=user,
        action="SUBMIT_FEEDBACK",
        resource_type="feedback",
        resource_id=fb.feedback_uid,
        client_ip=resolve_client_ip(request),
        detail={"category": fb.category, "tags": fb.tags_json},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {"ok": True, "id": fb.id, "feedback_uid": fb.feedback_uid}


@app.patch("/api/v1/feedback/{feedback_id}")
def update_feedback(
    feedback_id: int,
    payload: FeedbackUpdateRequest,
    request: Request,
    user: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    fb = db.get(FeedbackItem, feedback_id)
    if fb is None:
        raise HTTPException(status_code=404, detail="反馈记录不存在")
    fb.status = payload.status
    fb.handler_engineer_id = user.id
    if payload.reply_note is not None:
        fb.reply_note = payload.reply_note.strip()
    if payload.status in ("RESOLVED", "CLOSED"):
        fb.resolved_at = _now_local()
    write_audit(
        db,
        actor=user,
        action="UPDATE_FEEDBACK",
        resource_type="feedback",
        resource_id=fb.feedback_uid,
        client_ip=resolve_client_ip(request),
        detail={"status": fb.status},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {"ok": True, "id": fb.id, "status": fb.status, "reply_note": fb.reply_note or ""}


# ============================================================================
# 8. 版本发布与客户端「检查更新」
# ============================================================================
@app.get("/api/v1/releases/latest")
def get_latest_release(
    current_version: str = Query(default="3.1.0"),
    protocol_version: str = Query(default="0.3"),
    channel: str = Query(default="stable", pattern="^(stable|beta)$"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rel = db.scalar(
        select(AppRelease)
        .where(AppRelease.channel == channel, AppRelease.is_active == 1)
        .order_by(desc(AppRelease.published_at), desc(AppRelease.id))
        .limit(1)
    )
    if rel is None:
        return {
            "has_update": False,
            "current_version": current_version,
            "latest": None,
            "message": "暂无已发布版本信息",
        }
    has_update = _parse_semver(rel.version) > _parse_semver(current_version)
    return {
        "has_update": has_update,
        "current_version": current_version,
        "protocol_compatible": rel.protocol_version == protocol_version,
        "latest": {
            "id": rel.id,
            "version": rel.version,
            "protocol_version": rel.protocol_version,
            "channel": rel.channel,
            "force_update": bool(rel.force_update),
            "download_url": rel.download_url,
            "sha256": rel.sha256,
            "changelog": rel.changelog,
            "published_at": _fmt_dt(rel.published_at),
        },
        "message": f"发现新版本 V{rel.version}" if has_update else f"当前已是最新版本 V{current_version}",
    }


@app.get("/api/v1/releases")
def list_releases(_user: Engineer = Depends(require_auth), db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.scalars(select(AppRelease).order_by(desc(AppRelease.published_at), desc(AppRelease.id))).all()
    return {
        "items": [
            {
                "id": r.id,
                "version": r.version,
                "protocol_version": r.protocol_version,
                "channel": r.channel,
                "force_update": bool(r.force_update),
                "download_url": r.download_url,
                "sha256": r.sha256,
                "changelog": r.changelog,
                "is_active": bool(r.is_active),
                "published_at": _fmt_dt(r.published_at),
            }
            for r in rows
        ]
    }


@app.post("/api/v1/releases", status_code=201)
def create_release(
    payload: ReleaseCreateRequest,
    request: Request,
    admin: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.scalar(select(AppRelease).where(AppRelease.version == payload.version.strip())) is not None:
        raise HTTPException(status_code=409, detail="该版本号已存在")
    rel = AppRelease(
        version=payload.version.strip(),
        protocol_version=payload.protocol_version.strip(),
        channel=payload.channel,
        force_update=1 if payload.force_update else 0,
        download_url=payload.download_url.strip(),
        sha256=payload.sha256.strip(),
        changelog=payload.changelog.strip(),
        is_active=1 if payload.is_active else 0,
        published_at=_now_local(),
    )
    db.add(rel)
    db.flush()
    write_audit(
        db,
        actor=admin,
        action="PUBLISH_RELEASE",
        resource_type="app_release",
        resource_id=rel.version,
        client_ip=resolve_client_ip(request),
    )
    db.commit()
    return {"ok": True, "id": rel.id, "version": rel.version}


# ============================================================================
# 9. 操作审计日志
# ============================================================================
@app.get("/api/v1/audit-logs")
def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    total = db.scalar(select(func.count(AuditLog.id))) or 0
    rows = (
        db.scalars(
            select(AuditLog)
            .options(joinedload(AuditLog.actor))
            .order_by(desc(AuditLog.created_at), desc(AuditLog.id))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": a.id,
                "actor_name": a.actor.display_name if a.actor else "系统",
                "action": a.action,
                "resource_type": a.resource_type,
                "resource_id": a.resource_id,
                "client_ip": a.client_ip,
                "detail": a.detail_json,
                "created_at": _fmt_dt(a.created_at),
            }
            for a in rows
        ],
    }


# ============================================================================
# 10. 产品工艺规格模板与批次良率统计（PASS/FAIL）
# ============================================================================
def _serialize_spec(sp: ProductSpec) -> dict[str, Any]:
    return {
        "id": sp.id,
        "spec_code": sp.spec_code,
        "product_prefix": sp.product_prefix,
        "u1ma_min_v": float(sp.u1ma_min_v),
        "u1ma_max_v": float(sp.u1ma_max_v),
        "i75_max_ua": float(sp.i75_max_ua),
        "alpha_min": float(sp.alpha_min) if getattr(sp, "alpha_min", None) is not None else None,
        "description": sp.description,
        "is_active": bool(sp.is_active),
        "updated_at": _fmt_dt(sp.updated_at),
    }


@app.get("/api/v1/specs")
def list_specs(
    include_inactive: bool = Query(default=False),
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(ProductSpec).order_by(ProductSpec.id.asc())
    if not include_inactive:
        stmt = stmt.where(ProductSpec.is_active == 1)
    return {"items": [_serialize_spec(s) for s in db.scalars(stmt).all()]}


@app.post("/api/v1/specs", status_code=201)
def create_spec(
    payload: ProductSpecCreateRequest,
    request: Request,
    user: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if payload.u1ma_max_v <= payload.u1ma_min_v:
        raise HTTPException(status_code=400, detail="U1mA 上限必须大于下限")
    if db.scalar(select(ProductSpec).where(ProductSpec.spec_code == payload.spec_code.strip())) is not None:
        raise HTTPException(status_code=409, detail="该规格编号已存在")
    sp = ProductSpec(
        spec_code=payload.spec_code.strip(),
        product_prefix=payload.product_prefix.strip(),
        u1ma_min_v=payload.u1ma_min_v,
        u1ma_max_v=payload.u1ma_max_v,
        i75_max_ua=payload.i75_max_ua,
        alpha_min=payload.alpha_min,
        description=payload.description.strip(),
        is_active=1 if payload.is_active else 0,
    )
    db.add(sp)
    db.flush()
    write_audit(
        db,
        actor=user,
        action="MANAGE_SPEC",
        resource_type="product_spec",
        resource_id=sp.spec_code,
        client_ip=resolve_client_ip(request),
        detail={"op": "create"},
    )
    db.commit()
    return {"item": _serialize_spec(sp)}


@app.patch("/api/v1/specs/{spec_id}")
def update_spec(
    spec_id: int,
    payload: ProductSpecUpdateRequest,
    request: Request,
    user: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sp = db.get(ProductSpec, spec_id)
    if sp is None:
        raise HTTPException(status_code=404, detail="规格模板不存在")
    if payload.product_prefix is not None:
        sp.product_prefix = payload.product_prefix.strip()
    if payload.u1ma_min_v is not None:
        sp.u1ma_min_v = payload.u1ma_min_v
    if payload.u1ma_max_v is not None:
        sp.u1ma_max_v = payload.u1ma_max_v
    if sp.u1ma_max_v <= sp.u1ma_min_v:
        raise HTTPException(status_code=400, detail="U1mA 上限必须大于下限")
    if payload.i75_max_ua is not None:
        sp.i75_max_ua = payload.i75_max_ua
    if payload.alpha_min is not None:
        sp.alpha_min = payload.alpha_min
    if payload.description is not None:
        sp.description = payload.description.strip()
    if payload.is_active is not None:
        sp.is_active = 1 if payload.is_active else 0
    write_audit(
        db,
        actor=user,
        action="MANAGE_SPEC",
        resource_type="product_spec",
        resource_id=sp.spec_code,
        client_ip=resolve_client_ip(request),
        detail={"op": "update"},
    )
    db.commit()
    return {"item": _serialize_spec(sp)}


@app.delete("/api/v1/specs/{spec_id}")
def delete_spec(
    spec_id: int,
    request: Request,
    admin: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sp = db.get(ProductSpec, spec_id)
    if sp is None:
        raise HTTPException(status_code=404, detail="规格模板不存在")
    code = sp.spec_code
    db.delete(sp)
    write_audit(
        db,
        actor=admin,
        action="MANAGE_SPEC",
        resource_type="product_spec",
        resource_id=code,
        client_ip=resolve_client_ip(request),
        detail={"op": "delete"},
    )
    db.commit()
    return {"ok": True}


@app.get("/api/v1/analytics/batch-yield")
def get_batch_yield(
    spec_id: int | None = Query(default=None),
    exclude_simulator: bool = Query(default=True),
    date_preset: str = Query(default="30d"),
    keyword: str = Query(default=""),
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """按批次统计氧化锌电阻片合格率（PASS/FAIL）与 U1mA / I75 离散指标。"""
    specs = db.scalars(select(ProductSpec).where(ProductSpec.is_active == 1).order_by(ProductSpec.id.asc())).all()
    explicit_spec = next((s for s in specs if s.id == spec_id), None) if spec_id is not None else None
    prefix_specs = sorted([s for s in specs if s.product_prefix], key=lambda s: len(s.product_prefix), reverse=True)

    stmt = select(TestRecord).where(TestRecord.is_deleted == 0)
    if exclude_simulator:
        stmt = stmt.where(TestRecord.run_mode != "模拟器")
    today = date.today()
    if date_preset == "today":
        stmt = stmt.where(TestRecord.tested_date == today)
    elif date_preset == "7d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=6))
    elif date_preset == "30d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=29))
    elif date_preset == "90d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=89))
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(or_(TestRecord.batch_id.like(like), TestRecord.product_id.like(like)))

    rows = db.scalars(stmt.order_by(desc(TestRecord.tested_at)).limit(5000)).all()

    def _match_spec(product_id: str) -> ProductSpec | None:
        if explicit_spec is not None:
            return explicit_spec
        pid = (product_id or "").strip().upper()
        for sp in prefix_specs:
            if pid.startswith(sp.product_prefix.upper()):
                return sp
        return None

    groups: dict[str, list[TestRecord]] = {}
    for r in rows:
        b_key = (r.batch_id or "未填批次").strip()
        groups.setdefault(b_key, []).append(r)

    summary_items = []
    for batch_key, items in groups.items():
        sample_pid = next((r.product_id for r in items if r.product_id), "")
        sp = _match_spec(sample_pid)
        total = len(items)
        valid_items = [r for r in items if r.result_state == "VALID" and r.u1ma_v is not None]
        u1_vals = [float(r.u1ma_v) for r in valid_items if r.u1ma_v is not None]
        i75_vals = [float(r.i75_ua) for r in valid_items if r.i75_ua is not None]
        alpha_vals = [float(r.alpha_val) for r in valid_items if r.alpha_val is not None]

        pass_cnt = 0
        fail_cnt = 0
        if sp is not None:
            for r in valid_items:
                u_ok = sp.u1ma_min_v <= r.u1ma_v <= sp.u1ma_max_v
                i_ok = r.i75_ua is None or r.i75_ua <= sp.i75_max_ua
                if u_ok and i_ok:
                    pass_cnt += 1
                else:
                    fail_cnt += 1

        u_avg = round(sum(u1_vals) / len(u1_vals), 2) if u1_vals else None
        u_min = round(min(u1_vals), 2) if u1_vals else None
        u_max = round(max(u1_vals), 2) if u1_vals else None
        u_std = (
            round(math.sqrt(sum((v - u_avg) ** 2 for v in u1_vals) / len(u1_vals)), 2)
            if u1_vals and u_avg is not None
            else None
        )
        i_avg = round(sum(i75_vals) / len(i75_vals), 2) if i75_vals else None
        i_max = round(max(i75_vals), 2) if i75_vals else None
        alpha_avg = round(sum(alpha_vals) / len(alpha_vals), 2) if alpha_vals else None
        cpk = None
        if sp is not None and u_avg is not None and u_std is not None and u_std > 0 and len(u1_vals) >= 2:
            cpk = round(
                min((float(sp.u1ma_max_v) - u_avg) / (3.0 * u_std), (u_avg - float(sp.u1ma_min_v)) / (3.0 * u_std)),
                2,
            )
        pass_rate = round((pass_cnt / len(valid_items)) * 100, 1) if (sp is not None and valid_items) else None

        summary_items.append({
            "batch_id": batch_key,
            "sample_product": sample_pid or "-",
            "spec_code": sp.spec_code if sp else "未匹配规格",
            "spec_window": f"{float(sp.u1ma_min_v):g}~{float(sp.u1ma_max_v):g}V / I75≤{float(sp.i75_max_ua):g}µA" if sp else "-",
            "total": total,
            "valid_count": len(valid_items),
            "pass_count": pass_cnt if sp else None,
            "fail_count": fail_cnt if sp else None,
            "pass_rate": pass_rate,
            "u1ma_avg": u_avg,
            "u1ma_min": u_min,
            "u1ma_max": u_max,
            "u1ma_std": u_std,
            "i75_avg": i_avg,
            "i75_max": i_max,
            "alpha_avg": alpha_avg,
            "cpk": cpk,
            "latest_tested_at": _fmt_dt(items[0].tested_at) if items else None,
        })

    return {
        "exclude_simulator": exclude_simulator,
        "specs": [_serialize_spec(s) for s in specs],
        "items": summary_items,
    }


# ============================================================================
# 11. 测试机台 / 设备台账（关联「人 + 机 + 料」溯源与校准周期预警）
# ============================================================================
def _serialize_device(
    d: TestDevice,
    *,
    record_count: int = 0,
    latest_tested_at: datetime | None = None,
) -> dict[str, Any]:
    today = date.today()
    days_left: int | None = None
    calib_alert = "UNSET"
    if d.next_calib_date is not None:
        days_left = (d.next_calib_date - today).days
        if days_left < 0:
            calib_alert = "OVERDUE"
        elif days_left <= 30:
            calib_alert = "SOON"
        else:
            calib_alert = "OK"
    return {
        "id": d.id,
        "device_code": d.device_code,
        "device_name": d.device_name,
        "model": d.model,
        "serial_no": d.serial_no,
        "firmware_version": d.firmware_version,
        "location": d.location,
        "owner_engineer_id": d.owner_engineer_id,
        "owner_name": d.owner.display_name if d.owner else "-",
        "last_calib_date": d.last_calib_date.strftime("%Y-%m-%d") if d.last_calib_date else "",
        "next_calib_date": d.next_calib_date.strftime("%Y-%m-%d") if d.next_calib_date else "",
        "calib_days_left": days_left,
        "calib_alert": calib_alert,
        "calib_cert_no": d.calib_cert_no,
        "status": d.status,
        "note": d.note,
        "record_count": record_count,
        "latest_tested_at": _fmt_dt(latest_tested_at),
        "updated_at": _fmt_dt(d.updated_at),
    }


@app.get("/api/v1/devices")
def list_devices(
    include_retired: bool = Query(default=False),
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(TestDevice).options(joinedload(TestDevice.owner)).order_by(TestDevice.id.asc())
    if not include_retired:
        stmt = stmt.where(TestDevice.status != "RETIRED")
    devices = db.scalars(stmt).all()

    agg_rows = db.execute(
        select(
            TestRecord.device_id,
            func.count(TestRecord.id).label("cnt"),
            func.max(TestRecord.tested_at).label("last_at"),
        )
        .where(TestRecord.is_deleted == 0, TestRecord.device_id.is_not(None))
        .group_by(TestRecord.device_id)
    ).all()
    agg_map = {int(r.device_id): (int(r.cnt), r.last_at) for r in agg_rows}

    items = []
    for d in devices:
        cnt, last_at = agg_map.get(d.id, (0, None))
        items.append(_serialize_device(d, record_count=cnt, latest_tested_at=last_at))
    return {"items": items}


@app.post("/api/v1/devices", status_code=201)
def create_device(
    payload: DeviceCreateRequest,
    request: Request,
    user: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    code = payload.device_code.strip()
    if db.scalar(select(TestDevice).where(TestDevice.device_code == code)) is not None:
        raise HTTPException(status_code=409, detail="该机台编号已存在")
    dev = TestDevice(
        device_code=code,
        device_name=payload.device_name.strip(),
        model=payload.model.strip(),
        serial_no=payload.serial_no.strip(),
        firmware_version=payload.firmware_version.strip(),
        location=payload.location.strip(),
        owner_engineer_id=payload.owner_engineer_id or user.id,
        last_calib_date=_parse_date_opt(payload.last_calib_date),
        next_calib_date=_parse_date_opt(payload.next_calib_date),
        calib_cert_no=payload.calib_cert_no.strip(),
        status=payload.status,
        note=payload.note.strip(),
    )
    db.add(dev)
    db.flush()
    write_audit(
        db,
        actor=user,
        action="MANAGE_DEVICE",
        resource_type="test_device",
        resource_id=dev.device_code,
        client_ip=resolve_client_ip(request),
        detail={"op": "create", "device_name": dev.device_name},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    dev = db.scalar(select(TestDevice).options(joinedload(TestDevice.owner)).where(TestDevice.id == dev.id))
    return {"item": _serialize_device(dev)}


@app.patch("/api/v1/devices/{device_id}")
def update_device(
    device_id: int,
    payload: DeviceUpdateRequest,
    request: Request,
    user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    dev = db.scalar(select(TestDevice).options(joinedload(TestDevice.owner)).where(TestDevice.id == device_id))
    if dev is None:
        raise HTTPException(status_code=404, detail="测试机台不存在")
    if user.role != "ADMIN" and dev.owner_engineer_id != user.id:
        raise HTTPException(status_code=403, detail="仅机台责任人或管理员可修改机台台账")
    if payload.device_name is not None:
        dev.device_name = payload.device_name.strip()
    if payload.model is not None:
        dev.model = payload.model.strip()
    if payload.serial_no is not None:
        dev.serial_no = payload.serial_no.strip()
    if payload.firmware_version is not None:
        dev.firmware_version = payload.firmware_version.strip()
    if payload.location is not None:
        dev.location = payload.location.strip()
    if payload.owner_engineer_id is not None:
        dev.owner_engineer_id = payload.owner_engineer_id if payload.owner_engineer_id > 0 else None
    if payload.last_calib_date is not None:
        dev.last_calib_date = _parse_date_opt(payload.last_calib_date)
    if payload.next_calib_date is not None:
        dev.next_calib_date = _parse_date_opt(payload.next_calib_date)
    if payload.calib_cert_no is not None:
        dev.calib_cert_no = payload.calib_cert_no.strip()
    if payload.status is not None:
        dev.status = payload.status
    if payload.note is not None:
        dev.note = payload.note.strip()
    write_audit(
        db,
        actor=user,
        action="MANAGE_DEVICE",
        resource_type="test_device",
        resource_id=dev.device_code,
        client_ip=resolve_client_ip(request),
        detail={"op": "update", "status": dev.status},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    dev = db.scalar(select(TestDevice).options(joinedload(TestDevice.owner)).where(TestDevice.id == dev.id))
    return {"item": _serialize_device(dev)}


@app.delete("/api/v1/devices/{device_id}")
def delete_device(
    device_id: int,
    request: Request,
    admin: Engineer = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    dev = db.get(TestDevice, device_id)
    if dev is None:
        raise HTTPException(status_code=404, detail="测试机台不存在")
    code = dev.device_code
    db.delete(dev)
    write_audit(
        db,
        actor=admin,
        action="MANAGE_DEVICE",
        resource_type="test_device",
        resource_id=code,
        client_ip=resolve_client_ip(request),
        detail={"op": "delete"},
    )
    db.commit()
    invalidate_caches(KEY_DASHBOARD_CACHE)
    return {"ok": True}


# ============================================================================
# 12. 质量分析图表聚合（散点合格框 / SPC趋势 / 分布直方图与批次对比 / 人员与异常帕累托 / 机台对比）
# ============================================================================
@app.get("/api/v1/analytics/charts")
def get_analytics_charts(
    date_preset: str = Query(default="30d"),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    batch_id: str = Query(default=""),
    engineer_id: int | None = Query(default=None),
    device_id: int | None = Query(default=None),
    spec_id: int | None = Query(default=None),
    exclude_simulator: bool = Query(default=True),
    keyword: str = Query(default=""),
    _user: Engineer = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    specs = db.scalars(select(ProductSpec).where(ProductSpec.is_active == 1).order_by(ProductSpec.id.asc())).all()
    explicit_spec = next((s for s in specs if s.id == spec_id), None) if spec_id is not None else None
    prefix_specs = sorted([s for s in specs if s.product_prefix], key=lambda s: len(s.product_prefix), reverse=True)

    stmt = (
        select(TestRecord)
        .options(joinedload(TestRecord.owner), joinedload(TestRecord.device))
        .where(TestRecord.is_deleted == 0)
    )
    if exclude_simulator:
        stmt = stmt.where(TestRecord.run_mode != "模拟器")

    today = date.today()
    if date_preset == "today":
        stmt = stmt.where(TestRecord.tested_date == today)
    elif date_preset == "7d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=6))
    elif date_preset == "30d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=29))
    elif date_preset == "90d":
        stmt = stmt.where(TestRecord.tested_date >= today - timedelta(days=89))

    if date_from:
        df = _parse_date_opt(date_from)
        if df:
            stmt = stmt.where(TestRecord.tested_date >= df)
    if date_to:
        dt = _parse_date_opt(date_to)
        if dt:
            stmt = stmt.where(TestRecord.tested_date <= dt)
    if batch_id.strip():
        stmt = stmt.where(TestRecord.batch_id == batch_id.strip())
    if engineer_id is not None:
        stmt = stmt.where(TestRecord.owner_engineer_id == engineer_id)
    if device_id is not None:
        stmt = stmt.where(TestRecord.device_id == device_id)
    if keyword.strip():
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                TestRecord.product_id.like(like),
                TestRecord.batch_id.like(like),
                TestRecord.note.like(like),
            )
        )

    rows = db.scalars(stmt.order_by(TestRecord.tested_at.asc(), TestRecord.id.asc()).limit(3000)).all()

    def _match_spec(product_id: str) -> ProductSpec | None:
        if explicit_spec is not None:
            return explicit_spec
        pid = (product_id or "").strip().upper()
        for sp in prefix_specs:
            if pid.startswith(sp.product_prefix.upper()):
                return sp
        return None

    # 选定主规格框（若未手动指定，则按样本中匹配最多的规格）
    active_spec = explicit_spec
    if active_spec is None and rows:
        spec_hits: dict[int, int] = {}
        for r in rows:
            sp = _match_spec(r.product_id)
            if sp is not None:
                spec_hits[sp.id] = spec_hits.get(sp.id, 0) + 1
        if spec_hits:
            best_id = max(spec_hits.items(), key=lambda kv: kv[1])[0]
            active_spec = next((s for s in specs if s.id == best_id), None)

    scatter_points: list[dict[str, Any]] = []
    spc_series: list[dict[str, Any]] = []
    u1_vals: list[float] = []
    i75_vals: list[float] = []
    alpha_vals: list[float] = []
    pass_cnt = 0
    fail_cnt = 0

    batch_map: dict[str, list[TestRecord]] = {}
    eng_map: dict[int, dict[str, Any]] = {}
    dev_map: dict[str, dict[str, Any]] = {}
    stop_reason_counts: dict[str, int] = {}

    for r in rows:
        b_key = (r.batch_id or "未填批次").strip()
        batch_map.setdefault(b_key, []).append(r)

        e_entry = eng_map.setdefault(
            r.owner_engineer_id,
            {
                "engineer_id": r.owner_engineer_id,
                "owner_name": r.owner.display_name if r.owner else "-",
                "total": 0,
                "valid": 0,
                "pass": 0,
                "eval_cnt": 0,
                "alphas": [],
            },
        )
        e_entry["total"] += 1

        d_code = r.device.device_code if r.device else "未绑定机台"
        d_name = r.device.device_name if r.device else "历史/未指定机台"
        d_entry = dev_map.setdefault(
            d_code,
            {"device_code": d_code, "device_name": d_name, "total": 0, "valid": 0, "u1s": [], "i75s": [], "alphas": []},
        )
        d_entry["total"] += 1

        is_valid = r.result_state == "VALID" and r.u1ma_v is not None
        if not is_valid:
            reason = (r.stop_reason or r.result_display or r.result_state or "未知异常").strip()
            stop_reason_counts[reason] = stop_reason_counts.get(reason, 0) + 1
            continue

        e_entry["valid"] += 1
        d_entry["valid"] += 1

        u1 = float(r.u1ma_v)
        i75 = float(r.i75_ua) if r.i75_ua is not None else None
        u01 = float(r.u01ma_v) if r.u01ma_v is not None else None
        alp = float(r.alpha_val) if r.alpha_val is not None else None

        u1_vals.append(u1)
        d_entry["u1s"].append(u1)
        if i75 is not None:
            i75_vals.append(i75)
            d_entry["i75s"].append(i75)
        if alp is not None:
            alpha_vals.append(alp)
            e_entry["alphas"].append(alp)
            d_entry["alphas"].append(alp)

        sp = active_spec or _match_spec(r.product_id)
        pt_status = "VALID"
        fail_reasons: list[str] = []
        if sp is not None:
            e_entry["eval_cnt"] += 1
            if r.u1ma_v < sp.u1ma_min_v:
                fail_reasons.append("U1mA偏低")
            elif r.u1ma_v > sp.u1ma_max_v:
                fail_reasons.append("U1mA偏高")
            if r.i75_ua is not None and r.i75_ua > sp.i75_max_ua:
                fail_reasons.append("I75超标")
            if not fail_reasons:
                pt_status = "PASS"
                pass_cnt += 1
                e_entry["pass"] += 1
            else:
                pt_status = "FAIL"
                fail_cnt += 1

        scatter_points.append({
            "id": r.id,
            "record_uid": r.record_uid,
            "product_id": r.product_id or "-",
            "batch_id": b_key,
            "owner_name": r.owner.display_name if r.owner else "-",
            "device_code": d_code,
            "u1ma_v": round(u1, 3),
            "i75_ua": round(i75, 3) if i75 is not None else None,
            "u01ma_v": round(u01, 3) if u01 is not None else None,
            "alpha_val": round(alp, 2) if alp is not None else None,
            "tested_at": _fmt_dt(r.tested_at),
            "status": pt_status,
            "fail_reason": "、".join(fail_reasons),
            "note": r.note,
        })

        spc_series.append({
            "seq": len(spc_series) + 1,
            "record_uid": r.record_uid,
            "product_id": r.product_id or "-",
            "batch_id": b_key,
            "device_code": d_code,
            "tested_at": _fmt_dt(r.tested_at),
            "u1ma_v": round(u1, 3),
            "i75_ua": round(i75, 3) if i75 is not None else None,
            "alpha_val": round(alp, 2) if alp is not None else None,
            "status": pt_status,
        })

    # SPC 均值与 ±3σ 控制线
    u_mean = round(sum(u1_vals) / len(u1_vals), 2) if u1_vals else None
    u_std = (
        round(math.sqrt(sum((v - u_mean) ** 2 for v in u1_vals) / len(u1_vals)), 3)
        if u1_vals and u_mean is not None
        else None
    )
    i_mean = round(sum(i75_vals) / len(i75_vals), 2) if i75_vals else None
    i_std = (
        round(math.sqrt(sum((v - i_mean) ** 2 for v in i75_vals) / len(i75_vals)), 3)
        if i75_vals and i_mean is not None
        else None
    )
    alp_avg = round(sum(alpha_vals) / len(alpha_vals), 2) if alpha_vals else None

    overall_cpk = None
    if active_spec is not None and u_mean is not None and u_std is not None and u_std > 0 and len(u1_vals) >= 2:
        overall_cpk = round(
            min(
                (float(active_spec.u1ma_max_v) - u_mean) / (3.0 * u_std),
                (u_mean - float(active_spec.u1ma_min_v)) / (3.0 * u_std),
            ),
            2,
        )

    # U1mA 分布直方图（8~12 桶）
    histogram: list[dict[str, Any]] = []
    if u1_vals:
        lo, hi = min(u1_vals), max(u1_vals)
        if hi - lo < 1e-6:
            histogram.append({
                "bin_start": round(lo - 1.0, 2),
                "bin_end": round(hi + 1.0, 2),
                "label": f"{lo:.1f}V",
                "count": len(u1_vals),
                "in_spec": (
                    float(active_spec.u1ma_min_v) <= lo <= float(active_spec.u1ma_max_v)
                    if active_spec
                    else True
                ),
            })
        else:
            bins = min(12, max(6, int(round(math.sqrt(len(u1_vals))))))
            step = (hi - lo) / bins
            counts = [0] * bins
            for v in u1_vals:
                idx = min(bins - 1, int((v - lo) / step))
                counts[idx] += 1
            for idx, cnt in enumerate(counts):
                b0 = lo + idx * step
                b1 = lo + (idx + 1) * step
                mid = (b0 + b1) / 2.0
                in_sp = (
                    float(active_spec.u1ma_min_v) <= mid <= float(active_spec.u1ma_max_v)
                    if active_spec
                    else True
                )
                histogram.append({
                    "bin_start": round(b0, 2),
                    "bin_end": round(b1, 2),
                    "label": f"{b0:.0f}~{b1:.0f}",
                    "count": cnt,
                    "in_spec": in_sp,
                })

    # 批次横向对比
    batch_comparison: list[dict[str, Any]] = []
    for b_key, b_rows in batch_map.items():
        valids = [r for r in b_rows if r.result_state == "VALID" and r.u1ma_v is not None]
        us = [float(r.u1ma_v) for r in valids]
        is_ = [float(r.i75_ua) for r in valids if r.i75_ua is not None]
        als = [float(r.alpha_val) for r in valids if r.alpha_val is not None]
        sp = active_spec or _match_spec(next((r.product_id for r in b_rows if r.product_id), ""))
        bp = 0
        if sp is not None:
            for r in valids:
                if sp.u1ma_min_v <= r.u1ma_v <= sp.u1ma_max_v and (r.i75_ua is None or r.i75_ua <= sp.i75_max_ua):
                    bp += 1
        bu_avg = round(sum(us) / len(us), 2) if us else None
        bu_std = round(math.sqrt(sum((x - bu_avg) ** 2 for x in us) / len(us)), 2) if us and bu_avg is not None else None
        b_cpk = None
        if sp is not None and bu_avg is not None and bu_std and len(us) >= 2:
            b_cpk = round(min((float(sp.u1ma_max_v) - bu_avg) / (3.0 * bu_std), (bu_avg - float(sp.u1ma_min_v)) / (3.0 * bu_std)), 2)
        batch_comparison.append({
            "batch_id": b_key,
            "total": len(b_rows),
            "valid": len(valids),
            "pass_count": bp if sp else None,
            "pass_rate": round((bp / len(valids)) * 100, 1) if (sp and valids) else None,
            "u1ma_avg": bu_avg,
            "u1ma_std": bu_std,
            "i75_avg": round(sum(is_) / len(is_), 2) if is_ else None,
            "alpha_avg": round(sum(als) / len(als), 2) if als else None,
            "cpk": b_cpk,
        })
    batch_comparison.sort(key=lambda x: x["total"], reverse=True)

    # 工程师工作量排行
    engineer_stats = []
    for e in eng_map.values():
        engineer_stats.append({
            "engineer_id": e["engineer_id"],
            "owner_name": e["owner_name"],
            "total": e["total"],
            "valid": e["valid"],
            "valid_rate": round((e["valid"] / e["total"]) * 100, 1) if e["total"] else 0.0,
            "pass_rate": round((e["pass"] / e["eval_cnt"]) * 100, 1) if e["eval_cnt"] else None,
            "alpha_avg": round(sum(e["alphas"]) / len(e["alphas"]), 2) if e["alphas"] else None,
        })
    engineer_stats.sort(key=lambda x: x["total"], reverse=True)

    # 机台对比
    device_stats = []
    for dv in dev_map.values():
        device_stats.append({
            "device_code": dv["device_code"],
            "device_name": dv["device_name"],
            "total": dv["total"],
            "valid": dv["valid"],
            "u1ma_avg": round(sum(dv["u1s"]) / len(dv["u1s"]), 2) if dv["u1s"] else None,
            "i75_avg": round(sum(dv["i75s"]) / len(dv["i75s"]), 2) if dv["i75s"] else None,
            "alpha_avg": round(sum(dv["alphas"]) / len(dv["alphas"]), 2) if dv["alphas"] else None,
        })
    device_stats.sort(key=lambda x: x["total"], reverse=True)

    # 异常停止原因帕累托
    stop_sorted = sorted(stop_reason_counts.items(), key=lambda kv: kv[1], reverse=True)
    stop_total = sum(v for _, v in stop_sorted)
    stop_reasons = []
    cum = 0
    for reason, cnt in stop_sorted[:10]:
        cum += cnt
        stop_reasons.append({
            "reason": reason,
            "count": cnt,
            "pct": round((cnt / stop_total) * 100, 1) if stop_total else 0.0,
            "cumulative_pct": round((cum / stop_total) * 100, 1) if stop_total else 0.0,
        })

    # 全局筛选下拉项
    all_batches = [
        b
        for b in db.scalars(
            select(TestRecord.batch_id)
            .where(TestRecord.is_deleted == 0, TestRecord.batch_id != "")
            .distinct()
            .order_by(desc(TestRecord.batch_id))
            .limit(100)
        ).all()
        if b
    ]
    all_engineers = [
        {"id": e.id, "display_name": e.display_name, "emp_code": e.emp_code}
        for e in db.scalars(select(Engineer).where(Engineer.is_active == 1).order_by(Engineer.id.asc())).all()
    ]
    all_devices = [
        {"id": d.id, "device_code": d.device_code, "device_name": d.device_name, "status": d.status}
        for d in db.scalars(select(TestDevice).order_by(TestDevice.id.asc())).all()
    ]

    valid_total = len(scatter_points)
    return {
        "summary": {
            "total": len(rows),
            "valid": valid_total,
            "valid_rate": round((valid_total / len(rows)) * 100, 1) if rows else 0.0,
            "pass_count": pass_cnt if active_spec else None,
            "fail_count": fail_cnt if active_spec else None,
            "pass_rate": round((pass_cnt / (pass_cnt + fail_cnt)) * 100, 1) if (pass_cnt + fail_cnt) > 0 else None,
            "u1ma_avg": u_mean,
            "u1ma_std": u_std,
            "i75_avg": i_mean,
            "alpha_avg": alp_avg,
            "cpk": overall_cpk,
        },
        "active_spec": _serialize_spec(active_spec) if active_spec else None,
        "spc_limits": {
            "u1ma_mean": u_mean,
            "u1ma_ucl": round(u_mean + 3.0 * u_std, 2) if (u_mean is not None and u_std is not None) else None,
            "u1ma_lcl": round(u_mean - 3.0 * u_std, 2) if (u_mean is not None and u_std is not None) else None,
            "i75_mean": i_mean,
            "i75_ucl": round(i_mean + 3.0 * i_std, 2) if (i_mean is not None and i_std is not None) else None,
        },
        "scatter_points": scatter_points,
        "spc_series": spc_series,
        "histogram": histogram,
        "batch_comparison": batch_comparison,
        "engineer_stats": engineer_stats,
        "device_stats": device_stats,
        "stop_reasons": stop_reasons,
        "filter_options": {
            "batches": all_batches,
            "engineers": all_engineers,
            "devices": all_devices,
            "specs": [_serialize_spec(s) for s in specs],
        },
    }
