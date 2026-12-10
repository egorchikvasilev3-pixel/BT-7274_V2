r"""
tools/improve_dataset.py — улучшение датасета Piper перед обучением.

Что делает:
1. Пунктуация. GigaAM выдаёт текст без запятых, а знаки управляют паузами и
   интонацией. Просим локальную LLM расставить знаки, но принимаем ответ только
   если последовательность слов не изменилась (иначе — правило-фолбэк).
2. Контроль аудио. Отбрасываем клипы с клиппингом, слишком тихие и обрезанные
   по краям (речь в первых/последних 20 мс).

Результат — новый каталог с wav/ и metadata.csv, готовый для preprocess.

Запуск:
    python tools/improve_dataset.py --input "...\dataset_piper" --output "...\dataset_piper2"
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
OLLAMA_URL = os.environ.get("BT7274_OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("BT7274_OLLAMA_MODEL", "llama3.2:3b")

SYSTEM_PROMPT = (
    "Ты корректор русской пунктуации. Добавь запятые, точки и тире там, где это "
    "нужно по смыслу. Строго запрещено менять, добавлять или удалять слова, "
    "числа и имена. Верни только исправленный текст одной строкой, без пояснений."
)

WORD_RE = re.compile(r"[а-яё0-9]+", re.IGNORECASE)
CONJUNCTIONS = (
    "но",
    "а",
    "что",
    "чтобы",
    "потому что",
    "если",
    "когда",
    "который",
    "которая",
    "которое",
    "которые",
    "хотя",
    "пока",
    "зато",
)
LOG = logging.getLogger("improve")


def words(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


INTRO_WORDS = (
    "отлично",
    "хорошо",
    "так точно",
    "понял",
    "принято",
    "внимание",
    "готов",
    "конечно",
    "спасибо",
)

# Типичные ошибки ASR в игровых терминах BT.
LEXICON_FIXES = (
    (re.compile(r"\bшлен\w*\b", re.IGNORECASE), "шлем"),
    (re.compile(r"\bшлей\w*\b", re.IGNORECASE), "шлем"),
    (re.compile(r"\bшлеи\b", re.IGNORECASE), "шлем"),
    (re.compile(r"\bгибется\b", re.IGNORECASE), "бьется"),
)


def polish(text: str) -> str:
    """Второй проход: лексика и запятые после вводных слов."""
    value = " ".join(str(text or "").split()).strip()
    for pattern, replacement in LEXICON_FIXES:
        value = pattern.sub(replacement, value)
    for intro in INTRO_WORDS:
        pattern = re.compile(rf"^({intro})\s+(?=\S)", re.IGNORECASE)
        match = pattern.match(value)
        if match and "," not in match.group(1):
            value = pattern.sub(rf"{match.group(1)}, ", value, count=1)
            break
    # Запятая перед союзами вводится только для явных придаточных,
    # чтобы не испортить простые перечисления («шлем и оружие»).
    value = re.sub(r"\s*,\s*", ", ", value)
    value = re.sub(r",\s*,", ",", value)
    value = re.sub(r"\s+([.!?])", r"\1", value)
    return value


def rule_punctuate(text: str) -> str:
    """Осторожная расстановка знаков без изменения слов."""
    value = " ".join(text.split()).strip()
    if not value:
        return ""
    for conj in CONJUNCTIONS:
        value = re.sub(rf"\s+({conj})\s+", r", \1 ", value, flags=re.IGNORECASE)
    # Обращение «пилот» в начале или конце фразы.
    value = re.sub(r"^пилот\s+", "Пилот, ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+пилот([.!?]?)$", r", пилот\1", value, flags=re.IGNORECASE)
    value = re.sub(r"\s*,\s*", ", ", value)
    value = re.sub(r"\s+([.!?])", r"\1", value)
    value = value[0].upper() + value[1:] if value else value
    if value[-1] not in ".!?":
        value += "."
    return value


def _ollama_available() -> bool:
    try:
        import requests

        return requests.get(f"{OLLAMA_URL}/api/tags", timeout=3).status_code == 200
    except Exception:  # noqa: BLE001
        return False


def llm_punctuate(text: str) -> str | None:
    """Просит LLM расставить знаки; None, если ответ испортил слова."""
    try:
        import requests

        response = requests.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": OLLAMA_MODEL,
                "stream": False,
                "think": False,
                "options": {"temperature": 0.0, "num_predict": 160},
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": text},
                ],
            },
            timeout=60,
        )
        response.raise_for_status()
        content = str(response.json().get("message", {}).get("content", "")).strip()
    except Exception:  # noqa: BLE001
        return None
    content = content.splitlines()[0].strip().strip('"«»')
    if not content:
        return None
    if words(content) != words(text):
        return None
    return content


def audio_quality(path: Path) -> tuple[bool, str]:
    """Проверяет клиппинг, громкость и обрезанность краёв."""
    try:
        audio, rate = sf.read(str(path), dtype="float32", always_2d=False)
    except OSError as error:
        return False, f"не читается: {error}"
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if audio.size < int(rate * 0.5):
        return False, "слишком короткий"
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak >= 0.999:
        clipped = float(np.mean(np.abs(audio) >= 0.995))
        if clipped > 0.001:
            return False, f"клиппинг {clipped * 100:.2f}%"
    rms = float(np.sqrt(np.mean(np.square(audio)) + 1e-12))
    if rms < 0.003:
        return False, "слишком тихий"
    edge = max(1, int(rate * 0.02))
    head = float(np.sqrt(np.mean(np.square(audio[:edge])) + 1e-12))
    tail = float(np.sqrt(np.mean(np.square(audio[-edge:])) + 1e-12))
    if head > max(0.06, rms * 1.8):
        return False, "обрезано начало"
    if tail > max(0.06, rms * 1.8):
        return False, "обрезан конец"
    return True, "ok"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Пунктуация и чистка датасета")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--no-llm", action="store_true", help="только правило-фолбэк")
    parser.add_argument(
        "--polish",
        action="store_true",
        help="только второй проход по готовому metadata.csv (без аудио)",
    )
    args = parser.parse_args()

    source = Path(args.input)
    target = Path(args.output)
    if args.polish:
        metadata = source / "metadata.csv"
        rows = 0
        with metadata.open(encoding="utf-8") as handle:
            entries = [row for row in csv.reader(handle, delimiter="|") if len(row) >= 2]
        with metadata.open("w", encoding="utf-8", newline="\n") as handle:
            writer = csv.writer(handle, delimiter="|", lineterminator="\n")
            for identifier, text in entries:
                writer.writerow((identifier, polish(text)))
                rows += 1
        LOG.info("polish: %s строк в %s", rows, metadata)
        return 0 if rows else 1
    (target / "wav").mkdir(parents=True, exist_ok=True)
    use_llm = not args.no_llm and _ollama_available()
    LOG.info("пунктуация: %s", "LLM " + OLLAMA_MODEL if use_llm else "правила")

    rows: list[tuple[str, str]] = []
    dropped = 0
    llm_used = 0
    started = time.time()
    with (source / "metadata.csv").open(encoding="utf-8") as handle:
        entries = [row for row in csv.reader(handle, delimiter="|") if len(row) >= 2]

    for index, (identifier, text) in enumerate(entries, 1):
        wav = source / "wav" / f"{identifier}.wav"
        if not wav.is_file():
            dropped += 1
            continue
        ok, reason = audio_quality(wav)
        if not ok:
            LOG.info("пропуск %s: %s", identifier, reason)
            dropped += 1
            continue
        punctuated = llm_punctuate(text) if use_llm else None
        if punctuated:
            llm_used += 1
        else:
            punctuated = rule_punctuate(text)
        destination = target / "wav" / f"{identifier}.wav"
        try:
            os.link(wav, destination)
        except OSError:
            shutil.copy2(wav, destination)
        rows.append((identifier, punctuated))
        if index % 50 == 0:
            LOG.info("%s/%s готово (LLM: %s)", index, len(entries), llm_used)

    with (target / "metadata.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.writer(handle, delimiter="|", lineterminator="\n")
        for identifier, text in rows:
            writer.writerow((identifier, text))

    summary = {
        "source": str(source),
        "output": str(target),
        "rows": len(rows),
        "dropped": dropped,
        "llm_punctuated": llm_used,
        "seconds": round(time.time() - started, 1),
        "model": OLLAMA_MODEL if use_llm else "rules",
    }
    (target / "improve_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    LOG.info(
        "готово: %s строк, отброшено %s, LLM %s, %.0f c",
        len(rows),
        dropped,
        llm_used,
        summary["seconds"],
    )
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
