"""tools/smoke_test.py — смоук-прогон подсистем без GUI.

Проверяет то, что не покрыто юнит-тестами: импорты всех модулей, запись и
чтение настроек, ограничение кэша озвучки, отчёт диагностики, поиск модели
распознавания, реальный синтез через сайдкар и целостность релизного архива.

Запуск:
    python tools/smoke_test.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(r"C:\Users\Admin\Desktop\BT-7274_V2")
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

results: list[tuple[str, bool, str]] = []


def step(name: str):
    def wrapper(func):
        started = time.perf_counter()
        try:
            detail = func() or ""
            results.append((name, True, f"{detail} ({time.perf_counter() - started:.2f} с)"))
        except Exception as exc:  # noqa: BLE001
            results.append((name, False, f"{type(exc).__name__}: {exc}"))
        return func

    return wrapper


@step("импорт версии")
def _version():
    import re

    import version

    # Версию не фиксируем: проверяем формат и согласованность имени сборки.
    assert re.fullmatch(r"\d+\.\d+\.\d+", version.__version__), version.__version__
    assert version.__version__ in version.RELEASE_NAME, version.RELEASE_NAME
    return version.RELEASE_NAME


@step("импорт модулей проекта")
def _imports():
    import asr_download  # noqa: F401
    import asr_sherpa
    import audio_devices  # noqa: F401
    import cache_maintenance  # noqa: F401
    import config  # noqa: F401
    import obs_control  # noqa: F401
    import wake_word  # noqa: F401
    import widgets  # noqa: F401

    return f"asr={asr_sherpa.available()}"


@step("импорт voice_server")
def _voice_server():
    import voice_server as vs

    assert vs.ENGINE == "piper", vs.ENGINE
    assert vs.PIPER_MODEL.name == "bt7274-ru-clean.onnx", vs.PIPER_MODEL.name
    assert vs.VOICE_PROFILE in {"classic", "clean", "presence"}, vs.VOICE_PROFILE
    return f"{vs.MODEL_VERSION}"


@step("настройки: запись/чтение")
def _prefs():
    import preferences

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        defaults = preferences.load_settings(base_dir=base)
        assert isinstance(defaults, dict) and defaults, "пустые настройки по умолчанию"
        merged = {**defaults, "reply_delay": "2.5", "vad_silence": "1.5", "wake_word": "on"}
        path = preferences.save_settings(merged, base_dir=base)
        assert path.exists(), path
        again = preferences.load_settings(base_dir=base)
        assert again["reply_delay"] == "2.5", again
        assert again["wake_word"] == "on", again
        return f"{path.name}, полей {len(again)}"


@step("кэш озвучки: prune")
def _cache():
    import cache_maintenance

    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for index in range(12):
            (directory / f"clip_{index}.wav").write_bytes(b"0" * 8192)
        removed, freed = cache_maintenance.prune_cache(
            directory, max_bytes=8192 * 4, max_files=100, min_age_seconds=0
        )
        left = len(list(directory.glob("*.wav")))
        assert left < 12, f"ничего не удалено: {left}"
        assert removed >= 8 and freed >= 8192 * 8, (removed, freed)
        return f"удалено {removed} файлов, освобождено {freed // 1024} КБ, осталось {left}"


@step("диагностика: отчёт")
def _diagnostics():
    import diagnostics

    report = diagnostics.run_all()
    checks = list(getattr(report, "checks", []))
    assert checks, "отчёт без проверок"
    with tempfile.TemporaryDirectory() as tmp:
        archive = diagnostics.build_report(report_dir=Path(tmp), report=report)
        assert Path(archive).exists(), archive
    failed = [c for c in checks if not c.ok]
    return f"проверок {len(checks)}, сбоев {len(failed)}"


@step("распознавание: self-test")
def _asr():
    import asr_sherpa

    spec = asr_sherpa.find_model(ROOT / "models" / "asr")
    assert spec is not None, "модель ASR не найдена"
    return f"{spec.kind}"


@step("голос: синтез через сайдкар-класс")
def _voice():
    import voice_server

    service = voice_server.VoiceService()
    data, info = service.synthesize("Пилот, проверка голосового канала.", "mild")
    assert len(data) > 20000, len(data)
    assert 0.5 < info["duration_s"] < 12, info
    data2, info2 = service.synthesize("Пилот, проверка голосового канала.", "mild")
    assert info2.get("cached") is True, info2
    assert abs(info["duration_s"] - info2["duration_s"]) < 0.05, (info, info2)
    return f"{info['duration_s']} с, rtf {info['rtf']}, кэш {info2['duration_s']} с"


@step("сборка релиза: проверка")
def _release():
    import subprocess

    out = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "pack_release.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout.strip().splitlines()[0]


print()
for name, ok, detail in results:
    mark = "OK  " if ok else "FAIL"
    print(f"{mark} {name:38s} {detail}")
failed = [r for r in results if not r[1]]
print(f"\nитого: {len(results) - len(failed)}/{len(results)} ok")
raise SystemExit(1 if failed else 0)

