"""电脑端 WAV 提示音服务(辅助提示,不作为安全判断依据)。

非阻塞队列播放:普通提示顺序播完;故障可打断普通提示。
"""

from __future__ import annotations

import os
import struct
import threading
import time
import wave
from collections import deque
from pathlib import Path

from .paths import AppPaths, resolve_paths
from .settings import SoundSettings

# 事件名 -> 文件名
EVENT_FILES = {
    "connect": "connect.wav",
    "start": "start.wav",
    "target": "target.wav",
    "hv_off": "hv_off.wav",
    "safe": "safe.wav",
    "warning": "warning.wav",
    "fault": "fault.wav",
}

_PRIORITY = {
    "fault": 100,
    "warning": 80,
    "hv_off": 70,
    "safe": 60,
    "target": 50,
    "start": 40,
    "connect": 20,
}

_DEDUP_MS = {
    "connect": 400,
    "start": 350,
    "target": 500,
    "hv_off": 400,
    "safe": 500,
    "warning": 400,
    "fault": 200,
}


def _write_tone_wav(
    path: Path, *, frequency_hz: float,
    pulses: tuple[tuple[float, float], ...], volume: float,
) -> None:
    """生成固定音高的工业设备脉冲提示，不使用多音阶旋律。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    sample_rate = 44100
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        import math
        for pulse_index, (duration_s, gap_s) in enumerate(pulses):
            n_samples = max(1, int(sample_rate * duration_s))
            attack = max(1, int(sample_rate * 0.012))
            release = max(1, int(sample_rate * 0.045))
            for i in range(n_samples):
                rise = min(1.0, i / attack)
                fall = min(1.0, (n_samples - i - 1) / release)
                envelope = min(rise, fall)
                phase = 2 * math.pi * frequency_hz * i / sample_rate
                fundamental = math.sin(phase) * 0.88
                harmonic = math.sin(phase * 2) * 0.12
                value = int(volume * envelope * 32767 * (fundamental + harmonic))
                frames.extend(struct.pack("<h", max(-32767, min(32767, value))))
            if pulse_index < len(pulses) - 1 and gap_s > 0:
                frames.extend(b"\x00\x00" * int(sample_rate * gap_s))
        wf.writeframes(frames)


def ensure_default_sounds(sounds_dir: Path) -> None:
    """若缺少 WAV 则生成默认提示音。"""
    specs = {
        "connect.wav": (620.0, ((0.16, 0.09), (0.16, 0.0)), 0.27),
        "start.wav": (700.0, ((0.32, 0.0),), 0.30),
        "target.wav": (820.0, ((0.20, 0.11), (0.20, 0.0)), 0.32),
        "hv_off.wav": (390.0, ((0.48, 0.0),), 0.34),
        "safe.wav": (600.0, ((0.22, 0.10), (0.22, 0.0)), 0.25),
        "warning.wav": (740.0, ((0.15, 0.08), (0.15, 0.08), (0.15, 0.0)), 0.36),
        "fault.wav": (
            430.0,
            ((0.22, 0.09), (0.22, 0.09), (0.22, 0.09), (0.22, 0.0)),
            0.44,
        ),
    }
    for name, (frequency_hz, pulses, volume) in specs.items():
        path = sounds_dir / name
        if not path.is_file():
            _write_tone_wav(
                path, frequency_hz=frequency_hz, pulses=pulses, volume=volume,
            )


class SoundService:
    def __init__(
        self,
        settings: SoundSettings | None = None,
        paths: AppPaths | None = None,
    ) -> None:
        self.settings = settings or SoundSettings()
        self.paths = paths or resolve_paths()
        self.available = True
        try:
            ensure_default_sounds(self.paths.sounds_dir)
        except OSError:
            self.available = False
        self._fault_repeat_stop = threading.Event()
        self._fault_thread: threading.Thread | None = None
        self._queue: deque[str] = deque()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._last_enqueued: dict[str, float] = {}
        self._interrupt = threading.Event()
        self._worker = threading.Thread(target=self._worker_loop, name="u1ma-sound", daemon=True)
        self._worker.start()

    def update_settings(self, settings: SoundSettings) -> None:
        self.settings = settings

    def play(self, event: str, *, urgent: bool = False) -> None:
        if os.environ.get("U1MA_MUTE", "").strip() in ("1", "true", "TRUE", "yes", "YES"):
            return
        if not self.available or not self._allowed(event):
            return
        if event not in EVENT_FILES:
            return
        path = self.paths.sounds_dir / EVENT_FILES[event]
        if not path.is_file():
            return

        now = time.monotonic()
        dedup = _DEDUP_MS.get(event, 300) / 1000.0
        with self._lock:
            last = self._last_enqueued.get(event, 0.0)
            if now - last < dedup:
                return
            self._last_enqueued[event] = now
            if event == "fault" or urgent:
                # 故障清空普通队列并打断当前播放
                self._queue.clear()
                self._interrupt.set()
                self._queue.append(event)
            else:
                # 避免同类普通提示堆积
                if event in self._queue:
                    return
                self._queue.append(event)
            self._wake.set()

    def start_fault_alarm(self) -> None:
        if os.environ.get("U1MA_MUTE", "").strip() in ("1", "true", "TRUE", "yes", "YES"):
            return
        self.stop_fault_alarm()
        if not self.settings.fault:
            return
        if not self.settings.fault_independent and not self.settings.enabled:
            return
        self._fault_repeat_stop.clear()

        def _loop() -> None:
            while not self._fault_repeat_stop.wait(1.2):
                self.play("fault")

        self.play("fault")
        self._fault_thread = threading.Thread(target=_loop, daemon=True)
        self._fault_thread.start()

    def stop_fault_alarm(self) -> None:
        self._fault_repeat_stop.set()
        thread = self._fault_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=0.5)
        self._fault_thread = None

    def shutdown(self) -> None:
        self.stop_fault_alarm()
        self._stop.set()
        self._interrupt.set()
        self._wake.set()
        if self._worker is not threading.current_thread():
            self._worker.join(timeout=1.0)

    def _allowed(self, event: str) -> bool:
        cfg = self.settings
        if event == "fault":
            if not cfg.fault:
                return False
            if not cfg.fault_independent and not cfg.enabled:
                return False
            return True
        if not cfg.enabled:
            return False
        return bool(getattr(cfg, event, True))

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            while not self._stop.is_set():
                with self._lock:
                    if not self._queue:
                        break
                    event = self._queue.popleft()
                # play() may have requested an interruption before the worker
                # dequeues the urgent item. Clear only for the item now chosen.
                self._interrupt.clear()
                path = self.paths.sounds_dir / EVENT_FILES[event]
                self._play_file(path)

    def _play_file(self, path: Path) -> None:
        try:
            import winsound
            with wave.open(str(path), "rb") as wav:
                duration = wav.getnframes() / max(wav.getframerate(), 1)
            winsound.PlaySound(
                str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT | winsound.SND_ASYNC,
            )
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline and not self._stop.is_set():
                if self._interrupt.wait(min(0.02, max(0.0, deadline - time.monotonic()))):
                    try:
                        winsound.PlaySound(None, winsound.SND_PURGE)
                    except Exception:
                        pass
                    return
        except Exception:
            pass
