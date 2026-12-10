"""Регресс на «молчащий» голосовой канал: локальный сайдкар сбоит, БТ молчит."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

import main  # noqa: E402


class FakeLocalVoice:
    """Сайдкар, который установлен, но не может синтезировать аудио."""

    def __init__(self, error: str = "сайдкар вернул HTTP 500") -> None:
        self._last_error = error
        self._unavailable_until = 0.0
        self.last_error = error

    def _find_launcher(self):
        return (["BT7274_Voice.exe"], Path("."))

    def status(self):
        return None

    def warmup(self) -> bool:
        return False

    def synthesize(self, text: str):
        return None


class VoiceFallbackTest(unittest.TestCase):
    def _engine(self) -> main.VoiceEngine:
        engine = main.VoiceEngine()
        engine._local = FakeLocalVoice()
        engine._played = []
        engine._play = lambda audio, sample_rate, stop_before=False: engine._played.append(
            (len(audio), sample_rate)
        )
        return engine

    def test_falls_back_to_cloud_instead_of_silence(self):
        engine = self._engine()
        engine._prepare_edge_audio = lambda text, chunks: [
            (np.zeros(1600, dtype=np.float32), 24000)
        ]
        engine.speak("Проверка голосового канала, пилот.")
        self.assertTrue(engine._played, "облачный резерв не сработал — БТ молчал бы")

    def test_reports_reason_when_both_channels_fail(self):
        engine = self._engine()
        engine._prepare_edge_audio = lambda text, chunks: None
        with self.assertRaises(main.VoiceError) as caught:
            engine.speak("Проверка голосового канала, пилот.")
        message = str(caught.exception)
        self.assertIn("недоступен", message)
        self.assertIn("HTTP 500", message)

    def test_local_only_mode_keeps_silence_explicit(self):
        engine = self._engine()
        engine._prepare_edge_audio = lambda text, chunks: self.fail(
            "в режиме только локального голоса облако вызываться не должно"
        )
        original = main.LOCAL_TTS_ONLY
        main.LOCAL_TTS_ONLY = True
        try:
            with self.assertRaises(main.VoiceError):
                engine.speak("Проверка, пилот.")
        finally:
            main.LOCAL_TTS_ONLY = original

    def test_retries_simplified_text(self):
        client = main.LocalVoiceClient()
        calls: list[str] = []

        def fake_request(text: str):
            calls.append(text)
            return None

        client._request_speech = fake_request
        self.assertIsNone(client.synthesize("Привет 🚀, пилот!"))
        self.assertEqual(len(calls), 2, "не было повторной попытки с упрощённым текстом")
        self.assertNotIn("🚀", calls[1])
        self.assertIn("Привет", calls[1])


if __name__ == "__main__":
    unittest.main()
