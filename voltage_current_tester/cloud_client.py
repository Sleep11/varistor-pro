"""HV-VI-Tector 桌面端与协作总后台（Docker MySQL + Redis + FastAPI）HTTP 客户端。

纯 Python 标准库实现（零新增第三方依赖），短超时不阻塞 UI；
支持账号密码登录（Redis Bearer Token）、工程师名单拉取、云端测试记录与曲线同步、
分享流转、反馈提交与检查更新；离线或未登录时由调用方自动降级至本地队列。
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class CloudResult:
    ok: bool
    status_code: int = 0
    data: dict[str, Any] | None = None
    error: str = ""
    latency_ms: int = 0


class CloudBackendClient:
    """轻量级 REST API v1 客户端（优先 Bearer Token，兼容 X-Desktop-Api-Key）。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        engineer_name: str = "",
        bearer_token: str = "",
        timeout: float = 4.0,
    ) -> None:
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.api_key = str(api_key or "").strip()
        self.engineer_name = str(engineer_name or "").strip()
        self.bearer_token = str(bearer_token or "").strip()
        self.timeout = max(0.5, float(timeout))

    @property
    def has_auth(self) -> bool:
        return bool(self.bearer_token or self.api_key)

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
        }
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        elif self.api_key:
            headers["X-Desktop-Api-Key"] = self.api_key
        if self.engineer_name:
            headers["X-Engineer-Name"] = urllib.parse.quote(self.engineer_name, safe="")
        return headers

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> CloudResult:
        if not self.base_url:
            return CloudResult(ok=False, error="未配置服务器地址")
        url = f"{self.base_url}{path}"
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url=url, data=body, headers=self._headers(), method=method.upper())
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw else {}
                ms = int((time.perf_counter() - t0) * 1000)
                return CloudResult(
                    ok=True,
                    status_code=int(resp.status),
                    data=data if isinstance(data, dict) else {"data": data},
                    latency_ms=ms,
                )
        except urllib.error.HTTPError as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            try:
                err_raw = exc.read().decode("utf-8", errors="replace")
                err_obj = json.loads(err_raw) if err_raw else {}
                detail = err_obj.get("detail") or err_obj.get("message") or err_raw
            except Exception:
                detail = str(exc)
            return CloudResult(ok=False, status_code=int(exc.code), error=str(detail), latency_ms=ms)
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return CloudResult(ok=False, error=str(exc), latency_ms=ms)

    # ---------------- 认证与会话 ----------------

    def health(self) -> CloudResult:
        return self._request("GET", "/api/v1/health")

    def login(self, username: str, password: str) -> CloudResult:
        return self._request(
            "POST",
            "/api/v1/auth/login",
            {"username": str(username or "").strip(), "password": str(password or "")},
        )

    def me(self) -> CloudResult:
        return self._request("GET", "/api/v1/auth/me")

    def logout(self) -> CloudResult:
        return self._request("POST", "/api/v1/auth/logout")

    def change_password(self, old_password: str, new_password: str) -> CloudResult:
        return self._request(
            "POST",
            "/api/v1/auth/change-password",
            {"old_password": old_password, "new_password": new_password},
        )

    def create_sso_ticket(self) -> CloudResult:
        """申请 30 秒一次性免登票据，供「我的数据」直达网页总后台换取独立浏览器会话。"""
        return self._request("POST", "/api/v1/auth/sso-ticket", {})

    # ---------------- 人员、记录与曲线 ----------------

    def list_engineers(self) -> CloudResult:
        return self._request("GET", "/api/v1/engineers")

    def list_devices(self) -> CloudResult:
        return self._request("GET", "/api/v1/devices")

    def list_records(
        self,
        *,
        scope: str = "all",
        person: str = "",
        keyword: str = "",
        date_preset: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> CloudResult:
        params: dict[str, Any] = {"scope": scope, "page": page, "page_size": page_size}
        if person:
            params["person"] = person
        if keyword:
            params["keyword"] = keyword
        if date_preset:
            params["date_preset"] = date_preset
        return self._request("GET", f"/api/v1/records?{urllib.parse.urlencode(params)}")

    def get_record_detail(self, record_uid: str) -> CloudResult:
        return self._request("GET", f"/api/v1/records/{urllib.parse.quote(record_uid)}")

    def upsert_record(self, record: dict[str, Any], *, run_mode: str = "真实串口") -> CloudResult:
        payload = {
            "record_uid": str(record.get("record_id") or record.get("record_uid") or ""),
            "owner_name": self.engineer_name or str(record.get("owner") or ""),
            "product_id": str(record.get("product_id") or ""),
            "batch_id": str(record.get("batch_id") or ""),
            "note": str(record.get("note") or ""),
            "u1ma_v": record.get("u1ma_v"),
            "u01ma_v": record.get("u01ma_v"),
            "alpha_val": record.get("alpha_val"),
            "v75_v": record.get("v75_v"),
            "i75_ua": record.get("i75_ua"),
            "device_code": str(record.get("device_code") or "").strip() or None,
            "limit_ua": record.get("limit_ua", 1000.0),
            "standard_run": bool(record.get("standard_run", True)),
            "result_state": str(record.get("result_state") or "INVALID"),
            "result_display": str(record.get("result_display") or ""),
            "stop_reason": str(record.get("stop_reason") or ""),
            "safety_state": str(record.get("safety") or record.get("safety_state") or ""),
            "session_code": str(record.get("session") or record.get("session_code") or "-"),
            "run_mode": str(record.get("run_mode") or run_mode),
            "axis_mode": str(record.get("axis_mode") or "电流-电压"),
            "sample_count": int(record.get("sample_count") or len(record.get("samples") or ())),
            "samples": record.get("samples") or [],
            "uploaded_to_hub": bool(record.get("uploaded_to_hub", False)),
            "tested_at": str(record.get("created_at") or ""),
        }
        return self._request("POST", "/api/v1/records", payload)

    def update_record_note(self, record_uid: str, note: str) -> CloudResult:
        return self._request("PATCH", f"/api/v1/records/{urllib.parse.quote(record_uid)}/note", {"note": note})

    # ---------------- 分享、反馈与更新 ----------------

    def get_unread_share_count(self) -> CloudResult:
        return self._request("GET", "/api/v1/shares/unread-count")

    def list_shares(self, *, direction: str = "received", page_size: int = 50) -> CloudResult:
        qs = urllib.parse.urlencode({"direction": direction, "page_size": page_size})
        return self._request("GET", f"/api/v1/shares?{qs}")

    def acknowledge_share(self, share_id: int) -> CloudResult:
        return self._request("PATCH", f"/api/v1/shares/{int(share_id)}/status", {"read_status": "ACKNOWLEDGED"})

    def create_share(
        self,
        *,
        record_uid: str,
        share_uid: str,
        share_to_engineer: bool,
        recipient: str,
        upload_to_hub: bool,
        note: str | None = None,
        share_note: str | None = None,
    ) -> CloudResult:
        body: dict[str, Any] = {
            "share_uid": share_uid,
            "record_uid": record_uid,
            "share_to_engineer": bool(share_to_engineer),
            "recipient": str(recipient or ""),
            "upload_to_hub": bool(upload_to_hub),
        }
        if share_note is not None:
            body["share_note"] = str(share_note)
        elif note is not None:
            body["note"] = str(note)
        return self._request("POST", "/api/v1/shares", body)

    def create_batch_shares(
        self,
        *,
        record_uids: list[str],
        recipients: list[str],
        upload_to_hub: bool,
        share_note: str = "",
    ) -> CloudResult:
        return self._request(
            "POST",
            "/api/v1/shares/batch",
            {
                "record_uids": [str(u) for u in record_uids if str(u).strip()],
                "recipients": [str(r) for r in recipients if str(r).strip()],
                "upload_to_hub": bool(upload_to_hub),
                "share_note": str(share_note or "").strip(),
            },
        )

    def submit_feedback(
        self,
        *,
        feedback_uid: str,
        category: str,
        tags: list[str] | tuple[str, ...],
        content: str,
        contact: str,
        record_uid: str | None = None,
        session_summary: dict[str, Any] | None = None,
        attachment_data: str | None = None,
    ) -> CloudResult:
        body: dict[str, Any] = {
            "feedback_uid": feedback_uid,
            "category": category,
            "record_uid": record_uid,
            "tags": list(tags),
            "content": content,
            "contact": contact,
            "session_summary": session_summary,
        }
        if attachment_data:
            body["attachment_data"] = attachment_data
        return self._request("POST", "/api/v1/feedback", body)

    def list_my_feedback(self, *, page_size: int = 30) -> CloudResult:
        qs = urllib.parse.urlencode({"mine_only": "true", "page_size": page_size})
        return self._request("GET", f"/api/v1/feedback?{qs}")

    def check_updates(self, *, current_version: str, protocol_version: str) -> CloudResult:
        qs = urllib.parse.urlencode({"current_version": current_version, "protocol_version": protocol_version})
        return self._request("GET", f"/api/v1/releases/latest?{qs}")

    def download_file_with_progress(
        self,
        url: str,
        dest_path: Path,
        *,
        expected_sha256: str = "",
        on_progress: Callable[[int, int], None] | None = None,
        timeout: float = 30.0,
    ) -> CloudResult:
        """带进度回调与 SHA-256 强制校验的更新包下载器。"""
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        hasher = hashlib.sha256()
        downloaded = 0
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VaristorPro-Updater/3.1"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                with tmp.open("wb") as fh:
                    while True:
                        chunk = resp.read(131072)
                        if not chunk:
                            break
                        fh.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        if on_progress is not None:
                            on_progress(downloaded, total)
            actual_sha = hasher.hexdigest().lower()
            exp = str(expected_sha256 or "").strip().lower()
            if not exp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return CloudResult(
                    ok=False,
                    error="安装包缺少 SHA-256，已阻断未校验安装",
                )
            if actual_sha != exp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return CloudResult(
                    ok=False,
                    error=f"安装包 SHA-256 校验失败（期望 {exp[:12]}…，实际 {actual_sha[:12]}…）",
                )
            tmp.replace(target)
            ms = int((time.perf_counter() - t0) * 1000)
            return CloudResult(
                ok=True,
                status_code=200,
                data={"path": str(target), "size": downloaded, "sha256": actual_sha},
                latency_ms=ms,
            )
        except Exception as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return CloudResult(ok=False, error=str(exc))
