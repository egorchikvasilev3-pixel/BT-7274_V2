"""Тесты живых субтитров: стабилизация текста, сегментация и настройка."""

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import preferences  # noqa: E402
import subtitles  # noqa: E402


class StablePrefixTest(unittest.TestCase):
    def test_keeps_only_common_words(self):
        self.assertEqual(
            subtitles.stable_prefix("привет как дела", "привет как делишки"),
            "привет как",
        )

    def test_growing_text_is_kept(self):
        self.assertEqual(
            subtitles.stable_prefix("привет", "привет пилот"),
            "привет",
        )

    def test_first_decode_returns_text(self):
        self.assertEqual(subtitles.stable_prefix("", "первая фраза"), "первая фраза")

    def test_shrinking_text_does_not_duplicate(self):
        self.assertEqual(
            subtitles.stable_prefix("привет пилот как", "привет"),
            "привет",
        )


class SegmentationTest(unittest.TestCase):
    """Проверяем пороги VAD и выдачу фраз без реального микрофона."""

    def _engine(self):
        self.lines: list[tuple[str, bool]] = []

        def transcribe(audio: np.ndarray) -> str:
            duration = audio.size / subtitles.TARGET_RATE
            return f"фраза {duration:.1f} с"

        engine = subtitles.SubtitleEngine(
            lambda text, final: self.lines.append((text, final)), transcribe=transcribe
        )
        engine.start()
        self.addCleanup(engine.stop)
        return engine

    @staticmethod
    def _blocks(level: float, seconds: float) -> list[np.ndarray]:
        step = int(subtitles.TARGET_RATE * subtitles.BLOCK_SECONDS)
        count = max(1, int(seconds / subtitles.BLOCK_SECONDS))
        return [np.full(step, level, dtype=np.float32) for _ in range(count)]

    def test_speech_then_silence_emits_final(self):
        engine = self._engine()
        for block in self._blocks(0.001, 1.0):
            engine.feed(block)
        for block in self._blocks(0.15, 1.2):
            engine.feed(block)
        for block in self._blocks(0.001, 1.2):
            engine.feed(block)
        import time

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not any(final for _, final in self.lines):
            time.sleep(0.05)
        finals = [text for text, final in self.lines if final]
        self.assertTrue(finals, f"финальная строка не пришла: {self.lines}")

    def test_quiet_noise_is_ignored(self):
        engine = self._engine()
        for block in self._blocks(0.0015, 2.0):
            engine.feed(block)
        import time

        time.sleep(0.4)
        self.assertEqual(self.lines, [])

    def test_short_blip_is_not_a_phrase(self):
        engine = self._engine()
        engine.feed(np.full(int(subtitles.TARGET_RATE * 0.05), 0.2, dtype=np.float32))
        for block in self._blocks(0.001, 1.0):
            engine.feed(block)
        import time

        time.sleep(0.4)
        self.assertEqual(self.lines, [])


class SubtitleSettingsTest(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(preferences.normalize_subtitles("ON"), "on")
        self.assertEqual(preferences.normalize_subtitles("выкл"), "off")
        self.assertTrue(preferences.subtitles_enabled("on"))
        self.assertFalse(preferences.subtitles_enabled("off"))
        self.assertEqual(preferences.subtitles_label("on"), "Слушать системный звук")

    def test_saved_and_loaded(self):
        self.assertIn("subtitles", preferences.DEFAULT_SETTINGS)
        self.assertEqual(preferences.DEFAULT_SETTINGS["subtitles"], "off")


if __name__ == "__main__":
    unittest.main()
