"""
subtitles.py — живые субтитры для ЛЮБОГО системного звука.

Зачем: БТ умеет слушать микрофон, а этот модуль даёт ему «слух» на видео,
созвоны, игры и стримы — то есть на всё, что играет в колонках или наушниках.
Звук берётся не с микрофона, а с вывода: WASAPI loopback (`soundcard`), а если
его нет — резервный «Стерео микшер» через `sounddevice`.

Как устроено:
1. Захват идёт блоками ~50 мс, сразу приводится к 16 кГц моно (этого ждёт ASR).
2. VAD по плавающему шумовому полу режет поток на фразы (как активация голосом).
3. Пока фраза звучит, ASR перераспознаёт её каждые ~300 мс и отдаёт частичный
   текст; на экран попадает только «устойчивый» префикс, чтобы строка не дёргалась.
4. Пауза 0.45 с закрывает фразу — текст фиксируется и остаётся на экране.

Ресурсы: GigaAM на CPU, RTF ≈ 0.1, то есть распознавание почти не мешает играм.
GPU не нужен, VRAM не занимается.

Запуск для проверки:
    python subtitles.py --meter              # уровень системного звука
    python subtitles.py --selftest file.wav  # прогон пайплайна по готовому файлу
    python subtitles.py --seconds 20         # распознавать 20 с и печатать строки
"""

from __future__ import annotations

import argparse
import collections
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

TARGET_RATE = 16000
BLOCK_SECONDS = 0.05
SILENCE_SECONDS = 0.45
MIN_SPEECH_SECONDS = 0.25
MAX_SEGMENT_SECONDS = 8.0
DECODE_EVERY_SECONDS = 0.30
NOISE_WINDOW_SECONDS = 3.0
ABS_MIN_RMS = 0.0030
SPEECH_RATIO = 2.4


def _rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples)) + 1e-12))


def _resample(samples: np.ndarray, source_rate: int, target_rate: int = TARGET_RATE) -> np.ndarray:
    """Линейная передискретизация: для речи этого достаточно и это дёшево."""
    if source_rate == target_rate or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    count = int(round(samples.size * target_rate / source_rate))
    if count <= 1:
        return np.zeros(0, dtype=np.float32)
    positions = np.linspace(0.0, samples.size - 1, count, dtype=np.float32)
    return np.interp(positions, np.arange(samples.size, dtype=np.float32), samples).astype(np.float32)


def stable_prefix(previous: str, current: str) -> str:
    """Общий префикс двух распознаваний на уровне слов: убирает дрожание строки."""
    if not previous:
        return current
    old_words = previous.split()
    new_words = current.split()
    limit = min(len(old_words), len(new_words))
    index = 0
    while index < limit and old_words[index] == new_words[index]:
        index += 1
    # Последнее слово могло ещё не дописаться — его не фиксируем.
    if index == len(new_words) and len(new_words) <= len(old_words):
        return current
    return " ".join(new_words[:index])


@dataclass
class CaptureInfo:
    """Что удалось открыть для захвата — для диагностики и журнала."""

    backend: str
    device: str
    sample_rate: int


