from __future__ import annotations

import tempfile
import threading
import time
import unittest
import wave
import math
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from voltage_current_tester.settings import SoundSettings
from voltage_current_tester.sound_service import EVENT_FILES, SoundService, ensure_default_sounds


class RecordingSoundService(SoundService):
    def __init__(self, sounds_dir: Path) -> None:
        self.started_events: list[str] = []
        self.first_started = threading.Event()
        super().__init__(SoundSettings(), SimpleNamespace(sounds_dir=sounds_dir))

    def _play_file(self, path: Path) -> None:
        self.started_events.append(path.name)
        self.first_started.set()
        self._interrupt.wait(0.3)


class SoundServiceTest(unittest.TestCase):
    def _service(self, root: Path) -> RecordingSoundService:
        for filename in EVENT_FILES.values():
            (root / filename).touch()
        return RecordingSoundService(root)

    def test_urgent_hv_off_interrupts_normal_and_drops_pending_normal_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"U1MA_MUTE": ""}):
            service = self._service(Path(tmp))
            try:
                service.play("start")
                self.assertTrue(service.first_started.wait(0.5))
                service.play("target")
                service.play("hv_off", urgent=True)
                deadline = time.monotonic() + 1.0
                while "hv_off.wav" not in service.started_events and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(service.started_events[0], "start.wav")
                self.assertIn("hv_off.wav", service.started_events)
                self.assertNotIn("target.wav", service.started_events)
            finally:
                service.shutdown()

    def test_shutdown_joins_worker_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"U1MA_MUTE": ""}):
            service = self._service(Path(tmp))
            service.shutdown()
            self.assertFalse(service._worker.is_alive())

    def test_missing_wav_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"U1MA_MUTE": ""}), \
                patch("voltage_current_tester.sound_service.ensure_default_sounds"):
            service = SoundService(SoundSettings(), SimpleNamespace(sounds_dir=Path(tmp)))
            try:
                service.play("start")
                self.assertEqual(list(service._queue), [])
            finally:
                service.shutdown()

    def test_generated_event_sounds_use_industrial_preview_format_and_durations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ensure_default_sounds(root)
            durations = {}
            for event, filename in EVENT_FILES.items():
                with wave.open(str(root / filename), "rb") as wav:
                    self.assertEqual(wav.getnchannels(), 1)
                    self.assertEqual(wav.getsampwidth(), 2)
                    self.assertEqual(wav.getframerate(), 44100)
                    durations[event] = wav.getnframes() / wav.getframerate()
            self.assertAlmostEqual(durations["connect"], 0.41, delta=0.02)
            self.assertAlmostEqual(durations["start"], 0.32, delta=0.02)
            self.assertAlmostEqual(durations["target"], 0.51, delta=0.02)
            self.assertAlmostEqual(durations["hv_off"], 0.48, delta=0.02)
            self.assertAlmostEqual(durations["safe"], 0.54, delta=0.02)
            self.assertAlmostEqual(durations["warning"], 0.61, delta=0.02)
            self.assertAlmostEqual(durations["fault"], 1.15, delta=0.02)
            self.assertGreaterEqual(len(set(round(value, 2) for value in durations.values())), 5)

    def test_existing_custom_wav_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = root / "connect.wav"
            custom.write_bytes(b"custom-user-wav")
            ensure_default_sounds(root)
            self.assertEqual(custom.read_bytes(), b"custom-user-wav")

    def test_shipped_wavs_are_loud_without_clipping(self) -> None:
        sounds = Path(__file__).resolve().parents[1] / "sounds"
        urgent = {"warning", "fault", "hv_off"}
        for event, filename in EVENT_FILES.items():
            with self.subTest(event=event), wave.open(str(sounds / filename), "rb") as wav:
                self.assertEqual(wav.getsampwidth(), 2)
                samples = array("h")
                samples.frombytes(wav.readframes(wav.getnframes()))
            peak = max(abs(value) for value in samples)
            peak_dbfs = 20 * math.log10(peak / 32767)
            target = -1.5 if event in urgent else -3.0
            self.assertGreaterEqual(peak_dbfs, target - 0.8)
            self.assertLessEqual(peak_dbfs, target + 0.3)
            self.assertLess(peak, 32767)


if __name__ == "__main__":
    unittest.main()
