"""
asr_sherpa.py — опциональное быстрое распознавание речи на sherpa-onnx.

Русские модели GigaAM распространяются по собственной лицензии (v1 — только
некоммерческое использование), поэтому модель НЕ входит в поставку BT-7274:
пользователь скачивает её отдельно, приложение использует уже готовую папку.

Поддерживаются два формата моделей sherpa-onnx:
- NeMo CTC (`model.int8.onnx` + `tokens.txt`) — GigaAM, Parakeet CTC;
- NeMo transducer (`encoder*.onnx` + `decoder*.onnx` + `joiner*.onnx` + `tokens.txt`).

Преимущество перед Whisper на CPU — в разы меньшая задержка: у GigaAM v2
RTF ≈ 0.3, то есть 6 секунд речи распознаются примерно за 2 секунды, а
Whisper small на CPU тратит на это 5–6 секунд.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

try:
    import sherpa_onnx
except Exception:  # noqa: BLE001 - пакет опционален
    sherpa_onnx = None  # type: ignore[assignment]

LOG = logging.getLogger("bt7274")

# В frozen-сборке __file__ указывает на временную распаковку PyInstaller,
# а модели лежат рядом с exe.
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL_ROOT = ROOT / "models" / "asr"
SAMPLE_RATE = 16000
NUM_THREADS = max(1, min(4, (os.cpu_count() or 4) - 1))


@dataclass(frozen=True)
class ModelSpec:
    """Найденная модель: тип и файлы."""

    kind: str
    directory: Path
    files: dict[str, str]


def available() -> bool:
    """Установлен ли пакет sherpa-onnx."""
    return sherpa_onnx is not None


def model_root(path: str | os.PathLike[str] | None = None) -> Path:
    override = os.environ.get("BT7274_ASR_MODEL_DIR", "").strip()
    if override:
        return Path(override)
    if path:
        return Path(path)
    return DEFAULT_MODEL_ROOT


def _find_in(directory: Path) -> ModelSpec | None:
    if not directory.is_dir():
        return None
    tokens = directory / "tokens.txt"
    if not tokens.is_file():
        return None
    model = next(
        (
            candidate
            for candidate in ("model.int8.onnx", "model.onnx")
            if (directory / candidate).is_file()
        ),
        None,
    )
    if model is not None:
        return ModelSpec(
            kind="nemo_ctc",
            directory=directory,
            files={"model": model, "tokens": "tokens.txt"},
        )
    encoder = next(iter(sorted(directory.glob("encoder*.onnx"))), None)
    decoder = next(iter(sorted(directory.glob("decoder*.onnx"))), None)
    joiner = next(iter(sorted(directory.glob("joiner*.onnx"))), None)
    if encoder and decoder and joiner:
        return ModelSpec(
            kind="nemo_transducer",
            directory=directory,
            files={
                "encoder": encoder.name,
                "decoder": decoder.name,
                "joiner": joiner.name,
                "tokens": "tokens.txt",
            },
        )
    return None


def find_model(path: str | os.PathLike[str] | None = None) -> ModelSpec | None:
    """
    Ищет модель в каталоге: сначала сам каталог, затем вложенные папки.

    Возвращает None, если модели нет или она неполная (нет tokens.txt).
    """
    root = model_root(path)
    direct = _find_in(root)
    if direct is not None:
        return direct
    try:
        children = sorted(child for child in root.iterdir() if child.is_dir())
    except OSError:
        return None
    for child in children:
        found = _find_in(child)
        if found is not None:
            return found
    return None


def model_present(path: str | os.PathLike[str] | None = None) -> bool:
    return find_model(path) is not None


class SherpaAsrEngine:
    """Распознавание речи через sherpa-onnx (GigaAM / Parakeet)."""

    def __init__(self, spec: ModelSpec | None = None) -> None:
        self._lock = threading.RLock()
        self._recognizer: Any = None
        self._spec = spec or find_model()
        self._last_error = ""

    @property
    def engine_name(self) -> str:
        return "sherpa"

    @property
    def model_name(self) -> str:
        return self._spec.directory.name if self._spec else "нет модели"

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._recognizer is not None

    def preload(self) -> bool:
        try:
            self._load()
            LOG.info("Sherpa ASR прогрето: %s", self.model_name)
            return True
        except Exception as error:  # noqa: BLE001
            self._last_error = str(error)
            LOG.exception("Не удалось загрузить модель sherpa-onnx")
            return False

    def _load(self) -> Any:
        with self._lock:
            if self._recognizer is not None:
                return self._recognizer
            if sherpa_onnx is None:
                raise RuntimeError("Пакет sherpa-onnx не установлен")
            if self._spec is None:
                spec = find_model()
                if spec is None:
                    raise RuntimeError(
                        "Модель распознавания не найдена в models\\asr"
                    )
                self._spec = spec
            spec = self._spec
            assert spec is not None
            directory = spec.directory
            files = spec.files
            started = __import__("time").perf_counter()
            if spec.kind == "nemo_ctc":
                recognizer = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
                    model=str(directory / files["model"]),
                    tokens=str(directory / files["tokens"]),
                    num_threads=NUM_THREADS,
                )
            else:
                recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                    encoder=str(directory / files["encoder"]),
                    decoder=str(directory / files["decoder"]),
                    joiner=str(directory / files["joiner"]),
                    tokens=str(directory / files["tokens"]),
                    num_threads=NUM_THREADS,
                )
            self._recognizer = recognizer
            LOG.info(
                "Sherpa ASR: модель %s (%s) загружена за %.2f с",
                spec.directory.name,
                spec.kind,
                __import__("time").perf_counter() - started,
            )
            return recognizer

    def transcribe(self, audio: np.ndarray) -> str:
        recognizer = self._load()
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return ""
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        text = str(stream.result.text or "").strip()
        return text

    def describe(self) -> str:
        if self._spec is None:
            return "sherpa: модель не найдена"
        state = "загружена" if self.ready else "ещё не загружена"
        return f"sherpa: {self._spec.directory.name} ({state})"
