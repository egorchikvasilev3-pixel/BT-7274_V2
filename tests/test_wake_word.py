"""Тесты активации голосом: распознавание позывного и сегментация."""

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import preferences  # noqa: E402
import wake_word  # noqa: E402


class MatchWakeTest(unittest.TestCase):
    def test_plain_wake_word(self):
        self.assertEqual(wake_word.match_wake("БТ"), "")

    def test_wake_with_command(self):
        self.assertEqual(wake_word.match_wake("БТ, который час?"), "который час?")
        self.assertEqual(
            wake_word.match_wake("бт 7274 открой ютуб"), "открой ютуб"
        )

    def test_spoken_variants(self):
        self.assertEqual(
            wake_word.match_wake("бэ тэ сделай скриншот"), "сделай скриншот"
        )
        self.assertEqual(
            wake_word.match_wake("би-ти, пауза"), "пауза"
        )
        self.assertEqual(
            wake_word.match_wake("бити 7274 громче"), "громче"
        )

    def test_no_wake(self):
        self.assertIsNone(wake_word.match_wake("просто фраза без позывного"))
        self.assertIsNone(wake_word.match_wake(""))
        # Похожее слово не должно срабатывать как позывной.
        self.assertIsNone(wake_word.match_wake("брат, открой ютуб"))

    def test_wake_inside_sentence(self):
        self.assertEqual(
            wake_word.match_wake("слушай бт открой проводник"), "слушай открой проводник"
        )


def speech(seconds: float, level: float = 0.09) -> np.ndarray:
    return np.full(int(16000 * seconds), level, dtype=np.float32)


def quiet(seconds: float, level: float = 0.0008) -> np.ndarray:
    return np.full(int(16000 * seconds), level, dtype=np.float32)


class ListenerSegmentationTest(unittest.TestCase):
    def _listener(self):
        self.wakes = []

        listener = wake_word.WakeWordListener(
            on_wake=lambda remainder, audio: self.wakes.append((remainder, audio)),
            recognizer=lambda audio: "бт открой ютуб",
        )
        # Тестируем сегментацию без открытия микрофона.
        listener._running = True
        listener._noise_floor = 0.0008
        return listener

    def _feed(self, listener, chunk: np.ndarray) -> None:
        step = 1024
        for start in range(0, chunk.size, step):
            listener._handle_frame(chunk[start : start + step])

    def test_emits_segment_after_speech_and_silence(self):
        listener = self._listener()
        self._feed(listener, quiet(0.3))
        self._feed(listener, speech(0.8))
        self.assertEqual(listener._jobs.qsize(), 0, "сегмент выдан до паузы")
        self._feed(listener, quiet(0.5))
        self.assertEqual(listener._jobs.qsize(), 1, "сегмент не отправлен")

    def test_short_blip_is_ignored(self):
        listener = self._listener()
        self._feed(listener, speech(0.1))
        self._feed(listener, quiet(0.6))
        self.assertEqual(listener._jobs.qsize(), 0)

    def test_pause_stops_segmentation(self):
        listener = self._listener()
        listener.pause()
        self._feed(listener, speech(1.0))
        self._feed(listener, quiet(0.5))
        self.assertEqual(listener._jobs.qsize(), 0)

    def test_worker_invokes_on_wake(self):
        listener = self._listener()
        listener._jobs.put_nowait(speech(1.0))
        import threading

        worker = threading.Thread(target=listener._worker, daemon=True)
        worker.start()
        deadline = __import__("time").monotonic() + 3.0
        while not self.wakes and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.02)
        listener._stop_event.set()
        worker.join(timeout=2.0)
        self.assertEqual(len(self.wakes), 1)
        remainder, received = self.wakes[0]
        self.assertEqual(remainder, "открой ютуб")
        self.assertIsInstance(received, np.ndarray)

    def test_worker_ignores_segment_without_wake(self):
        listener = self._listener()
        listener._recognize = lambda audio: "просто шум"
        listener._jobs.put_nowait(speech(1.0))
        import threading

        worker = threading.Thread(target=listener._worker, daemon=True)
        worker.start()
        __import__("time").sleep(0.4)
        listener._stop_event.set()
        worker.join(timeout=2.0)
        self.assertEqual(self.wakes, [])


