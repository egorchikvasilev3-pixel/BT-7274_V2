#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генератор вертикального аутро BT-7274 (1080x1920, 60 FPS).

Аутро — это «конец ролика» для TikTok/Reels: экран со связью с командой.
Содержимое:
1. Заголовок «СВЯЗЬ С КОМАНДИРОМ» и HUD-рамка в стиле интро.
2. Карточка Discord: название сервера, ссылка и QR-код.
3. Карточка GitHub: репозиторий, ссылка и QR-код.
4. Призыв «ПОДПИШИСЬ» с версией сборки.

Стиль, шрифты и палитра берутся из generate_intro.py, чтобы ролики выглядели
как одна серия. Кадры рисуются Pillow/NumPy, видео собирает MoviePy (libx264).

Зависимости:
    pip install moviepy opencv-python imageio-ffmpeg pillow numpy

Запуск:
    python generate_outro.py                     # outro_bt7274.mp4
    python generate_outro.py --preview           # только стоп-кадры
    python generate_outro.py --discord discord.gg/xxxx --github github.com/user/repo
    python generate_outro.py --voice            # добавить фразу БТ голосом
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from generate_intro import (
    AMBER,
    BG_BOTTOM,
    BG_TOP,
    CYAN,
    DIM_CYAN,
    GRID_MAJOR,
    GRID_MINOR,
    HEIGHT,
    WIDTH,
    clamp,
    col,
    draw_tracked_center,
    draw_tracked_left,
    mono,
    smoothstep,
    tracked_width,
)

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "outro_bt7274.mp4"
PREVIEW_DIR = ROOT / "outro_preview"

FPS = 60
DURATION = 6.4
FRAME_COUNT = int(round(DURATION * FPS))

# Содержимое аутро. Меняется флагами командной строки.
DEFAULT_DISCORD_NAME = "BT-7274 PROJECT"
DEFAULT_DISCORD_URL = "https://discord.gg/3vY45S7qA"
DEFAULT_GITHUB_NAME = "BT-7274_V2"
DEFAULT_GITHUB_URL = "https://github.com/egorchikvasilev3-pixel/BT-7274_V2"

GREEN = (0, 255, 170)
SOFT_WHITE = (232, 250, 255)

# Фазы анимации (секунды).
T_HEADER = (0.05, 0.65)
T_DISCORD = (0.70, 1.65)
T_GITHUB = (1.85, 2.90)
T_CTA = (3.10, 4.10)
T_OUTRO = (5.75, 6.40)


