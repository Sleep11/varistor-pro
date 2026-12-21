"""SQLAlchemy 2.0 ORM 模型定义（与 mysql/init/01_schema_and_seed.sql 一一对应）。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.mysql import BIGINT, INTEGER, MEDIUMTEXT, TINYINT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


class Engineer(Base):
    __tablename__ = "sys_engineers"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    emp_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(Enum("ADMIN", "ENGINEER", "VIEWER"), nullable=False, default="ENGINEER")
    department: Mapped[str] = mapped_column(String(64), nullable=False, default="高压测试组")
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_active: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=1)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class TestDevice(Base):
    __tablename__ = "test_devices"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    device_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    device_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    serial_no: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    firmware_version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    location: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    owner_engineer_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    last_calib_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_calib_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    calib_cert_no: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(
        Enum("ACTIVE", "MAINTENANCE", "CALIB_DUE", "RETIRED"), nullable=False, default="ACTIVE"
    )
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    owner: Mapped[Engineer | None] = relationship("Engineer", foreign_keys=[owner_engineer_id])


class TestRecord(Base):
    __tablename__ = "test_records"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    record_uid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    owner_engineer_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    product_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    batch_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    u1ma_v: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    u01ma_v: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    alpha_val: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    v75_v: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    i75_ua: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    device_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("test_devices.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    limit_ua: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False, default=Decimal("1000.0000"))
    standard_run: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=1)
    result_state: Mapped[str] = mapped_column(String(32), nullable=False, default="INVALID")
    result_display: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    stop_reason: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    safety_state: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    session_code: Mapped[str] = mapped_column(String(64), nullable=False, default="-")
    protocol_version: Mapped[str] = mapped_column(String(16), nullable=False, default="0.3")
    software_version: Mapped[str] = mapped_column(String(32), nullable=False, default="3.1.0")
    run_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="真实串口")
    axis_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="电流-电压")
    sample_count: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, default=0)
    uploaded_to_hub: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=0)
    tested_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    tested_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_deleted: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    owner: Mapped[Engineer] = relationship("Engineer", foreign_keys=[owner_engineer_id])
    device: Mapped[TestDevice | None] = relationship("TestDevice", foreign_keys=[device_id])
    curve: Mapped["TestRecordCurve | None"] = relationship(
        "TestRecordCurve", back_populates="record", uselist=False, cascade="all, delete-orphan"
    )
    shares: Mapped[list["RecordShare"]] = relationship(
        "RecordShare", back_populates="record", cascade="all, delete-orphan"
    )
    note_history: Mapped[list["RecordNoteHistory"]] = relationship(
        "RecordNoteHistory", back_populates="record", cascade="all, delete-orphan"
    )


class TestRecordCurve(Base):
    __tablename__ = "test_record_curves"

    record_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("test_records.id", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    )
    point_count: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, default=0)
    max_voltage_v: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    max_current_ua: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    samples_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    record: Mapped[TestRecord] = relationship("TestRecord", back_populates="curve")


class RecordShare(Base):
    __tablename__ = "record_shares"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    share_uid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    record_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("test_records.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
    )
    sender_engineer_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    target_type: Mapped[str] = mapped_column(Enum("ENGINEER", "ALL_COLLEAGUES", "HUB"), nullable=False)
    recipient_engineer_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=True,
    )
    share_note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    read_status: Mapped[str] = mapped_column(Enum("UNREAD", "READ", "ACKNOWLEDGED"), nullable=False, default="UNREAD")
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    record: Mapped[TestRecord] = relationship("TestRecord", back_populates="shares")
    sender: Mapped[Engineer] = relationship("Engineer", foreign_keys=[sender_engineer_id])
    recipient: Mapped[Engineer | None] = relationship("Engineer", foreign_keys=[recipient_engineer_id])


class RecordNoteHistory(Base):
    __tablename__ = "record_note_history"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    record_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("test_records.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
    )
    editor_engineer_id: Mapped[int] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="RESTRICT", onupdate="CASCADE"),
        nullable=False,
    )
    old_note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    new_note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    record: Mapped[TestRecord] = relationship("TestRecord", back_populates="note_history")
    editor: Mapped[Engineer] = relationship("Engineer", foreign_keys=[editor_engineer_id])


class FeedbackItem(Base):
    __tablename__ = "feedback_items"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    feedback_uid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    category: Mapped[str] = mapped_column(Enum("data_feedback", "software_feedback"), nullable=False)
    record_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("test_records.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    submitter_engineer_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    tags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    contact: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    session_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    attachment_data: Mapped[str | None] = mapped_column(MEDIUMTEXT, nullable=True)
    status: Mapped[str] = mapped_column(
        Enum("OPEN", "IN_REVIEW", "RESOLVED", "CLOSED"), nullable=False, default="OPEN"
    )
    handler_engineer_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    reply_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    record: Mapped[TestRecord | None] = relationship("TestRecord", foreign_keys=[record_id])
    submitter: Mapped[Engineer | None] = relationship("Engineer", foreign_keys=[submitter_engineer_id])
    handler: Mapped[Engineer | None] = relationship("Engineer", foreign_keys=[handler_engineer_id])


class AppRelease(Base):
    __tablename__ = "app_releases"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(16), nullable=False, default="0.3")
    channel: Mapped[str] = mapped_column(Enum("stable", "beta"), nullable=False, default="stable")
    force_update: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=0)
    download_url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    changelog: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=1)
    published_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    actor_engineer_id: Mapped[int | None] = mapped_column(
        BIGINT(unsigned=True),
        ForeignKey("sys_engineers.id", ondelete="SET NULL", onupdate="CASCADE"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    client_ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    actor: Mapped[Engineer | None] = relationship("Engineer", foreign_keys=[actor_engineer_id])


class ProductSpec(Base):
    __tablename__ = "product_specs"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    spec_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    product_prefix: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    u1ma_min_v: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    u1ma_max_v: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    i75_max_ua: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    alpha_min: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    is_active: Mapped[int] = mapped_column(TINYINT(1), nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
