"""
cache_maintenance.py — ограничение размера дисковых кэшей озвучки БТ-7274.

Кэши `bt_voice_cache` (клиент) и `voice_cache` (сайдкар) раньше только росли:
каждая новая фраза добавляла mp3/wav и оставалась навсегда. Этот модуль
удаляет самые старые файлы, пока каталог не впишется в лимиты по объёму и
количеству файлов.

Модуль намеренно не зависит ни от PySide6, ни от numpy: его импортируют и
агент (main.py), и голосовой сайдкар (voice_server.py).
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

LOG = logging.getLogger("bt7274")

# Файлы моложе этого возраста не трогаем: их может писать другой поток/процесс.
DEFAULT_MIN_AGE_SECONDS = 120.0

# Лимиты по умолчанию. Переопределяются переменными окружения.
DEFAULT_MAX_BYTES = 96 * 1024 * 1024  # 96 МБ
DEFAULT_MAX_FILES = 600

ENV_MAX_MB = "BT7274_TTS_CACHE_MB"
ENV_MAX_FILES = "BT7274_TTS_CACHE_FILES"


def _env_int(name: str, default: int, minimum: int) -> int:
    """Читает положительное целое из окружения, иначе возвращает default."""
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def cache_limits() -> tuple[int, int]:
    """Возвращает (лимит_байт, лимит_файлов) с учётом переменных окружения."""
    limit_mb = _env_int(ENV_MAX_MB, DEFAULT_MAX_BYTES // (1024 * 1024), minimum=8)
    limit_files = _env_int(ENV_MAX_FILES, DEFAULT_MAX_FILES, minimum=50)
    return limit_mb * 1024 * 1024, limit_files


def prune_cache(
    directory: Path | str,
    max_bytes: int | None = None,
    max_files: int | None = None,
    min_age_seconds: float = DEFAULT_MIN_AGE_SECONDS,
) -> tuple[int, int]:
    """
    Удаляет самые старые файлы кэша, пока каталог не впишется в лимиты.

    Возвращает (удалено_файлов, освобождено_байт). Ошибки отдельных файлов
    игнорируются: кэш — не критичные данные, а гонка с записью возможна.
    """
    if max_bytes is None or max_files is None:
        env_bytes, env_files = cache_limits()
        max_bytes = env_bytes if max_bytes is None else max_bytes
        max_files = env_files if max_files is None else max_files

    root = Path(directory)
    try:
        if not root.is_dir():
            return 0, 0
        entries: list[tuple[float, int, Path]] = []
        total_bytes = 0
        for entry in root.iterdir():
            try:
                if not entry.is_file() or entry.is_symlink():
                    continue
                stat = entry.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, entry))
            total_bytes += stat.st_size
    except OSError:
        LOG.debug("Не удалось прочитать кэш %s", root, exc_info=True)
        return 0, 0

    if total_bytes <= max_bytes and len(entries) <= max_files:
        return 0, 0

    entries.sort(key=lambda item: item[0])
    deadline = time.time() - max(0.0, float(min_age_seconds))
    removed_files = 0
    freed_bytes = 0
    remaining = len(entries)
    for mtime, size, path in entries:
        if total_bytes <= max_bytes and remaining <= max_files:
            break
        if mtime > deadline:
            # Свежие файлы могут быть ещё не дописаны — оставляем их.
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            remaining -= 1
            total_bytes -= size
            continue
        except OSError:
            continue
        removed_files += 1
        freed_bytes += size
        remaining -= 1
        total_bytes -= size

    if removed_files:
        LOG.info(
            "Кэш %s: удалено файлов %s, освобождено %.1f МБ",
            root.name,
            removed_files,
            freed_bytes / (1024 * 1024),
        )
    return removed_files, freed_bytes
