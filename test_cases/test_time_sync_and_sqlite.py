"""SQLite3 WAL 本地存储平滑迁移与 14 节点阿里/腾讯 SNTP 权威时钟单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from voltage_current_tester.collaboration import CollaborationStore, SELF_PERSON_LABEL
from voltage_current_tester.paths import AppPaths
from voltage_current_tester.time_sync import AuthoritativeClock, DEFAULT_NTP_SERVERS


def _temp_paths(root: Path) -> AppPaths:
    return AppPaths(
        portable=True,
        app_root=root,
        config_dir=root / "config",
        calibration_dir=root / "calibration",
        device_dir=root / "device",
        logs_dir=root / "logs",
        backup_dir=root / "backup",
        results_dir=root / "Results",
        csv_dir=root / "CSV",
        reports_dir=root / "Reports",
        export_dir=root / "Export",
        sounds_dir=root / "sounds",
        docs_dir=root / "docs",
    )


class TimeSyncAndSqliteTest(unittest.TestCase):
    def test_default_ntp_pool_contains_all_14_aliyun_and_tencent_servers(self) -> None:
        expected = {
            "ntp.aliyun.com", "ntp1.aliyun.com", "ntp2.aliyun.com", "ntp3.aliyun.com",
            "ntp4.aliyun.com", "ntp5.aliyun.com", "ntp6.aliyun.com", "ntp7.aliyun.com",
            "ntp.tencent.com", "ntp1.tencent.com", "ntp2.tencent.com", "ntp3.tencent.com",
            "ntp4.tencent.com", "ntp5.tencent.com",
        }
        self.assertEqual(set(DEFAULT_NTP_SERVERS), expected)
        self.assertEqual(len(DEFAULT_NTP_SERVERS), 14)

    def test_authoritative_clock_monotonic_progression(self) -> None:
        clk = AuthoritativeClock()
        st = clk.status()
        self.assertFalse(st.synced)
        self.assertIn("本机时钟", st.label_short())
        # 模拟设定 +5s 偏移并校验单调递增
        t0 = clk.now_epoch()
        clk._synced = True
        clk._anchor_epoch = t0 + 5.0
        t1 = clk.now_epoch()
        self.assertGreaterEqual(t1 - t0, 4.8)

    def test_sqlite_store_migrates_legacy_json_and_supports_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = _temp_paths(Path(tmp))
            paths.config_dir.mkdir(parents=True, exist_ok=True)
            # 先写入一条旧版 test_records.json
            legacy = [{
                "record_id": "LEGACY000001",
                "created_at": "2026-11-20 10:00:00",
                "date": "2026-11-20",
                "owner": SELF_PERSON_LABEL,
                "run_mode": "真实串口",
                "device_code": "DEV-01",
                "product_id": "ZN-420-OLD",
                "batch_id": "B-OLD",
                "note": "历史数据",
                "u1ma_v": 420.0,
                "v75_v": 315.0,
                "i75_ua": 12.0,
                "samples": [[420.0, 1000.0, 100, 1]],
                "synced": False,
            }]
            (paths.config_dir / "test_records.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

            store = CollaborationStore(paths)
            self.assertTrue(store.db_path.is_file())
            self.assertFalse((paths.config_dir / "test_records.json").exists())
            self.assertTrue((paths.config_dir / "test_records.json.migrated.bak").is_file())
            self.assertEqual(store.total_record_count(), 1)
            old_rec = store.get_record("LEGACY000001")
            self.assertIsNotNone(old_rec)
            self.assertEqual(old_rec["product_id"], "ZN-420-OLD")

            # 新增记录、更新备注、标记已同步
            sample = SimpleNamespace(voltage_v=422.5, current_ua=1000.0, out=105, seq=2)
            new_rec = store.save_test_record(
                product_id="ZN-420-NEW",
                batch_id="B-NEW",
                note="初测",
                u1ma_v=422.5,
                u01ma_v=392.0,
                alpha_val=30.8,
                v75_v=316.875,
                i75_ua=11.2,
                limit_ua=1000.0,
                standard_run=True,
                result_state="VALID_COMPLETE",
                result_display="有效",
                stop_reason="TARGET_REACHED",
                safety="RESIDUAL_SAFE",
                session="S1",
                axis_mode="电流-电压",
                samples=[sample],
                run_mode="真实串口",
                device_code="DEV-02",
            )
            self.assertEqual(store.total_record_count(), 2)
            self.assertEqual(len(store.unsynced_records()), 2)
            store.update_record_note(new_rec["record_id"], "复测合格")
            self.assertEqual(store.get_record(new_rec["record_id"])["note"], "复测合格")
            store.mark_record_synced(new_rec["record_id"])
            self.assertEqual(len(store.unsynced_records()), 1)


if __name__ == "__main__":
    unittest.main()
