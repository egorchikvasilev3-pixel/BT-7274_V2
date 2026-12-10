"""Тесты выбора быстрого ASR и отката на Whisper."""

import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import asr_sherpa  # noqa: E402
import main  # noqa: E402


def make_ctc(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "model.int8.onnx").write_bytes(b"0" * 1024)
    (directory / "tokens.txt").write_text("а 0\n", encoding="utf-8")


def make_transducer(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx"):
        (directory / name).write_bytes(b"0" * 1024)
    (directory / "tokens.txt").write_text("а 0\n", encoding="utf-8")


class ModelDiscoveryTest(unittest.TestCase):
    def test_finds_ctc_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_ctc(root / "gigaam")
            spec = asr_sherpa.find_model(root)
            self.assertIsNotNone(spec)
            assert spec is not None
            self.assertEqual(spec.kind, "nemo_ctc")
            self.assertEqual(spec.files["model"], "model.int8.onnx")

    def test_finds_transducer_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_transducer(root / "parakeet")
            spec = asr_sherpa.find_model(root)
            self.assertIsNotNone(spec)
            assert spec is not None
            self.assertEqual(spec.kind, "nemo_transducer")
            self.assertIn("encoder", spec.files)

    def test_missing_or_incomplete_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "empty").mkdir()
            self.assertIsNone(asr_sherpa.find_model(root))
            # Модель без tokens.txt считается неполной.
            broken = root / "broken"
            broken.mkdir()
            (broken / "model.int8.onnx").write_bytes(b"0" * 1024)
            self.assertIsNone(asr_sherpa.find_model(root))

    def test_direct_model_in_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_ctc(root)
            spec = asr_sherpa.find_model(root)
            self.assertIsNotNone(spec)


class FakeWhisper:
    ready = True

    def __init__(self) -> None:
        self.calls = 0
        self.preloads = 0

    def model_present(self) -> bool:
        return True

    def preload(self) -> bool:
        self.preloads += 1
        return True

    def transcribe(self, audio) -> str:
        self.calls += 1
        return "whisper text"


class FakeSherpaOK:
    ready = True

    def __init__(self) -> None:
        self.model_name = "fake"

    def model_present(self) -> bool:
        return True

    def preload(self) -> bool:
        return True

    def transcribe(self, audio) -> str:
        return "sherpa text"


class FakeSherpaBroken(FakeSherpaOK):
    def transcribe(self, audio) -> str:
        raise RuntimeError("boom")


class FakeSherpaEmpty(FakeSherpaOK):
    def transcribe(self, audio) -> str:
        return "   "


class FacadeTest(unittest.TestCase):
    def _engine(self):
        engine = main.AsrEngine.__new__(main.AsrEngine)
        engine._whisper = FakeWhisper()
        engine._sherpa = None
        engine._sherpa_disabled = False
        engine._sherpa_checked_at = float("inf")  # не перепроверять модель в тестах
        engine._sherpa_retry_seconds = 30.0
        engine._sherpa_announced = True
        return engine

    def test_uses_sherpa_when_available(self):
        engine = self._engine()
        engine._sherpa = FakeSherpaOK()
        self.assertEqual(engine.transcribe(np.zeros(100, dtype=np.float32)), "sherpa text")
        self.assertEqual(engine._whisper.calls, 0)

    def test_falls_back_when_sherpa_fails(self):
        engine = self._engine()
        engine._sherpa = FakeSherpaBroken()
        text = engine.transcribe(np.zeros(100, dtype=np.float32))
        self.assertEqual(text, "whisper text")
        self.assertTrue(engine._sherpa_disabled, "сбойный sherpa должен отключаться")
        # Второй вызов уже не трогает сломанный движок.
        self.assertEqual(engine.transcribe(np.zeros(100, dtype=np.float32)), "whisper text")
        self.assertEqual(engine._whisper.calls, 2)

    def test_empty_sherpa_result_uses_whisper(self):
        engine = self._engine()
        engine._sherpa = FakeSherpaEmpty()
        self.assertEqual(engine.transcribe(np.zeros(100, dtype=np.float32)), "whisper text")
        self.assertEqual(engine._whisper.calls, 1)

    def test_engine_name_reports_backend(self):
        engine = self._engine()
        self.assertEqual(engine.engine_name, "whisper")
        engine._sherpa = FakeSherpaOK()
        self.assertIn("sherpa", engine.engine_name)

    def test_preload_uses_whisper_without_sherpa(self):
        """Регрессия: preload() звал сам себя (self._asr) и падал на --self-test-asr."""
        engine = self._engine()
        self.assertTrue(engine.preload())
        self.assertEqual(engine._whisper.preloads, 1)

    def test_preload_prefers_sherpa(self):
        engine = self._engine()
        engine._sherpa = FakeSherpaOK()
        self.assertTrue(engine.preload())
        self.assertEqual(engine._whisper.preloads, 0)


class FakeSherpaModule:
    """Подменяет модуль asr_sherpa: модель «скачали» во время работы."""

    def __init__(self, present: bool) -> None:
        self.present = present
        self.created = 0

    def model_present(self) -> bool:
        return self.present

    def SherpaAsrEngine(self):  # noqa: N802 - повторяем имя класса модуля
        self.created += 1
        return FakeSherpaOK()


class LateModelTest(unittest.TestCase):
    """После «СКАЧАТЬ ASR» движок должен подхватиться без перезапуска."""

    def _engine(self, checked_at: float) -> main.AsrEngine:
        engine = main.AsrEngine.__new__(main.AsrEngine)
        engine._whisper = FakeWhisper()
        engine._sherpa = None
        engine._sherpa_disabled = False
        engine._sherpa_checked_at = checked_at
        engine._sherpa_retry_seconds = 30.0
        engine._sherpa_announced = True
        return engine

    def test_enables_sherpa_when_model_appeared(self):
        module = FakeSherpaModule(present=True)
        engine = self._engine(checked_at=0.0)
        with unittest.mock.patch.object(main, "asr_sherpa", module), unittest.mock.patch.object(
            main, "ASR_MODE", "auto"
        ):
            self.assertIsNotNone(engine._sherpa is None and engine.model_present())
            self.assertIsNotNone(engine._sherpa)
            self.assertEqual(module.created, 1)
            self.assertIn("sherpa", engine.engine_name)

    def test_does_not_recheck_within_interval(self):
        module = FakeSherpaModule(present=True)
        engine = self._engine(checked_at=time.monotonic())
        with unittest.mock.patch.object(main, "asr_sherpa", module), unittest.mock.patch.object(
            main, "ASR_MODE", "auto"
        ):
            engine.model_present()
            self.assertIsNone(engine._sherpa)
            self.assertEqual(module.created, 0)

    def test_keeps_whisper_when_model_missing(self):
        module = FakeSherpaModule(present=False)
        engine = self._engine(checked_at=0.0)
        with unittest.mock.patch.object(main, "asr_sherpa", module), unittest.mock.patch.object(
            main, "ASR_MODE", "auto"
        ):
            engine.preload()
            self.assertIsNone(engine._sherpa)
            self.assertEqual(engine._whisper.preloads, 1)


if __name__ == "__main__":
    unittest.main()
