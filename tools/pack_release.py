"""
tools/pack_release.py — сборка релизного архива BT-7274 и SHA256.

Версия берётся из version.py, поэтому скрипт не нужно править под каждый релиз.

Запуск:
    python tools/pack_release.py            # собрать release/BT-7274_V2_vX.Y.Z.zip
    python tools/pack_release.py --check    # только проверить текущие артефакты

Состав архива: BT-7274_Command.exe, папка BT7274_Voice, helmet.webp, README.md,
LICENSE и data/user_tools.json. Модели ASR/Whisper в архив не входят.
"""

from __future__ import annotations

import hashlib
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE_DIR = ROOT / "release"
EXE = ROOT / "dist" / "BT-7274_Command.exe"
VOICE_DIR = ROOT / "dist" / "BT7274_Voice"
OPTIONAL_FILES = ("helmet.webp", "README.md", "LICENSE")
USER_TOOLS = ROOT / "data" / "user_tools.json"


def read_version() -> str:
    text = (ROOT / "version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("version.py: не найдена строка __version__")
    return match.group(1)


def zip_path(version: str) -> Path:
    return RELEASE_DIR / f"BT-7274_V2_v{version}.zip"


def build(version: str) -> Path:
    if not EXE.is_file():
        raise SystemExit(f"Нет собранного exe: {EXE}")
    if not (VOICE_DIR / "BT7274_Voice.exe").is_file():
        raise SystemExit(f"Нет собранного сайдкара: {VOICE_DIR}")
    target = zip_path(version)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    entries = 0
    with zipfile.ZipFile(
        target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        archive.write(EXE, "BT-7274_Command.exe")
        entries += 1
        for path in sorted(VOICE_DIR.rglob("*")):
            if path.is_file():
                archive.write(path, Path("BT7274_Voice") / path.relative_to(VOICE_DIR))
                entries += 1
        for name in OPTIONAL_FILES:
            path = ROOT / name
            if not path.is_file():
                raise SystemExit(f"Нет обязательного файла: {path}")
            archive.write(path, name)
            entries += 1
        if USER_TOOLS.is_file():
            archive.write(USER_TOOLS, "data/user_tools.json")
            entries += 1
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    checksum = digest.hexdigest()
    (RELEASE_DIR / "SHA256.txt").write_text(
        f"{checksum}  {target.name}\n", encoding="utf-8"
    )
    print(f"zip: {target.name}  {target.stat().st_size / (1024 * 1024):.1f} MB  entries={entries}")
    print(f"sha256: {checksum}")
    return target


def check(version: str) -> int:
    target = zip_path(version)
    if not target.is_file():
        print(f"НЕТ АРХИВА: {target.name}")
        return 1
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        bad = archive.testzip()
        required = {
            "BT-7274_Command.exe",
            "BT7274_Voice/BT7274_Voice.exe",
            "helmet.webp",
            "README.md",
            "LICENSE",
        }
        missing = sorted(required - names)
        print(f"zip: {target.name}  entries={len(names)}  testzip={bad or 'ok'}")
        print("missing:", missing or "нет")
        if bad or missing:
            return 1
    checksum_line = (RELEASE_DIR / "SHA256.txt").read_text(encoding="utf-8").strip()
    print("SHA256.txt:", checksum_line)
    if target.name not in checksum_line:
        print("ВНИМАНИЕ: SHA256.txt не совпадает с текущим архивом")
        return 1
    return 0


def main() -> int:
    version = read_version()
    if "--check" in sys.argv:
        return check(version)
    build(version)
    return check(version)


if __name__ == "__main__":
    raise SystemExit(main())
