"""
subtitle_overlay.py — плашка живых субтитров поверх любых окон.

Показывает 1–2 строки текста от `subtitles.py`. Окно прозрачное для мыши и
клавиатуры (`WindowTransparentForInput`), поэтому не мешает ни игре, ни работе;
исчезает само через несколько секунд после последней реплики.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

PANEL_BG = QColor(4, 10, 18, 205)
PANEL_BORDER = QColor(0, 229, 255, 150)
TEXT_COLOR = QColor(234, 252, 255)
LABEL_COLOR = QColor(0, 229, 255, 200)

HIDE_AFTER_MS = 5000
MAX_LINES = 2


class SubtitleOverlay(QWidget):
    """Нижняя плашка с субтитрами: тёмная панель, неоновая рамка, до двух строк."""

    def __init__(self, font_px: int = 30, position: str = "bottom") -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._font_px = max(14, int(font_px))
        self._position = position if position in {"bottom", "top"} else "bottom"
        self._text = ""
        self._final = True
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    # ------------------------------------------------------------------ API
    def set_text(self, text: str, final: bool = True) -> None:
        """Показывает текст; частичные строки не сбрасывают таймер скрытия."""
        value = " ".join(str(text or "").split())
        if not value:
            return
        self._text = value
        self._final = bool(final)
        self._layout_and_show()
        self.update()

    def clear(self) -> None:
        self._text = ""
        self._hide_timer.stop()
        self.hide()

    def set_font_px(self, size: int) -> None:
        self._font_px = max(14, int(size))
        self.update()

    def set_position(self, position: str) -> None:
        if position in {"bottom", "top"}:
            self._position = position
            self._layout_and_show()

    # ------------------------------------------------------------ геометрия
    def _layout_and_show(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width = int(area.width() * 0.76)
        line_height = int(self._font_px * 1.32)
        height = line_height * MAX_LINES + int(self._font_px * 1.5)
        x = area.x() + (area.width() - width) // 2
        if self._position == "bottom":
            y = area.y() + area.height() - height - int(area.height() * 0.06)
        else:
            y = area.y() + int(area.height() * 0.06)
        self.setGeometry(x, y, width, height)
        if not self.isVisible():
            self.show()
        # Таймер прячет плашку только после того, как распознавание замолчало.
        self._hide_timer.start(HIDE_AFTER_MS if self._final else HIDE_AFTER_MS * 2)

    # ------------------------------------------------------------- отрисовка
    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        panel = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        painter.setBrush(PANEL_BG)
        painter.setPen(QPen(PANEL_BORDER, 1.5))
        painter.drawRoundedRect(panel, 10.0, 10.0)

        # Ярлык режима.
        label_font = QFont("Consolas", max(7, int(self._font_px * 0.30)), QFont.Weight.Bold)
        painter.setFont(label_font)
        painter.setPen(LABEL_COLOR)
        painter.drawText(
            QPointF(panel.left() + 14, panel.top() + label_font.pointSize() + 8),
            "BT // LIVE",
        )

        # Текст: максимум две строки, лишнее обрезается многоточием.
        font = QFont("Bahnschrift", self._font_px)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(TEXT_COLOR)
        text_rect = panel.adjusted(14, self._font_px * 1.05, -14, -8)
        metrics = QFontMetrics(font)
        lines = self._wrap(text_rect.width(), metrics)
        line_height = metrics.lineSpacing()
        y = text_rect.top() + metrics.ascent()
        for index, line in enumerate(lines[:MAX_LINES]):
            if index == MAX_LINES - 1 and len(lines) > MAX_LINES:
                line = metrics.elidedText(line, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(QPointF(text_rect.left(), y), line)
            y += line_height
        painter.end()

    def _wrap(self, width: float, metrics: QFontMetrics) -> list[str]:
        words = self._text.split()
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if metrics.horizontalAdvance(candidate) <= width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines or [""]