"""
asr_download.py — загрузка русской модели GigaAM для быстрого ASR.

Модель не входит в поставку BT-7274: у GigaAM собственная лицензия
(некоммерческое использование), поэтому пользователь скачивает её сам,
а приложение только использует готовые файлы в models\\asr.

Загрузка идёт потоком с отчётом о прогрессе; распаковка — tar.bz2.
"""

from __future__ import annotations

import logging
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Callable

import requests

LOG = logging.getLogger("bt7274")

GIGAAM_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-nemo-ctc-giga-am-v2-russian-2025-04-19.tar.bz2"
)
GIGAAM_APPROX_MB = 160
DOWNLOAD_TIMEOUT = (10, 120)

ProgressCallback = Callable[[int, int], None]


def download_and_install(
    target_dir: Path | str,
    url: str = GIGAAM_URL,
    progress: ProgressCallback | None = None,
) -> Path:
    """
    Скачивает архив с моделью и распаковывает его в target_dir.

    Возвращает путь к папке модели. Бросает requests.RequestException или
    OSError — вызывающий код показывает причину пользователю.
    """
    destination = Path(target_dir)
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bt7274-asr-") as temporary:
        archive_path = Path(temporary) / "model.tar.bz2"
        with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            with archive_path.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    downloaded += len(chunk)
                    if progress is not None:
                        progress(downloaded, total)
        LOG.info(
            "Модель ASR скачана: %.1f МБ", archive_path.stat().st_size / (1024 * 1024)
        )
        with tarfile.open(archive_path, mode="r:bz2") as archive:
            members = archive.getmembers()
            for member in members:
                name = member.name.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise OSError(f"Небезопасный путь в архиве: {member.name}")
            # filter="data" закрывает symlink/hardlink-выходы за пределы папки,
            # а в Python 3.14 это поведение станет умолчанием.
            try:
                archive.extractall(destination, filter="data")
            except TypeError:  # Python < 3.12 не знает про filter
                archive.extractall(destination)
            roots = {
                Path(member.name).parts[0]
                for member in members
                if Path(member.name).parts
            }
    LOG.info("Модель ASR установлена в %s", destination)
    for root in sorted(roots):
        candidate = destination / root
        if candidate.is_dir():
            return candidate
    return destination


def remove_model(path: Path | str) -> None:
    """Удаляет папку модели (кнопка «освободить место»)."""
    target = Path(path)
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
