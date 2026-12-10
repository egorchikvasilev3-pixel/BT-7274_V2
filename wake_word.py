"""
wake_word.py — активация голосом по позывному «БТ» (экспериментально).

Как работает:
1. Тихий фоновый поток слушает микрофон и режет поток на речевые сегменты
   тем же VAD-подходом, что и авто-стоп записи (RMS + адаптивный шумовой пол).
2. Каждый сегмент (0.4–4 с) распознаётся быстрым ASR (sherpa/GigaAM, иначе
   Whisper). Это дешево: у GigaAM RTF ≈ 0.15, то есть 1.5 с речи — ~0.25 с CPU.
3. Если в тексте есть позывной, слушатель зовёт on_wake(остаток, аудио).
   Остаток можно сразу выполнить как команду («БТ, который час»), иначе
   контроллер просто открывает канал и ждёт приказ.

Слушатель не работает, пока БТ говорит, слушает или думает: контроллер
вызывает pause()/resume(), чтобы БТ не срабатывал на собственный голос.
"""

from __future__ import annotations

import collections
import logging
import queue
import re
import threading
import time
from typing import Any, Callable

import numpy as np

LOG = logging.getLogger("bt7274")

SAMPLE_RATE = 16000
BLOCK_SIZE = 1024
MIN_SPEECH_SECONDS = 0.30
SILENCE_SECONDS = 0.45
MAX_SEGMENT_SECONDS = 4.5
MIN_SEGMENT_SECONDS = 0.3
WAKE_COOLDOWN_SECONDS = 2.0

# Шумовой пол считаем по 15-му перцентилю за последние ~3 секунды: одиночный
# громкий кадр (кашель, дверь) не задирает порог, как это делало скользящее
# среднее, после которого тихая речь перестала ловиться.
NOISE_WINDOW_SECONDS = 3.0
NOISE_PERCENTILE = 15
ABS_MIN_RMS = 0.0035
SPEECH_RATIO = 2.2

# Чувствительность: множитель порога. «Тихая речь» — ниже порог, «шумно» — выше.
SENSITIVITY_SCALES = {
    "quiet": 0.65,
    "normal": 1.0,
    "noisy": 1.5,
}
DEFAULT_SENSITIVITY = "normal"

# Целевой уровень сегмента перед распознаванием: GigaAM теряет тихую речь,
# поэтому поднимаем её до -20 dBFS (не более чем на 18 дБ).
AGC_TARGET_RMS = 0.1
AGC_MAX_GAIN = 7.94  # +18 дБ
AGC_MAX_PEAK = 0.98

# Позывной и типичные варианты распознавания: «БТ», «бэ тэ», «би-ти», «бт 7274».
WAKE_RE = re.compile(
    r"(?:^|[\s,.;:!?—-]+)"
    r"(?:(?:б\s*т|бэ[\s-]*тэ|би[\s-]*ти|bt)"
    r"(?:[\s-]*(?:7274|72[\s-]*74))?|(?:7274|72[\s-]*74))"
    r"(?=$|[\s,.;:!?…—–-])",
    re.IGNORECASE,
)


def sensitivity_scale(value: Any) -> float:
    """Множитель порога по настройке чувствительности."""
    text = " ".join(str(value or "").split()).strip().lower()
    return SENSITIVITY_SCALES.get(text, SENSITIVITY_SCALES[DEFAULT_SENSITIVITY])


def normalize_for_asr(audio: np.ndarray) -> np.ndarray:
    """Поднимает тихий сегмент до комфортного для ASR уровня, не клиппуя."""
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    if samples.size == 0:
        return samples
    rms = float(np.sqrt(np.mean(np.square(samples)) + 1e-12))
    if rms <= 0.0 or rms >= AGC_TARGET_RMS:
        return samples
    gain = min(AGC_TARGET_RMS / rms, AGC_MAX_GAIN)
    peak = float(np.max(np.abs(samples)))
    if peak > 1e-6:
        gain = min(gain, AGC_MAX_PEAK / peak)
    if gain <= 1.02:
        return samples
    return np.clip(samples * gain, -AGC_MAX_PEAK, AGC_MAX_PEAK).astype(np.float32)


