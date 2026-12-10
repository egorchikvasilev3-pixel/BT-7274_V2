"""tools/publish_release.py — публикация релиза BT-7274 на GitHub.

Создаёт тег версии из version.py, публикует релиз с текстом из
`release/RELEASE_NOTES.md` и заливает архив с сборкой + SHA256.txt.

Запуск:
    python tools/publish_release.py --dry-run    # показать, что будет сделано
    python tools/publish_release.py              # создать тег, релиз и залить архив

Токен берётся из менеджера учётных данных Git (как при push), в вывод не попадает.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
RELEASE_DIR = ROOT / "release"
OWNER = "egorchikvasilev3-pixel"
REPO = "BT-7274_V2"
GIT = r"C:\Users\Admin\AppData\Local\GitHubDesktop\app-3.6.11\resources\app\git\cmd\git.exe"


def app_version() -> str:
    text = (ROOT / "version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("version.py: не найдена строка __version__")
    return match.group(1)


def archive_path(version: str) -> Path:
    return RELEASE_DIR / f"BT-7274_V2_v{version}.zip"


def get_token() -> str:
    env = {**os.environ, "GCM_INTERACTIVE": "never", "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(
        [GIT, "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        env=env,
        timeout=30,
    )
    if result.returncode != 0:
        raise SystemExit(f"credential fill failed: {result.returncode}")
    for line in result.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("GitHub token not found")


def create_tag(token: str, version: str, commit: str) -> None:
    """Создаёт annotated-тег версии на локальном коммите и пушит его."""
    exists = subprocess.run(
        [GIT, "rev-parse", "--verify", f"v{version}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if exists.returncode != 0:
        subprocess.run(
            [GIT, "tag", "-a", f"v{version}", "-m", f"BT-7274 V{version}", commit],
            cwd=ROOT,
            check=True,
        )
        print(f"тег v{version} создан", flush=True)
    push = subprocess.run(
        [GIT, "push", "origin", f"refs/tags/v{version}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "GCM_INTERACTIVE": "never", "GIT_TERMINAL_PROMPT": "0"},
    )
    if push.returncode != 0 and "already exists" not in (push.stderr or "").lower():
        print(push.stderr.strip()[:400], flush=True)
        raise SystemExit("не удалось отправить тег")


def get_or_create_release(session: requests.Session, api: str, version: str, body: str) -> dict:
    tag = f"v{version}"
    existing = session.get(f"{api}/releases/tags/{tag}", timeout=60)
    if existing.status_code == 200:
        release = existing.json()
        print(f"релиз {tag} уже есть (id {release['id']}), обновляю текст", flush=True)
        resp = session.patch(
            f"{api}/releases/{release['id']}",
            json={"body": body, "name": f"BT-7274 V{version}"},
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()

    payload = {
        "tag_name": tag,
        "target_commitish": "main",
        "name": f"BT-7274 V{version}",
        "body": body,
        "draft": False,
        "prerelease": False,
    }
    resp = session.post(f"{api}/releases", json=payload, timeout=120)
    if resp.status_code >= 300:
        print(resp.text[:800], flush=True)
        resp.raise_for_status()
    print(f"релиз {tag} создан", flush=True)
    return resp.json()


def upload_asset(
    session: requests.Session,
    api: str,
    release: dict,
    path: Path,
    content_type: str,
) -> None:
    for asset in release.get("assets", []):
        if asset.get("name") == path.name:
            session.delete(f"{api}/releases/assets/{asset['id']}", timeout=60)
            print(f"старый ассет {path.name} удалён", flush=True)

    upload_url = release["upload_url"].split("{", 1)[0]
    size = path.stat().st_size
    print(f"загружаю {path.name} ({size / (1024 * 1024):.1f} МБ)…", flush=True)
    started = time.perf_counter()
    with path.open("rb") as handle:
        resp = session.post(
            upload_url,
            params={"name": path.name},
            headers={
                **session.headers,
                "Content-Type": content_type,
                "Content-Length": str(size),
            },
            data=handle,
            timeout=(60, 3600),
        )
    if resp.status_code >= 300:
        print(resp.text[:800], flush=True)
        resp.raise_for_status()
    asset = resp.json()
    elapsed = time.perf_counter() - started
    print(
        f"  {asset.get('name')}: {asset.get('size')} байт, {asset.get('state')}, "
        f"{elapsed:.1f} с",
        flush=True,
    )
    if asset.get("size") != size:
        print("ВНИМАНИЕ: размер загруженного файла отличается от локального", flush=True)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Публикация релиза BT-7274 на GitHub")
    parser.add_argument("--dry-run", action="store_true", help="ничего не менять, только показать план")
    args = parser.parse_args(argv)

    version = app_version()
    archive = archive_path(version)
    checksum = RELEASE_DIR / "SHA256.txt"
    notes = RELEASE_DIR / "RELEASE_NOTES.md"
    if not archive.is_file():
        raise SystemExit(f"нет архива: {archive} (соберите tools/pack_release.py)")
    if not notes.is_file():
        raise SystemExit(f"нет текста релиза: {notes}")

    body = notes.read_text(encoding="utf-8").strip()
    print(f"версия: {version}\nархив: {archive.name} ({archive.stat().st_size / (1024 * 1024):.1f} МБ)")
    print(f"текст релиза: {len(body)} символов")
    if args.dry_run:
        print("dry-run: тег, релиз и загрузка не выполнялись")
        return 0

    token = get_token()
    commit = subprocess.run(
        [GIT, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()
    create_tag(token, version, commit)

    session = requests.Session()
    session.headers.update(
        {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "bt7274-release-publisher",
        }
    )
    api = f"https://api.github.com/repos/{OWNER}/{REPO}"
    release = get_or_create_release(session, api, version, body)

    upload_asset(session, api, release, archive, "application/zip")
    if checksum.is_file():
        upload_asset(session, api, release, checksum, "text/plain")

    print("готово:", release.get("html_url"), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
