from __future__ import annotations

import os
import unittest

from PySide6.QtWidgets import QApplication

os.environ.setdefault("U1MA_TEST", "1")
os.environ.setdefault("U1MA_MUTE", "1")

from tools import ui_runtime_probe
from voltage_current_tester.app_v3 import AppV3


def _get_qapp() -> QApplication:
    qapp = QApplication.instance()
    if qapp is None:
        qapp = QApplication([])
    assert isinstance(qapp, QApplication)
    return qapp


class UiRuntimeProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _get_qapp()

    def test_import_benchmark_uses_fresh_process_without_excel_backend(self) -> None:
        self.assertTrue(hasattr(ui_runtime_probe, "benchmark_app_import"))
        measurements = ui_runtime_probe.benchmark_app_import(iterations=1)
        self.assertEqual(len(measurements), 1)
        duration_ms, excel_loaded = measurements[0]
        self.assertGreater(duration_ms, 0.0)
        self.assertFalse(excel_loaded)

    def test_minimize_restore_measurement_runs_requested_cycles(self) -> None:
        self.assertTrue(hasattr(ui_runtime_probe, "measure_minimize_restore"))
        app = AppV3()
        try:
            app.show()
            self._qapp.processEvents()
            measurements = ui_runtime_probe.measure_minimize_restore(app, cycles=2)
            self.assertEqual(len(measurements), 2)
            self.assertTrue(all(duration_ms > 0.0 for duration_ms in measurements))
            self.assertFalse(app.isMinimized())
        finally:
            app.cleanup()
            app.close()
            app.deleteLater()
            self._qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
