"""
diagnostics.py — самодиагностика BT-7274 и сбор отчёта о проблеме.

Проверки не зависят от PySide6: их вызывают и лаунчер, и тесты. Каждая проверка
возвращает Check с понятной причиной и подсказкой «что делать», чтобы вместо
молчания пользователь видел конкретный шаг.
"""

from __future__ import annotations

import json
import os
import platform
import socket
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil
import requests

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

TAGS_URL = os.environ.get("BT7274_OLLAMA_TAGS", "http://localhost:11434/api/tags")
VOICE_URL = os.environ.get("BT7274_LOCAL_TTS_URL", "http://127.0.0.1:8765").rstrip("/")
VOICE_HEALTH_URL = VOICE_URL + "/health"
OLLAMA_MODEL = (
    os.environ.get("BT7274_OLLAMA_MODEL", "llama3.2:3b").strip() or "llama3.2:3b"
)


@dataclass(frozen=True)
class Check:
    """Результат одной проверки подсистемы."""

    key: str
    title: str
    ok: bool
    detail: str
    hint: str = ""


@dataclass
class Report:
    """Сводка проверок для экрана «Состояние систем»."""

    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failed(self) -> list[Check]:
        return [check for check in self.checks if not check.ok]


def _model_size(root: Path) -> int:
    total = 0
    try:
        for weights in root.glob("models--*/snapshots/*/model.bin"):
            try:
                total += weights.stat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return total


def check_microphone(base_dir: Path | None = None) -> Check:
    """Есть ли устройство ввода и какое выбрано."""
    try:
        import audio_devices
    except Exception as error:  # noqa: BLE001 - диагностика не должна падать
        return Check(
            "microphone",
            "Микрофон",
            False,
            f"не удалось проверить: {error}",
            "Проверьте установку sounddevice и драйверы звука.",
        )
    try:
        index, label = audio_devices.resolve_input_device("auto")
        devices = audio_devices.list_input_devices()
    except Exception as error:  # noqa: BLE001
        return Check(
            "microphone",
            "Микрофон",
            False,
            f"ошибка опроса устройств: {error}",
            "Перезапустите БТ и проверьте микрофон в настройках Windows.",
        )
    if not devices:
        return Check(
            "microphone",
            "Микрофон",
            False,
            "устройства ввода не найдены",
            "Подключите гарнитуру или включите микрофон в настройках Windows.",
        )
    resolved = label if index is not None else "устройство по умолчанию"
    return Check(
        "microphone",
        "Микрофон",
        True,
        f"{resolved}; устройств ввода: {len(devices)}",
        "",
    )


def check_asr(base_dir: Path | None = None) -> Check:
    """Скачана ли модель распознавания речи и какой движок будет использован."""
    root = Path(base_dir or BASE_DIR)
    try:
        import asr_sherpa

        spec = asr_sherpa.find_model(root / "models" / "asr")
    except Exception:  # noqa: BLE001
        spec = None
    if spec is not None:
        return Check(
            "asr",
            "Распознавание речи",
            True,
            f"быстрый движок sherpa: {spec.directory.name} ({spec.kind})",
            "",
        )
    size = _model_size(root / "models" / "whisper")
    if size > 10 * 1024 * 1024:
        return Check(
            "asr",
            "Распознавание речи",
            True,
            f"модель Whisper на месте ({size / (1024 * 1024):.0f} МБ)",
            "",
        )
    return Check(
        "asr",
        "Распознавание речи",
        False,
        "модель распознавания не найдена локально",
        "Она скачается при первом запуске (~470 МБ, нужен интернет) "
        f"или положите модель в {root / 'models' / 'asr'} "
        "(быстрый GigaAM, см. README).",
    )


def check_ollama() -> Check:
    """Доступен ли сервер Ollama и загружена ли модель."""
    try:
        response = requests.get(TAGS_URL, timeout=2.5)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        return Check(
            "ollama",
            "Дата-ядро (Ollama)",
            False,
            f"сервер не отвечает: {error}",
            "Установите и запустите Ollama: https://ollama.com, затем "
            f"ollama pull {OLLAMA_MODEL}.",
        )
    names = [
        str(item.get("name", ""))
        for item in payload.get("models", [])
        if isinstance(item, dict)
    ]
    found = any(name == OLLAMA_MODEL or name.startswith(OLLAMA_MODEL) for name in names)
    if found:
        return Check(
            "ollama",
            "Дата-ядро (Ollama)",
            True,
            f"модель {OLLAMA_MODEL} найдена; всего моделей: {len(names)}",
            "",
        )
    return Check(
        "ollama",
        "Дата-ядро (Ollama)",
        False,
        f"сервер работает, но модели {OLLAMA_MODEL} нет (есть: {len(names)})",
        f"Выполните: ollama pull {OLLAMA_MODEL}",
    )


def _sidecar_path(base_dir: Path | None = None) -> Path | None:
    root = Path(base_dir or BASE_DIR)
    candidates = (
        root / "BT7274_Voice" / "BT7274_Voice.exe",
        root.parent / "BT-VoiceLab" / "voice_server.py",
        root / "BT-VoiceLab" / "voice_server.py",
    )
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    return None


