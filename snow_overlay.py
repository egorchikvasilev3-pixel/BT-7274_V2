"""
snow_overlay.py — снег как фон рабочего стола для новогодней темы.

Окно прозрачное, без рамки, лежит ВНИЗУ z-порядка (`WindowStaysOnBottomHint`):
снег виден только на свободном рабочем столе, а любые окна — браузер, проводник,
HUD БТ, игра — рисуются поверх и снежинки им не мешают. Мышь и фокус проходят
сквозь окно (`WindowTransparentForInput`).

Снежинки рисуются на QPainter с таймером ~30 кадров/с, спрайты кэшируются;
при выключении темы окно просто прячется и таймер останавливается.
"""

from __future__ import annotations

import random

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

import festive

FLAKES_DEFAULT = 150
TICK_MS = 33


class Snowflake:
    __slots__ = ("x", "y", "radius", "speed", "sway", "phase", "color", "alpha")

    def __init__(self, width: int, height: int, *, top: bool = False) -> None:
        self.x = random.uniform(0, max(1, width))
        self.y = random.uniform(-height, 0) if top else random.uniform(0, max(1, height))
        self.radius = random.uniform(1.6, 4.2)
        self.speed = random.uniform(14.0, 52.0)
        self.sway = random.uniform(6.0, 24.0)
        self.phase = random.uniform(0.0, 6.28)
        self.color = random.choice((festive.SNOW, festive.SNOW, festive.GOLD))
        self.alpha = random.randint(90, 205)


class SnowOverlay(QWidget):
    """Снег как фон рабочего стола: ниже всех окон, но выше обоев."""

    def __init__(self, parent=None, count: int = FLAKES_DEFAULT) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            # Внизу z-порядка: окна приложений и вкладки браузера перекрывают снег.
            | Qt.WindowType.WindowStaysOnBottomHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._count = max(10, int(count))
        self._flakes: list[Snowflake] = []
        # Спрайты снежинок кэшируются: рисовать градиент 150 раз за кадр дорого.
        self._sprites: dict[tuple[str, int], QPixmap] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._last_geometry = None

    # ------------------------------------------------------------------ показ
    def start(self) -> None:
        """Показывает снег на всех экранах и запускает анимацию."""
        self._resize_to_virtual_desktop()
        geometry = self.geometry()
        area = max(1, geometry.width() * geometry.height())
        # Плотность по площади: на 1080p снега больше, чем на маленьком окне.
        self._count = int(min(260, max(60, area / 14000)))
        if len(self._flakes) != self._count:
            self._flakes = [
                Snowflake(geometry.width(), geometry.height()) for _ in range(self._count)
            ]
        self.show()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    @property
    def active(self) -> bool:
        return self.isVisible()

    def _resize_to_virtual_desktop(self) -> None:
        """Растягивает оверлей на все подключённые мониторы."""
        from PySide6.QtWidgets import QApplication

        geometry = None
        for screen in QApplication.screens():
            geometry = screen.geometry() if geometry is None else geometry.united(screen.geometry())
        if geometry is None:
            return
        if geometry == self._last_geometry and self.geometry() == geometry:
            return
        self._last_geometry = geometry
        self.setGeometry(geometry)

    # --------------------------------------------------------------- анимация
    def _tick(self) -> None:
        geometry = self.geometry()
        width, height = geometry.width(), geometry.height()
        if width <= 0 or height <= 0:
            return
        for flake in self._flakes:
            flake.phase += 0.02
            flake.y += flake.speed / 30.0
            flake.x += flake.sway / 30.0 * 0.35 * (1.0 + (flake.phase % 3.0) / 3.0) - 0.1
            if flake.y - flake.radius > height:
                fresh = Snowflake(width, height, top=True)
                fresh.y = -fresh.radius - random.uniform(0, 40)
                flake.x = fresh.x
                flake.y = fresh.y
                flake.speed = fresh.speed
                flake.sway = fresh.sway
                flake.radius = fresh.radius
                flake.alpha = fresh.alpha
                flake.color = fresh.color
                flake.phase = fresh.phase
            if flake.x < -10:
                flake.x = width + 5
            elif flake.x > width + 10:
                flake.x = -5
        self.update()

    def _sprite(self, color: str, radius: float, alpha: int) -> QPixmap:
        """Мягкая снежинка, нарисованная один раз и переиспользуемая."""
        key = (color, int(round(radius * 4)), int(alpha // 24))
        cached = self._sprites.get(key)
        if cached is not None:
            return cached
        size = max(10, int(round(radius * 6)) + 2)
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        center = QPointF(size / 2.0, size / 2.0)
        gradient = QRadialGradient(center, size / 2.0)
        core = QColor(color)
        core.setAlpha(alpha)
        body = QColor(color)
        body.setAlpha(int(alpha * 0.55))
        halo = QColor(color)
        halo.setAlpha(int(alpha * 0.16))
        edge = QColor(color)
        edge.setAlpha(0)
        gradient.setColorAt(0.0, core)
        gradient.setColorAt(0.22, body)
        gradient.setColorAt(0.55, halo)
        gradient.setColorAt(1.0, edge)
        painter.setBrush(gradient)
        painter.drawEllipse(center, size / 2.0 - 0.5, size / 2.0 - 0.5)
        painter.end()
        self._sprites[key] = pixmap
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for flake in self._flakes:
            sprite = self._sprite(flake.color, flake.radius, flake.alpha)
            half = sprite.width() / 2.0
            painter.drawPixmap(
                int(round(flake.x - half)), int(round(flake.y - half)), sprite
            )
        painter.end()