def match_wake(text: str) -> str | None:
    """
    Ищет позывной во фразе.

    Возвращает остаток команды (может быть пустым) или None, если позывного нет.
    """
    value = " ".join(str(text or "").split()).strip()
    if not value:
        return None
    match = WAKE_RE.search(value)
    if match is None:
        return None
    # Знаки вопроса/восклицания в конце команды сохраняем: они несут интонацию.
    remainder = (value[: match.start()] + " " + value[match.end() :]).strip(
        " ,.;:—-"
    )
    return " ".join(remainder.split())


class WakeWordListener:
    """Фоновый слушатель позывного: VAD → ASR → on_wake."""

    def __init__(
        self,
        on_wake: Callable[[str, np.ndarray | None], None],
        recognizer: Callable[[np.ndarray], str],
        device: int | None = None,
        on_status: Callable[[str], None] | None = None,
        sensitivity: str = DEFAULT_SENSITIVITY,
    ) -> None:
        self._on_wake = on_wake
        self._recognize = recognizer
        self._device = device
        self._on_status = on_status
        self._sensitivity = " ".join(str(sensitivity or "").split()).strip().lower()
        if self._sensitivity not in SENSITIVITY_SCALES:
            self._sensitivity = DEFAULT_SENSITIVITY

        self._lock = threading.RLock()
        self._running = False
        self._paused = False
        self._stop_event = threading.Event()
        self._stream: Any = None
        self._handler_thread: threading.Thread | None = None
        self._jobs: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=2)
        self._last_wake = 0.0

        # Состояние сегментации (защищено _lock).
        self._noise_floor = 0.0
        self._levels: collections.deque[float] = collections.deque(
            maxlen=max(8, int(NOISE_WINDOW_SECONDS * SAMPLE_RATE / BLOCK_SIZE))
        )
        self._speech_seconds = 0.0
        self._silence_seconds = 0.0
        self._buffer: list[np.ndarray] = []
        self._buffer_seconds = 0.0
        self._in_speech = False

    def set_sensitivity(self, value: Any) -> None:
        """Меняет чувствительность на лету (настройка в лаунчере)."""
        text = " ".join(str(value or "").split()).strip().lower()
        if text not in SENSITIVITY_SCALES:
            text = DEFAULT_SENSITIVITY
        with self._lock:
            self._sensitivity = text

    @property
    def sensitivity(self) -> str:
        with self._lock:
            return self._sensitivity

    def _threshold_locked(self) -> float:
        """Порог речи: шумовой пол × коэффициент, с поправкой на чувствительность."""
        floor = self._noise_floor if self._noise_floor > 0 else ABS_MIN_RMS / SPEECH_RATIO
        return max(ABS_MIN_RMS, floor * SPEECH_RATIO) * sensitivity_scale(self._sensitivity)

    # ------------------------------------------------------------------ статус
    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def pause(self) -> None:
        with self._lock:
            self._paused = True
            self._reset_segment_locked()

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            self._reset_segment_locked()

    # -------------------------------------------------------------- управление
    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
        import sounddevice as sd  # локальный импорт: модуль не тянет аудио при импорте

        try:
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SIZE,
                device=self._device,
                callback=self._callback,
            )
            stream.start()
        except Exception as error:  # noqa: BLE001 - микрофон может быть занят
            LOG.warning("Wake word: микрофон недоступен: %s", error)
            return False
        with self._lock:
            self._stream = stream
            self._running = True
            self._paused = False
            self._reset_segment_locked()
        self._stop_event.clear()
        self._handler_thread = threading.Thread(
            target=self._worker,
            name="bt-wake-worker",
            daemon=True,
        )
        self._handler_thread.start()
        LOG.info("Wake word: слушатель запущен")
        return True

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            self._running = False
            self._reset_segment_locked()
        self._stop_event.set()
        try:
            self._jobs.put_nowait(None)
        except queue.Full:
            pass
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001
                LOG.debug("Wake word: ошибка закрытия потока", exc_info=True)
        thread = self._handler_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._handler_thread = None
        LOG.info("Wake word: слушатель остановлен")

    def _callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if status:
            LOG.debug("Wake word: статус потока: %s", status)
        self._handle_frame(indata.copy())

    # ------------------------------------------------------------- сегментация
    def _reset_segment_locked(self) -> None:
        self._speech_seconds = 0.0
        self._silence_seconds = 0.0
        self._buffer = []
        self._buffer_seconds = 0.0
        self._in_speech = False

    def _handle_frame(self, frame: np.ndarray) -> None:
        """Обрабатывает один блок микрофона (вызывается из аудиопотока)."""
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return
        rms = float(np.sqrt(np.mean(np.square(samples)) + 1e-12))
        duration = samples.size / float(SAMPLE_RATE)
        with self._lock:
            if self._paused or not self._running:
                return
            if not self._in_speech:
                # Пол обновляем только вне речи: иначе фраза сама себя «утопит».
                self._levels.append(rms)
                if self._levels:
                    self._noise_floor = max(
                        1e-5, float(np.percentile(np.fromiter(self._levels, dtype=np.float32), NOISE_PERCENTILE))
                    )
            threshold = self._threshold_locked()

            if rms >= threshold:
                if not self._in_speech:
                    LOG.debug(
                        "Wake word: речь (rms %.4f, порог %.4f, пол %.4f)",
                        rms,
                        threshold,
                        self._noise_floor,
                    )
                self._speech_seconds += duration
                self._silence_seconds = 0.0
                self._in_speech = True
                self._buffer.append(samples)
                self._buffer_seconds += duration
                if self._buffer_seconds >= MAX_SEGMENT_SECONDS:
                    self._emit_locked()
                return

            if not self._in_speech:
                # До речи копим только тишину не дольше лимита.
                return
            self._silence_seconds += duration
            self._buffer.append(samples)
            self._buffer_seconds += duration
            if (
                self._silence_seconds >= SILENCE_SECONDS
                or self._buffer_seconds >= MAX_SEGMENT_SECONDS
            ):
                self._emit_locked()

    def _emit_locked(self) -> None:
        """Отправляет готовый сегмент в очередь распознавания."""
        speech = self._speech_seconds
        audio = (
            np.concatenate(self._buffer).astype(np.float32)
            if self._buffer
            else np.zeros(0, dtype=np.float32)
        )
        self._reset_segment_locked()
        if speech < MIN_SPEECH_SECONDS or audio.size < int(SAMPLE_RATE * MIN_SEGMENT_SECONDS):
            return
        if time.monotonic() - self._last_wake < WAKE_COOLDOWN_SECONDS:
            return
        # Тихий сегмент поднимаем до комфортного уровня: и позывной, и команда
        # распознаются заметно устойчивее, если пилот говорит вполголоса.
        audio = normalize_for_asr(audio)
        try:
            self._jobs.put_nowait(audio)
        except queue.Full:
            LOG.debug("Wake word: очередь занята, сегмент пропущен")

    # ---------------------------------------------------------- распознавание
    def _worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                audio = self._jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            if audio is None:
                break
            with self._lock:
                if self._paused or not self._running:
                    continue
            try:
                text = self._recognize(audio)
            except Exception:  # noqa: BLE001 - ASR может сбоить
                LOG.exception("Wake word: сбой распознавания сегмента")
                continue
            remainder = match_wake(text)
            if remainder is None:
                LOG.debug("Wake word: сегмент без позывного: %s", text)
                continue
            with self._lock:
                if self._paused or not self._running:
                    continue
                self._last_wake = time.monotonic()
            LOG.info("Wake word: позывной найден, остаток=%r", remainder)
            try:
                self._on_wake(remainder, audio)
            except Exception:  # noqa: BLE001
                LOG.exception("Wake word: обработчик сбоя")
