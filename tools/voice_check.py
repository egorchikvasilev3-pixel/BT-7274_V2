"""tools/voice_check.py — объективная проверка озвучки: слова, темп, тон, спектр.

Зачем: на слух «качество голоса» оценивается субъективно, а при обучении модели
нужны повторяемые метрики. Скрипт прогоняет WAV через распознавание (GigaAM CTC
из models/asr) и считает медианный F0, длительность и распределение энергии по
полосам — по ним видно «бубнёж» (перебор низа), провал разборчивости и уплывание
тона.

Запуск:
    python tools/voice_check.py samples/voice_clean/*.wav
    python tools/voice_check.py --no-asr samples/voice_clean/prof_clean_warmup.wav

Требует пакет sherpa-onnx и скачанную модель распознавания (кнопка «Скачать ASR»
в настройках приложения или tools/asr_download.py).
"""

from __future__ import annotations

import argparse
import glob
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
ASR_DIR = ROOT / "models" / "asr"
ASR_MODEL = ASR_DIR / "sherpa-onnx-nemo-ctc-giga-am-v2-russian-2025-04-19" / "model.int8.onnx"
ASR_TOKENS = ASR_MODEL.with_name("tokens.txt")


def load_wav(path: Path) -> tuple[np.ndarray, int]:
    """Читает WAV в моно float32.

    Через soundfile, когда он есть: модуль `wave` не умеет 24-бит и молча
    отдаёт стерео как чередование каналов — цифрам такого замера нельзя верить.
    """
    try:
        import soundfile as sf

        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
        return np.ascontiguousarray(mono, dtype=np.float32), int(rate)
    except ImportError:
        pass
    with wave.open(str(path)) as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 3:
        triplets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        packed = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        packed = np.where(packed & 0x800000, packed - 0x1000000, packed)
        samples = packed.astype(np.float32) / 8388608.0
    elif width == 4:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"неизвестная разрядность WAV: {width * 8} бит")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(samples, dtype=np.float32), int(rate)


def median_f0(samples: np.ndarray, rate: int) -> float:
    """Медианный F0 по озвученным кадрам: ниже 100 Гц — «бубнёж» и потеря тона."""
    frame = int(0.04 * rate)
    hop = int(0.02 * rate)
    low, high = int(rate / 320), int(rate / 55)
    values: list[float] = []
    for start in range(0, max(0, samples.size - frame), hop):
        chunk = samples[start : start + frame]
        if float(np.sqrt(np.mean(chunk**2))) < 0.02:
            continue
        chunk = chunk - chunk.mean()
        corr = np.correlate(chunk, chunk, "full")[frame - 1 :]
        if high >= corr.size:
            continue
        index = int(np.argmax(corr[low:high])) + low
        if corr[index] > 0.3 * corr[0]:
            values.append(rate / index)
    return float(np.median(values)) if values else 0.0


def band_shares(samples: np.ndarray, rate: int) -> tuple[float, float, float, float, float]:
    """Доли энергии: <100 Гц, 100–300 Гц, 0.3–3.4 кГц, 3.4–8 кГц и спектральный центроид."""
    if samples.size < 16 or rate <= 0:
        # Пустой или слишком короткий файл: метрики не определены, но это не падение.
        return 0.0, 0.0, 0.0, 0.0, 0.0
    windowed = samples * np.hanning(samples.size)
    spectrum = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(samples.size, 1 / rate)
    total = float((spectrum**2).sum()) or 1e-9

    def share(low: float, high: float) -> float:
        mask = (freqs >= low) & (freqs < high)
        return float((spectrum[mask] ** 2).sum()) / total * 100.0

    centroid = float((freqs * spectrum**2).sum() / total)
    return share(0, 100), share(100, 300), share(300, 3400), share(3400, 8000), centroid


class Recognizer:
    """Ленивая загрузка GigaAM: без модели скрипт просто пропускает распознавание."""

    def __init__(self) -> None:
        self._engine = None

    def available(self) -> bool:
        if self._engine is not None:
            return True
        if not (ASR_MODEL.exists() and ASR_TOKENS.exists()):
            return False
        try:
            import sherpa_onnx
        except ImportError:
            return False
        self._engine = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            model=str(ASR_MODEL),
            tokens=str(ASR_TOKENS),
            num_threads=2,
            sample_rate=16000,
        )
        return True

    def transcribe(self, samples: np.ndarray, rate: int) -> str:
        if not self.available() or self._engine is None:
            return ""
        if rate != 16000:
            count = int(round(samples.size * 16000 / rate))
            samples = np.interp(
                np.linspace(0, samples.size - 1, count), np.arange(samples.size), samples
            ).astype(np.float32)
        stream = self._engine.create_stream()
        stream.accept_waveform(16000, samples)
        self._engine.decode_stream(stream)
        return stream.result.text


def check(path: Path, recognizer: Recognizer | None, with_asr: bool) -> dict[str, object]:
    samples, rate = load_wav(path)
    low, mid, speech, high, centroid = band_shares(samples, rate)
    result: dict[str, object] = {
        "file": path.name,
        "duration": samples.size / rate if rate else 0.0,
        "f0": median_f0(samples, rate),
        "rms": float(np.sqrt(np.mean(samples**2))) if samples.size else 0.0,
        "peak": float(np.abs(samples).max()) if samples.size else 0.0,
        "bands": (low, mid, speech, high, centroid),
        "text": "",
    }
    if with_asr and recognizer is not None and samples.size >= 400:
        result["text"] = recognizer.transcribe(samples, rate)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Проверка озвучки: слова, темп, тон, спектр")
    parser.add_argument("paths", nargs="+", help="WAV-файлы или маски (glob)")
    parser.add_argument("--no-asr", action="store_true", help="не запускать распознавание")
    args = parser.parse_args(argv)

    files: list[Path] = []
    for item in args.paths:
        matches = glob.glob(item)
        files.extend(Path(m) for m in (matches or [item]))
    files = [f for f in files if f.exists()]
    if not files:
        print("Не найдено ни одного WAV-файла", file=sys.stderr)
        return 2

    recognizer = None if args.no_asr else Recognizer()
    with_asr = not args.no_asr and recognizer is not None and recognizer.available()

    print(
        "{:28s} {:>7s} {:>7s} {:>6s} {:>6s} {:>7s} {:>8s} {:>7s}".format(
            "файл", "сек", "F0 Гц", "rms", "<100", "0.3-3.4k", "centroid", ""
        )
    )
    for path in files:
        try:
            data = check(path, recognizer, with_asr)
        except Exception as error:  # noqa: BLE001 - битый файл не должен ронять прогон
            print(f"{path.name:28s} ОШИБКА ЧТЕНИЯ: {type(error).__name__}: {error}")
            continue
        low, _mid, speech, _high, centroid = data["bands"]  # type: ignore[misc]
        print(
            "{:28s} {:7.2f} {:7.1f} {:6.3f} {:5.1f}% {:6.1f}% {:8.0f}".format(
                str(data["file"])[:28],
                float(data["duration"]),  # type: ignore[arg-type]
                float(data["f0"]),  # type: ignore[arg-type]
                float(data["rms"]),  # type: ignore[arg-type]
                low,
                speech,
                centroid,
            )
        )
        if data["text"]:
            print(f"    → {data['text']}")
    if args.no_asr:
        print("\n(распознавание отключено флагом --no-asr)")
    elif not with_asr:
        print("\n(распознавание пропущено: нет модели ASR или пакета sherpa-onnx)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