class SystemAudioCapture:
    """Поток системного звука → float32 моно 16 кГц.

    Сначала пробуем WASAPI loopback (модуль `soundcard`) — он пишет с текущего
    устройства вывода и переживает переключение наушников. Если модуля нет или
    он не открылся, откатываемся на «Стерео микшер» через `sounddevice`.
    """

    def __init__(self, device: str | None = None) -> None:
        self._device = device
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.info: CaptureInfo | None = None
        self.last_error: str = ""
        self._on_block: Callable[[np.ndarray], None] | None = None

    # ------------------------------------------------------------------ запуск
    def start(self, on_block: Callable[[np.ndarray], None]) -> bool:
        self._on_block = on_block
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="bt-subtitles-capture", daemon=True
        )
        self._thread.start()
        # Ждём первого блока, чтобы сразу понять, открылся ли звук.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self.info is not None:
                return True
            if self.last_error:
                return False
            time.sleep(0.05)
        return self.info is not None

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None

    # ------------------------------------------------------------ реализация
    def _run(self) -> None:
        if self._run_soundcard():
            return
        if self.last_error and "soundcard" not in self.last_error:
            return
        self._run_sounddevice()

    def _run_soundcard(self) -> bool:
        try:
            import soundcard as sc
        except Exception as error:  # noqa: BLE001 - модуль опционален
            self.last_error = f"soundcard недоступен: {error}"
            return False

        try:
            if self._device:
                microphone = sc.get_microphone(self._device, include_loopback=True)
            else:
                speaker = sc.default_speaker()
                microphone = sc.get_microphone(speaker.name, include_loopback=True)
        except Exception as error:  # noqa: BLE001
            self.last_error = f"loopback не найден: {error}"
            return False

        try:
            with microphone.recorder(samplerate=48000, channels=1, blocksize=2400) as recorder:
                self.info = CaptureInfo("wasapi-loopback", microphone.name, 48000)
                while not self._stop.is_set():
                    data = recorder.record(numframes=2400)
                    if data is None or data.size == 0:
                        continue
                    block = np.asarray(data, dtype=np.float32).reshape(-1)
                    self._deliver(_resample(block, 48000))
        except Exception as error:  # noqa: BLE001 - устройство могли отключить
            self.last_error = f"loopback прервался: {error}"
            return False
        return True

    def _run_sounddevice(self) -> None:
        try:
            import sounddevice as sd
        except Exception as error:  # noqa: BLE001
            self.last_error = f"sounddevice недоступен: {error}"
            return

        device_index = self._stereo_mix_index(sd)
        if device_index is None:
            if not self.last_error:
                self.last_error = "нет ни loopback, ни «Стерео микшера»"
            return

        try:
            info = sd.query_devices(device_index)
            rate = int(info["default_samplerate"]) or 48000
            block = max(256, int(rate * BLOCK_SECONDS))
            with sd.InputStream(
                device=device_index,
                channels=min(2, int(info["max_input_channels"]) or 1),
                samplerate=rate,
                blocksize=block,
                dtype="float32",
            ) as stream:
                self.info = CaptureInfo("stereo-mix", str(info["name"]), rate)
                while not self._stop.is_set():
                    data, _overflow = stream.read(block)
                    if data is None or len(data) == 0:
                        continue
                    mono = data.mean(axis=1) if data.ndim > 1 else data
                    self._deliver(_resample(np.asarray(mono, dtype=np.float32), rate))
        except Exception as error:  # noqa: BLE001
            self.last_error = f"Стерео микшер не открылся: {error}"

    @staticmethod
    def _stereo_mix_index(sd) -> int | None:
        keywords = ("стерео микшер", "stereo mix", "what u hear", "стереоMix", "loopback")
        try:
            devices = sd.query_devices()
        except Exception:  # noqa: BLE001
            return None
        for index, device in enumerate(devices):
            if device["max_input_channels"] < 1:
                continue
            name = str(device["name"]).lower()
            if any(keyword.lower() in name for keyword in keywords):
                return index
        return None

    def _deliver(self, block: np.ndarray) -> None:
        callback = self._on_block
        if callback is None or block.size == 0:
            return
        try:
            callback(block)
        except Exception:  # noqa: BLE001 - распознавание не должно убивать захват
            pass


