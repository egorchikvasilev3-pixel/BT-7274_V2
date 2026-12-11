"""
widgets.py — общие элементы интерфейса: неоновые надписи, кнопки, карточки превью и видео.
"""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pathlib import Path

from config import (
    ALERT_RED,
    MUTED_GREY,
    NEON_BLUE,
    NEON_GREEN,
    THUMB_HEIGHT,
    THUMB_WIDTH,
    BASE_DIR,
)

# Кэш готового рисунка колпака: перечитывать файл на каждую отрисовку незачем.
_SANTA_HAT_CACHE: QPixmap | None = None


def add_glow(widget, color=NEON_BLUE, radius=18):
    """Добавляет неоновое свечение к виджету."""
    glow = QGraphicsDropShadowEffect(widget)
    glow.setBlurRadius(radius)
    glow.setColor(QColor(color))
    glow.setOffset(0, 0)
    widget.setGraphicsEffect(glow)


def draw_santa_hat(
    painter: QPainter,
    width: float,
    height: float,
    *,
    center_x_ratio: float = 0.62,
    brim_y_ratio: float = 0.310,
    hat_width_ratio: float = 0.23,
    tilt_degrees: float = -13.0,
) -> None:
    """Рисует красный новогодний колпак поверх окуляра БТ.

    Привязка к helmet.webp: окуляр стоит примерно на 62 % ширины, а верх его
    корпуса — на 31 % высоты. Пропорции заданы в долях ширины картинки, поэтому
    колпак «сидит» на окуляре при любом масштабе.
    """
    anchor_x = width * center_x_ratio
    anchor_y = height * brim_y_ratio
    scale = width * hat_width_ratio  # ширина тульи
    if scale < 8:
        return

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.translate(anchor_x, anchor_y)
    painter.rotate(tilt_degrees)

    # Тулья: высокая красная шапка с заломом и свисающим кончиком.
    dome = QPainterPath()
    dome.moveTo(-0.62 * scale, 0.02 * scale)
    dome.cubicTo(
        -0.66 * scale, -0.58 * scale,
        -0.36 * scale, -1.02 * scale,
        0.02 * scale, -0.98 * scale,
    )
    dome.cubicTo(
        0.40 * scale, -0.94 * scale,
        0.64 * scale, -0.74 * scale,
        0.86 * scale, -0.62 * scale,
    )
    dome.cubicTo(
        1.06 * scale, -0.52 * scale,
        1.04 * scale, -0.24 * scale,
        0.84 * scale, -0.16 * scale,
    )
    dome.cubicTo(
        0.40 * scale, -0.02 * scale,
        -0.18 * scale, 0.05 * scale,
        -0.62 * scale, 0.02 * scale,
    )
    dome.closeSubpath()

    red = QLinearGradient(QPointF(0, -1.0 * scale), QPointF(0, 0.05 * scale))
    red.setColorAt(0.0, QColor("#f4574a"))
    red.setColorAt(0.55, QColor("#d62d22"))
    red.setColorAt(1.0, QColor("#a1140f"))
    painter.setBrush(red)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPath(dome)

    # Блик и складки рисуем только внутри тульи, чтобы не выйти за контур.
    painter.save()
    painter.setClipPath(dome)
    highlight = QRadialGradient(
        QPointF(-0.18 * scale, -0.72 * scale), 0.85 * scale
    )
    highlight.setColorAt(0.0, QColor(255, 255, 255, 110))
    highlight.setColorAt(0.6, QColor(255, 255, 255, 26))
    highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(highlight)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(QPointF(-0.18 * scale, -0.72 * scale), 0.85 * scale, 0.85 * scale)

    fold_pen = QPen(QColor(96, 8, 6, 90), max(1.0, scale * 0.05))
    fold_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(fold_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for offset in (-0.30, 0.02, 0.34):
        fold = QPainterPath()
        fold.moveTo(offset * scale, -0.95 * scale)
        fold.cubicTo(
            (offset - 0.10) * scale, -0.55 * scale,
            (offset - 0.06) * scale, -0.20 * scale,
            (offset + 0.02) * scale, 0.02 * scale,
        )
        painter.drawPath(fold)
    painter.restore()

    # Контур поверх заливки: колпак не сливается с тёмным шлемом.
    outline_pen = QPen(QColor(112, 10, 7, 205), max(1.2, scale * 0.035))
    outline_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(outline_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(dome)

    # Помпон на кончике: несколько кружков дают «пух» вместо ровного шарика.
    pom_x, pom_y, pom_r = 1.02 * scale, -0.36 * scale, 0.19 * scale
    for offset_x, offset_y, factor in (
        (-0.55, -0.10, 0.55),
        (0.45, -0.15, 0.5),
        (-0.10, 0.55, 0.5),
        (0.25, 0.35, 0.45),
    ):
        puff_x = pom_x + offset_x * pom_r
        puff_y = pom_y + offset_y * pom_r
        puff_r = pom_r * factor
        puff = QRadialGradient(
            QPointF(puff_x - puff_r * 0.3, puff_y - puff_r * 0.35), puff_r * 1.5
        )
        puff.setColorAt(0.0, QColor("#ffffff"))
        puff.setColorAt(0.65, QColor("#f0f6fc"))
        puff.setColorAt(1.0, QColor(214, 226, 238, 90))
        painter.setBrush(puff)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(puff_x, puff_y), puff_r, puff_r)

    pom = QRadialGradient(
        QPointF(pom_x - pom_r * 0.3, pom_y - pom_r * 0.4), pom_r * 1.4
    )
    pom.setColorAt(0.0, QColor("#ffffff"))
    pom.setColorAt(0.7, QColor("#eef4fb"))
    pom.setColorAt(1.0, QColor("#bfcddb"))
    painter.setBrush(pom)
    painter.setPen(QPen(QColor(150, 165, 180, 140), max(1.0, scale * 0.012)))
    painter.drawEllipse(QPointF(pom_x, pom_y), pom_r, pom_r)

    # Белая опушка у основания.
    brim = QRectF(-0.66 * scale, -0.09 * scale, 1.42 * scale, 0.21 * scale)
    band = QLinearGradient(QPointF(0, brim.top()), QPointF(0, brim.bottom()))
    band.setColorAt(0.0, QColor("#ffffff"))
    band.setColorAt(0.45, QColor("#f2f7fc"))
    band.setColorAt(1.0, QColor("#c9d6e4"))
    painter.setBrush(band)
    painter.setPen(QPen(QColor(150, 165, 180, 170), max(1.0, scale * 0.014)))
    painter.drawRoundedRect(brim, brim.height() * 0.5, brim.height() * 0.5)

    painter.restore()


def add_santa_hat(pixmap: QPixmap) -> QPixmap:
    """Возвращает копию картинки БТ с колпаком (новогодняя тема).

    Если рядом лежит `assets/santa_hat.png` (или .webp) — используется этот
    рисунок: так колпак можно заменить без правки кода. Векторный вариант
    остаётся резервным, чтобы тема работала и без файла.
    """
    if pixmap.isNull():
        return pixmap
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.drawPixmap(0, 0, pixmap)

    hat = _load_santa_hat_image()
    if hat is not None:
        target = pixmap.width() * 0.34
        scaled = hat.scaledToWidth(
            max(8, int(round(target))),
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.translate(pixmap.width() * 0.60, pixmap.height() * 0.30)
        painter.rotate(-8.0)
        painter.drawPixmap(
            int(-scaled.width() / 2),
            int(-scaled.height() * 0.82),
            scaled,
        )
        painter.restore()
    else:
        draw_santa_hat(painter, float(pixmap.width()), float(pixmap.height()))
    painter.end()
    return result


def _load_santa_hat_image() -> QPixmap | None:
    """Ищет готовый PNG/WebP колпака в assets (кэширует результат)."""
    global _SANTA_HAT_CACHE
    if _SANTA_HAT_CACHE is not None:
        return _SANTA_HAT_CACHE or None
    for name in ("santa_hat.png", "santa_hat.webp"):
        path = Path(BASE_DIR) / "assets" / name
        if path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                _SANTA_HAT_CACHE = pixmap
                return pixmap
    _SANTA_HAT_CACHE = QPixmap()  # пустая: файла нет, не ищем повторно
    return None


def create_button(text, height=46, object_name=None):
    """Кнопка с фиксированной высотой и курсором-рукой."""
    button = QPushButton(text)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedHeight(height)
    if object_name:
        button.setObjectName(object_name)
    return button


def create_back_button(text="НАЗАД В МЕНЮ"):
    """Зелёная кнопка возврата на главный экран."""
    return create_button(text, 38, "backButton")


def create_title(text, size=15):
    """Крупная неоновая надпись для заголовков экранов."""
    label = QLabel(text)
    label.setAlignment(Qt.AlignCenter)
    label.setStyleSheet(f"color: {NEON_BLUE}; font-size: {size}pt; font-weight: bold;")
    add_glow(label)
    return label


def create_status_label(text, color, height=32):
    """Строка статуса в рамке выбранного цвета."""
    label = QLabel(text)
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    label.setFixedHeight(height)
    apply_status_style(label, color)
    return label


def apply_status_style(label, color):
    """Меняет цвет и рамку у строки статуса."""
    label.setStyleSheet(
        f"color: {color}; font-size: 9pt; font-weight: bold;"
        f" border: 1px solid {color}; border-radius: 4px; padding: 4px;"
    )


def _cut_points(rect, cut):
    """Возвращает углы панели со срезанными углами."""
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    return [
        QPointF(x1 + cut, y1),
        QPointF(x2 - cut, y1),
        QPointF(x2, y1 + cut),
        QPointF(x2, y2 - cut),
        QPointF(x2 - cut, y2),
        QPointF(x1 + cut, y2),
        QPointF(x1, y2 - cut),
        QPointF(x1, y1 + cut),
    ]


class CommandRow(QPushButton):
    """HUD-строка команды: номер, название, подпись и акцентная полоса."""

    def __init__(
        self,
        index,
        title,
        subtitle,
        accent=NEON_BLUE,
        primary=False,
        height=40,
        parent=None,
    ):
        super().__init__(parent)
        self._index = str(index)
        self._title = str(title)
        self._subtitle = str(subtitle)
        self._accent = QColor(accent)
        self._primary = bool(primary)
        self._hover = False
        self.setFixedHeight(height)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")
        self.setToolTip(self._subtitle)

    def sizeHint(self):
        return QSize(380, self.height())

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        enabled = self.isEnabled()
        accent = QColor(self._accent) if enabled else QColor(MUTED_GREY)
        active = (self._primary or self._hover) and enabled

        points = _cut_points(rect, 8.0)
        fill = QColor(12, 40, 64, 235) if active else QColor(10, 22, 36, 210)
        border = accent if active else QColor(60, 100, 140, 160)
        painter.setBrush(fill)
        painter.setPen(QPen(border, 2.0 if active else 1.0))
        painter.drawPolygon(QPolygonF(points))

        painter.fillRect(
            QRectF(rect.left() + 1.0, rect.top() + 7.0, 4.0, rect.height() - 14.0),
            accent,
        )

        index_font = QFont("Consolas", 8)
        index_font.setBold(True)
        painter.setFont(index_font)
        painter.setPen(accent)
        painter.drawText(
            QRectF(rect.left() + 14.0, rect.top() + 5.0, 28.0, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._index,
        )

        title_font = QFont("Consolas", 9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#eafcff") if active else QColor(NEON_BLUE))
        painter.drawText(
            QRectF(rect.left() + 44.0, rect.top() + 4.0, rect.width() - 74.0, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )

        subtitle_font = QFont("Consolas", 7)
        painter.setFont(subtitle_font)
        painter.setPen(QColor(MUTED_GREY))
        painter.drawText(
            QRectF(rect.left() + 44.0, rect.top() + 21.0, rect.width() - 74.0, 14.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._subtitle,
        )

        arrow_font = QFont("Consolas", 15)
        arrow_font.setBold(True)
        painter.setFont(arrow_font)
        painter.setPen(accent)
        painter.drawText(
            QRectF(rect.right() - 26.0, rect.top(), 18.0, rect.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "\u203a",
        )
        painter.end()


def create_telemetry_chip(label, value, color=NEON_BLUE):
    """Возвращает виджет телеметрии и ссылку на метку значения."""
    host = QWidget()
    host.setMinimumWidth(96)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    caption = QLabel(label)
    caption.setStyleSheet(
        f"color: {MUTED_GREY}; background: transparent;"
        " font-family: Consolas; font-size: 7pt;"
    )
    value_label = QLabel(value)
    value_label.setStyleSheet(
        f"color: {color}; background: transparent;"
        " font-family: Consolas; font-size: 8.5pt; font-weight: bold;"
    )
    layout.addWidget(caption)
    layout.addWidget(value_label)
    return host, value_label


def set_telemetry_value(label, value, color):
    """Обновляет значение телеметрии и его цвет."""
    label.setText(value)
    label.setStyleSheet(
        f"color: {color}; background: transparent;"
        " font-family: Consolas; font-size: 8.5pt; font-weight: bold;"
    )


class PreviewCard(QFrame):
    """Карточка скриншота: миниатюра и подпись. Клик посылает сигнал с путём к файлу."""

    clicked = Signal(str)

    def __init__(self, path, caption):
        super().__init__()
        self.path = path
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            f"PreviewCard {{ border: 1px solid {NEON_BLUE}; border-radius: 4px;"
            f" background: rgba(10, 22, 36, 200); }}"
            f"PreviewCard:hover {{ border: 2px solid {NEON_GREEN}; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        thumb = QLabel()
        thumb.setAlignment(Qt.AlignCenter)
        thumb.setFixedSize(THUMB_WIDTH, THUMB_HEIGHT)
        pixmap = QPixmap(path)
        if pixmap.isNull():
            thumb.setText("[НЕТ ПРЕВЬЮ]")
            thumb.setStyleSheet(f"color: {ALERT_RED}; font-size: 8pt;")
        else:
            thumb.setPixmap(
                pixmap.scaled(THUMB_WIDTH, THUMB_HEIGHT, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        layout.addWidget(thumb)

        text = QLabel(caption)
        text.setAlignment(Qt.AlignCenter)
        text.setStyleSheet(f"color: {NEON_BLUE}; font-size: 8pt;")
        layout.addWidget(text)

    def mousePressEvent(self, event):
        """Клик по карточке открывает скриншот во весь размер."""
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.path)
        super().mousePressEvent(event)


class VideoRow(QFrame):
    """Строка списка видео: неоновая иконка плеера, имя, дата. Клик посылает путь к файлу."""

    clicked = Signal(str)

    def __init__(self, path, name, date_text):
        super().__init__()
        self.path = path
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(
            f"VideoRow {{ border: 1px solid {NEON_BLUE}; border-radius: 4px;"
            f" background: rgba(10, 22, 36, 200); }}"
            f"VideoRow:hover {{ border: 2px solid {NEON_GREEN}; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(12)

        icon = QLabel("\u25B6")
        icon.setFixedWidth(34)
        icon.setAlignment(Qt.AlignCenter)
        icon.setStyleSheet(
            f"color: {NEON_GREEN}; font-size: 16pt; font-weight: bold;"
            f" border: 2px solid {NEON_GREEN}; border-radius: 17px;"
        )
        layout.addWidget(icon)

        info = QVBoxLayout()
        info.setSpacing(2)
        name_label = QLabel(name)
        name_label.setStyleSheet(f"color: {NEON_BLUE}; font-size: 9pt; font-weight: bold;")
        date_label = QLabel(date_text)
        date_label.setStyleSheet(f"color: {MUTED_GREY}; font-size: 8pt;")
        info.addWidget(name_label)
        info.addWidget(date_label)
        layout.addLayout(info, 1)

    def mousePressEvent(self, event):
        """Клик по строке запускает видео."""
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.path)
        super().mousePressEvent(event)


def _cut_path(rect, cut):
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(x1 + cut, y1)
    path.lineTo(x2 - cut, y1)
    path.lineTo(x2, y1 + cut)
    path.lineTo(x2, y2 - cut)
    path.lineTo(x2 - cut, y2)
    path.lineTo(x1 + cut, y2)
    path.lineTo(x1, y2 - cut)
    path.lineTo(x1, y1 + cut)
    path.closeSubpath()
    return path


class HudPanel(QFrame):
    """HUD-панель со срезанными углами и неоновой рамкой."""

    def __init__(
        self,
        accent=NEON_BLUE,
        *,
        cut=12,
        fill="rgba(10, 22, 36, 220)",
        border_alpha=170,
        parent=None,
    ):
        super().__init__(parent)
        self._accent = QColor(accent)
        self._cut = float(cut)
        self._fill = QColor(fill)
        self._border_alpha = int(border_alpha)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setStyleSheet("background: transparent;")

    def set_accent(self, accent):
        self._accent = QColor(accent)
        self.update()

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = _cut_path(rect, min(self._cut, rect.width() / 4, rect.height() / 4))
        painter.fillPath(path, self._fill)

        border = QColor(self._accent)
        border.setAlpha(self._border_alpha)
        painter.setPen(QPen(border, 1.2))
        painter.drawPath(path)

        accent = QColor(self._accent)
        accent.setAlpha(220)
        painter.setPen(QPen(accent, 2.0))
        painter.drawLine(
            QPointF(rect.left() + self._cut + 2, rect.top()),
            QPointF(rect.left() + min(rect.width() * 0.45, 180.0), rect.top()),
        )
        painter.drawLine(
            QPointF(rect.left(), rect.top() + self._cut + 2),
            QPointF(rect.left(), rect.top() + min(rect.height() * 0.35, 52.0)),
        )
        painter.end()


class StatusChip(QFrame):
    """Компактный статус-чип с точкой."""

    def __init__(self, label, value="OFF", color=MUTED_GREY, parent=None):
        super().__init__(parent)
        self._dot_color = QColor(color)
        self.setStyleSheet("background: transparent; border: none;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 8, 3)
        layout.setSpacing(6)
        self._dot = QLabel("●")
        self._dot.setFixedWidth(12)
        self._dot.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 8pt; background: transparent;"
        )
        self._label = QLabel(label)
        self._label.setStyleSheet(
            f"color: {MUTED_GREY}; font-family: Consolas; font-size: 7pt; background: transparent;"
        )
        self._value = QLabel(value)
        self._value.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 7.5pt; font-weight: bold; background: transparent;"
        )
        layout.addWidget(self._dot)
        layout.addWidget(self._label)
        layout.addWidget(self._value, 1)

    def set_state(self, value, color):
        self._dot_color = QColor(color)
        self._dot.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 8pt; background: transparent;"
        )
        self._value.setText(value)
        self._value.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 7.5pt; font-weight: bold; background: transparent;"
        )

    def set_pulse(self, alpha):
        c = QColor(self._dot_color)
        c.setAlpha(max(60, min(255, int(alpha))))
        self._dot.setStyleSheet(
            f"color: rgba({c.red()},{c.green()},{c.blue()},{c.alpha()});"
            " font-family: Consolas; font-size: 8pt; background: transparent;"
        )


class TelemetryBar(QWidget):
    """Телеметрия с подписью, значением и тонким баром."""

    def __init__(self, label, value="--", color=NEON_BLUE, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._ratio = 0.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        self._label = QLabel(label)
        self._label.setStyleSheet(
            f"color: {MUTED_GREY}; font-family: Consolas; font-size: 7pt; background: transparent;"
        )
        self._value = QLabel(value)
        self._value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._value.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 7.5pt; font-weight: bold; background: transparent;"
        )
        top.addWidget(self._label)
        top.addWidget(self._value, 1)
        layout.addLayout(top)
        self._bar = QFrame()
        self._bar.setFixedHeight(4)
        self._bar.setStyleSheet("background: rgba(77, 184, 255, 25); border: none;")
        layout.addWidget(self._bar)

    def set_value(self, value, color, ratio=None):
        self._color = QColor(color)
        self._value.setText(value)
        self._value.setStyleSheet(
            f"color: {color}; font-family: Consolas; font-size: 7.5pt; font-weight: bold; background: transparent;"
        )
        if ratio is None:
            ratio = self._ratio
        self._ratio = max(0.0, min(1.0, float(ratio)))
        self._bar.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f" stop:0 {color}, stop:{max(0.001, self._ratio)} {color},"
            f" stop:{min(1.0, self._ratio + 0.001)} rgba(77,184,255,25), stop:1 rgba(77,184,255,25));"
            " border: none;"
        )


class ActionCard(QPushButton):
    """Карточка быстрого действия в HUD-стиле."""

    def __init__(
        self,
        code,
        title,
        subtitle,
        accent=NEON_BLUE,
        *,
        primary=False,
        danger=False,
        parent=None,
    ):
        super().__init__(parent)
        self._code = str(code)
        self._title = str(title)
        self._subtitle = str(subtitle)
        self._accent = QColor(accent)
        self._primary = bool(primary)
        self._danger = bool(danger)
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(68)
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")

    def set_content(self, code, title, subtitle):
        """Меняет подписи карточки без пересоздания виджета."""
        self._code = str(code)
        self._title = str(title)
        self._subtitle = str(subtitle)
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        enabled = self.isEnabled()
        accent = QColor(self._accent) if enabled else QColor(MUTED_GREY)
        active = (self._hover or self._primary) and enabled
        path = _cut_path(rect, 10.0)

        fill = QColor(12, 40, 64, 235) if active else QColor(10, 22, 36, 215)
        if self._danger:
            fill = QColor(55, 18, 24, 235) if active else QColor(34, 12, 16, 215)
        painter.fillPath(path, fill)

        border = QColor(accent)
        border.setAlpha(230 if active else 140)
        painter.setPen(QPen(border, 1.6 if active else 1.1))
        painter.drawPath(path)

        painter.setPen(QPen(accent, 2.0 if active else 1.4))
        painter.drawLine(
            QPointF(rect.left() + 12, rect.top() + 1),
            QPointF(rect.left() + min(rect.width() * 0.55, 150.0), rect.top() + 1),
        )

        code_font = QFont("Consolas", 8)
        code_font.setBold(True)
        painter.setFont(code_font)
        painter.setPen(accent)
        painter.drawText(
            QRectF(rect.left() + 12, rect.top() + 8, 32, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._code,
        )

        title_font = QFont("Bahnschrift", 10)
        title_font.setBold(True)
        painter.setFont(title_font)
        title_color = QColor("#eafcff") if active else QColor(NEON_BLUE)
        if self._danger and not active:
            title_color = QColor(ALERT_RED)
        painter.setPen(title_color)
        painter.drawText(
            QRectF(rect.left() + 12, rect.top() + 24, rect.width() - 24, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )

        sub_font = QFont("Consolas", 7)
        painter.setFont(sub_font)
        sub_color = QColor(185, 214, 230) if active else QColor(MUTED_GREY)
        painter.setPen(sub_color)
        painter.drawText(
            QRectF(rect.left() + 12, rect.top() + 44, rect.width() - 24, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._subtitle,
        )

        painter.setPen(QPen(accent, 1.5))
        painter.drawLine(
            QPointF(rect.right() - 14, rect.bottom() - 1),
            QPointF(rect.right() - 1, rect.bottom() - 1),
        )
        painter.drawLine(
            QPointF(rect.right() - 1, rect.bottom() - 14),
            QPointF(rect.right() - 1, rect.bottom() - 1),
        )
        painter.end()
