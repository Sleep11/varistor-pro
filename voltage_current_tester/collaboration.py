"""本地数据记录库（SQLite3 WAL 持久化）与协作离线队列（分享待发送队列 / 反馈本地草稿箱）。

特性：
- 使用 Python 标准库 sqlite3（零外部依赖、WAL 模式防断电损坏、支持数万条本地记录毫秒级检索）；
- 首次启动自动将历史 test_records.json 无损迁移至 u1ma_local.db；
- 所有记录时间默认采自多源 NTP（阿里云/腾讯云 14 节点）权威时钟。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator, Sequence

from .paths import AppPaths
from .time_sync import global_clock

SELF_PERSON_LABEL = "我的测试"
RECEIVED_SHARES_LABEL = "收到分享"
SENT_SHARES_LABEL = "我发出的"
ALL_COLLEAGUES_LABEL = "全部同事"
HUB_TARGET_LABEL = "团队共享库"
COLLEAGUE_ENGINEERS: tuple[str, ...] = ("张工", "李工", "王工", "赵工")
DEFAULT_ENGINEERS: tuple[str, ...] = (*COLLEAGUE_ENGINEERS, ALL_COLLEAGUES_LABEL)
SHARE_PEOPLE_ROSTER: tuple[str, ...] = (
    SELF_PERSON_LABEL,
    RECEIVED_SHARES_LABEL,
    SENT_SHARES_LABEL,
    HUB_TARGET_LABEL,
    *COLLEAGUE_ENGINEERS,
    ALL_COLLEAGUES_LABEL,
)


@dataclass(frozen=True)
class ShareRecord:
    record_id: str
    created_at: str
    share_to_engineer: bool
    recipient: str
    upload_to_hub: bool
    note: str
    summary: dict[str, Any]
    source_record_id: str = ""
    status: str = "PENDING_LOCAL_QUEUE"


@dataclass(frozen=True)
class FeedbackRecord:
    record_id: str
    created_at: str
    category: str  # "data_feedback" | "software_feedback"
    tags: tuple[str, ...]
    content: str
    contact: str
    session_summary: dict[str, Any] | None
    status: str = "DRAFT_LOCAL"


def _downsample_for_archive(samples: Sequence[object], max_points: int = 600) -> list[list[float | int]]:
    items = list(samples)
    if not items:
        return []
    total = len(items)
    if total > max_points:
        step = (total - 1) / float(max_points - 1)
        picked = [items[int(round(i * step))] for i in range(max_points)]
    else:
        picked = items
    packed: list[list[float | int]] = []
    for idx, s in enumerate(picked, start=1):
        v = float(getattr(s, "voltage_v"))
        i = float(getattr(s, "current_ua"))
        out = int(getattr(s, "out", idx))
        seq = int(getattr(s, "seq", idx))
        packed.append([round(v, 4), round(i, 4), out, seq])
    return packed


def record_samples_as_objects(record: dict[str, Any]) -> list[SimpleNamespace]:
    """将归档曲线点还原为可直接送入 QtChartWidget.update_chart() 的轻量对象列表。"""
    rows = record.get("samples") or []
    result: list[SimpleNamespace] = []
    for idx, row in enumerate(rows, start=1):
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        v = float(row[0])
        i = float(row[1])
        out = int(row[2]) if len(row) > 2 else idx
        seq = int(row[3]) if len(row) > 3 else idx
        result.append(SimpleNamespace(
            voltage_v=v,
            current_ua=i,
            out=out,
            seq=seq,
            sample_id=seq,
            v_status="OK",
            i_status="OK",
            stop=None,
        ))
    return result


class CollaborationStore:
    """本地测试数据记录（SQLite3 WAL）、备注关联、分享队列与反馈草稿持久化。"""

    MAX_STORED_RECORDS = 50000

    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths
        self.db_path: Path = paths.config_dir / "u1ma_local.db"
        self.test_records_path: Path = paths.config_dir / "test_records.json"
        self.share_outbox_path: Path = paths.config_dir / "share_outbox.json"
        self.received_shares_path: Path = paths.config_dir / "received_shares.json"
        self.feedback_drafts_path: Path = paths.config_dir / "feedback_drafts.json"
        self._init_sqlite()
        self._migrate_legacy_json_if_needed()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_sqlite(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_test_records (
                    record_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    date TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    run_mode TEXT NOT NULL DEFAULT '真实串口',
                    device_code TEXT NOT NULL DEFAULT '',
                    product_id TEXT NOT NULL DEFAULT '',
                    batch_id TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    uploaded_to_hub INTEGER NOT NULL DEFAULT 0,
                    synced INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_rec_created ON local_test_records(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_local_rec_owner ON local_test_records(owner, date);
                CREATE INDEX IF NOT EXISTS idx_local_rec_synced ON local_test_records(synced, run_mode);
                CREATE INDEX IF NOT EXISTS idx_local_rec_batch ON local_test_records(batch_id, product_id);
                """
            )

    def _upsert_row(self, conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
        rid = str(rec.get("record_id") or "").strip()
        if not rid:
            return
        conn.execute(
            """
            INSERT INTO local_test_records (
                record_id, created_at, date, owner, run_mode, device_code,
                product_id, batch_id, note, uploaded_to_hub, synced, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                created_at=excluded.created_at,
                date=excluded.date,
                owner=excluded.owner,
                run_mode=excluded.run_mode,
                device_code=excluded.device_code,
                product_id=excluded.product_id,
                batch_id=excluded.batch_id,
                note=excluded.note,
                uploaded_to_hub=excluded.uploaded_to_hub,
                synced=excluded.synced,
                payload_json=excluded.payload_json
            """,
            (
                rid,
                str(rec.get("created_at") or ""),
                str(rec.get("date") or str(rec.get("created_at") or "")[:10]),
                str(rec.get("owner") or SELF_PERSON_LABEL),
                str(rec.get("run_mode") or "真实串口"),
                str(rec.get("device_code") or ""),
                str(rec.get("product_id") or ""),
                str(rec.get("batch_id") or ""),
                str(rec.get("note") or ""),
                1 if rec.get("uploaded_to_hub") else 0,
                1 if rec.get("synced") else 0,
                json.dumps(rec, ensure_ascii=False),
            ),
        )

    def _migrate_legacy_json_if_needed(self) -> None:
        """首次升级平滑导入旧版 test_records.json 至 SQLite 并备份旧文件。"""
        if not self.test_records_path.is_file():
            return
        legacy = self._read_list(self.test_records_path)
        if legacy:
            with self._connect() as conn:
                for rec in legacy:
                    if isinstance(rec, dict) and rec.get("record_id"):
                        self._upsert_row(conn, rec)
        try:
            backup = self.test_records_path.with_name("test_records.json.migrated.bak")
            if backup.exists():
                backup.unlink()
            self.test_records_path.replace(backup)
        except OSError:
            pass

    @staticmethod
    def _now_local() -> datetime:
        return global_clock.now_naive()

    @classmethod
    def _now_iso(cls) -> str:
        return cls._now_local().isoformat(timespec="seconds")

    @staticmethod
    def _read_list(path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return data if isinstance(data, list) else []

    @staticmethod
    def _write_list(path: Path, items: list[dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    # ---------------- 本地数据记录库（SQLite3 WAL 后端） ----------------

    def list_records(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        # 同秒归档时用 rowid 保证「最新」稳定，避免分享页偶发选中旧记录
        sql = "SELECT payload_json FROM local_test_records ORDER BY created_at DESC, rowid DESC"
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (int(limit),)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                obj = json.loads(row["payload_json"])
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
        return out

    def total_record_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM local_test_records").fetchone()
            return int(row["cnt"]) if row else 0

    def get_record(self, record_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM local_test_records WHERE record_id = ?",
                (str(record_id or ""),),
            ).fetchone()
        if not row:
            return None
        try:
            obj = json.loads(row["payload_json"])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None

    def save_test_record(
        self,
        *,
        product_id: str,
        batch_id: str,
        note: str,
        u1ma_v: float | None,
        v75_v: float | None,
        i75_ua: float | None,
        limit_ua: float,
        standard_run: bool,
        result_state: str,
        result_display: str,
        stop_reason: str,
        safety: str,
        session: str,
        axis_mode: str,
        samples: Sequence[object],
        owner: str = SELF_PERSON_LABEL,
        run_mode: str = "真实串口",
        u01ma_v: float | None = None,
        alpha_val: float | None = None,
        device_code: str = "",
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        now = created_at or self._now_local()
        ts_status = global_clock.status()
        record: dict[str, Any] = {
            "record_id": uuid.uuid4().hex[:12].upper(),
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "date": now.strftime("%Y-%m-%d"),
            "time_source": ts_status.label_short(),
            "owner": owner or SELF_PERSON_LABEL,
            "run_mode": str(run_mode or "真实串口"),
            "device_code": str(device_code or "").strip(),
            "product_id": str(product_id or "").strip(),
            "batch_id": str(batch_id or "").strip(),
            "note": str(note or "").strip(),
            "u1ma_v": None if u1ma_v is None else round(float(u1ma_v), 4),
            "u01ma_v": None if u01ma_v is None else round(float(u01ma_v), 4),
            "alpha_val": None if alpha_val is None else round(float(alpha_val), 4),
            "v75_v": None if v75_v is None else round(float(v75_v), 4),
            "i75_ua": None if i75_ua is None else round(float(i75_ua), 4),
            "limit_ua": float(limit_ua),
            "standard_run": bool(standard_run),
            "result_state": str(result_state or ""),
            "result_display": str(result_display or ""),
            "stop_reason": str(stop_reason or ""),
            "safety": str(safety or ""),
            "session": str(session or "-"),
            "axis_mode": str(axis_mode or "电流-电压"),
            "sample_count": len(samples),
            "samples": _downsample_for_archive(samples),
            "shared_to": [],
            "uploaded_to_hub": False,
            "synced": False,
        }
        with self._connect() as conn:
            self._upsert_row(conn, record)
            conn.execute(
                """
                DELETE FROM local_test_records
                WHERE record_id NOT IN (
                    SELECT record_id FROM local_test_records ORDER BY created_at DESC, rowid DESC LIMIT ?
                )
                """,
                (self.MAX_STORED_RECORDS,),
            )
        return record

    def update_record_note(self, record_id: str, note: str) -> dict[str, Any] | None:
        item = self.get_record(record_id)
        if item is None:
            return None
        item["note"] = str(note or "").strip()
        with self._connect() as conn:
            self._upsert_row(conn, item)
        return item

    def share_record(
        self,
        *,
        record_id: str,
        share_to_engineer: bool,
        recipient: str,
        upload_to_hub: bool,
        note: str | None = None,
        share_note: str | None = None,
    ) -> tuple[dict[str, Any] | None, ShareRecord, int]:
        target = self.get_record(record_id)
        if target is not None:
            if note is not None and share_note is None:
                target["note"] = str(note).strip()
            shared_to = list(target.get("shared_to") or [])
            if share_to_engineer and recipient:
                if recipient not in shared_to:
                    shared_to.append(recipient)
            target["shared_to"] = shared_to
            if upload_to_hub:
                target["uploaded_to_hub"] = True
            with self._connect() as conn:
                self._upsert_row(conn, target)

        summary = {
            "product_id": (target.get("product_id") or "未填写") if target else "未填写",
            "batch_id": (target.get("batch_id") or "未填写") if target else "未填写",
            "u1ma_v": (
                f"{target['u1ma_v']:.2f} V"
                if target and target.get("u1ma_v") is not None
                else "-"
            ),
            "i75_ua": (
                f"{target['i75_ua']:.2f} µA"
                if target and target.get("i75_ua") is not None
                else "-"
            ),
            "result_display": target.get("result_display", "-") if target else "-",
            "session": target.get("session", "-") if target else "-",
            "time": target.get("created_at", self._now_iso()) if target else self._now_iso(),
        }
        effective_msg = (
            str(share_note).strip()
            if share_note is not None
            else (target.get("note", "") if target else str(note or ""))
        )
        share_rec, total = self.enqueue_share(
            share_to_engineer=share_to_engineer,
            recipient=recipient,
            upload_to_hub=upload_to_hub,
            note=effective_msg,
            summary=summary,
            source_record_id=record_id,
        )
        return target, share_rec, total

    def save_received_shares(self, shares: Sequence[dict[str, Any]]) -> None:
        self._write_list(self.received_shares_path, [dict(x) for x in shares])

    def list_received_shares(self) -> list[dict[str, Any]]:
        return self._read_list(self.received_shares_path)

    def get_received_share_for_record(self, record_id: str) -> dict[str, Any] | None:
        for s in self.list_received_shares():
            if str(s.get("record_uid") or "") == record_id:
                return s
        return None

    def mark_received_share_read(self, share_id: int) -> None:
        items = self.list_received_shares()
        changed = False
        for item in items:
            if int(item.get("id") or 0) == int(share_id) and item.get("read_status") == "UNREAD":
                item["read_status"] = "ACKNOWLEDGED"
                changed = True
        if changed:
            self._write_list(self.received_shares_path, items)

    def find_record_by_session(self, session: str, sample_count: int) -> dict[str, Any] | None:
        """按 SESSION 与采样点数防重，防止同一轮首页测试被重复收录。"""
        sess = str(session or "").strip()
        if not sess or sess == "-":
            return None
        for item in self.list_records(limit=50):
            if str(item.get("session") or "") == sess and int(item.get("sample_count") or 0) == int(sample_count):
                return item
        return None

    def get_colleague_share_counts(self, colleague: str, *, exclude_simulator: bool = False) -> tuple[int, int]:
        """返回 (TA分享给我的数量, 我分享给TA的数量)，让左侧人员旁数字含义绝对清晰。"""
        name = str(colleague or "").strip()
        items = self.list_records()
        rec_by_id = {str(r.get("record_id") or ""): r for r in items}
        recv_uids: set[str] = set()
        for s in self.list_received_shares():
            sender = str(s.get("sender_name") or "").strip()
            uid = str(s.get("record_uid") or "").strip()
            if sender == name and uid:
                rec = rec_by_id.get(uid)
                if exclude_simulator and rec and str(rec.get("run_mode") or "") == "模拟器":
                    continue
                recv_uids.add(uid)
        sent_cnt = 0
        for r in items:
            if exclude_simulator and str(r.get("run_mode") or "") == "模拟器":
                continue
            if str(r.get("owner") or "") in (SELF_PERSON_LABEL, "我自己"):
                shared_to = list(r.get("shared_to") or [])
                if name in shared_to or ALL_COLLEAGUES_LABEL in shared_to:
                    sent_cnt += 1
        return len(recv_uids), sent_cnt

    def query_records(
        self,
        *,
        person: str = SELF_PERSON_LABEL,
        keyword: str = "",
        date_filter: str = "",
        exclude_simulator: bool = False,
        colleague_direction: str = "all",
    ) -> list[dict[str, Any]]:
        items = self.list_records()
        received_shares = self.list_received_shares()
        received_uids = {
            str(s.get("record_uid") or "")
            for s in received_shares
            if str(s.get("record_uid") or "")
        }
        received_from_map: dict[str, set[str]] = {}
        for s in received_shares:
            uid = str(s.get("record_uid") or "").strip()
            sender = str(s.get("sender_name") or "").strip()
            if uid and sender:
                received_from_map.setdefault(sender, set()).add(uid)
        kw = str(keyword or "").strip().lower()
        df = str(date_filter or "").strip()
        today = self._now_local().date()
        result: list[dict[str, Any]] = []
        for item in items:
            if exclude_simulator and str(item.get("run_mode") or "") == "模拟器":
                continue
            if not self._matches_person(
                item,
                person,
                received_uids=received_uids,
                received_from_map=received_from_map,
                colleague_direction=colleague_direction,
            ):
                continue
            if not self._matches_date(item, df, today):
                continue
            if kw and not self._matches_keyword(item, kw):
                continue
            result.append(item)
        return result

    @staticmethod
    def _matches_person(
        item: dict[str, Any],
        person: str,
        *,
        received_uids: set[str] | None = None,
        received_from_map: dict[str, set[str]] | None = None,
        colleague_direction: str = "all",
    ) -> bool:
        p = str(person or SELF_PERSON_LABEL).strip()
        owner = str(item.get("owner") or SELF_PERSON_LABEL)
        is_mine = owner in (SELF_PERSON_LABEL, "我自己")
        shared_to = list(item.get("shared_to") or [])
        rid = str(item.get("record_id") or "")
        if p in (SELF_PERSON_LABEL, "我自己"):
            return is_mine
        if p == RECEIVED_SHARES_LABEL:
            return bool(received_uids and rid in received_uids)
        if p == SENT_SHARES_LABEL:
            return is_mine and bool(shared_to)
        if p in (HUB_TARGET_LABEL, "总后台"):
            return bool(item.get("uploaded_to_hub"))
        if p == ALL_COLLEAGUES_LABEL:
            return bool(shared_to) or not is_mine
        # 某位具体同事：精确支持「TA发给我的 / 我发给TA的 / 全部互动」
        from_colleague = bool(received_from_map and rid in received_from_map.get(p, set()))
        sent_to_colleague = is_mine and (p in shared_to or ALL_COLLEAGUES_LABEL in shared_to)
        if colleague_direction == "from_them":
            return from_colleague
        if colleague_direction == "sent_to_them":
            return sent_to_colleague
        return from_colleague or sent_to_colleague or owner == p

    @staticmethod
    def _matches_date(item: dict[str, Any], date_filter: str, today) -> bool:
        if not date_filter or date_filter == "全部日期":
            return True
        raw_date = str(item.get("date") or str(item.get("created_at") or "")[:10])
        if date_filter == "今天":
            return raw_date == today.strftime("%Y-%m-%d")
        if date_filter == "近 7 天":
            cutoff = (today - timedelta(days=6)).strftime("%Y-%m-%d")
            return raw_date >= cutoff
        if date_filter == "近 30 天":
            cutoff = (today - timedelta(days=29)).strftime("%Y-%m-%d")
            return raw_date >= cutoff
        return date_filter in raw_date

    @staticmethod
    def _matches_keyword(item: dict[str, Any], keyword_lower: str) -> bool:
        haystack = " ".join((
            str(item.get("product_id") or ""),
            str(item.get("batch_id") or ""),
            str(item.get("device_code") or ""),
            str(item.get("note") or ""),
            str(item.get("record_id") or ""),
            str(item.get("owner") or ""),
            str(item.get("created_at") or ""),
            str(item.get("session") or ""),
            str(item.get("result_display") or ""),
            " ".join(str(x) for x in (item.get("shared_to") or ())),
        )).lower()
        return keyword_lower in haystack

    def count_for_person(self, person: str) -> int:
        return len(self.query_records(person=person))

    def merge_remote_records(self, remote_items: Sequence[dict[str, Any]], *, current_user_name: str = "") -> int:
        """将服务端拉取的记录按 record_uid 合并入本地 SQLite（保留本地已缓存的采样曲线）。"""
        merged_count = 0
        with self._connect() as conn:
            for r in remote_items:
                uid = str(r.get("record_uid") or r.get("record_id") or "").strip()
                if not uid:
                    continue
                row = conn.execute(
                    "SELECT payload_json FROM local_test_records WHERE record_id = ?",
                    (uid,),
                ).fetchone()
                base: dict[str, Any] = {}
                if row:
                    try:
                        parsed = json.loads(row["payload_json"])
                        if isinstance(parsed, dict):
                            base = parsed
                    except json.JSONDecodeError:
                        pass
                owner_raw = str(r.get("owner_name") or "").strip()
                owner_mapped = (
                    SELF_PERSON_LABEL
                    if (current_user_name and owner_raw == current_user_name)
                    else (owner_raw or SELF_PERSON_LABEL)
                )
                tested_at = str(r.get("tested_at") or r.get("created_at") or "")
                base.update({
                    "record_id": uid,
                    "created_at": tested_at,
                    "date": str(r.get("tested_date") or tested_at[:10]),
                    "owner": owner_mapped,
                    "owner_display": owner_raw or owner_mapped,
                    "product_id": str(r.get("product_id") or ""),
                    "batch_id": str(r.get("batch_id") or ""),
                    "note": str(r.get("note") or ""),
                    "u1ma_v": r.get("u1ma_v"),
                    "u01ma_v": r.get("u01ma_v"),
                    "alpha_val": r.get("alpha_val"),
                    "v75_v": r.get("v75_v"),
                    "i75_ua": r.get("i75_ua"),
                    "device_code": str(r.get("device_code") or base.get("device_code") or "").strip(),
                    "limit_ua": float(r.get("limit_ua") or 1000.0),
                    "standard_run": bool(r.get("standard_run", True)),
                    "result_state": str(r.get("result_state") or ""),
                    "result_display": str(r.get("result_display") or ""),
                    "stop_reason": str(r.get("stop_reason") or ""),
                    "safety": str(r.get("safety_state") or r.get("safety") or ""),
                    "session": str(r.get("session_code") or r.get("session") or "-"),
                    "run_mode": str(r.get("run_mode") or "真实串口"),
                    "axis_mode": str(r.get("axis_mode") or "电流-电压"),
                    "sample_count": int(r.get("sample_count") or len(base.get("samples") or ())),
                    "shared_to": list(r.get("shared_to") or base.get("shared_to") or []),
                    "uploaded_to_hub": bool(r.get("uploaded_to_hub", False)),
                    "synced": True,
                })
                if "samples" in r and isinstance(r.get("samples"), list):
                    base["samples"] = r["samples"]
                elif "samples" not in base:
                    base["samples"] = []
                self._upsert_row(conn, base)
                merged_count += 1
        return merged_count

    def mark_record_synced(self, record_id: str) -> None:
        item = self.get_record(record_id)
        if item is not None and not item.get("synced"):
            item["synced"] = True
            with self._connect() as conn:
                self._upsert_row(conn, item)

    def unsynced_records(self, *, include_simulator: bool = False, limit: int = 20) -> list[dict[str, Any]]:
        sql = "SELECT payload_json FROM local_test_records WHERE synced = 0"
        params: list[Any] = []
        if not include_simulator:
            sql += " AND run_mode != ?"
            params.append("模拟器")
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                obj = json.loads(row["payload_json"])
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
        return out

    def update_record_samples(
        self, record_id: str, samples: Sequence[Any], sample_count: int | None = None
    ) -> dict[str, Any] | None:
        item = self.get_record(record_id)
        if item is None:
            return None
        item["samples"] = list(samples)
        if sample_count is not None:
            item["sample_count"] = int(sample_count)
        item["synced"] = True
        with self._connect() as conn:
            self._upsert_row(conn, item)
        return item

    # ---------------- 分享待发送队列与反馈草稿箱 ----------------

    def enqueue_share(
        self,
        *,
        share_to_engineer: bool,
        recipient: str,
        upload_to_hub: bool,
        note: str,
        summary: dict[str, Any],
        source_record_id: str = "",
    ) -> tuple[ShareRecord, int]:
        record = ShareRecord(
            record_id=uuid.uuid4().hex[:12].upper(),
            created_at=self._now_iso(),
            share_to_engineer=bool(share_to_engineer),
            recipient=str(recipient or "").strip(),
            upload_to_hub=bool(upload_to_hub),
            note=str(note or "").strip(),
            summary=dict(summary),
            source_record_id=str(source_record_id or ""),
        )
        items = self._read_list(self.share_outbox_path)
        items.append(asdict(record))
        self._write_list(self.share_outbox_path, items)
        return record, len(items)

    def list_shares(self) -> list[dict[str, Any]]:
        return self._read_list(self.share_outbox_path)

    def pending_shares(self) -> list[dict[str, Any]]:
        return [x for x in self.list_shares() if x.get("status") != "SYNCED"]

    def mark_share_synced(self, share_record_id: str) -> None:
        items = self._read_list(self.share_outbox_path)
        changed = False
        for item in items:
            if item.get("record_id") == share_record_id and item.get("status") != "SYNCED":
                item["status"] = "SYNCED"
                changed = True
        if changed:
            self._write_list(self.share_outbox_path, items)

    def save_feedback_draft(
        self,
        *,
        category: str,
        tags: tuple[str, ...],
        content: str,
        contact: str,
        session_summary: dict[str, Any] | None,
    ) -> tuple[FeedbackRecord, int]:
        record = FeedbackRecord(
            record_id=uuid.uuid4().hex[:12].upper(),
            created_at=self._now_iso(),
            category=category,
            tags=tuple(tags),
            content=str(content or "").strip(),
            contact=str(contact or "").strip(),
            session_summary=dict(session_summary) if session_summary is not None else None,
        )
        items = self._read_list(self.feedback_drafts_path)
        items.append(asdict(record))
        self._write_list(self.feedback_drafts_path, items)
        return record, len(items)

    def list_feedback_drafts(self) -> list[dict[str, Any]]:
        return self._read_list(self.feedback_drafts_path)

    def pending_feedbacks(self) -> list[dict[str, Any]]:
        return [x for x in self.list_feedback_drafts() if x.get("status") != "SYNCED"]

    def mark_feedback_synced(self, feedback_record_id: str) -> None:
        items = self._read_list(self.feedback_drafts_path)
        changed = False
        for item in items:
            if item.get("record_id") == feedback_record_id and item.get("status") != "SYNCED":
                item["status"] = "SYNCED"
                changed = True
        if changed:
            self._write_list(self.feedback_drafts_path, items)