class WakeSettingsTest(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(preferences.normalize_wake("ON"), "on")
        self.assertEqual(preferences.normalize_wake("выкл"), "off")
        self.assertTrue(preferences.wake_enabled("on"))
        self.assertFalse(preferences.wake_enabled("off"))
        self.assertEqual(preferences.wake_label("on"), "Позывной «БТ»")

    def test_sensitivity_normalization(self):
        self.assertEqual(preferences.normalize_wake_sensitivity("QUIET"), "quiet")
        self.assertEqual(preferences.normalize_wake_sensitivity("шумно"), "normal")
        self.assertEqual(preferences.wake_sensitivity_label("noisy"), "Низкая (шумно вокруг)")


class QuietSpeechTest(unittest.TestCase):
    """Регрессия: тихая речь не ловилась из-за жёсткого порога 0.008."""

    def _listener(self, sensitivity: str = "normal"):
        self.wakes = []
        listener = wake_word.WakeWordListener(
            on_wake=lambda remainder, audio: self.wakes.append((remainder, audio)),
            recognizer=lambda audio: "бт открой ютуб",
            sensitivity=sensitivity,
        )
        listener._running = True
        return listener

    def _feed(self, listener, chunk: np.ndarray) -> None:
        for start in range(0, chunk.size, 1024):
            listener._handle_frame(chunk[start : start + 1024])

    def test_quiet_speech_is_segmented(self):
        listener = self._listener()
        self._feed(listener, quiet(1.0))
        self._feed(listener, speech(0.8, level=0.006))
        self._feed(listener, quiet(0.6))
        self.assertEqual(listener._jobs.qsize(), 1, "тихая речь не попала в сегмент")

    def test_loud_transient_does_not_raise_floor(self):
        listener = self._listener()
        self._feed(listener, quiet(1.2))
        before = listener._noise_floor
        self._feed(listener, speech(0.07, level=0.5))
        self._feed(listener, quiet(0.4))
        self.assertLess(listener._noise_floor, before * 4, "громкий кадр задрал шумовой пол")
        self.assertEqual(listener._jobs.qsize(), 0, "короткий хлопок не должен стать командой")

    def test_sensitivity_changes_threshold(self):
        quiet_listener = self._listener("normal")
        self._feed(quiet_listener, quiet(1.0))
        self._feed(quiet_listener, speech(0.8, level=0.004))
        self._feed(quiet_listener, quiet(0.6))
        self.assertEqual(quiet_listener._jobs.qsize(), 1)

        noisy_listener = self._listener("noisy")
        self._feed(noisy_listener, quiet(1.0))
        self._feed(noisy_listener, speech(0.8, level=0.004))
        self._feed(noisy_listener, quiet(0.6))
        self.assertEqual(noisy_listener._jobs.qsize(), 0, "шумный режим должен игнорировать шёпот")

    def test_set_sensitivity_on_the_fly(self):
        listener = self._listener()
        listener.set_sensitivity("quiet")
        self.assertEqual(listener.sensitivity, "quiet")
        listener.set_sensitivity("ерунда")
        self.assertEqual(listener.sensitivity, wake_word.DEFAULT_SENSITIVITY)


class NormalizeForAsrTest(unittest.TestCase):
    def test_boosts_quiet_segment(self):
        boosted = wake_word.normalize_for_asr(quiet(0.5, level=0.01))
        rms = float(np.sqrt(np.mean(boosted**2)))
        self.assertGreater(rms, 0.05)
        self.assertLessEqual(float(np.abs(boosted).max()), wake_word.AGC_MAX_PEAK + 1e-6)

    def test_does_not_touch_loud_segment(self):
        loud = speech(0.5, level=0.2)
        self.assertTrue(np.allclose(wake_word.normalize_for_asr(loud), loud))

    def test_empty_segment(self):
        self.assertEqual(wake_word.normalize_for_asr(np.zeros(0, dtype=np.float32)).size, 0)


if __name__ == "__main__":
    unittest.main()