class SubtitleEngine:
    """Режет системный звук на фразы и отдаёт стабильный текст."""

    def __init__(
        self,
        on_text: Callable[[str, bool], None],
        transcribe: Callable[[np.ndarray], str] | None = None,
    ) -> None:
        self._on_text = on_text
        self._transcribe = transcribe or self._default_transcribe()
        self._lock = threading.RLock()
        self._levels: collections.deque[float] = collections.deque(
            maxlen=max(8, int(NOISE_WINDOW_SECONDS / BLOCK_SECONDS))
        )
        self._noise_floor = 0.0
        self._buffer: list[np.ndarray] = []
        self._buffer_seconds = 0.0
        self._speech_seconds = 0.0
        self._silence_seconds = 0.0
        self._in_speech = False
        self._last_decode = 0.0
        self._last_text = ""
        self._emitted = ""
        self._worker: threading.Thread | None = None
        self._jobs: "collections.deque[tuple[np.ndarray, bool]]" = collections.deque(maxlen=4)
        self._job_event = threading.Event()
        self._stop = threading.Event()
        self.lines_emitted = 0

    # ------------------------------------------------------------------- ASR
    @staticmethod
    def _default_transcribe() -> Callable[[np.ndarray], str]:
        try:
            import asr_sherpa

            engine = asr_sherpa.SherpaAsrEngine()
            engine.preload()
            return engine.transcribe
        except Exception:  # noqa: BLE001 - если GigaAM нет, субтитры не запустятся
            return lambda _audio: ""

    def start(self) -> None:
        self._stop.clear()
        self._worker = threading.Thread(
            target=self._decode_loop, name="bt-subtitles-asr", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._job_event.set()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        self._worker = None

    # ----------------------------------------------------------- сегментация
    def feed(self, block: np.ndarray) -> None:
        """Принимает блок 16 кГц моно и решает, где начинается/кончается фраза."""
        samples = np.asarray(block, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return
        duration = samples.size / TARGET_RATE
        level = _rms(samples)
        with self._lock:
            if not self._in_speech:
                self._levels.append(level)
                if self._levels:
                    self._noise_floor = max(
                        1e-5, float(np.percentile(np.fromiter(self._levels, np.float32), 15))
                    )
            threshold = max(ABS_MIN_RMS, self._noise_floor * SPEECH_RATIO)

            if level >= threshold:
                self._in_speech = True
                self._speech_seconds += duration
                self._silence_seconds = 0.0
                self._buffer.append(samples)
                self._buffer_seconds += duration
                if self._buffer_seconds >= MAX_SEGMENT_SECONDS:
                    self._flush(force=True)
                elif (
                    time.monotonic() - self._last_decode >= DECODE_EVERY_SECONDS
                    and self._buffer_seconds >= 0.6
                ):
                    self._schedule_decode()
                return

            if not self._in_speech:
                return
            self._silence_seconds += duration
            self._buffer.append(samples)
            self._buffer_seconds += duration
            if self._silence_seconds >= SILENCE_SECONDS:
                self._flush(force=False)

    def _collect_locked(self) -> np.ndarray:
        audio = (
            np.concatenate(self._buffer).astype(np.float32)
            if self._buffer
            else np.zeros(0, dtype=np.float32)
        )
        speech = self._speech_seconds
        self._buffer = []
        self._buffer_seconds = 0.0
        self._speech_seconds = 0.0
        self._silence_seconds = 0.0
        self._in_speech = False
        return audio if speech >= MIN_SPEECH_SECONDS else np.zeros(0, dtype=np.float32)

    def _schedule_decode(self) -> None:
        self._last_decode = time.monotonic()
        audio = np.concatenate(self._buffer).astype(np.float32) if self._buffer else None
        if audio is None or audio.size < TARGET_RATE * 0.3:
            return
        self._jobs.append((audio, False))
        self._job_event.set()

    def _flush(self, force: bool) -> None:
        audio = self._collect_locked()
        if audio.size == 0:
            self._last_text = ""
            return
        self._jobs.append((audio, True))
        self._job_event.set()
        self._last_decode = time.monotonic()

    # --------------------------------------------------------- распознавание
    def _decode_loop(self) -> None:
        while not self._stop.is_set():
            self._job_event.wait(0.2)
            self._job_event.clear()
            while self._jobs and not self._stop.is_set():
                audio, final = self._jobs.popleft()
                try:
                    text = self._transcribe(audio)
                except Exception:  # noqa: BLE001
                    continue
                text = " ".join(str(text or "").split())
                if not text:
                    continue
                if final:
                    # Финал показываем целиком: хвост фразы наконец распознан.
                    self._last_text = text
                    self._emitted = text
                    self._on_text(text, True)
                    self.lines_emitted += 1
                    continue
                stable = stable_prefix(self._last_text, text)
                self._last_text = text
                # Частичную строку обновляем только когда она выросла и не короче
                # уже показанной: иначе текст на экране прыгает назад.
                if len(stable) > len(self._emitted):
                    self._emitted = stable
                    self._on_text(stable, False)
                    self.lines_emitted += 1


class SubtitleService:
    """Связка «захват → распознавание → экран» с удобным вкл/выкл."""

    def __init__(self, on_text: Callable[[str, bool], None]) -> None:
        self._on_text = on_text
        self._capture: SystemAudioCapture | None = None
        self._engine: SubtitleEngine | None = None
        self.last_error = ""
        self.info: CaptureInfo | None = None

    @property
    def running(self) -> bool:
        return self._capture is not None

    def start(self) -> bool:
        engine = SubtitleEngine(self._on_text)
        engine.start()
        capture = SystemAudioCapture()
        if not capture.start(engine.feed):
            engine.stop()
            self.last_error = capture.last_error or "не удалось открыть системный звук"
            return False
        self._engine = engine
        self._capture = capture
        self.info = capture.info
        return True

    def stop(self) -> None:
        if self._capture is not None:
            self._capture.stop()
        if self._engine is not None:
            self._engine.stop()
        self._capture = None
        self._engine = None


def _meter(seconds: float) -> int:
    """Показывает уровень системного звука — быстрая проверка, что захват живой."""
    capture = SystemAudioCapture()
    levels: list[float] = []

    def on_block(block: np.ndarray) -> None:
        levels.append(_rms(block))

    if not capture.start(on_block):
        print("ошибка:", capture.last_error)
        return 1
    print(f"источник: {capture.info.backend} — {capture.info.device} ({capture.info.sample_rate} Гц)")
    deadline = time.monotonic() + seconds
    peak = 0.0
    while time.monotonic() < deadline:
        time.sleep(0.25)
        if levels:
            peak = max(peak, levels[-1])
            bar = "#" * int(min(40, levels[-1] * 400))
            print(f"уровень {levels[-1]:.4f} {bar}", flush=True)
    capture.stop()
    print("пик:", round(peak, 4), "— если 0, включите видео/музыку и повторите")
    return 0


def _selftest(path: str) -> int:
    """Прогоняет пайплайн по готовому WAV: проверка без микрофона и колонок."""
    import wave

    with wave.open(path) as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        print("нужен 16-бит WAV")
        return 2
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    data = _resample(data, rate)

    lines: list[str] = []

    def on_text(text: str, final: bool) -> None:
        lines.append(("[final] " if final else "[part]  ") + text)

    engine = SubtitleEngine(on_text)
    engine.start()
    step = int(TARGET_RATE * BLOCK_SECONDS)
    # Кормим в реальном темпе: иначе тайминги частичных распознаваний не сработают.
    for start in range(0, data.size, step):
        engine.feed(data[start : start + step])
        time.sleep(BLOCK_SECONDS)
    # Хвост тишины закрывает фразу и даёт финальное распознавание.
    silence = np.zeros(step, dtype=np.float32)
    for _ in range(int(SILENCE_SECONDS / BLOCK_SECONDS) + 6):
        engine.feed(silence)
        time.sleep(BLOCK_SECONDS)
    time.sleep(0.8)
    engine.stop()
    for line in lines[-12:]:
        print(line)
    print(f"строк: {len(lines)}")
    return 0 if lines else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Живые субтитры системного звука")
    parser.add_argument("--meter", action="store_true", help="показать уровень системного звука")
    parser.add_argument("--seconds", type=float, default=10.0, help="длительность проверки")
    parser.add_argument("--selftest", type=Path, default=None, help="прогнать WAV через пайплайн")
    args = parser.parse_args(argv)

    if args.selftest:
        return _selftest(str(args.selftest))
    if args.meter:
        return _meter(args.seconds)

    service = SubtitleService(lambda text, final: print(("[final] " if final else "[part]  ") + text))
    if not service.start():
        print("ошибка:", service.last_error)
        return 1
    print(f"слушаю: {service.info.backend} — {service.info.device}")
    try:
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
