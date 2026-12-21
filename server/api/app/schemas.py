"""Pydantic v2 请求与响应数据契约。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class SsoExchangeRequest(BaseModel):
    ticket: str = Field(..., min_length=16, max_length=128)


class EngineerCreateRequest(BaseModel):
    emp_code: str = Field(..., min_length=2, max_length=32)
    username: str = Field(..., min_length=2, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)
    role: str = Field(default="ENGINEER", pattern="^(ADMIN|ENGINEER|VIEWER)$")
    department: str = Field(default="高压测试组", max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)


class EngineerUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    role: str | None = Field(default=None, pattern="^(ADMIN|ENGINEER|VIEWER)$")
    department: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    is_active: bool | None = None
    reset_password: str | None = Field(default=None, min_length=6, max_length=128)


class TestRecordUpsertRequest(BaseModel):
    record_uid: str | None = Field(default=None, max_length=36)
    owner_name: str | None = Field(default=None, max_length=64)
    product_id: str = Field(default="", max_length=128)
    batch_id: str = Field(default="", max_length=128)
    note: str = Field(default="", max_length=1000)
    u1ma_v: Decimal | None = None
    u01ma_v: Decimal | None = None
    alpha_val: Decimal | None = None
    v75_v: Decimal | None = None
    i75_ua: Decimal | None = None
    device_code: str | None = Field(default=None, max_length=64)
    device_name: str | None = Field(default=None, max_length=128)
    limit_ua: Decimal = Field(default=Decimal("1000.0000"))
    standard_run: bool = True
    result_state: str = Field(default="INVALID", max_length=32)
    result_display: str = Field(default="", max_length=64)
    stop_reason: str = Field(default="", max_length=128)
    safety_state: str = Field(default="", max_length=32)
    session_code: str = Field(default="-", max_length=64)
    protocol_version: str = Field(default="0.3", max_length=16)
    software_version: str = Field(default="3.1.0", max_length=32)
    run_mode: str = Field(default="真实串口", max_length=32)
    axis_mode: str = Field(default="电流-电压", max_length=32)
    sample_count: int = Field(default=0, ge=0)
    samples: list[list[float | int]] = Field(default_factory=list)
    uploaded_to_hub: bool = False
    tested_at: str | None = None


class RecordNoteUpdateRequest(BaseModel):
    note: str = Field(default="", max_length=1000)


class ShareCreateRequest(BaseModel):
    share_uid: str | None = Field(default=None, max_length=36)
    record_uid: str | None = Field(default=None, max_length=36)
    record_id: int | None = None
    share_to_engineer: bool = True
    recipient: str = Field(default="", max_length=64)
    upload_to_hub: bool = False
    note: str | None = Field(default=None, max_length=1000)
    share_note: str | None = Field(default=None, max_length=1000)


class BatchShareCreateRequest(BaseModel):
    record_uids: list[str] = Field(..., min_length=1, max_length=100)
    recipients: list[str] = Field(default_factory=list, max_length=50)
    upload_to_hub: bool = False
    share_note: str = Field(default="", max_length=1000)


class ProductSpecCreateRequest(BaseModel):
    spec_code: str = Field(..., min_length=1, max_length=64)
    product_prefix: str = Field(default="", max_length=64)
    u1ma_min_v: Decimal = Field(..., ge=0)
    u1ma_max_v: Decimal = Field(..., gt=0)
    i75_max_ua: Decimal = Field(..., ge=0)
    alpha_min: Decimal | None = Field(default=None, ge=0)
    description: str = Field(default="", max_length=255)
    is_active: bool = True


class ProductSpecUpdateRequest(BaseModel):
    product_prefix: str | None = Field(default=None, max_length=64)
    u1ma_min_v: Decimal | None = Field(default=None, ge=0)
    u1ma_max_v: Decimal | None = Field(default=None, gt=0)
    i75_max_ua: Decimal | None = Field(default=None, ge=0)
    alpha_min: Decimal | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None


class ShareStatusUpdateRequest(BaseModel):
    read_status: str = Field(..., pattern="^(UNREAD|READ|ACKNOWLEDGED)$")


class FeedbackCreateRequest(BaseModel):
    feedback_uid: str | None = Field(default=None, max_length=36)
    category: str = Field(..., pattern="^(data_feedback|software_feedback)$")
    record_uid: str | None = Field(default=None, max_length=36)
    record_id: int | None = None
    tags: list[str] = Field(default_factory=list)
    content: str = Field(..., min_length=1, max_length=5000)
    contact: str = Field(default="", max_length=128)
    session_summary: dict[str, Any] | None = None
    attachment_data: str | None = Field(default=None, max_length=4_500_000)


class FeedbackUpdateRequest(BaseModel):
    status: str = Field(..., pattern="^(OPEN|IN_REVIEW|RESOLVED|CLOSED)$")
    reply_note: str | None = Field(default=None, max_length=5000)


class ReleaseCreateRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=32)
    protocol_version: str = Field(default="0.3", max_length=16)
    channel: str = Field(default="stable", pattern="^(stable|beta)$")
    force_update: bool = False
    download_url: str = Field(default="", max_length=512)
    sha256: str = Field(default="", max_length=64)
    changelog: str = Field(..., min_length=1, max_length=5000)
    is_active: bool = True


class DeviceCreateRequest(BaseModel):
    device_code: str = Field(..., min_length=1, max_length=64)
    device_name: str = Field(..., min_length=1, max_length=128)
    model: str = Field(default="", max_length=64)
    serial_no: str = Field(default="", max_length=64)
    firmware_version: str = Field(default="", max_length=32)
    location: str = Field(default="", max_length=128)
    owner_engineer_id: int | None = None
    last_calib_date: str | None = None
    next_calib_date: str | None = None
    calib_cert_no: str = Field(default="", max_length=64)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|MAINTENANCE|CALIB_DUE|RETIRED)$")
    note: str = Field(default="", max_length=500)


class DeviceUpdateRequest(BaseModel):
    device_name: str | None = Field(default=None, min_length=1, max_length=128)
    model: str | None = Field(default=None, max_length=64)
    serial_no: str | None = Field(default=None, max_length=64)
    firmware_version: str | None = Field(default=None, max_length=32)
    location: str | None = Field(default=None, max_length=128)
    owner_engineer_id: int | None = None
    last_calib_date: str | None = None
    next_calib_date: str | None = None
    calib_cert_no: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, pattern="^(ACTIVE|MAINTENANCE|CALIB_DUE|RETIRED)$")
    note: str | None = Field(default=None, max_length=500)