def short_url(url: str) -> str:
    """Ссылка без схемы: на экране она читается легче и не режется."""
    text = str(url or "").strip()
    for prefix in ("https://", "http://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
    return text.rstrip("/")


def qr_matrix(text: str) -> np.ndarray:
    """Булева матрица QR-кода: True = тёмный модуль."""
    encoder = cv2.QRCodeEncoder_create()
    image = encoder.encode(text)
    return image < 128


def draw_qr(
    draw: ImageDraw.ImageDraw,
    matrix: np.ndarray,
    box: tuple[int, int, int, int],
    reveal: float,
    plate: tuple[int, int, int] = (236, 250, 255),
    ink: tuple[int, int, int] = (3, 12, 20),
) -> None:
    """Рисует QR-код по модулям, с появлением сверху вниз (reveal 0..1).

    Код намеренно классический: тёмные модули на светлой подложке. Инверсные
    (светлые на тёмном) сканеры распознают нестабильно, а нам важна работа
    с телефона по видео.
    """
    x0, y0, x1, y1 = box
    size = min(x1 - x0, y1 - y0)
    modules = matrix.shape[0]
    # Тихая зона в 2 модуля: без неё сканеры капризничают.
    scale = size / (modules + 4)
    origin_x = x0 + (x1 - x0 - size) / 2 + scale * 2
    origin_y = y0 + (y1 - y0 - size) / 2 + scale * 2
    visible_until = origin_y + modules * scale * clamp(reveal)
    draw.rectangle(
        (origin_x - 2 * scale, origin_y - 2 * scale, origin_x + modules * scale + 2 * scale,
         min(y1, origin_y + modules * scale + 2 * scale)),
        fill=plate,
    )
    rows_visible = int(round(modules * clamp(reveal)))
    for row in range(rows_visible):
        for column in range(modules):
            if not matrix[row, column]:
                continue
            left = origin_x + column * scale
            top = origin_y + row * scale
            if top > visible_until:
                continue
            draw.rectangle(
                (left, top, left + scale - 0.4, top + scale - 0.4),
                fill=ink,
            )


def build_background() -> np.ndarray:
    """Фон: градиент, сетка, рамка, уголки и линейки — как в интро, но пустее."""
    ramp = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)[:, None, None]
    top = np.array(BG_TOP, dtype=np.float32)
    bottom = np.array(BG_BOTTOM, dtype=np.float32)
    frame = top + (bottom - top) * ramp

    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    dist = np.sqrt(((xx - WIDTH / 2) / 760.0) ** 2 + ((yy - HEIGHT / 2) / 1180.0) ** 2)
    glow = np.clip(1.0 - dist, 0.0, 1.0) ** 2 * 0.06
    frame = frame + glow[..., None] * np.array(CYAN, dtype=np.float32)

    img = Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)

    for x in range(0, WIDTH + 1, 72):
        draw.line((x, 0, x, HEIGHT), fill=GRID_MINOR, width=1)
    for y in range(0, HEIGHT + 1, 72):
        draw.line((0, y, WIDTH, y), fill=GRID_MINOR, width=1)
    for x in range(0, WIDTH + 1, 288):
        draw.line((x, 0, x, HEIGHT), fill=GRID_MAJOR, width=1)
    for y in range(0, HEIGHT + 1, 288):
        draw.line((0, y, WIDTH, y), fill=GRID_MAJOR, width=1)

    arr = np.asarray(img, dtype=np.float32).copy()
    arr[::4, :, :] *= 0.88
    vy, vx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    radial = ((vx - WIDTH / 2) / (WIDTH * 0.68)) ** 2 + ((vy - HEIGHT / 2) / (HEIGHT * 0.68)) ** 2
    vignette = 1.0 - 0.6 * np.clip(radial - 0.1, 0.0, 1.0) ** 1.25
    arr *= vignette[..., None]

    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)

    draw.rectangle((42, 42, WIDTH - 42, HEIGHT - 42), outline=(0, 52, 66), width=2)
    draw.rectangle((54, 54, WIDTH - 54, HEIGHT - 54), outline=(0, 27, 36), width=1)

    def corner(x: int, y: int, sx: int, sy: int) -> None:
        size = 118
        draw.line((x, y + sy * size, x, y), fill=(0, 118, 145), width=5)
        draw.line((x, y, x + sx * size, y), fill=(0, 118, 145), width=5)
        draw.line((x + sx * 18, y + sy * 18, x + sx * 34, y + sy * 18), fill=AMBER, width=4)
        draw.rectangle((x - 3, y - 3, x + 3, y + 3), fill=AMBER)

    corner(42, 42, 1, 1)
    corner(WIDTH - 42, 42, -1, 1)
    corner(42, HEIGHT - 42, 1, -1)
    corner(WIDTH - 42, HEIGHT - 42, -1, -1)

    for y in range(230, HEIGHT - 200, 48):
        length = 16 if (y // 48) % 4 == 0 else 8
        shade = (0, 82, 100) if length == 16 else (0, 52, 66)
        draw.line((42, y, 42 + length, y), fill=shade, width=1)
        draw.line((WIDTH - 42, y, WIDTH - 42 - length, y), fill=shade, width=1)

    label_font = mono(23)
    draw.text((78, 62), "VANGUARD // OUTRO-09", font=label_font, fill=(0, 116, 138), anchor="la")
    draw.text((WIDTH - 78, 62), "END OF TRANSMISSION", font=label_font, fill=(0, 116, 138), anchor="ra")
    draw.text((78, HEIGHT - 74), "TITANFALL PROTOCOL", font=label_font, fill=(0, 94, 112), anchor="la")
    draw.text((WIDTH - 78, HEIGHT - 74), "SEC // LINK-02", font=label_font, fill=(0, 94, 112), anchor="ra")

    return np.asarray(img, dtype=np.float32).copy()


class SnowField:
    """Немного снега для преемственности с новогодней темой 2.6.0."""

    def __init__(self, count: int = 70, seed: int = 7274) -> None:
        rng = random.Random(seed)
        self.flakes = [
            (
                rng.uniform(0, WIDTH),
                rng.uniform(0, HEIGHT),
                rng.uniform(1.4, 3.6),
                rng.uniform(18.0, 60.0),
                rng.uniform(0, 6.28),
                rng.choice((CYAN, SOFT_WHITE, AMBER)),
            )
            for _ in range(count)
        ]

    def draw(self, draw: ImageDraw.ImageDraw, t: float, alpha_scale: float = 1.0) -> None:
        for x, y, radius, speed, phase, color in self.flakes:
            py = (y + speed * t) % (HEIGHT + 80) - 40
            px = x + 9.0 * math.sin(t * 0.9 + phase)
            alpha = int(70 * alpha_scale * (0.55 + 0.45 * math.sin(t * 2.0 + phase)))
            draw.ellipse(
                (px - radius, py - radius, px + radius, py + radius),
                fill=col(color, max(0.0, alpha / 255.0)),
            )


class OutroRenderer:
    """Рисует кадры аутро по времени t."""

    def __init__(
        self,
        discord_name: str = DEFAULT_DISCORD_NAME,
        discord_url: str = DEFAULT_DISCORD_URL,
        github_name: str = DEFAULT_GITHUB_NAME,
        github_url: str = DEFAULT_GITHUB_URL,
        version: str = "2.6.0",
    ) -> None:
        self.base = build_background()
        self.base.setflags(write=False)
        self.discord_name = discord_name
        self.discord_url = discord_url
        self.github_name = github_name
        self.github_url = github_url
        self.version = version
        self.discord_qr = qr_matrix(discord_url)
        self.github_qr = qr_matrix(github_url)
        self.snow = SnowField()

        self.f_title = mono(96, bold=True)
        self.f_sub = mono(30)
        self.f_card = mono(44, bold=True)
        self.f_url = mono(34)
        self.f_small = mono(24)
        self.f_cta = mono(78, bold=True)

    # ------------------------------------------------------------------ утилиты
    @staticmethod
    def _panel(
        draw: ImageDraw.ImageDraw,
        box: tuple[int, int, int, int],
        progress: float,
        accent: tuple[int, int, int],
    ) -> None:
        """Панель, которая «включается» слева направо."""
        if progress <= 0.0:
            return
        x0, y0, x1, y1 = box
        width = int((x1 - x0) * clamp(progress))
        if width < 4:
            return
        draw.rectangle((x0, y0, x0 + width, y1), fill=(4, 12, 20))
        draw.rectangle((x0, y0, x0 + width, y1), outline=col(accent, 0.85), width=3)
        # Уголки панели.
        for cx, cy, sx, sy in (
            (x0, y0, 1, 1),
            (x0 + width, y0, -1, 1),
            (x0, y1, 1, -1),
            (x0 + width, y1, -1, -1),
        ):
            draw.line((cx, cy + sy * 26, cx, cy), fill=accent, width=4)
            draw.line((cx, cy, cx + sx * 26, cy), fill=accent, width=4)

    def _draw_header(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        appear = smoothstep(T_HEADER[0], T_HEADER[1], t)
        if appear <= 0.01:
            return
        slide = int(40 * (1.0 - appear))
        draw_tracked_center(draw, WIDTH / 2, 250 + slide, "BT-7274", self.f_title, col(SOFT_WHITE, appear), 6)
        draw_tracked_center(
            draw, WIDTH / 2, 372 + slide, "СВЯЗЬ С КОМАНДИРОМ", self.f_sub, col(AMBER, appear * 0.95), 3
        )
        line_w = int(520 * appear)
        draw.line(
            (WIDTH / 2 - line_w / 2, 424, WIDTH / 2 + line_w / 2, 424),
            fill=col(DIM_CYAN, appear),
            width=2,
        )

    def _wrap_url(
        self, url: str, max_width: float
    ) -> tuple[list[str], ImageFont.FreeTypeFont]:
        """Подбирает кегль и переносит адрес так, чтобы он влез над QR-кодом.

        Длинные ссылки режем по «/» и «-», а не посреди слова; если не выходит,
        уменьшаем шрифт на шаг.
        """
        for size in (34, 30, 26):
            font = mono(size)
            if self._text_width(url, font) <= max_width:
                return [url], font
            for index in range(len(url) - 1, 8, -1):
                if url[index] not in ("/", "-", "_"):
                    continue
                head, tail = url[: index + 1], url[index + 1 :]
                if (
                    self._text_width(head, font) <= max_width
                    and self._text_width(tail, font) <= max_width
                ):
                    return [head, tail], font
        font = mono(24)
        middle = len(url) // 2
        return [url[:middle], url[middle:]], font

    @staticmethod
    def _text_width(text: str, font: ImageFont.FreeTypeFont) -> float:
        drawer = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        return tracked_width(drawer, text, font, 1.4)

    def _draw_card(
        self,
        draw: ImageDraw.ImageDraw,
        t: float,
        window: tuple[float, float],
        *,
        box: tuple[int, int, int, int],
        accent: tuple[int, int, int],
        badge: str,
        title: str,
        url: str,
        qr: np.ndarray,
        hint: str = "",
    ) -> None:
        start, _end = window
        if t < start:
            return
        progress = clamp((t - start) / 0.45)
        reveal = clamp((t - start - 0.2) / 0.5)
        x0, y0, x1, y1 = box
        self._panel(draw, box, progress, accent)

        if progress < 0.75:
            return

        text_alpha = clamp((progress - 0.7) / 0.3)
        # Бейдж-метка слева сверху.
        draw.rectangle((x0 + 30, y0 + 26, x0 + 30 + 190, y0 + 26 + 46), fill=col(accent, 0.16 * text_alpha))
        draw_tracked_left(
            draw, x0 + 44, y0 + 36, badge, self.f_small, col(accent, text_alpha), 4
        )
        draw_tracked_left(draw, x0 + 30, y0 + 88, title, self.f_card, col(SOFT_WHITE, text_alpha), 2)

        qr_box = (x1 - 290, y0 + 30, x1 - 30, y0 + 290)
        draw.rectangle(qr_box, fill=(2, 9, 15), outline=col(accent, 0.5 * text_alpha), width=2)
        draw_qr(draw, qr, qr_box, reveal)

        # Адрес печатается посимвольно и переносится, если не влезает до QR.
        available = (x1 - 290) - (x0 + 30) - 26
        lines, url_font = self._wrap_url(url, available)
        typed = int(clamp((t - start - 0.45) / 0.55) * len(url))
        consumed = 0
        for row, line in enumerate(lines):
            visible = max(0, min(len(line), typed - consumed))
            consumed += len(line)
            if visible <= 0 and row > 0:
                continue
            draw_tracked_left(
                draw,
                x0 + 30,
                y0 + 168 + row * 44,
                line[:visible],
                url_font,
                col(CYAN, text_alpha),
                1.4,
            )
        if hint:
            hint_alpha = clamp((t - start - 1.0) / 0.4)
            if hint_alpha > 0.01:
                draw_tracked_left(
                    draw,
                    x0 + 30,
                    y0 + 168 + len(lines) * 44 + 14,
                    hint,
                    self.f_small,
                    col(DIM_CYAN, hint_alpha),
                    3,
                )

    def _draw_cta(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        start, end = T_CTA
        appear = smoothstep(start, start + 0.5, t)
        if appear <= 0.01:
            return
        pulse = 0.82 + 0.18 * math.sin((t - start) * 5.2)
        draw_tracked_center(
            draw, WIDTH / 2, 1385, "ПОДПИШИСЬ", self.f_cta, col(GREEN, appear * pulse), 8
        )
        draw_tracked_center(
            draw,
            WIDTH / 2,
            1480,
            "ССЫЛКИ В ОПИСАНИИ",
            self.f_sub,
            col(SOFT_WHITE, appear * 0.9),
            4,
        )
        draw_tracked_center(
            draw,
            WIDTH / 2,
            1545,
            f"BT-7274 V{self.version}  ·  СДЕЛАНО НА PYTHON",
            self.f_small,
            col(DIM_CYAN, appear),
            2,
        )

    # ------------------------------------------------------------------- кадры
    def render_frame(self, t: float) -> np.ndarray:
        frame = self.base.copy()
        img = Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8))
        draw = ImageDraw.Draw(img)

        self.snow.draw(draw, t, alpha_scale=smoothstep(0.0, 1.0, t) * (1.0 - smoothstep(T_OUTRO[0], T_OUTRO[1], t)))
        self._draw_header(draw, t)

        self._draw_card(
            draw,
            t,
            T_DISCORD,
            box=(90, 545, WIDTH - 90, 905),
            accent=CYAN,
            badge="DISCORD // КАНАЛ",
            title=self.discord_name,
            url=short_url(self.discord_url),
            qr=self.discord_qr,
            hint="ОБЩЕНИЕ · ТЕСТЫ · СБОРКИ",
        )
        self._draw_card(
            draw,
            t,
            T_GITHUB,
            box=(90, 940, WIDTH - 90, 1300),
            accent=AMBER,
            badge="GITHUB // ИСХОДНИКИ",
            title=self.github_name,
            url=short_url(self.github_url),
            qr=self.github_qr,
            hint="ИСХОДНИКИ · РЕЛИЗЫ · ISSUES",
        )

        # Сканирующая полоса поверх карточек — оживляет статичные блоки.
        if T_DISCORD[0] < t < T_GITHUB[1] + 0.6:
            sweep = (t * 620.0) % (HEIGHT + 240) - 120
            draw.line((70, sweep, WIDTH - 70, sweep), fill=col(CYAN, 0.12), width=3)

        self._draw_cta(draw, t)

        # Плавное затемнение в конце ролика.
        fade = smoothstep(T_OUTRO[0], T_OUTRO[1], t)
        if fade > 0.0:
            overlay = np.asarray(img, dtype=np.float32) * (1.0 - 0.85 * fade)
            img = Image.fromarray(np.clip(overlay, 0, 255).astype(np.uint8))

        return np.asarray(img, dtype=np.uint8).copy()

    # ---------------------------------------------------------------- вывод
    def save_previews(self, times: Sequence[float] = (0.7, 1.6, 2.9, 3.8, 5.2)) -> list[Path]:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for index, moment in enumerate(times):
            path = PREVIEW_DIR / f"outro_{index:02d}_{moment:.1f}s.png"
            Image.fromarray(self.render_frame(moment)).save(path)
            paths.append(path)
        print("preview:", ", ".join(p.name for p in paths))
        return paths

    def render_video(self, output: Path, audio_path: Path | None = None) -> Path:
        from moviepy import AudioFileClip, CompositeAudioClip, VideoClip

        output.parent.mkdir(parents=True, exist_ok=True)
        clip = VideoClip(self.render_frame, duration=DURATION)

        if audio_path and audio_path.is_file():
            try:
                voice = AudioFileClip(str(audio_path)).with_start(0.55)
                clip = clip.with_audio(CompositeAudioClip([voice]))
                print(f"audio: {audio_path.name}")
            except Exception as exc:  # noqa: BLE001 - видео должно собраться в любом случае
                print(f"warning: не удалось подключить голос: {exc}")

        print(f"render: {FRAME_COUNT} кадров, {DURATION} c, {FPS} FPS")
        clip.write_videofile(
            str(output),
            fps=FPS,
            codec="libx264",
            pixel_format="yuv420p",
            preset="medium",
            threads=4,
            audio_codec="aac",
            logger=None,
        )
        clip.close()
        return output


def synth_voice(text: str, output: Path) -> Path | None:
    """Озвучивает фразу локальным голосом BT (Piper) через voice_server."""
    try:
        import voice_server

        service = voice_server.VoiceService()
        data, info = service.synthesize(text, "mild")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        print(f"voice: {output.name}, {info.get('duration_s')} c")
        return output
    except Exception as exc:  # noqa: BLE001 - голос опционален
        print(f"warning: не удалось озвучить фразу: {exc}")
        return None


def verify_video(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"файл не создан: {path}")
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise SystemExit("не удалось открыть готовое видео через OpenCV")
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    size_mb = path.stat().st_size / (1024 * 1024)
    print(f"check: {width}x{height}, {fps:.2f} FPS, {frames} кадров, {frames / max(fps, 1):.2f} c")
    print(f"done: {path} ({size_mb:.2f} MB)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сгенерировать HUD-аутро BT-7274")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--discord", default=DEFAULT_DISCORD_URL)
    parser.add_argument("--discord-name", default=DEFAULT_DISCORD_NAME)
    parser.add_argument("--github", default=DEFAULT_GITHUB_URL)
    parser.add_argument("--github-name", default=DEFAULT_GITHUB_NAME)
    parser.add_argument("--preview", action="store_true", help="только ключевые стоп-кадры")
    parser.add_argument("--voice", action="store_true", help="добавить фразу БТ голосом")
    parser.add_argument("--no-audio", action="store_true")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    import version

    renderer = OutroRenderer(
        discord_name=args.discord_name,
        discord_url=args.discord,
        github_name=args.github_name,
        github_url=args.github,
        version=version.__version__,
    )

    try:
        if args.preview:
            renderer.save_previews()
            return 0

        audio = None
        if args.voice and not args.no_audio:
            audio = synth_voice(
                "Присоединяйся, пилот. Все ссылки в описании.", ROOT / "outro_voice.wav"
            )
        renderer.render_video(args.output, audio_path=audio)
        verify_video(args.output)
    except KeyboardInterrupt:
        print("\nотменено пользователем")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
