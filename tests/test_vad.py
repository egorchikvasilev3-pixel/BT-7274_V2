"""Тесты VAD-автостопа: оценка речевой активности без микрофона."""

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main  # noqa: E402


def quiet(seconds: float, rate: int = 16000, level: float = 0.001) -> np.ndarray:
    return np.full(int(rate * seconds), level, dtype=np.float32)


def speech(seconds: float, rate: int = 16000, level: float = 0.08) -> np.ndarray:
    return np.full(int(rate * seconds), level, dtype=np.float32)


def feed(monitor, chunk: np.ndarray, rate: int = 16000) -> None:
    """Кормит монитор блоками по 1024 сэмпла, как это делает аудиопоток."""
    step = 1024
    for start in range(0, chunk.size, step):
        monitor.feed(chunk[start : start + step])


class SpeechActivityMonitorTest(unittest.TestCase):
    def test_no_speech_does_not_stop(self):
        monitor = main.SpeechActivityMonitor()
        monitor.reset(16000)
        feed(monitor, quiet(2.0))
        seen, _, _ = monitor.snapshot
        self.assertFalse(seen)
        self.assertFalse(monitor.should_auto_stop(1.0))

    def test_speech_then_silence_triggers_auto_stop(self):
        monitor = main.SpeechActivityMonitor()
        monitor.reset(16000)
        feed(monitor, quiet(0.3))
        feed(monitor, speech(0.8))
        seen, _, spoken = monitor.snapshot
        self.assertTrue(seen)
        self.assertGreater(spoken, 0.5)
        self.assertFalse(monitor.should_auto_stop(1.0))
        feed(monitor, quiet(1.2))
        self.assertTrue(monitor.should_auto_stop(1.0))

    def test_short_silence_does_not_stop(self):
        monitor = main.SpeechActivityMonitor()
        monitor.reset(16000)
        feed(monitor, speech(0.8))
        feed(monitor, quiet(0.4))
        self.assertFalse(monitor.should_auto_stop(1.0))

    def test_noise_floor_adapts_to_loud_room(self):
        monitor = main.SpeechActivityMonitor()
        monitor.reset(16000)
        # Постоянный шум 0.05 не должен считаться речью после адаптации.
        for _ in range(6):
            feed(monitor, quiet(0.5, level=0.05))
        seen, _, _ = monitor.snapshot
        self.assertFalse(seen)
        # А громкая речь на этом фоне — считается.
        feed(monitor, speech(0.8, level=0.25))
        seen, _, _ = monitor.snapshot
        self.assertTrue(seen)

    def test_reset_clears_state(self):
        monitor = main.SpeechActivityMonitor()
        monitor.reset(16000)
        feed(monitor, speech(1.0))
        monitor.reset(16000)
        seen, silence, spoken = monitor.snapshot
        self.assertFalse(seen)
        self.assertEqual(silence, 0.0)
        self.assertEqual(spoken, 0.0)


if __name__ == "__main__":
    unittest.main()
