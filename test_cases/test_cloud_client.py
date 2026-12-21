"""单元测试：ServerSettings 默认值兼容与 CloudBackendClient 编码/离线降级行为。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from voltage_current_tester.cloud_client import CloudBackendClient
from voltage_current_tester.settings import AppSettings


class CloudClientTest(unittest.TestCase):
    def test_server_settings_defaults_are_offline_without_hardcoded_server_url(self) -> None:
        cfg = AppSettings.from_dict({})
        self.assertFalse(cfg.server.enabled)
        self.assertEqual(cfg.server.base_url, "")
        self.assertEqual(cfg.server.auth_token, "")
        self.assertTrue(cfg.server.remember_login)
        self.assertTrue(cfg.server.auto_upload_simulator)

    def test_sso_ticket_and_feedback_with_attachment_payloads(self) -> None:
        client = CloudBackendClient(base_url="http://127.0.0.1:18080", bearer_token="tok-1")
        calls: list[tuple] = []

        def _fake_req(method: str, path: str, payload=None):
            calls.append((method, path, payload))
            return type("R", (), {"ok": True, "status_code": 200, "data": {"ticket": "t123"}, "error": ""})()

        with patch.object(client, "_request", side_effect=_fake_req):
            client.create_sso_ticket()
            client.submit_feedback(
                feedback_uid="FB-1",
                category="software_feedback",
                tags=["Bug 反馈"],
                content="附图测试",
                contact="",
                attachment_data="data:image/png;base64,iVBORw0KGgo=",
            )
            client.list_my_feedback(page_size=20)

        self.assertEqual(calls[0][:2], ("POST", "/api/v1/auth/sso-ticket"))
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[1][1], "/api/v1/feedback")
        self.assertEqual(calls[1][2]["attachment_data"], "data:image/png;base64,iVBORw0KGgo=")
        self.assertEqual(calls[2][:2], ("GET", "/api/v1/feedback?mine_only=true&page_size=20"))

    def test_download_file_with_progress_enforces_sha256(self) -> None:
        import hashlib
        import io
        import tempfile
        from pathlib import Path

        client = CloudBackendClient(base_url="http://127.0.0.1:18080")
        payload = b"VaristorPro-Binary-Payload-Test-1234567890"
        good_sha = hashlib.sha256(payload).hexdigest()

        class _FakeResp(io.BytesIO):
            def __init__(self, data: bytes) -> None:
                super().__init__(data)
                self.headers = {"Content-Length": str(len(data))}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "VaristorPro.exe"
            progress_events: list[tuple[int, int]] = []
            with patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                ok_res = client.download_file_with_progress(
                    "http://127.0.0.1:18080/downloads/VaristorPro.exe",
                    dest,
                    expected_sha256=good_sha,
                    on_progress=lambda d, t: progress_events.append((d, t)),
                )
            self.assertTrue(ok_res.ok)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertTrue(progress_events and progress_events[-1] == (len(payload), len(payload)))

            bad_dest = Path(td) / "bad.exe"
            with patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                bad_res = client.download_file_with_progress(
                    "http://127.0.0.1:18080/downloads/VaristorPro.exe",
                    bad_dest,
                    expected_sha256="0" * 64,
                )
            self.assertFalse(bad_res.ok)
            self.assertIn("SHA-256", bad_res.error)
            self.assertFalse(bad_dest.exists())

            empty_dest = Path(td) / "empty-sha.exe"
            with patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                empty_res = client.download_file_with_progress(
                    "http://127.0.0.1:18080/downloads/VaristorPro.exe",
                    empty_dest,
                    expected_sha256="",
                )
            self.assertFalse(empty_res.ok)
            self.assertIn("缺少 SHA-256", empty_res.error)
            self.assertFalse(empty_dest.exists())

    def test_chinese_engineer_header_is_url_encoded_latin1_safe(self) -> None:
        client = CloudBackendClient(
            base_url="http://127.0.0.1:18080/",
            api_key="demo-key",
            engineer_name="张工",
        )
        headers = client._headers()
        self.assertEqual(headers["X-Desktop-Api-Key"], "demo-key")
        # RFC 7230 requires latin-1 encodable header values
        headers["X-Engineer-Name"].encode("latin-1")
        self.assertIn("%E5%BC%A0%E5%B7%A5", headers["X-Engineer-Name"])

    def test_empty_base_url_returns_clean_error_without_network(self) -> None:
        client = CloudBackendClient(base_url="")
        res = client.health()
        self.assertFalse(res.ok)
        self.assertIn("未配置", res.error)

    def test_upsert_record_preserves_none_u1ma(self) -> None:
        client = CloudBackendClient(base_url="http://127.0.0.1:18080", api_key="k", engineer_name="张工")
        captured: dict = {}

        def _fake_req(method: str, path: str, payload=None):
            captured["method"] = method
            captured["path"] = path
            captured["payload"] = payload
            return type("R", (), {"ok": True, "status_code": 201, "data": {}, "error": ""})()

        with patch.object(client, "_request", side_effect=_fake_req):
            client.upsert_record({
                "record_id": "ABC123",
                "product_id": "ZN-01",
                "batch_id": "B01",
                "u1ma_v": None,
                "result_state": "STOPPED",
                "samples": [[10.0, 1.0, 10, 1]],
            }, run_mode="真实串口")

        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["path"], "/api/v1/records")
        self.assertIsNone(captured["payload"]["u1ma_v"])
        self.assertEqual(captured["payload"]["run_mode"], "真实串口")


if __name__ == "__main__":
    unittest.main()