def check_voice(base_dir: Path | None = None) -> Check:
    """Локальный голос: сайдкар найден и отвечает на /health."""
    sidecar = _sidecar_path(base_dir)
    health: dict[str, Any] | None = None
    try:
        response = requests.get(VOICE_HEALTH_URL, timeout=2.0)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict) and data.get("ok"):
                health = data
    except (requests.RequestException, ValueError):
        health = None
    if health:
        engine = health.get("engine", "?")
        model = health.get("model", "?")
        loaded = "загружена" if health.get("loaded") else "ещё не загружена"
        return Check(
            "voice",
            "Локальный голос",
            True,
            f"сайдкар {engine}, модель {model}, {loaded}",
            "",
        )
    if sidecar is not None:
        return Check(
            "voice",
            "Локальный голос",
            False,
            f"сайдкар найден ({sidecar.name}), но не отвечает на {VOICE_URL}",
            "Перезапустите БТ: он поднимет сайдкар сам. Если не помогло — "
            "запустите BT7274_Voice.exe вручную и проверьте logs\\voice_server.log.",
        )
    return Check(
        "voice",
        "Локальный голос",
        False,
        "папка BT7274_Voice рядом с программой не найдена",
        "Распакуйте архив релиза целиком: рядом с BT-7274_Command.exe должна "
        "лежать папка BT7274_Voice. Без неё голос уйдёт в облачный Edge TTS.",
    )


def check_obs() -> Check:
    """Запущен ли OBS (нужен для записи экрана)."""
    names = {"obs64.exe", "obs32.exe"}
    try:
        running = any(
            str(process.info.get("name") or "").lower() in names
            for process in psutil.process_iter(["name"])
        )
    except (psutil.Error, OSError):
        running = False
    if running:
        return Check("obs", "OBS Studio", True, "OBS запущен", "")
    return Check(
        "obs",
        "OBS Studio",
        False,
        "OBS не запущен",
        "Запись экрана и сцены недоступны без OBS с включённым obs-websocket (порт 4455).",
    )


def check_network() -> Check:
    """Есть ли сеть для облачного резерва и загрузки моделей."""
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=2.0).close()
        return Check("network", "Сеть", True, "интернет доступен", "")
    except OSError:
        return Check(
            "network",
            "Сеть",
            False,
            "интернет недоступен",
            "Облачный голос и первая загрузка моделей не работают. "
            "БТ продолжит работать офлайн, если модели уже скачаны.",
        )


def check_settings_file(base_dir: Path | None = None) -> Check:
    """Читается ли data/settings.json."""
    path = Path(base_dir or BASE_DIR) / "data" / "settings.json"
    if not path.exists():
        return Check(
            "settings",
            "Настройки",
            True,
            "файл ещё не создан (будут значения по умолчанию)",
            "",
        )
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return Check(
            "settings",
            "Настройки",
            False,
            f"файл повреждён: {error}",
            "Удалите data\\settings.json — БТ создаст его заново.",
        )
    return Check("settings", "Настройки", True, "settings.json читается", "")


def check_wake_word(base_dir: Path | None = None) -> Check:
    """Включена ли активация голосом и чем распознаётся позывной."""
    root = Path(base_dir or BASE_DIR)
    try:
        import preferences

        enabled = preferences.wake_enabled(
            preferences.load_settings(root).get("wake_word")
        )
    except Exception:  # noqa: BLE001
        enabled = False
    if not enabled:
        return Check(
            "wake",
            "Активация голосом",
            True,
            "выключена (используется только клавиша рации)",
            "",
        )
    fast = False
    try:
        import asr_sherpa

        fast = asr_sherpa.available() and asr_sherpa.model_present(
            root / "models" / "asr"
        )
    except Exception:  # noqa: BLE001
        fast = False
    if fast:
        return Check(
            "wake",
            "Активация голосом",
            True,
            "позывной «БТ», быстрый ASR (sherpa)",
            "",
        )
    return Check(
        "wake",
        "Активация голосом",
        True,
        "позывной «БТ», распознавание через Whisper (медленнее)",
        "Для мгновенной реакции скачайте модель ASR: "
        "«СОСТОЯНИЕ СИСТЕМ → СКАЧАТЬ ASR».",
    )


def run_all(base_dir: Path | None = None) -> Report:
    """Выполняет все проверки (сетевые — с короткими таймаутами)."""
    root = Path(base_dir or BASE_DIR)
    checks = [
        check_microphone(root),
        check_asr(root),
        check_wake_word(root),
        check_ollama(),
        check_voice(root),
        check_obs(),
        check_network(),
        check_settings_file(root),
    ]
    return Report(checks=checks)


def system_facts() -> dict[str, Any]:
    """Короткая сводка о машине и версии — для отчёта."""
    try:
        import version

        app_version = version.__version__
    except Exception:  # noqa: BLE001
        app_version = "?"
    memory = psutil.virtual_memory()
    return {
        "app_version": app_version,
        "windows": platform.platform(),
        "python": platform.python_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "cpu_cores": os.cpu_count(),
        "ram_total_gb": round(memory.total / (1024**3), 1),
        "base_dir": str(BASE_DIR),
    }


def build_report(
    base_dir: Path | None = None,
    report_dir: Path | None = None,
    report: Report | None = None,
) -> Path:
    """
    Собирает zip с логами, настройками и сводкой проверок.

    В архив намеренно не попадает chat_history.txt и заметки: отчёт о проблеме
    не должен содержать личных разговоров пилота.
    """
    root = Path(base_dir or BASE_DIR)
    destination = Path(report_dir) if report_dir else root / "reports"
    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = destination / f"bt7274_report_{stamp}.zip"
    summary = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "system": system_facts(),
        "checks": [asdict(check) for check in (report or run_all(root)).checks],
    }
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "summary.json",
            json.dumps(summary, ensure_ascii=False, indent=2),
        )
        for name in ("bt7274.log", "bt7274.log.1", "voice_server.log", "bt_voice_server.out"):
            path = root / "logs" / name
            if path.exists():
                archive.write(path, f"logs/{name}")
        for name in ("settings.json", "user_tools.json"):
            path = root / "data" / name
            if path.exists():
                archive.write(path, f"data/{name}")
    return target
