"""
tools/piper_voice.py — подготовка датасета для обучения голоса Piper.

Шаги:
1. Читает исходные реплики (wav/mp3/ogg/flac) из --input.
2. Приводит к mono 22050 Гц, обрезает тишину по краям.
3. Распознаёт текст быстрым ASR (sherpa/GigaAM) и нормализует его.
4. Пишет <output>/wav/*.wav и <output>/metadata.csv в формате Piper (id|текст).

Дальше датасет превращается в piper_training скриптом prep_piper.py
(фононизация espeak + нормализация аудио), а обучение запускается piper_train.

Запуск:
    python tools/piper_voice.py prepare --input "C:\\...\\bt_voice_cache" --output "C:\\...\\dataset_piper"
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sp_signal

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TARGET_RATE = 22050
ASR_RATE = 16000
AUDIO_SUFFIXES = {".wav", ".mp3", ".ogg", ".flac", ".m4a"}
MIN_SECONDS = 0.7
MAX_SECONDS = 16.0
TRIM_MARGIN = 0.05
SILENCE_RATIO = 0.06

# Окружение прошлого обучения Piper (файлы автора голоса, не нашего проекта).
PIPER_SRC = Path(
    os.environ.get(
        "PIPER_SRC", r"C:\Users\Admin\Desktop\BT-VoiceLab\piper\src\python"
    )
)
ESPEAK_DLL = os.environ.get(
    "PHONEMIZER_ESPEAK_LIBRARY", r"C:\Program Files\eSpeak NG\libespeak-ng.dll"
)

LOG = logging.getLogger("piper_voice")


def load_audio(path: Path) -> tuple[np.ndarray, int]:
    data, rate = sf.read(str(path), dtype="float32", always_2d=False)
    audio = np.asarray(data, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio.reshape(-1), int(rate)


def resample(audio: np.ndarray, rate: int, target: int) -> np.ndarray:
    if rate == target:
        return audio.astype(np.float32, copy=False)
    divisor = int(np.gcd(rate, target))
    converted = sp_signal.resample_poly(audio, target // divisor, rate // divisor)
    return np.ascontiguousarray(converted, dtype=np.float32)


def trim_silence(audio: np.ndarray, rate: int) -> np.ndarray:
    """Обрезает тишину по краям по порогу относительно громкости речи."""
    frame = max(1, int(rate * 0.02))
    usable = audio.size - (audio.size % frame)
    if usable < frame * 4:
        return audio
    frames = audio[:usable].reshape(-1, frame)
    rms = np.sqrt(np.mean(np.square(frames), axis=1) + 1e-12)
    peak = float(np.max(rms))
    if peak <= 1e-6:
        return audio
    threshold = max(0.004, peak * SILENCE_RATIO)
    active = np.where(rms >= threshold)[0]
    if active.size == 0:
        return audio
    start = max(0, int(active[0] * frame - rate * TRIM_MARGIN))
    end = min(audio.size, int((active[-1] + 1) * frame + rate * TRIM_MARGIN))
    return audio[start:end]


def normalize_text(text: str) -> str:
    value = " ".join(str(text or "").split()).strip().lower()
    value = re.sub(r"[^а-яё0-9\s,.;:!?—-]", " ", value)
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"\s+([,.;:!?])", r"\1", value)
    value = value.strip(" ,;:—-")
    if not value:
        return ""
    if value[-1] not in ".!?":
        value += "."
    return value


def build_asr():
    import asr_sherpa

    engine = asr_sherpa.SherpaAsrEngine()
    if not engine.preload():
        raise SystemExit("ASR-модель не загрузилась: нужна GigaAM в models\\asr")
    return engine


def prepare(input_dir: Path, output_dir: Path) -> int:
    files = sorted(
        path
        for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in AUDIO_SUFFIXES
    )
    if not files:
        raise SystemExit(f"В {input_dir} нет аудиофайлов")
    (output_dir / "wav").mkdir(parents=True, exist_ok=True)
    engine = build_asr()

    rows: list[tuple[str, str]] = []
    skipped = 0
    total_seconds = 0.0
    for index, path in enumerate(files, 1):
        try:
            audio, rate = load_audio(path)
            audio = resample(audio, rate, TARGET_RATE)
            audio = trim_silence(audio, TARGET_RATE)
            duration = audio.size / TARGET_RATE
            if duration < MIN_SECONDS or duration > MAX_SECONDS:
                LOG.warning("пропуск %s: %.1f с вне диапазона", path.name, duration)
                skipped += 1
                continue
            peak = float(np.max(np.abs(audio))) if audio.size else 0.0
            if peak <= 1e-5:
                LOG.warning("пропуск %s: тишина", path.name)
                skipped += 1
                continue
            asr_audio = resample(audio, TARGET_RATE, ASR_RATE)
            text = normalize_text(engine.transcribe(asr_audio))
            if len(text) < 4:
                LOG.warning("пропуск %s: пустой текст", path.name)
                skipped += 1
                continue
            identifier = re.sub(r"[^0-9A-Za-z_.-]", "_", path.stem)[:80]
            target = output_dir / "wav" / f"{identifier}.wav"
            sf.write(str(target), audio, TARGET_RATE, subtype="PCM_16")
            rows.append((identifier, text))
            total_seconds += duration
        except Exception as error:  # noqa: BLE001
            LOG.warning("пропуск %s: %s", path.name, error)
            skipped += 1
        if index % 25 == 0:
            LOG.info("%s/%s обработано, ok=%s skip=%s", index, len(files), len(rows), skipped)

    if not rows:
        raise SystemExit("Не удалось подготовить ни одной реплики")
    with (output_dir / "metadata.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.writer(handle, delimiter="|", lineterminator="\n")
        for identifier, text in rows:
            writer.writerow((identifier, text))
    LOG.info(
        "готово: %s реплик, %.1f мин, пропущено %s -> %s",
        len(rows),
        total_seconds / 60,
        skipped,
        output_dir,
    )
    return 0


def _training_imports():
    """Импортирует piper_train из окружения прошлого обучения."""
    if str(PIPER_SRC) not in sys.path:
        sys.path.insert(0, str(PIPER_SRC))
    os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", ESPEAK_DLL)
    import json as _json

    from phonemizer.backend import EspeakBackend
    from piper_train.norm_audio import cache_norm_audio, make_silence_detector

    return _json, EspeakBackend, cache_norm_audio, make_silence_detector


def _phonemize(backend, text: str, id_map: dict) -> tuple[str, list[int]]:
    phonemes = backend.phonemize([text])[0]
    ids = [1, 0]  # BOS + pad
    for char in phonemes:
        entry = id_map.get(char)
        if entry:
            ids.extend([entry[0], 0])
    ids.append(2)  # EOS
    return phonemes, ids


def preprocess(
    input_dir: Path,
    output_dir: Path,
    config_path: Path,
    language: str = "ru",
    sample_rate: int = TARGET_RATE,
) -> int:
    """Фононизация espeak + кэш нормализованного аудио -> dataset.jsonl."""
    json_mod, EspeakBackend, cache_norm_audio, make_silence_detector = (
        _training_imports()
    )
    base = json_mod.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    audio_cfg = dict(base.get("audio") or {})
    audio_cfg["sample_rate"] = sample_rate
    config = dict(base)
    config.update(
        {
            "dataset": "bt7274_clean",
            "audio": audio_cfg,
            "espeak": {"voice": language},
            "phoneme_type": "espeak",
            "num_speakers": 1,
            "speaker_id_map": {},
        }
    )
    config.setdefault(
        "inference",
        {"noise_scale": 0.5, "length_scale": 1.0, "noise_w": 0.333},
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config.json").write_text(
        json_mod.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    cache_dir = output_dir / "cache" / str(sample_rate)
    cache_dir.mkdir(parents=True, exist_ok=True)
    id_map = config["phoneme_id_map"]
    backend = EspeakBackend(language, preserve_punctuation=True, with_stress=True)
    detector = make_silence_detector()

    ok = 0
    skipped = 0
    with (input_dir / "metadata.csv").open(encoding="utf-8") as meta, (
        output_dir / "dataset.jsonl"
    ).open("w", encoding="utf-8") as dataset:
        for row in csv.reader(meta, delimiter="|"):
            if len(row) < 2:
                continue
            identifier, text = row[0].strip(), row[1].strip()
            wav_path = input_dir / "wav" / f"{identifier}.wav"
            if not wav_path.is_file():
                LOG.warning("нет файла %s", wav_path.name)
                skipped += 1
                continue
            try:
                phonemes, phoneme_ids = _phonemize(backend, text, id_map)
                if len(phoneme_ids) < 5:
                    skipped += 1
                    continue
                norm_path, spec_path = cache_norm_audio(
                    wav_path, cache_dir, detector, sample_rate
                )
                dataset.write(
                    json_mod.dumps(
                        {
                            "phoneme_ids": phoneme_ids,
                            "audio_norm_path": str(norm_path),
                            "audio_spec_path": str(spec_path),
                            "text": text,
                            "phonemes": phonemes,
                            "audio_path": str(wav_path.resolve()),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                ok += 1
            except Exception as error:  # noqa: BLE001
                LOG.warning("пропуск %s: %s", identifier, error)
                skipped += 1
            if (ok + skipped) % 50 == 0:
                LOG.info("preprocess: обработано %s, ok=%s", ok + skipped, ok)
    LOG.info("preprocess готово: ok=%s skip=%s -> %s", ok, skipped, output_dir)
    return 0 if ok else 1


def export_onnx(checkpoint: Path, output: Path, config_path: Path) -> int:
    """Экспортирует чекпоинт в ONNX и кладёт рядом .onnx.json для Piper."""
    output.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PIPER_SRC) + os.pathsep + env.get("PYTHONPATH", "")
    command = [
        sys.executable,
        "-m",
        "piper_train.export_onnx",
        str(checkpoint),
        str(output),
    ]
    LOG.info("экспорт: %s", " ".join(command))
    result = subprocess.run(command, env=env)
    if result.returncode != 0:
        return result.returncode
    import json as _json

    config = _json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    sidecar = output.with_suffix(output.suffix + ".json")
    sidecar.write_text(
        _json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    LOG.info("готово: %s + %s", output.name, sidecar.name)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Подготовка и обучение Piper")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare_cmd = sub.add_parser("prepare", help="собрать wav + metadata.csv")
    prepare_cmd.add_argument("--input", required=True)
    prepare_cmd.add_argument("--output", required=True)

    preprocess_cmd = sub.add_parser(
        "preprocess", help="фононизация и dataset.jsonl (нужно train-окружение)"
    )
    preprocess_cmd.add_argument("--input", required=True)
    preprocess_cmd.add_argument("--output", required=True)
    preprocess_cmd.add_argument("--config", required=True)
    preprocess_cmd.add_argument("--language", default="ru")

    export_cmd = sub.add_parser("export", help="чекпоинт -> ONNX + .onnx.json")
    export_cmd.add_argument("--checkpoint", required=True)
    export_cmd.add_argument("--output", required=True)
    export_cmd.add_argument("--config", required=True)

    args = parser.parse_args()
    if args.command == "prepare":
        return prepare(Path(args.input), Path(args.output))
    if args.command == "preprocess":
        return preprocess(
            Path(args.input),
            Path(args.output),
            Path(args.config),
            language=args.language,
        )
    if args.command == "export":
        return export_onnx(
            Path(args.checkpoint), Path(args.output), Path(args.config)
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
