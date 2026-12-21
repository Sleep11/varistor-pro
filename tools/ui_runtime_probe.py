"""V3.1 PySide6 + pyqtgraph UI 运行时专项探针：窗口尺寸与最大化、页面切换、空闲 CPU/RSS。"""

from __future__ import annotations

import ctypes
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("U1MA_TEST", "1")
os.environ.setdefault("U1MA_MUTE", "1")

from voltage_current_tester.app_v3 import AppV3
from voltage_current_tester.chart_view import ChartViewCache


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def process_memory_bytes() -> int:
    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    ctypes.windll.kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(MemoryCounters), ctypes.c_ulong,
    )
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        handle, ctypes.byref(counters), counters.cb
    ):
        raise ctypes.WinError()
    return int(counters.WorkingSetSize)


def pump(app: AppV3, seconds: float) -> None:
    qapp = _ensure_qapp()
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()


def benchmark_app_import(*, iterations: int = 5) -> list[tuple[float, bool]]:
    """在全新解释器中测量应用模块导入，并记录是否提前加载 Excel。"""
    script = (
        "import sys,time; "
        "started=time.perf_counter(); "
        "import voltage_current_tester.app_v3; "
        "print(f'{(time.perf_counter()-started)*1000:.6f}|{int(\"openpyxl\" in sys.modules)}')"
    )
    measurements: list[tuple[float, bool]] = []
    for _ in range(iterations):
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "应用导入基准执行失败")
        duration_text, loaded_text = result.stdout.strip().split("|", 1)
        measurements.append((float(duration_text), loaded_text == "1"))
    return measurements


def measure_minimize_restore(app: AppV3, *, cycles: int = 20) -> list[float]:
    """测量最小化后恢复到事件队列处理完成的逐次耗时。"""
    qapp = _ensure_qapp()
    durations_ms: list[float] = []
    for _ in range(cycles):
        app.showMinimized()
        qapp.processEvents()
        started = time.perf_counter()
        app.showNormal()
        qapp.processEvents()
        durations_ms.append((time.perf_counter() - started) * 1000)
    return durations_ms


def benchmark_chart_preparation() -> list[str]:
    results: list[str] = []
    for size in (1000, 5000, 10000, 50000):
        samples = [
            SimpleNamespace(
                voltage_v=float(index),
                current_ua=float((index * 37) % 1001),
            )
            for index in range(size)
        ]
        durations_ms: list[float] = []
        selected = 0
        for _ in range(5):
            cache = ChartViewCache(max_points=1200)
            started = time.perf_counter()
            view = cache.get(samples, data_version=size)
            durations_ms.append((time.perf_counter() - started) * 1000)
            selected = len(view.samples)
        results.append(
            f"chart_prepare_{size}_median_ms={statistics.median(durations_ms):.3f}"
        )
        results.append(f"chart_prepare_{size}_max_ms={max(durations_ms):.3f}")
        results.append(f"chart_prepare_{size}_selected={selected}")
    return results


def main() -> None:
    _ensure_qapp()
    probe_lines: list[str] = []
    import_measurements = benchmark_app_import()
    import_durations = [duration for duration, _loaded in import_measurements]
    probe_lines.extend([
        f"startup_import_median_ms={statistics.median(import_durations):.2f}",
        f"startup_import_max_ms={max(import_durations):.2f}",
        f"startup_import_openpyxl_loaded={int(any(loaded for _, loaded in import_measurements))}",
    ])

    app = AppV3()
    app.show()
    pump(app, 0.15)
    try:
        probe_lines.extend([
            f"window_size={app.width()}x{app.height()}",
            f"window_maximize_hint={int(bool(app.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint))}",
        ])
        app.mode_combo.setCurrentText(app.MODE_SIMULATOR)
        app.start_test()
        deadline = time.perf_counter() + 10.0
        while time.perf_counter() < deadline:
            pump(app, 0.02)
            if app.coordinator and app.coordinator.state == "POST_TEST_SAFE":
                break
        restore_durations = measure_minimize_restore(app, cycles=5)
        probe_lines.append(f"minimize_restore_median_ms={statistics.median(restore_durations):.2f}")

        screenshot = PROJECT_ROOT / "data" / "ui_runtime_probe.png"
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        app.grab().save(str(screenshot))
        probe_lines.append(f"screenshot={screenshot}")
        probe_lines.extend(benchmark_chart_preparation())
    finally:
        app.cleanup()
        app.close()
    probe_lines.append(
        "threads_after_destroy="
        + ",".join(thread.name for thread in threading.enumerate())
    )
    print("\n".join(probe_lines))


if __name__ == "__main__":
    main()
