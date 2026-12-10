#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Генератор вертикального HUD-интро BT-7274 (1080x1920, 60 FPS, 2.8 c).

Скрипт полностью программно рисует кадры через Pillow/NumPy/OpenCV и собирает
видео через MoviePy (libx264, yuv420p). Если рядом с проектом найден звук
(bt_start.mp3 и т.п.), он аккуратно подмешивается; если нет — видео пишется
без аудиодорожки.

Зависимости (MoviePy 2.x):
    pip install moviepy opencv-python imageio-ffmpeg pillow numpy

Запуск:
    python generate_intro.py
    python generate_intro.py --preview          # только ключевые стоп-кадры
    python generate_intro.py --audio path.mp3   # явный звуковой файл
"""

from __future__ import annotations

import argparse
import math
import os
import random
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# Константы проекта
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "intro_bt7274.mp4"
PREVIEW_DIR = ROOT / "intro_preview"

WIDTH, HEIGHT = 1080, 1920
FPS = 60
DURATION = 2.8
FRAME_COUNT = int(round(DURATION * FPS))

BG_TOP = (4, 8, 12)          # почти чёрный графит
BG_BOTTOM = (8, 14, 20)      # #080E14
CYAN = (0, 229, 255)         # #00E5FF
WHITE = (255, 255, 255)      # #FFFFFF
AMBER = (255, 179, 0)        # #FFB300
GREEN = (0, 255, 170)        # неоново-зелёный статус связи
DIM_CYAN = (0, 105, 125)
GRID_MINOR = (8, 27, 35)
GRID_MAJOR = (11, 42, 55)

WINDIR = Path(os.environ.get("WINDIR", r"C:\Windows"))
FONT_DIR = WINDIR / "Fonts"

AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac")
AUDIO_STEMS = ("bt_start", "startup", "boot", "power_on", "intro", "link")

# ---------------------------------------------------------------------------
# Мелкие утилиты
# ---------------------------------------------------------------------------


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return low if value < low else high if value > high else value


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge0 == edge1:
        return 1.0 if x >= edge1 else 0.0
    t = clamp((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def ease_out_back(p: float, overshoot: float = 1.70158) -> float:
    """Плавное появление с лёгким «перелётом» (для раскрытия глаза/заголовка)."""
    p = clamp(p) - 1.0
    return 1.0 + (overshoot + 1.0) * p**3 + overshoot * p**2


def col(color: Sequence[int], alpha: float) -> tuple[int, int, int]:
    """Масштабирует цвет: на чёрном emissive-слое это работает как прозрачность."""
    k = clamp(alpha)
    return tuple(int(clamp(channel * k, 0, 255)) for channel in color[:3])


@lru_cache(maxsize=96)
def load_font(filename: str, size: int) -> ImageFont.FreeTypeFont:
    """Кэшированный загрузчик шрифтов с безопасным fallback."""
    path = FONT_DIR / filename
    try:
        if path.is_file():
            return ImageFont.truetype(str(path), max(6, int(size)))
    except OSError:
        pass
    try:
        return ImageFont.truetype("DejaVuSans.ttf", max(6, int(size)))
    except OSError:
        try:
            return ImageFont.load_default(size=max(6, int(size)))
        except TypeError:  # очень старый Pillow
            return ImageFont.load_default()


def mono(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return load_font("consolab.ttf" if bold else "consola.ttf", size)


def display_font(size: int) -> ImageFont.FreeTypeFont:
    return load_font("bahnschrift.ttf", size)


def tracked_width(draw: ImageDraw.ImageDraw, text: str, font, tracking: float) -> float:
    if not text:
        return 0.0
    widths = [draw.textlength(ch, font=font) for ch in text]
    return sum(widths) + tracking * (len(text) - 1)


def draw_tracked_left(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font,
    fill,
    tracking: float = 0.0,
    stroke_width: int = 0,
    stroke_fill=None,
) -> float:
    """Рисует текст с межбуквенным интервалом, выравнивая по левому краю."""
    for ch in text:
        draw.text(
            (x, y),
            ch,
            font=font,
            fill=fill,
            anchor="lm",
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        x += draw.textlength(ch, font=font) + tracking
    return x


def draw_tracked_center(
    draw: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    text: str,
    font,
    fill,
    tracking: float = 0.0,
    stroke_width: int = 0,
    stroke_fill=None,
) -> float:
    width = tracked_width(draw, text, font, tracking)
    draw_tracked_left(
        draw,
        cx - width / 2.0,
        y,
        text,
        font,
        fill,
        tracking,
        stroke_width,
        stroke_fill,
    )
    return width


# ---------------------------------------------------------------------------
# Статичный HUD-фон
# ---------------------------------------------------------------------------


def build_static_background() -> np.ndarray:
    """Собирает один раз фон: градиент, сетку, прицел, рамки и подписи."""
    ramp = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)[:, None, None]
    top = np.array(BG_TOP, dtype=np.float32)
    bottom = np.array(BG_BOTTOM, dtype=np.float32)
    frame = top + (bottom - top) * ramp  # (H, 1, 3)

    # Мягкое свечение за центром композиции.
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    dist = np.sqrt(((xx - 540.0) / 700.0) ** 2 + ((yy - 720.0) / 1100.0) ** 2)
    glow = np.clip(1.0 - dist, 0.0, 1.0) ** 2 * 0.055
    frame = frame + glow[..., None] * np.array(CYAN, dtype=np.float32)

    img = Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)

    # Тактическая сетка.
    for x in range(0, WIDTH + 1, 72):
        draw.line((x, 0, x, HEIGHT), fill=GRID_MINOR, width=1)
    for y in range(0, HEIGHT + 1, 72):
        draw.line((0, y, WIDTH, y), fill=GRID_MINOR, width=1)
    for x in range(0, WIDTH + 1, 288):
        draw.line((x, 0, x, HEIGHT), fill=GRID_MAJOR, width=1)
    for y in range(0, HEIGHT + 1, 288):
        draw.line((0, y, WIDTH, y), fill=GRID_MAJOR, width=1)
    draw.line((WIDTH // 2, 0, WIDTH // 2, HEIGHT), fill=(9, 34, 44), width=1)
    draw.line((0, 960, WIDTH, 960), fill=(9, 34, 44), width=1)

    # Большой оптический прицел вокруг будущего «глаза».
    cx, cy = 540, 665
    for radius, shade, width in ((300, (0, 42, 55), 2), (360, (0, 30, 40), 2)):
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=shade, width=width)
    for start in (18, 108, 198, 288):
        draw.arc(
            (cx - 330, cy - 330, cx + 330, cy + 330),
            start=start,
            end=start + 46,
            fill=(0, 78, 96),
            width=3,
        )
    # Перекрестие с разрывом в центре.
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        x1, y1 = cx + dx * 315, cy + dy * 315
        x2, y2 = cx + dx * 385, cy + dy * 385
        draw.line((x1, y1, x2, y2), fill=(0, 68, 85), width=2)
    for angle in range(0, 360, 15):
        rad = math.radians(angle)
        inner = 344
        outer = 356 if angle % 45 else 368
        x1 = cx + math.cos(rad) * inner
        y1 = cy + math.sin(rad) * inner
        x2 = cx + math.cos(rad) * outer
        y2 = cy + math.sin(rad) * outer
        draw.line((x1, y1, x2, y2), fill=(0, 58, 72), width=1)

    # Виньетка и скан-линии (применяем до верхнего HUD, чтобы углы не гасли).
    arr = np.asarray(img, dtype=np.float32).copy()
    arr[::4, :, :] *= 0.87
    vy, vx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    radial = ((vx - WIDTH / 2) / (WIDTH * 0.64)) ** 2 + ((vy - HEIGHT / 2) / (HEIGHT * 0.64)) ** 2
    vignette = 1.0 - 0.55 * np.clip(radial - 0.12, 0.0, 1.0) ** 1.25
    arr *= vignette[..., None]

    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(img)

    # Внешняя рамка.
    draw.rectangle((42, 42, WIDTH - 42, HEIGHT - 42), outline=(0, 52, 66), width=2)
    draw.rectangle((54, 54, WIDTH - 54, HEIGHT - 54), outline=(0, 27, 36), width=1)

    # Угловые видоискатели.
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

    # Линейки по краям.
    for y in range(230, HEIGHT - 200, 48):
        length = 16 if (y // 48) % 4 == 0 else 8
        shade = (0, 82, 100) if length == 16 else (0, 52, 66)
        draw.line((42, y, 42 + length, y), fill=shade, width=1)
        draw.line((WIDTH - 42, y, WIDTH - 42 - length, y), fill=shade, width=1)
    for x in range(70, WIDTH - 60, 36):
        length = 9 if (x // 36) % 4 == 0 else 5
        draw.line((x, 42, x, 42 + length), fill=(0, 52, 66), width=1)
        draw.line((x, HEIGHT - 42, x, HEIGHT - 42 - length), fill=(0, 52, 66), width=1)

    # Подписи HUD.
    label_font = mono(23)
    small_font = mono(17)
    draw.text((78, 62), "VANGUARD // HUD-09", font=label_font, fill=(0, 116, 138), anchor="la")
    draw.text((WIDTH - 78, 62), "OPTICS CAL // 7274", font=label_font, fill=(0, 116, 138), anchor="ra")
    draw.text((78, HEIGHT - 74), "TITANFALL PROTOCOL", font=label_font, fill=(0, 94, 112), anchor="la")
    draw.text((WIDTH - 78, HEIGHT - 74), "SEC // LINK-01", font=label_font, fill=(0, 94, 112), anchor="ra")
    draw.text((78, 100), "CLASS-V NEURAL INTERFACE", font=small_font, fill=(0, 60, 76), anchor="la")
    draw.text((WIDTH - 78, 100), "BUILD 2.0.7274", font=small_font, fill=(0, 60, 76), anchor="ra")

    # Декоративная линия в нижней части.
    line_y = 1592
    draw.line((250, line_y, WIDTH - 250, line_y), fill=(0, 45, 58), width=1)
    draw.polygon(((540, line_y - 5), (546, line_y), (540, line_y + 5), (534, line_y)), fill=AMBER)
    draw.text((540, line_y + 24), "NEURAL HANDSHAKE // CLASS-V", font=small_font, fill=(0, 62, 78), anchor="ma")

    return np.asarray(img, dtype=np.float32).copy()


# ---------------------------------------------------------------------------
# Рендерер
# ---------------------------------------------------------------------------


class IntroRenderer:
    """Хранит фон/шрифты и умеет отрисовать любой кадр по времени t."""

    def __init__(self, audio_path: Path | None = None) -> None:
        self.base = build_static_background()
        self.base.setflags(write=False)
        self.audio_path = audio_path if audio_path and audio_path.is_file() else None
        self._logged_frames: set[int] = set()

        # Шрифты, которые не меняются по размеру.
        self.f_sys = mono(42)
        self.f_small = mono(20)
        self.f_tiny = mono(17)
        self.f_hud = mono(24)
        self.f_status = mono(50, bold=True)
        self.f_label = mono(22)

        # Радиальная маска вспышки: центр выжигается ярче, края остаются читаемыми.
        gy, gx = np.mgrid[0:HEIGHT:2, 0:WIDTH:2].astype(np.float32)
        radial = ((gx - 540.0) / 720.0) ** 2 + ((gy - 700.0) / 940.0) ** 2
        mask = 0.16 + 0.84 * np.exp(-1.25 * radial)
        self.flash_mask = cv2.resize(mask, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)[..., None]

    # ------------------------------------------------------------------
    # Отрисовка дynamic-слоя
    # ------------------------------------------------------------------

    def _draw_system_block(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        """Терминальные строки и прогресс инициализации (0.0-0.8 c)."""
        # Терминал уходит в течение вспышки, к моменту раскрытия глаза его уже нет.
        fade = 1.0 - smoothstep(0.80, 0.89, t)
        if fade <= 0.01:
            return

        line1 = "// VANGUARD OS v2.0"
        line2 = "// NEURAL LINK: INITIALIZING..."

        # Скорость печати подобрана так, чтобы обе строки успели до вспышки.
        th1 = int(clamp((t - 0.10) / 0.34) * len(line1))
        th2 = int(clamp((t - 0.38) / 0.42) * len(line2))
        text1 = line1[:th1]
        text2 = line2[:th2]

        draw_tracked_left(draw, 180, 742, "> VANGUARD SYSTEM TERMINAL", mono(22), col(AMBER, fade * 0.65), 2)
        draw_tracked_left(draw, 180, 812, text1, self.f_sys, col(CYAN, fade), 1.2)
        draw_tracked_left(draw, 180, 878, text2, self.f_sys, col(WHITE, fade * 0.95), 1.2)

        # Мигающий курсор.
        cursor_x = 180 + tracked_width(draw, text2, self.f_sys, 1.2) + 10
        if math.sin(t * 46.0) > -0.15:
            draw.rectangle((cursor_x, 856, cursor_x + 15, 898), fill=col(CYAN, fade))

        # Прогресс-бар.
        progress = clamp((t - 0.04) / 0.76)
        bar_x, bar_y, bar_w = 180, 958, 620
        draw.line((bar_x, bar_y, bar_x + bar_w, bar_y), fill=col((0, 48, 62), fade), width=3)
        draw.line((bar_x, bar_y, bar_x + bar_w * progress, bar_y), fill=col(CYAN, fade), width=3)
        for i in range(21):
            x = bar_x + bar_w * i / 20.0
            draw.line((x, bar_y - 5, x, bar_y + 5), fill=col((0, 38, 50), fade), width=1)
        draw_tracked_left(draw, 180, 988, f"SYNC {int(progress * 100):03d}%", self.f_small, col((0, 150, 175), fade), 1.6)
        draw_tracked_left(draw, 800, 988, "CORE 0x2E", self.f_small, col(AMBER, fade * 0.75), 1.6)

    def _draw_eye(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        """Монокуляр BT: раскрывается после вспышки и мягко «дышит»."""
        if t < 0.72:
            return

        ring_alpha = smoothstep(0.72, 0.98, t)
        if t < 0.80:
            openness = 0.0
        else:
            openness = ease_out_back(smoothstep(0.80, 1.06, t), 1.35)
            openness = min(openness, 1.08)
            if t > 1.15:
                openness *= 1.0 + 0.006 * math.sin((t - 1.15) * math.tau * 0.9)

        cx, cy = 540.0, 665.0
        sink = 1.0 - smoothstep(1.9, 2.2, t) * 0.25

        # Вращающиеся дуги и тики вокруг объектива.
        for radius, start, span, shade, width in (
            (292, t * 22.0, 82, (0, 58, 74), 2),
            (318, -t * 14.0 + 120, 54, (0, 76, 96), 2),
            (342, t * 9.0 + 250, 38, (0, 44, 58), 3),
        ):
            draw.arc(
                (cx - radius, cy - radius, cx + radius, cy + radius),
                start=start % 360,
                end=(start % 360) + span,
                fill=col(shade, ring_alpha * sink),
                width=width,
            )
        for i in range(60):
            angle = math.radians(i * 6 + t * 8.0)
            long_tick = i % 5 == 0
            inner = 304 if long_tick else 312
            outer = 326 if long_tick else 320
            shade = (0, 120, 145) if long_tick else (0, 58, 72)
            draw.line(
                (
                    cx + math.cos(angle) * inner,
                    cy + math.sin(angle) * inner,
                    cx + math.cos(angle) * outer,
                    cy + math.sin(angle) * outer,
                ),
                fill=col(shade, ring_alpha * sink),
                width=2 if long_tick else 1,
            )

        if openness <= 0.01:
            return

        sx = 0.66 + 0.34 * clamp(openness, 0, 1.05)
        sy = max(0.035, openness)
        width = 468.0 * sx
        height = 214.0 * sy
        x0, y0 = cx - width / 2.0, cy - height / 2.0
        x1, y1 = cx + width / 2.0, cy + height / 2.0
        # Не «капсула», а широкий механический визор со скруглёнными углами.
        radius = max(3.0, min(height / 2.0, height * 0.36))
        alpha = clamp(openness * 1.4)

        # Корпус объектива.
        draw.rounded_rectangle(
            (x0, y0, x1, y1),
            radius=radius,
            fill=col((0, 18, 26), alpha),
            outline=col(CYAN, alpha),
            width=max(2, int(6 * min(sy, 1.0)) + 1),
        )
        inset = max(3.0, 14.0 * sy)
        draw.rounded_rectangle(
            (x0 + inset, y0 + inset, x1 - inset, y1 - inset),
            radius=max(2.0, radius - inset),
            outline=col((0, 112, 135), alpha * 0.9),
            width=2,
        )

        # Горизонтальная «щель» и белое ядро.
        slit_w = width * 0.68
        slit_h = max(2.0, 34.0 * sy)
        draw.rounded_rectangle(
            (cx - slit_w / 2, cy - slit_h / 2, cx + slit_w / 2, cy + slit_h / 2),
            radius=slit_h / 2,
            fill=col((0, 170, 200), alpha),
        )
        core_h = max(1.5, 11.0 * sy)
        draw.rounded_rectangle(
            (cx - slit_w * 0.42, cy - core_h / 2, cx + slit_w * 0.42, cy + core_h / 2),
            radius=core_h / 2,
            fill=col(WHITE, alpha),
        )

        # Бегущий блик и тонкие «ламели» диафрагмы.
        flare_x = cx + math.sin(t * 4.6) * slit_w * 0.32
        flare_r = max(2.0, 7.0 * sy)
        draw.ellipse((flare_x - flare_r, cy - flare_r, flare_x + flare_r, cy + flare_r), fill=col(WHITE, alpha))
        for offset in (-0.32, 0.0, 0.32):
            yy = cy + offset * height
            if abs(offset) * height < height / 2 - inset:
                draw.line(
                    (x0 + inset + 6, yy, x1 - inset - 6, yy),
                    fill=col((0, 50, 64), alpha * 0.8),
                    width=1,
                )

        # Маленькие боковые метки.
        for side in (-1, 1):
            x = cx + side * (width / 2 + 18)
            draw.line((x, cy - 12, x, cy + 12), fill=col(AMBER, alpha * 0.8), width=2)

    def _equalizer_heights(self, t: float) -> list[float]:
        """13 полос: покой до 0.8 c, всплеск на захвате связи, затухание."""
        if t < 0.80:
            return [6.0 + 5.0 * (0.5 + 0.5 * math.sin(t * 4.2 + i * 0.9)) for i in range(13)]

        since = t - 0.80
        spike = math.exp(-((t - 0.96) / 0.20) ** 2)
        settle = 0.34 + 0.66 * math.exp(-since / 0.85)
        energy = min(1.0, 0.16 + 0.86 * spike + 0.20 * settle)
        energy += 0.62 * math.exp(-((t - 2.07) / 0.09) ** 2)
        energy = min(1.35, energy)

        heights: list[float] = []
        for i in range(13):
            wave_a = 0.5 + 0.5 * math.sin(t * 10.7 + i * 0.78)
            wave_b = 0.5 + 0.5 * math.sin(t * 16.9 - i * 1.17 + 1.4)
            bell = 0.58 + 0.42 * math.exp(-((i - 6) / 4.3) ** 2)
            shape = 0.38 + 0.62 * (0.62 * wave_a + 0.38 * wave_b)
            height = 8.0 + 132.0 * energy * bell * shape
            heights.append(height)
        return heights

    def _draw_equalizer(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        if t < 0.82:
            alpha = 0.32 + 0.15 * smoothstep(0.0, 0.8, t)
        else:
            alpha = 0.95

        heights = self._equalizer_heights(t)
        bar_w, gap = 30, 20
        total = len(heights) * bar_w + (len(heights) - 1) * gap
        start_x = 540 - total / 2
        base_y = 1080

        # Базовая линия и мелкая разметка.
        draw.line((start_x - 40, base_y + 2, start_x + total + 40, base_y + 2), fill=col((0, 70, 88), alpha), width=1)
        for i in range(14):
            x = start_x - 20 + i * (total + 40) / 13
            draw.line((x, base_y + 6, x, base_y + 11), fill=col((0, 58, 74), alpha), width=1)

        for i, height in enumerate(heights):
            x0 = start_x + i * (bar_w + gap)
            x1 = x0 + bar_w
            top = base_y - height

            # Вертикальный градиент от тёмно-цианового к неоновому.
            segments = 6
            for s in range(segments):
                sy0 = base_y - height * s / segments
                sy1 = base_y - height * (s + 1) / segments
                k = s / max(1, segments - 1)
                shade = (
                    int(lerp(0, 0, k)),
                    int(lerp(92, 214, k)),
                    int(lerp(118, 242, k)),
                )
                draw.rectangle((x0, sy1, x1, sy0), fill=col(shade, alpha))

            draw.rectangle((x0, top, x1, base_y), outline=col((0, 135, 160), alpha * 0.85), width=1)
            draw.rectangle((x0, top, x1, top + max(3, int(5 * alpha))), fill=col(WHITE, alpha))

            # Янтарный peak-маркер.
            peak_y = top - 9 - 3 * math.sin(t * 9 + i)
            draw.line((x0, peak_y, x1, peak_y), fill=col(AMBER, alpha * 0.9), width=2)

            # Слабое отражение под линией.
            reflection = height * 0.16
            draw.rectangle((x0, base_y + 7, x1, base_y + 7 + reflection), fill=col((0, 48, 60), alpha * 0.65))

        draw_tracked_center(draw, 540, base_y + 34, "13-CH // AUDIO LINK", self.f_tiny, col((0, 105, 125), alpha), 3)

    def _draw_title(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        if t < 0.90:
            return

        p = smoothstep(0.90, 1.18, t)
        scale = 0.56 + 0.44 * ease_out_back(p, 1.5)
        alpha = smoothstep(0.90, 1.04, t)
        size = max(24, int(200 * scale))
        font = display_font(size)
        tracking = 10.0 * scale
        center_y = 1264

        glitch = smoothstep(2.0, 2.08, t) * (1.0 - smoothstep(2.46, 2.58, t))
        if glitch > 0.02:
            offset = int(4 + 16 * glitch)
            draw_tracked_center(
                draw, 540 - offset, center_y, "BT-7274", font, col(CYAN, alpha * 0.55), tracking
            )
            draw_tracked_center(
                draw, 540 + offset, center_y, "BT-7274", font, col(AMBER, alpha * 0.38), tracking
            )

        width = draw_tracked_center(
            draw,
            540,
            center_y,
            "BT-7274",
            font,
            col(WHITE, alpha),
            tracking,
            stroke_width=max(1, int(3 * scale)),
            stroke_fill=col(CYAN, alpha),
        )

        # Подчёркивание и мелкая подпись.
        line_alpha = smoothstep(1.10, 1.35, t)
        draw.line((540 - width / 2, 1350, 540 - 24, 1350), fill=col((0, 150, 175), line_alpha), width=2)
        draw.line((540 + 24, 1350, 540 + width / 2, 1350), fill=col((0, 150, 175), line_alpha), width=2)
        draw.polygon(((540, 1345), (546, 1350), (540, 1355), (534, 1350)), fill=col(AMBER, line_alpha))
        draw_tracked_center(
            draw,
            540,
            1378,
            "PILOT LINK // TITAN CLASS",
            self.f_tiny,
            col((0, 122, 145), line_alpha),
            3.2,
        )

    def _draw_status(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        if t < 1.16:
            return
        text = "[LINK ESTABLISHED]"
        typed_count = int(clamp((t - 1.16) / 0.46) * len(text))
        typed = text[:typed_count]
        alpha = smoothstep(1.16, 1.26, t)

        tracking = 4.2
        total_width = tracked_width(draw, text, self.f_status, tracking)
        x0 = 540 - total_width / 2
        draw_tracked_left(draw, x0, 1448, typed, self.f_status, col(GREEN, alpha), tracking)

        # Курсор/пульс после окончания печати.
        typed_width = tracked_width(draw, typed, self.f_status, tracking)
        if typed_count < len(text):
            if math.sin(t * 50) > -0.2:
                draw.rectangle((x0 + typed_width + 8, 1425, x0 + typed_width + 24, 1471), fill=col(GREEN, alpha))
        elif math.sin(t * 7.5) > 0.0:
            draw.rectangle((x0 + total_width + 14, 1443, x0 + total_width + 24, 1453), fill=col(GREEN, alpha))

        # Угловые засечки статуса.
        bracket_alpha = alpha * 0.8
        draw.line((x0 - 54, 1448, x0 - 24, 1448), fill=col((0, 150, 175), bracket_alpha), width=1)
        draw.line((x0 + total_width + 24, 1448, x0 + total_width + 54, 1448), fill=col((0, 150, 175), bracket_alpha), width=1)
        draw.line((x0 - 54, 1438, x0 - 54, 1458), fill=col((0, 150, 175), bracket_alpha), width=1)
        draw.line((x0 + total_width + 54, 1438, x0 + total_width + 54, 1458), fill=col((0, 150, 175), bracket_alpha), width=1)

        sig_alpha = smoothstep(1.55, 1.8, t)
        draw_tracked_center(
            draw, 540, 1512, "SIGNAL LOCKED // 100%", self.f_tiny, col(AMBER, sig_alpha * 0.75), 3
        )

    def _draw_top_status(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        linked = t >= 0.82
        accent = GREEN if linked else AMBER
        label = "VANGUARD OS // LINKED" if linked else "VANGUARD OS // BOOT"
        alpha = 0.75 if linked else 0.7
        draw.line((330, 150, 430, 150), fill=col((0, 78, 94), 0.8), width=1)
        draw.line((650, 150, 750, 150), fill=col((0, 78, 94), 0.8), width=1)
        draw_tracked_center(draw, 540, 150, label, self.f_hud, col(accent, alpha), 3.6)
        dot_x = 540 - tracked_width(draw, label, self.f_hud, 3.6) / 2 - 22
        if math.sin(t * 9) > -0.2:
            draw.ellipse((dot_x - 4, 146, dot_x + 4, 154), fill=col(accent, alpha))

        # Индикатор состояния справа.
        state = "LIVE" if linked else "STBY"
        state_color = CYAN if linked else AMBER
        draw.text((WIDTH - 78, 122), state, font=self.f_small, fill=col(state_color, 0.8), anchor="ra")
        if math.sin(t * 6.5) > -0.3:
            draw.ellipse((WIDTH - 132, 128, WIDTH - 124, 136), fill=col(state_color, 0.9))

    def _draw_shockwave(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        """Кольцо вспышки живёт только вокруг момента захвата связи."""
        if not (0.80 <= t <= 1.02):
            return
        p = (t - 0.80) / 0.22
        alpha = (1.0 - p) ** 2
        for delay, shade in ((0.0, (0, 190, 220)), (0.045, WHITE)):
            pp = clamp(p - delay)
            if pp <= 0 or pp >= 1:
                continue
            radius = 90 + 690 * pp
            draw.ellipse(
                (540 - radius, 665 - radius, 540 + radius, 665 + radius),
                outline=col(shade, alpha * 0.85),
                width=max(1, int(5 * (1 - pp)) + 1),
            )

    def _draw_glitch_overlay(self, draw: ImageDraw.ImageDraw, t: float) -> None:
        """Короткие цветные штрихи поверх кадра в моменты сбоя."""
        strength = 0.0
        if t < 0.8:
            strength = 0.35 if (int(t * FPS) % 19) < 2 else 0.0
        elif 2.0 <= t <= 2.55:
            strength = smoothstep(2.0, 2.1, t) * (1.0 - smoothstep(2.42, 2.55, t))
        if strength <= 0:
            return
        rng = random.Random(7274 + int(t * FPS))
        for _ in range(3):
            y = rng.randint(120, HEIGHT - 120)
            width = rng.randint(90, 520)
            x = rng.randint(0, WIDTH - width)
            shade = CYAN if rng.random() < 0.6 else AMBER
            draw.line((x, y, x + width, y), fill=col(shade, 0.25 + 0.35 * strength), width=rng.choice((1, 1, 2)))
        # Пара «битых» прямоугольников.
        for _ in range(2):
            x = rng.randint(80, WIDTH - 260)
            y = rng.randint(150, HEIGHT - 240)
            w = rng.randint(40, 200)
            h = rng.randint(4, 18)
            draw.rectangle((x, y, x + w, y + h), fill=col(CYAN, 0.10 + 0.25 * strength))

    # ------------------------------------------------------------------
    # Пост-обработка кадра
    # ------------------------------------------------------------------

    @staticmethod
    def _channel_split(frame: np.ndarray, amount: int) -> np.ndarray:
        if amount <= 0:
            return frame
        out = frame.copy()
        out[..., 0] = np.roll(frame[..., 0], amount, axis=1)
        out[..., 2] = np.roll(frame[..., 2], -amount, axis=1)
        return out

    @staticmethod
    def _slice_glitch(frame: np.ndarray, t: float, strength: float) -> np.ndarray:
        if strength <= 0.01:
            return frame
        out = frame.copy()
        rng = random.Random(9137 + int(t * FPS))
        for _ in range(rng.randint(3, 8)):
            y0 = rng.randint(0, HEIGHT - 8)
            h = rng.randint(5, 80)
            shift = int(rng.gauss(0, 70 * strength))
            if shift:
                out[y0 : y0 + h] = np.roll(out[y0 : y0 + h], shift, axis=1)
            if rng.random() < 0.12:
                out[y0 : y0 + h] = out[y0 : y0 + h, ::-1]
        return out

    def _add_texture(self, frame: np.ndarray, t: float) -> np.ndarray:
        # Плавающая полоса CRT (аккуратно обрезаем по границам кадра).
        y = int((t * 760.0) % (HEIGHT + 360)) - 180
        profile = np.exp(-0.5 * ((np.arange(y, y + 130) - (y + 65)) / 34.0) ** 2)
        start = max(0, y)
        end = min(HEIGHT, y + profile.size)
        if end > start:
            visible = profile[start - y : end - y]
            frame[start:end] += visible[:, None, None] * np.array((4.0, 14.0, 17.0), dtype=np.float32)

        # Быстрый сканирующий луч в фазе инициализации.
        if t < 0.80:
            scan_y = int((t / 0.80) * HEIGHT)
            lo, hi = max(0, scan_y - 3), min(HEIGHT, scan_y + 3)
            if hi > lo:
                frame[lo:hi] += np.array((0.0, 34.0, 42.0), dtype=np.float32)
            if 0 <= scan_y < HEIGHT:
                frame[scan_y] += np.array((10.0, 52.0, 62.0), dtype=np.float32)

        # Зерно (половинное разрешение — дешевле и мягче).
        idx = int(round(t * FPS))
        rng = np.random.default_rng(7274 + idx)
        grain = rng.normal(0.0, 2.1, (HEIGHT // 2, WIDTH // 2)).astype(np.float32)
        grain = cv2.resize(grain, (WIDTH, HEIGHT), interpolation=cv2.INTER_NEAREST)
        frame += grain[..., None]
        return frame

    # ------------------------------------------------------------------
    # Основной кадр
    # ------------------------------------------------------------------

    def render_frame(self, t: float) -> np.ndarray:
        t = clamp(t, 0.0, DURATION)
        idx = int(round(t * FPS))

        emissive_img = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
        draw = ImageDraw.Draw(emissive_img)

        # Динамические элементы (до вспышки — терминал; после — глаз/текст).
        # Ударная волна идёт первой, чтобы её тёмные края не резали заголовок.
        self._draw_shockwave(draw, t)
        self._draw_system_block(draw, t)
        self._draw_eye(draw, t)
        self._draw_equalizer(draw, t)
        self._draw_title(draw, t)
        self._draw_status(draw, t)
        self._draw_top_status(draw, t)
        self._draw_glitch_overlay(draw, t)

        emissive = np.asarray(emissive_img, dtype=np.float32)

        # Двухуровневый bloom на половинном разрешении.
        small = cv2.resize(emissive, (WIDTH // 2, HEIGHT // 2), interpolation=cv2.INTER_AREA)
        glow_near = cv2.GaussianBlur(small, (0, 0), 3.2)
        glow_far = cv2.GaussianBlur(small, (0, 0), 12.0)
        glow_near = cv2.resize(glow_near, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)
        glow_far = cv2.resize(glow_far, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)

        frame = self.base + emissive * 1.22 + glow_near * 0.55 + glow_far * 0.72
        frame = self._add_texture(frame, t)

        # Сдвиг каналов: лёгкий CRT-хроматизм + сильный RGB-split в глитчах.
        split = 1
        if t < 0.8:
            split += 3 if (idx % 23) < 2 else 0
        if 2.0 <= t <= 2.55:
            split += int(9 * smoothstep(2.0, 2.1, t) * (1.0 - smoothstep(2.42, 2.55, t)))
        frame = self._channel_split(frame, split)

        # Горизонтальные срезы.
        strength = 0.0
        if t < 0.8:
            strength = 0.22 if (idx % 19) < 2 else 0.0
        elif 2.0 <= t <= 2.56:
            strength = smoothstep(2.0, 2.08, t) * (1.0 - smoothstep(2.42, 2.56, t))
        frame = self._slice_glitch(frame, t, strength)

        # Вспышка захвата связи.
        flash = math.exp(-((t - 0.818) / 0.055) ** 2)
        flash += 0.30 * math.exp(-((t - 2.04) / 0.045) ** 2)
        if flash > 0.001:
            k = np.clip(flash, 0.0, 1.0) * 0.92 * self.flash_mask
            frame = frame * (1.0 - k) + np.array((225, 250, 255), dtype=np.float32) * k

        # Мерцание и короткие стробы в фазе инициализации.
        if t < 0.8:
            strobe = sum(
                0.26 * math.exp(-((t - center) / 0.016) ** 2)
                for center in (0.14, 0.42, 0.68)
            )
            if strobe > 0.001:
                k = np.clip(strobe, 0.0, 1.0) * 0.55 * self.flash_mask
                frame = frame * (1.0 - k) + np.array((205, 245, 255), dtype=np.float32) * k
            frame *= 0.92 + 0.08 * math.sin(t * 119.0)

        # Уход в чёрный: последние кадры полностью чёрные.
        fade = 1.0 - smoothstep(2.30, 2.68, t)
        frame *= fade

        if idx not in self._logged_frames and idx % 24 == 0:
            self._logged_frames.add(idx)
            print(f"  frame {idx:03d}/{FRAME_COUNT}  t={t:.2f}s", flush=True)

        return np.clip(frame, 0, 255).astype(np.uint8)

    # ------------------------------------------------------------------
    # Экспорт
    # ------------------------------------------------------------------

    def save_previews(self, times: Iterable[float] = (0.25, 0.55, 0.83, 1.05, 1.45, 2.08, 2.45, 2.78)) -> None:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for i, t in enumerate(times):
            frame = self.render_frame(t)
            path = PREVIEW_DIR / f"preview_{i:02d}_{t:.2f}s.png"
            Image.fromarray(frame).save(path)
            paths.append(path)
            print(f"preview: {path}")

        # Контактный лист 4x2 для быстрой визуальной проверки.
        thumb_w, thumb_h = WIDTH // 4, HEIGHT // 4
        sheet = Image.new("RGB", (thumb_w * 4, thumb_h * 2), (0, 0, 0))
        for i, path in enumerate(paths):
            thumb = Image.open(path).resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
            sheet.paste(thumb, ((i % 4) * thumb_w, (i // 4) * thumb_h))
        sheet_path = PREVIEW_DIR / "contact_sheet.png"
        sheet.save(sheet_path)
        print(f"contact sheet: {sheet_path}")

    def render_video(self, output: Path, audio_path: Path | None = None) -> Path:
        from moviepy import AudioFileClip, VideoClip
        import moviepy.audio.fx as afx

        output.parent.mkdir(parents=True, exist_ok=True)
        clip = VideoClip(self.render_frame, duration=DURATION)
        audio_clip = None
        audio_source = audio_path or self.audio_path

        if audio_source:
            try:
                audio_clip = AudioFileClip(str(audio_source))
                if audio_clip.duration < DURATION - 0.02:
                    audio_clip = audio_clip.with_effects([afx.AudioLoop(duration=DURATION)])
                else:
                    audio_clip = audio_clip.subclipped(0.0, DURATION)
                audio_clip = audio_clip.with_effects(
                    [afx.MultiplyVolume(0.9), afx.AudioFadeIn(0.04), afx.AudioFadeOut(0.28)]
                )
                clip = clip.with_audio(audio_clip)
                print(f"audio: {audio_source}")
            except Exception as exc:  # noqa: BLE001 - видео должно собраться в любом случае
                print(f"warning: не удалось подключить аудио {audio_source}: {exc}")
                if audio_clip is not None:
                    try:
                        audio_clip.close()
                    except Exception:
                        pass
                audio_clip = None

        if not audio_source:
            print("audio: не найден — видео будет без звука")

        print(f"render: {WIDTH}x{HEIGHT} @ {FPS} FPS, {FRAME_COUNT} кадров, {DURATION:.2f} c")
        try:
            clip.write_videofile(
                str(output),
                fps=FPS,
                codec="libx264",
                pixel_format="yuv420p",
                preset="slow",
                threads=4,
                audio=True,
                ffmpeg_params=[
                    "-crf", "17",
                    "-profile:v", "high",
                    "-level", "4.2",
                    "-movflags", "+faststart",
                ],
                logger=None,
            )
        finally:
            clip.close()
            if audio_clip is not None:
                audio_clip.close()

        verify_video(output)
        return output


# ---------------------------------------------------------------------------
# Проверка результата
# ---------------------------------------------------------------------------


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
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, frames - 1))
    ok, last = cap.read()
    last_mean = float(last.mean()) if ok and last is not None else -1.0
    cap.release()

    print(f"check: {width}x{height}, {fps:.2f} FPS, {frames} кадров, {frames / fps:.2f} c")
    print(f"check: последний кадр, средняя яркость = {last_mean:.2f}")

    try:
        import imageio_ffmpeg

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
        for line in proc.stderr.splitlines():
            if "Video:" in line or "Audio:" in line:
                print("ffmpeg:", line.strip())
    except Exception as exc:  # noqa: BLE001
        print(f"ffmpeg info: {exc}")

    size_mb = path.stat().st_size / (1024 * 1024)
    print(f"done: {path} ({size_mb:.2f} MB)")


def find_audio(explicit: Path | None = None) -> Path | None:
    if explicit:
        return explicit if explicit.is_file() else None

    search_dirs = (ROOT, ROOT / "assets")
    for stem in AUDIO_STEMS:
        for directory in search_dirs:
            for ext in AUDIO_EXTS:
                candidate = directory / f"{stem}{ext}"
                if candidate.is_file():
                    return candidate

    # Последний шанс: любой звук в корне/ assets, но не в кэшах голоса.
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for candidate in sorted(directory.iterdir()):
            if candidate.is_file() and candidate.suffix.lower() in AUDIO_EXTS:
                return candidate
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сгенерировать HUD-интро BT-7274")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="путь к mp4")
    parser.add_argument("--preview", action="store_true", help="сохранить ключевые стоп-кадры")
    parser.add_argument("--audio", type=Path, default=None, help="явный аудиофайл")
    parser.add_argument("--no-audio", action="store_true", help="не подмешивать звук")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    audio = None if args.no_audio else find_audio(args.audio)
    renderer = IntroRenderer(audio_path=audio)

    try:
        if args.preview:
            renderer.save_previews()
        else:
            renderer.render_video(args.output, audio_path=audio)
    except KeyboardInterrupt:
        print("\nотменено пользователем")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
