"""
screens.py — четыре экрана командного центра: главное меню, журнал, галерея скриншотов, список видео.
Экраны не запускают процессы сами: действия передаются наверх через сигналы.
"""

import json
import math
import os
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import asr_download
import audio_devices
import diagnostics
import preferences
from config import (
    ALERT_RED,
    HELMET_IMAGE,
    MUTED_GREY,
    NEON_BLUE,
    NEON_GREEN,
    WARN_AMBER,
)
from festive import BADGE_TEXT as FESTIVE_BADGE, GOLD as FESTIVE_GOLD, SUBTITLE_FESTIVE, DARK_ON_GOLD
from core import format_mtime, list_screenshots, list_videos, open_with_default_app, read_chat_entries
from widgets import (
    ActionCard,
    HudPanel,
    PreviewCard,
    StatusChip,
    TelemetryBar,
    VideoRow,
    add_glow,
    add_santa_hat,
    apply_status_style,
    create_back_button,
    create_button,
    create_status_label,
    create_title,
)


class MenuScreen(QWidget):
    """Главное HUD-меню: статус БТ, быстрые действия, телеметрия и лог."""

    start_requested = Signal()
    history_requested = Signal()
    screenshots_requested = Signal()
    videos_requested = Signal()
    ollama_requested = Signal()
    settings_requested = Signal()
    systems_requested = Signal()
    exit_requested = Signal()

    def __init__(self):
        super().__init__()
        self._pulse_phase = 0
        self._link_active = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(10)
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title = QLabel("BT-7274 // VANGUARD COMMAND CENTER")
        title.setStyleSheet(
            "color: #eafcff; background: transparent;"
            " font-family: Bahnschrift; font-size: 16pt; font-weight: 700;"
        )
        add_glow(title, NEON_BLUE, 14)
        subtitle = QLabel("HUD MENU  •  ЛОКАЛЬНЫЙ НЕЙРОЛИНК")
        subtitle.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7.5pt; font-weight: bold;"
        )
        self._title_label = title
        self._subtitle_label = subtitle
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box, 1)

        # Праздничный значок: показывается только в новогоднем режиме.
        self.festive_chip = QLabel("")
        self.festive_chip.setVisible(False)
        self.festive_chip.setStyleSheet(
            f"color: {DARK_ON_GOLD}; background: {FESTIVE_GOLD};"
            " border: 1px solid #ffe3a3; padding: 2px 8px;"
            " font-family: Consolas; font-size: 7.5pt; font-weight: bold;"
        )
        header.addWidget(
            self.festive_chip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        self.clock_label = QLabel("--:--:--")
        self.clock_label.setStyleSheet(
            f"color: {NEON_BLUE}; background: transparent;"
            " font-family: Consolas; font-size: 8.5pt; font-weight: bold;"
        )
        header.addWidget(self.clock_label, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.link_chip = StatusChip("СВЯЗЬ", "НЕТ", MUTED_GREY)
        header.addWidget(self.link_chip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        top_line = QFrame()
        top_line.setFrameShape(QFrame.Shape.HLine)
        top_line.setFixedHeight(1)
        top_line.setStyleSheet("background: rgba(77, 184, 255, 90); border: none;")
        root.addWidget(top_line)

        body = QHBoxLayout()
        body.setSpacing(10)

        # Left hero panel
        self.hero_panel = HudPanel(NEON_BLUE, cut=14, fill="rgba(8, 20, 34, 225)")
        hero_layout = QVBoxLayout(self.hero_panel)
        hero_layout.setContentsMargins(14, 12, 14, 12)
        hero_layout.setSpacing(6)

        hero_head = QHBoxLayout()
        hero_head.setSpacing(8)
        unit_box = QVBoxLayout()
        unit_box.setSpacing(0)
        unit_name = QLabel("BT-7274")
        unit_name.setStyleSheet(
            "color: #eafcff; background: transparent;"
            " font-family: Bahnschrift; font-size: 22pt; font-weight: 700;"
        )
        add_glow(unit_name, NEON_BLUE, 16)
        unit_class = QLabel("VANGUARD CLASS  //  PILOT: ADMIN")
        unit_class.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7.5pt; font-weight: bold;"
        )
        unit_box.addWidget(unit_name)
        unit_box.addWidget(unit_class)
        hero_head.addLayout(unit_box, 1)
        self.status_badge = QLabel("ГОТОВ")
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_badge.setFixedSize(86, 26)
        self.status_badge.setStyleSheet(
            f"color: {NEON_GREEN}; border: 1px solid {NEON_GREEN};"
            " background: rgba(57,255,136,18); font-family: Consolas;"
            " font-size: 8pt; font-weight: bold;"
        )
        hero_head.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignTop)
        hero_layout.addLayout(hero_head)

        helmet = QLabel()
        helmet.setAlignment(Qt.AlignmentFlag.AlignCenter)
        helmet.setMinimumHeight(170)
        pixmap = QPixmap(HELMET_IMAGE)
        self._helmet_label = helmet
        self._helmet_base = None
        if pixmap.isNull():
            helmet.setText("[НЕТ ОБРАЗА ШЛЕМА]")
            helmet.setStyleSheet(f"color: {MUTED_GREY}; font-size: 8pt; background: transparent;")
        else:
            self._helmet_base = pixmap.scaled(
                280,
                170,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            helmet.setPixmap(self._helmet_base)
        add_glow(helmet, NEON_BLUE, 22)
        hero_layout.addWidget(helmet, 1)

        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(8)
        info_grid.setVerticalSpacing(4)
        self.state_value = self._add_info_row(info_grid, 0, "СОСТОЯНИЕ", "ГОТОВ", NEON_GREEN)
        self.mode_value = self._add_info_row(info_grid, 1, "РЕЖИМ", "ОЖИДАНИЕ КЛАВИШИ", NEON_BLUE)
        self.core_value = self._add_info_row(info_grid, 2, "ЯДРО", "OLLAMA / ЛОКАЛЬНО", MUTED_GREY)
        hero_layout.addLayout(info_grid)

        hint = QLabel(
            "1) НЕЙРОЛИНК → 2) клавиша рации (по умолчанию F1, меняется в настройках) — "
            "говорить • запись сама остановится после паузы • микрофон — в настройках"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            "color: #9ec7de; background: rgba(77,184,255,14); border: 1px solid rgba(77,184,255,55);"
            " padding: 6px; font-family: Consolas; font-size: 7pt;"
        )
        hero_layout.addWidget(hint)
        body.addWidget(self.hero_panel, 42)

        # Right actions panel
        self.actions_panel = HudPanel(NEON_BLUE, cut=14, fill="rgba(8, 20, 34, 210)")
        actions_layout = QVBoxLayout(self.actions_panel)
        actions_layout.setContentsMargins(12, 12, 12, 12)
        actions_layout.setSpacing(8)

        actions_title = QLabel("БЫСТРЫЕ ДЕЙСТВИЯ")
        actions_title.setStyleSheet(
            f"color: {NEON_BLUE}; background: transparent;"
            " font-family: Consolas; font-size: 8pt; font-weight: bold; letter-spacing: 1px;"
        )
        actions_layout.addWidget(actions_title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)

        self.start_button = ActionCard("01", "НЕЙРОЛИНК", "Запуск / инициализация БТ", NEON_BLUE, primary=True)
        self.history_button = ActionCard("02", "ЖУРНАЛ", "История синхронизации")
        self.screenshots_button = ActionCard("03", "СКРИНШОТЫ", "Архив визуальных данных")
        self.videos_button = ActionCard("04", "ВИДЕО", "Архив видеопотока")
        self.ollama_button = ActionCard("05", "OLLAMA", "Диагностика дата-ядер")
        self.settings_button = ActionCard("06", "НАСТРОЙКИ", "Браузер, музыка, поиск", NEON_GREEN)
        self.systems_button = ActionCard("07", "СИСТЕМЫ", "Диагностика и отчёт о проблеме")
        self.exit_button = ActionCard("!!", "РАЗОРВАТЬ СВЯЗЬ", "Выход из командного центра", ALERT_RED, danger=True)
        self.exit_button.setMinimumHeight(56)

        buttons = [
            self.start_button,
            self.history_button,
            self.screenshots_button,
            self.videos_button,
            self.ollama_button,
            self.settings_button,
            self.systems_button,
        ]
        for i, btn in enumerate(buttons):
            grid.addWidget(btn, i // 2, i % 2)
        actions_layout.addLayout(grid)
        actions_layout.addWidget(self.exit_button)

        self.start_button.clicked.connect(self.start_requested)
        self.history_button.clicked.connect(self.history_requested)
        self.screenshots_button.clicked.connect(self.screenshots_requested)
        self.videos_button.clicked.connect(self.videos_requested)
        self.ollama_button.clicked.connect(self.ollama_requested)
        self.settings_button.clicked.connect(self.settings_requested)
        self.systems_button.clicked.connect(self.systems_requested)
        self.exit_button.clicked.connect(self.exit_requested)
        actions_layout.addStretch(1)
        body.addWidget(self.actions_panel, 58)
        root.addLayout(body, 1)

        # Telemetry
        telemetry_panel = HudPanel(NEON_BLUE, cut=10, fill="rgba(8, 20, 34, 200)", border_alpha=120)
        telemetry_layout = QVBoxLayout(telemetry_panel)
        telemetry_layout.setContentsMargins(12, 8, 12, 8)
        telemetry_layout.setSpacing(6)
        tele_top = QHBoxLayout()
        tele_top.setSpacing(10)
        self.cpu_bar = TelemetryBar("CPU", "--%", NEON_BLUE)
        self.ram_bar = TelemetryBar("RAM", "-- / -- GB", NEON_BLUE)
        self.gpu_bar = TelemetryBar("GPU", "N/A", MUTED_GREY)
        tele_top.addWidget(self.cpu_bar, 1)
        tele_top.addWidget(self.ram_bar, 1)
        tele_top.addWidget(self.gpu_bar, 1)
        self.ollama_chip = StatusChip("OLLAMA", "OFF", MUTED_GREY)
        self.obs_chip = StatusChip("OBS", "OFF", MUTED_GREY)
        tele_top.addWidget(self.ollama_chip)
        tele_top.addWidget(self.obs_chip)
        telemetry_layout.addLayout(tele_top)
        root.addWidget(telemetry_panel)

        self.log_label = QLabel("SYSTEM LOG > Системы в норме. Ожидание команды пилота.")
        self.log_label.setWordWrap(False)
        self.log_label.setMinimumHeight(30)
        self.log_label.setStyleSheet(
            f"color: {NEON_BLUE}; background: rgba(4, 10, 18, 210);"
            f" border: 1px solid rgba(77,184,255,120); padding: 6px 8px;"
            " font-family: Consolas; font-size: 8pt;"
        )
        root.addWidget(self.log_label)

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick_animation)
        self._anim_timer.start(120)
        self._refresh_clock()

    def _add_info_row(self, grid, row, label, value, color):
        cap = QLabel(label)
        cap.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7.5pt;"
        )
        val = QLabel(value)
        val.setStyleSheet(
            f"color: {color}; background: transparent;"
            " font-family: Consolas; font-size: 8pt; font-weight: bold;"
        )
        grid.addWidget(cap, row, 0)
        grid.addWidget(val, row, 1)
        return val

    def _refresh_clock(self):
        self.clock_label.setText(datetime.now().strftime("%H:%M:%S"))

    def set_festive(self, active: bool):
        """Включает/выключает праздничное оформление главного экрана."""
        self.festive_chip.setText(FESTIVE_BADGE if active else "")
        self.festive_chip.setVisible(bool(active))
        # Новогодний колпак на БТ: перекрашиваем картинку один раз.
        base = getattr(self, "_helmet_base", None)
        label = getattr(self, "_helmet_label", None)
        if base is not None and label is not None:
            label.setPixmap(add_santa_hat(base) if active else base)
        if active:
            self._subtitle_label.setText(SUBTITLE_FESTIVE)
            self._subtitle_label.setStyleSheet(
                f"color: {FESTIVE_GOLD}; background: transparent;"
                " font-family: Consolas; font-size: 7.5pt; font-weight: bold;"
            )
            self._title_label.setStyleSheet(
                f"color: {FESTIVE_GOLD}; background: transparent;"
                " font-family: Bahnschrift; font-size: 16pt; font-weight: 700;"
            )
            add_glow(self._title_label, FESTIVE_GOLD, 14)
        else:
            self._subtitle_label.setText("HUD MENU  •  ЛОКАЛЬНЫЙ НЕЙРОЛИНК")
            self._subtitle_label.setStyleSheet(
                f"color: {MUTED_GREY}; background: transparent;"
                " font-family: Consolas; font-size: 7.5pt; font-weight: bold;"
            )
            self._title_label.setStyleSheet(
                "color: #eafcff; background: transparent;"
                " font-family: Bahnschrift; font-size: 16pt; font-weight: 700;"
            )
            add_glow(self._title_label, NEON_BLUE, 14)

    def _tick_animation(self):
        self._refresh_clock()
        self._pulse_phase = (self._pulse_phase + 1) % 20
        # мягкий пульс 120..255
        alpha = 140 + int(90 * (1 + math.sin(self._pulse_phase / 20 * math.tau)) / 2)
        if self._link_active:
            self.link_chip.set_state("ACTIVE", NEON_GREEN)
            self.link_chip.set_pulse(alpha)
            self.hero_panel.set_accent(NEON_GREEN)
        else:
            self.link_chip.set_state("OFFLINE", MUTED_GREY)
            self.link_chip.set_pulse(160)
            self.hero_panel.set_accent(NEON_BLUE)

    def set_link_active(self, active):
        """Переключает индикатор связи и состояние БТ."""
        self._link_active = bool(active)
        if active:
            self.start_button.set_content(
                "01", "СЛУШАТЬ", "Открыть голосовой канал БТ"
            )
            self.status_badge.setText("АКТИВЕН")
            self.status_badge.setStyleSheet(
                f"color: {NEON_GREEN}; border: 1px solid {NEON_GREEN};"
                " background: rgba(57,255,136,18); font-family: Consolas;"
                " font-size: 8pt; font-weight: bold;"
            )
            self.state_value.setText("АКТИВЕН")
            self.state_value.setStyleSheet(
                f"color: {NEON_GREEN}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
            self.mode_value.setText("КАНАЛ F1/F2")
            self.mode_value.setStyleSheet(
                f"color: {NEON_GREEN}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
        else:
            self.start_button.set_content(
                "01", "НЕЙРОЛИНК", "Запуск / инициализация БТ"
            )
            self.status_badge.setText("ГОТОВ")
            self.status_badge.setStyleSheet(
                f"color: {NEON_BLUE}; border: 1px solid {NEON_BLUE};"
                " background: rgba(77,184,255,16); font-family: Consolas;"
                " font-size: 8pt; font-weight: bold;"
            )
            self.state_value.setText("ГОТОВ")
            self.state_value.setStyleSheet(
                f"color: {NEON_GREEN}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
            self.mode_value.setText("ОЖИДАНИЕ F1/F2")
            self.mode_value.setStyleSheet(
                f"color: {NEON_BLUE}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
        self._tick_animation()

    def update_telemetry(self, data):
        """Обновляет нижнюю панель телеметрии."""
        if not isinstance(data, dict):
            return
        cpu = data.get("cpu")
        if isinstance(cpu, (int, float)):
            cpu = max(0.0, min(100.0, float(cpu)))
            color = NEON_GREEN if cpu < 70 else WARN_AMBER if cpu < 90 else ALERT_RED
            self.cpu_bar.set_value(f"{cpu:.0f}%", color, cpu / 100.0)
        ram_used = data.get("ram_used")
        ram_total = data.get("ram_total")
        if isinstance(ram_used, (int, float)) and isinstance(ram_total, (int, float)):
            ratio = float(ram_used) / max(0.1, float(ram_total))
            color = NEON_GREEN if ratio < 0.85 else WARN_AMBER if ratio < 0.95 else ALERT_RED
            self.ram_bar.set_value(f"{ram_used:.1f} / {ram_total:.1f} GB", color, ratio)
        gpu_temp = data.get("gpu_temp")
        gpu_util = data.get("gpu_util")
        if isinstance(gpu_temp, (int, float)) and isinstance(gpu_util, (int, float)):
            util = max(0.0, min(100.0, float(gpu_util)))
            color = NEON_BLUE if gpu_temp < 80 else WARN_AMBER if gpu_temp < 90 else ALERT_RED
            self.gpu_bar.set_value(f"{gpu_temp:.0f}°C {util:.0f}%", color, util / 100.0)
        ollama = data.get("ollama")
        if isinstance(ollama, bool):
            self.ollama_chip.set_state("ONLINE" if ollama else "OFF", NEON_GREEN if ollama else MUTED_GREY)
            self.core_value.setText("OLLAMA / ONLINE" if ollama else "OLLAMA / OFFLINE")
            self.core_value.setStyleSheet(
                f"color: {NEON_GREEN if ollama else MUTED_GREY}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
        obs = data.get("obs")
        if isinstance(obs, bool):
            self.obs_chip.set_state("ON" if obs else "OFF", NEON_GREEN if obs else MUTED_GREY)

    def show_log(self, message, color):
        """Выводит сообщение в журнал главного экрана."""
        text = str(message).replace("\n", " ").strip()
        self.log_label.setText(f"SYSTEM LOG > {text}")
        self.log_label.setStyleSheet(
            f"color: {color}; background: rgba(4, 10, 18, 210);"
            f" border: 1px solid {color}; padding: 6px 8px;"
            " font-family: Consolas; font-size: 8pt;"
        )


class SettingsScreen(QWidget):
    """Настройки пилота: браузер, музыкальный сервис, поисковик и клавиша рации."""

    back_requested = Signal()
    saved = Signal(str)
    mic_test_done = Signal(bool, str)

    # Клавиши, которые можно назначить рацией: служебные, не мешают печати.
    HOTKEY_QT_KEYS = {
        Qt.Key.Key_F1: "f1",
        Qt.Key.Key_F2: "f2",
        Qt.Key.Key_F3: "f3",
        Qt.Key.Key_F4: "f4",
        Qt.Key.Key_F5: "f5",
        Qt.Key.Key_F6: "f6",
        Qt.Key.Key_F7: "f7",
        Qt.Key.Key_F8: "f8",
        Qt.Key.Key_F9: "f9",
        Qt.Key.Key_F10: "f10",
        Qt.Key.Key_F11: "f11",
        Qt.Key.Key_F12: "f12",
        Qt.Key.Key_CapsLock: "caps lock",
        Qt.Key.Key_ScrollLock: "scroll lock",
        Qt.Key.Key_Pause: "pause",
        Qt.Key.Key_Insert: "insert",
        Qt.Key.Key_Home: "home",
        Qt.Key.Key_End: "end",
        Qt.Key.Key_PageUp: "page up",
        Qt.Key.Key_PageDown: "page down",
        Qt.Key.Key_QuoteLeft: "`",
    }

    def __init__(self, base_dir=None):
        super().__init__()
        self._base_dir = base_dir
        self._mic_testing = False
        self._hotkey = preferences.DEFAULT_SETTINGS["hotkey"]
        self._capture_hotkey = False
        # Настроек становится больше, поэтому содержимое прокручивается:
        # иначе нижние строки упираются в кнопки на маленьком окне HUD.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            " QScrollBar:vertical { background: rgba(8, 20, 34, 120); width: 8px; margin: 0; }"
            " QScrollBar::handle:vertical { background: rgba(77, 184, 255, 110); border-radius: 4px; }"
            " QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        root = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        root.setContentsMargins(16, 12, 12, 12)
        root.setSpacing(6)

        root.addWidget(create_title("НАСТРОЙКИ ПИЛОТА", 13))

        hint = QLabel(
            "Браузер используется для сайтов, поиска и музыки. Микрофон — "
            "для голосового канала: выбирайте гарнитуру, а не веб-камеру. "
            "Клавиша рации применяется сразу после сохранения. "
            "Авто-стоп завершает запись после паузы, даже если клавиша ещё нажата. "
            "Активация голосом слушает позывной «БТ» в фоне."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7.5pt;"
        )
        root.addWidget(hint)

        self.browser_combo = self._add_field(root, "БРАУЗЕР")
        self.browser_info = QLabel("")
        self.browser_info.setWordWrap(True)
        self.browser_info.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7pt; padding-left: 150px;"
        )
        root.addWidget(self.browser_info)

        self.microphone_combo = self._add_mic_field(root)
        self.mic_info = QLabel("")
        self.mic_info.setWordWrap(True)
        self.mic_info.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7pt; padding-left: 150px;"
        )
        root.addWidget(self.mic_info)

        self.music_combo = self._add_field(root, "МУЗЫКАЛЬНЫЙ СЕРВИС")
        self.search_combo = self._add_field(root, "ПОИСКОВАЯ СИСТЕМА")
        self.hotkey_button = self._add_hotkey_field(root)
        self.vad_combo = self._add_field(root, "АВТО-СТОП")
        self.wake_combo = self._add_field(root, "АКТИВАЦИЯ ГОЛОСОМ")
        self.wake_sensitivity_combo = self._add_field(root, "ЧУВСТВИТЕЛЬНОСТЬ")
        self.reply_combo = self._add_field(root, "ПАУЗА ОТВЕТА")
        self.festive_combo = self._add_field(root, "НОВОГОДНЯЯ ТЕМА")
        root.addStretch(1)

        self.status = create_status_label(
            "НАСТРОЙКИ ПИЛОТА ГОТОВЫ К ИЗМЕНЕНИЮ.", MUTED_GREY, 28
        )
        root.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.save_button = create_button("СОХРАНИТЬ НАСТРОЙКИ", 36)
        self.save_button.clicked.connect(self.save)
        self.check_button = create_button("ПРОВЕРИТЬ ВКЛАДКУ", 36)
        self.check_button.clicked.connect(self.check_browser)
        self.back_button = create_back_button()
        self.back_button.clicked.connect(self.back_requested)
        buttons.addWidget(self.save_button, 2)
        buttons.addWidget(self.check_button, 2)
        buttons.addWidget(self.back_button, 1)
        root.addLayout(buttons)

        io_row = QHBoxLayout()
        io_row.setSpacing(8)
        self.export_button = create_button("ЭКСПОРТ НАСТРОЕК", 30)
        self.import_button = create_button("ИМПОРТ НАСТРОЕК", 30)
        self.export_button.clicked.connect(self.export_settings)
        self.import_button.clicked.connect(self.import_settings)
        io_row.addWidget(self.export_button, 1)
        io_row.addWidget(self.import_button, 1)
        root.addLayout(io_row)
        self.mic_test_done.connect(self._on_mic_test_done)

        self.reload()

    @staticmethod
    def _field_label(caption):
        label = QLabel(caption)
        label.setFixedWidth(142)
        label.setStyleSheet(
            f"color: {NEON_BLUE}; background: transparent;"
            " font-family: Consolas; font-size: 8pt; font-weight: bold;"
        )
        return label

    @staticmethod
    def _make_combo():
        combo = QComboBox()
        combo.setFixedHeight(30)
        combo.setCursor(Qt.PointingHandCursor)
        # Длинные названия устройств не должны распирать экран: комбо сжимается,
        # а полный текст виден в выпадающем списке.
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(12)
        combo.setMinimumWidth(140)
        return combo

    def _add_field(self, root, caption):
        """Добавляет строку «подпись + выпадающий список»."""
        row = QHBoxLayout()
        row.setSpacing(8)
        combo = self._make_combo()
        row.addWidget(self._field_label(caption))
        row.addWidget(combo, 1)
        root.addLayout(row)
        return combo

    def _add_mic_field(self, root):
        """Строка выбора микрофона с кнопкой быстрой проверки."""
        row = QHBoxLayout()
        row.setSpacing(8)
        combo = self._make_combo()
        self.mic_test_button = create_button("ТЕСТ", 30)
        self.mic_test_button.setFixedWidth(74)
        self.mic_test_button.clicked.connect(self.test_microphone)
        row.addWidget(self._field_label("МИКРОФОН"))
        row.addWidget(combo, 1)
        row.addWidget(self.mic_test_button)
        root.addLayout(row)
        return combo

    def _add_hotkey_field(self, root):
        """Строка выбора клавиши рации: кнопка перехватывает нажатие."""
        row = QHBoxLayout()
        row.setSpacing(8)
        button = create_button(
            preferences.hotkey_label(preferences.DEFAULT_SETTINGS["hotkey"]), 30
        )
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(self.capture_hotkey)
        row.addWidget(self._field_label("КЛАВИША РАЦИИ"))
        row.addWidget(button, 1)
        root.addLayout(row)
        return button

    def _refresh_hotkey_button(self):
        self.hotkey_button.setText(preferences.hotkey_label(self._hotkey))

    def capture_hotkey(self):
        """Переходит в режим захвата следующего нажатия клавиши."""
        if self._capture_hotkey:
            self._cancel_hotkey_capture()
            return
        self._capture_hotkey = True
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()
        self.grabKeyboard()
        self.hotkey_button.setText("НАЖМИТЕ КЛАВИШУ...")
        self._set_status(
            "НАЖМИТЕ НОВУЮ КЛАВИШУ РАЦИИ. ESC — ОТМЕНА.", WARN_AMBER
        )

    def _release_hotkey_capture(self):
        self._capture_hotkey = False
        self.releaseKeyboard()
        self._refresh_hotkey_button()

    def _cancel_hotkey_capture(self):
        self._release_hotkey_capture()
        self._set_status("СМЕНА КЛАВИШИ ОТМЕНЕНА.", MUTED_GREY)

    def keyPressEvent(self, event):
        if not self._capture_hotkey:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape:
            self._cancel_hotkey_capture()
            event.accept()
            return
        name = self.HOTKEY_QT_KEYS.get(event.key())
        self._release_hotkey_capture()
        if not name:
            self._set_status(
                "КЛАВИША НЕ ПОДХОДИТ: ВЫБЕРИТЕ F1–F12, INSERT, HOME, END "
                "ИЛИ ДРУГУЮ СЛУЖЕБНУЮ.",
                ALERT_RED,
            )
            event.accept()
            return
        self._hotkey = name
        self._refresh_hotkey_button()
        self._set_status(
            f"НОВАЯ КЛАВИША: {preferences.hotkey_label(name)}. "
            "НАЖМИТЕ «СОХРАНИТЬ НАСТРОЙКИ».",
            NEON_GREEN,
        )
        event.accept()

    @staticmethod
    def _fill_combo(combo, items, current):
        combo.blockSignals(True)
        combo.clear()
        for key, label in items:
            combo.addItem(label, key)
        index = combo.findData(current)
        if index < 0 and current:
            combo.addItem(f"{current} (не найден)", current)
            index = combo.count() - 1
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(False)

    def reload(self):
        """Перечитывает настройки и список установленных браузеров."""
        try:
            settings = preferences.load_settings(self._base_dir)
        except Exception:
            settings = dict(preferences.DEFAULT_SETTINGS)
        current_browser = settings.get(
            "browser", preferences.DEFAULT_SETTINGS["browser"]
        )
        try:
            browsers = preferences.browser_choices(current_browser)
        except Exception:
            browsers = [("default", preferences.BROWSER_LABELS["default"])]
        self._fill_combo(self.browser_combo, browsers, current_browser)
        self._fill_combo(
            self.music_combo,
            list(preferences.MUSIC_SERVICE_LABELS.items()),
            settings.get("music_service", "youtube_music"),
        )
        self._fill_combo(
            self.search_combo,
            list(preferences.SEARCH_ENGINE_LABELS.items()),
            settings.get("search_engine", "google"),
        )
        self._hotkey = preferences.normalize_hotkey(settings.get("hotkey"))
        self._refresh_hotkey_button()
        self._capture_hotkey = False
        self._fill_combo(
            self.vad_combo,
            list(preferences.VAD_SILENCE_LABELS.items()),
            settings.get("vad_silence", "1.5"),
        )
        self._fill_combo(
            self.wake_combo,
            list(preferences.WAKE_OPTIONS.items()),
            settings.get("wake_word", "off"),
        )
        self._fill_combo(
            self.wake_sensitivity_combo,
            list(preferences.WAKE_SENSITIVITY_OPTIONS.items()),
            settings.get("wake_sensitivity", "normal"),
        )
        self._fill_combo(
            self.reply_combo,
            list(preferences.REPLY_DELAY_OPTIONS.items()),
            settings.get("reply_delay", "auto"),
        )
        self._fill_combo(
            self.festive_combo,
            list(preferences.FESTIVE_OPTIONS.items()),
            settings.get("festive_theme", "auto"),
        )
        current_microphone = settings.get("microphone", "auto")
        try:
            microphones = audio_devices.input_choices()
        except Exception:
            microphones = [
                ("auto", "Автоматически (гарнитура / система)"),
            ]
        self._fill_combo(self.microphone_combo, microphones, current_microphone)
        try:
            _, active_mic = audio_devices.resolve_input_device(current_microphone)
        except Exception:
            active_mic = "не удалось определить"
        self.mic_info.setText(
            f"СЕЙЧАС: {active_mic}. Если БТ не слышит — выберите гарнитуру и нажмите ТЕСТ."
        )
        try:
            found = len(preferences.detect_browsers())
        except Exception:
            found = 0
        self.browser_info.setText(
            f"ОБНАРУЖЕНО БРАУЗЕРОВ: {found}. "
            "Проверка откроет тестовую вкладку."
        )
        self._set_status("НАСТРОЙКИ ПИЛОТА ЗАГРУЖЕНЫ.", MUTED_GREY)

    def _set_status(self, text, color):
        self.status.setText(text)
        apply_status_style(self.status, color)

    def save(self):
        """Сохраняет выбор в data/settings.json."""
        settings = {
            "browser": self.browser_combo.currentData() or "default",
            "music_service": self.music_combo.currentData() or "youtube_music",
            "search_engine": self.search_combo.currentData() or "google",
            "microphone": self.microphone_combo.currentData() or "auto",
            "hotkey": self._hotkey,
            "vad_silence": self.vad_combo.currentData() or "1.5",
            "wake_word": self.wake_combo.currentData() or "off",
            "wake_sensitivity": self.wake_sensitivity_combo.currentData() or "normal",
            "reply_delay": self.reply_combo.currentData() or "auto",
            "festive_theme": self.festive_combo.currentData() or "auto",
        }
        try:
            preferences.save_settings(settings, self._base_dir)
        except OSError as error:
            self._set_status(f"НЕ УДАЛОСЬ СОХРАНИТЬ: {error}", ALERT_RED)
            return
        mic_label = preferences.microphone_label(settings["microphone"])
        if len(mic_label) > 42:
            mic_label = mic_label[:39] + "…"
        message = (
            f"СОХРАНЕНО: {preferences.browser_label(settings['browser'])} / "
            f"{preferences.music_service_label(settings['music_service'])} / "
            f"{preferences.search_engine_label(settings['search_engine'])} / "
            f"МИКРОФОН: {mic_label} / "
            f"РАЦИЯ: {preferences.hotkey_label(settings['hotkey'])} / "
            f"АВТО-СТОП: {preferences.vad_silence_label(settings['vad_silence'])} / "
            f"ГОЛОС: {preferences.wake_label(settings['wake_word'])} / "
            f"СЛЫШИМОСТЬ: {preferences.wake_sensitivity_label(settings['wake_sensitivity'])} / "
            f"ПАУЗА: {preferences.reply_delay_label(settings['reply_delay'])} / "
            f"ТЕМА: {preferences.festive_label(settings['festive_theme'])}"
        )
        self._set_status(message, NEON_GREEN)
        self.saved.emit(message)

    def export_settings(self):
        """Сохраняет настройки в выбранный JSON-файл."""
        default_name = str(
            Path(self._base_dir or ".") / "bt7274_settings.json"
        )
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Экспорт настроек BT-7274",
            default_name,
            "JSON (*.json)",
        )
        if not path:
            return
        try:
            settings = preferences.load_settings(self._base_dir)
            Path(path).write_text(
                json.dumps(settings, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as error:
            self._set_status(f"НЕ УДАЛОСЬ ЭКСПОРТИРОВАТЬ: {error}", ALERT_RED)
            return
        self._set_status("НАСТРОЙКИ ЭКСПОРТИРОВАНЫ В ФАЙЛ.", NEON_GREEN)

    def import_settings(self):
        """Читает настройки из JSON и сразу применяет их."""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Импорт настроек BT-7274",
            "",
            "JSON (*.json)",
        )
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("ожидался JSON-объект с настройками")
            merged = preferences.load_settings(self._base_dir)
            for key, value in data.items():
                if key in merged and isinstance(value, (str, int, float, bool)):
                    merged[key] = value
            preferences.save_settings(merged, self._base_dir)
        except (OSError, ValueError) as error:
            self._set_status(f"НЕ УДАЛОСЬ ИМПОРТИРОВАТЬ: {error}", ALERT_RED)
            return
        self.reload()
        self._set_status("НАСТРОЙКИ ИМПОРТИРОВАНЫ И ПРИМЕНЕНЫ.", NEON_GREEN)

    def test_microphone(self):
        """Записывает две секунды и показывает, слышит ли выбранный микрофон."""
        if self._mic_testing:
            return
        self._mic_testing = True
        self.mic_test_button.setEnabled(False)
        setting = self.microphone_combo.currentData() or "auto"
        self._set_status("ТЕСТ МИКРОФОНА: ГОВОРИТЕ 2 СЕКУНДЫ...", WARN_AMBER)
        threading.Thread(
            target=self._mic_test_worker,
            args=(setting,),
            name="bt-mic-test",
            daemon=True,
        ).start()

    def _mic_test_worker(self, setting):
        try:
            import numpy as np
            import sounddevice as sd

            device_index, label = audio_devices.resolve_input_device(setting)
            try:
                info = (
                    sd.query_devices(device_index, kind="input")
                    if device_index is not None
                    else sd.query_devices(kind="input")
                )
            except Exception:
                info = sd.query_devices(kind="input")
            try:
                native_rate = int(round(float(info.get("default_samplerate") or 44100)))
            except (TypeError, ValueError):
                native_rate = 44100
            channels = 1
            rate = native_rate
            for candidate in (native_rate, 48000, 44100, 16000):
                try:
                    sd.check_input_settings(
                        device=device_index,
                        samplerate=candidate,
                        channels=1,
                        dtype="float32",
                    )
                    rate = candidate
                    break
                except Exception:
                    continue
            frames = max(1, int(rate * 2.0))
            try:
                sd.stop()
                recording = sd.rec(
                    frames,
                    samplerate=rate,
                    channels=channels,
                    dtype="float32",
                    device=device_index,
                )
                sd.wait()
                data = np.asarray(recording, dtype=np.float32)
                if data.ndim == 2:
                    data = data.mean(axis=1)
                data = data.reshape(-1)
                rms = float(np.sqrt(np.mean(np.square(data)))) if data.size else 0.0
            finally:
                try:
                    sd.stop()
                except Exception:
                    pass
            if rms >= 0.008:
                message = f"МИКРОФОН РАБОТАЕТ: {label}. Уровень {rms:.3f}."
                self.mic_test_done.emit(True, message)
            elif rms >= 0.0015:
                message = (
                    f"МИКРОФОН СЛЫШИТ ТИХО: {label}. Уровень {rms:.3f}. "
                    "Говорите ближе или выберите другое устройство."
                )
                self.mic_test_done.emit(True, message)
            else:
                message = (
                    f"МИКРОФОН МОЛЧИТ: {label}. Уровень {rms:.3f}. "
                    "Выберите гарнитуру, а не веб-камеру/кабель."
                )
                self.mic_test_done.emit(False, message)
        except Exception as error:
            self.mic_test_done.emit(False, f"ТЕСТ МИКРОФОНА НЕ УДАЛСЯ: {error}")

    def _on_mic_test_done(self, ok, message):
        self._mic_testing = False
        self.mic_test_button.setEnabled(True)
        self._set_status(message, NEON_GREEN if ok else ALERT_RED)

    def check_browser(self):
        """Открывает тестовую вкладку в выбранном браузере."""
        key = self.browser_combo.currentData() or "default"
        ok, warning = preferences.launch_url(
            "https://www.google.com", key, self._base_dir
        )
        label = preferences.browser_label(key)
        if ok:
            text = f"ТЕСТОВАЯ ВКЛАДКА ОТКРЫТА: {label}."
            if warning:
                text = warning
            self._set_status(text, WARN_AMBER if warning else NEON_GREEN)
        else:
            self._set_status(warning or "БРАУЗЕР НЕ ОТВЕТИЛ.", ALERT_RED)


class SystemsScreen(QWidget):
    """Состояние систем: проверки подсистем и сбор отчёта о проблеме."""

    back_requested = Signal()
    checks_ready = Signal(object)
    report_ready = Signal(str)
    report_failed = Signal(str)
    asr_progress = Signal(int, int)
    asr_done = Signal(str)
    asr_failed = Signal(str)

    def __init__(self, base_dir=None):
        super().__init__()
        self._base_dir = base_dir
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 12, 18, 12)
        root.setSpacing(6)

        root.addWidget(create_title("СОСТОЯНИЕ СИСТЕМ", 13))

        hint = QLabel(
            "Проверки выполняются локально: микрофон, модель распознавания, Ollama, "
            "локальный голос, OBS, сеть и настройки. Отчёт о проблеме содержит логи "
            "и конфигурацию, но не текст разговоров."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"color: {MUTED_GREY}; background: transparent;"
            " font-family: Consolas; font-size: 7.5pt;"
        )
        root.addWidget(hint)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.grid = QGridLayout(self.container)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(4)
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

        self.status = create_status_label("ГОТОВ К ПРОВЕРКЕ.", MUTED_GREY, 28)
        root.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.refresh_button = create_button("ПРОВЕРИТЬ ВСЁ", 36)
        self.refresh_button.clicked.connect(self.reload)
        self.report_button = create_button("СОБРАТЬ ОТЧЁТ", 36)
        self.report_button.clicked.connect(self.build_report)
        self.folder_button = create_button("ПАПКА ОТЧЁТОВ", 36)
        self.folder_button.clicked.connect(self.open_reports)
        self.asr_button = create_button("СКАЧАТЬ ASR", 36)
        self.asr_button.clicked.connect(self.download_asr)
        self.back_button = create_back_button()
        self.back_button.clicked.connect(self.back_requested)
        buttons.addWidget(self.refresh_button, 2)
        buttons.addWidget(self.report_button, 2)
        buttons.addWidget(self.folder_button, 2)
        buttons.addWidget(self.asr_button, 2)
        buttons.addWidget(self.back_button, 1)
        root.addLayout(buttons)

        self.checks_ready.connect(self._apply_checks)
        self.report_ready.connect(self._on_report_ready)
        self.report_failed.connect(self._on_report_failed)
        self.asr_progress.connect(self._on_asr_progress)
        self.asr_done.connect(self._on_asr_done)
        self.asr_failed.connect(self._on_asr_failed)

    def _set_status(self, text, color):
        self.status.setText(text)
        apply_status_style(self.status, color)

    def reload(self):
        """Запускает проверки в фоне, чтобы окно не подвисало."""
        self._set_status("ПРОВЕРЯЮ СИСТЕМЫ...", WARN_AMBER)
        self.refresh_button.setEnabled(False)
        self.report_button.setEnabled(False)
        threading.Thread(target=self._run_checks, daemon=True).start()

    def _run_checks(self):
        try:
            report = diagnostics.run_all(self._base_dir)
        except Exception as error:  # noqa: BLE001 - диагностика не должна ронять UI
            report = diagnostics.Report(
                checks=[
                    diagnostics.Check(
                        "fatal", "Проверки", False, str(error), "Смотрите logs\\bt7274.log."
                    )
                ]
            )
        self.checks_ready.emit(report)

    def _apply_checks(self, report):
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for row, check in enumerate(report.checks):
            color = NEON_GREEN if check.ok else ALERT_RED
            title = QLabel(check.title)
            title.setStyleSheet(
                f"color: {NEON_BLUE}; background: transparent;"
                " font-family: Consolas; font-size: 8.5pt; font-weight: bold;"
            )
            mark = QLabel("НОРМА" if check.ok else "СБОЙ")
            mark.setStyleSheet(
                f"color: {color}; background: transparent;"
                " font-family: Consolas; font-size: 8pt; font-weight: bold;"
            )
            detail = QLabel(check.detail)
            detail.setWordWrap(True)
            detail.setStyleSheet(
                f"color: {color if not check.ok else '#eafcff'}; background: transparent;"
                " font-family: Consolas; font-size: 7.5pt;"
            )
            base = row * 3
            self.grid.addWidget(title, base, 0)
            self.grid.addWidget(mark, base, 1)
            self.grid.addWidget(detail, base + 1, 0, 1, 2)
            if check.hint:
                hint = QLabel(check.hint)
                hint.setWordWrap(True)
                hint.setStyleSheet(
                    f"color: {WARN_AMBER}; background: transparent;"
                    " font-family: Consolas; font-size: 7.5pt;"
                )
                self.grid.addWidget(hint, base + 2, 0, 1, 2)
        self.refresh_button.setEnabled(True)
        self.report_button.setEnabled(True)
        asr_check = next(
            (check for check in report.checks if check.key == "asr"), None
        )
        if asr_check is not None and asr_check.ok and "sherpa" in asr_check.detail:
            self.asr_button.setText("ASR УСТАНОВЛЕН")
            self.asr_button.setEnabled(False)
        else:
            self.asr_button.setText("СКАЧАТЬ ASR")
            self.asr_button.setEnabled(True)
        failed = len(report.failed)
        if failed:
            self._set_status(f"ПРОВЕРКА ЗАВЕРШЕНА: СБОЕВ {failed} ИЗ {len(report.checks)}.", ALERT_RED)
        else:
            self._set_status("ВСЕ СИСТЕМЫ В НОРМЕ, ПИЛОТ.", NEON_GREEN)

    def build_report(self):
        """Собирает zip с логами в фоне."""
        self._set_status("СОБИРАЮ ОТЧЁТ...", WARN_AMBER)
        self.report_button.setEnabled(False)
        threading.Thread(target=self._run_report, daemon=True).start()

    def _run_report(self):
        try:
            target = diagnostics.build_report(self._base_dir)
        except Exception as error:  # noqa: BLE001
            self.report_failed.emit(str(error))
            return
        self.report_ready.emit(str(target))

    def _on_report_ready(self, path):
        self.report_button.setEnabled(True)
        self._set_status(f"ОТЧЁТ СОБРАН: {Path(path).name}", NEON_GREEN)

    def _on_report_failed(self, message):
        self.report_button.setEnabled(True)
        self._set_status(f"НЕ УДАЛОСЬ СОБРАТЬ ОТЧЁТ: {message}", ALERT_RED)

    def open_reports(self):
        reports = Path(self._base_dir or ".") / "reports"
        try:
            reports.mkdir(parents=True, exist_ok=True)
            open_with_default_app(str(reports))
        except OSError as error:
            self._set_status(f"НЕ УДАЛОСЬ ОТКРЫТЬ ПАПКУ: {error}", ALERT_RED)

    def _asr_target_dir(self) -> Path:
        return Path(self._base_dir or ".") / "models" / "asr"

    def download_asr(self):
        """Скачивает русскую модель GigaAM в models\\asr в фоне."""
        self.asr_button.setEnabled(False)
        self._set_status("ПОДГОТОВКА ЗАГРУЗКИ МОДЕЛИ ASR...", WARN_AMBER)
        threading.Thread(target=self._run_asr_download, daemon=True).start()

    def _run_asr_download(self):
        try:
            path = asr_download.download_and_install(
                self._asr_target_dir(),
                progress=lambda downloaded, total: self.asr_progress.emit(
                    downloaded, total
                ),
            )
        except Exception as error:  # noqa: BLE001 - показываем причину пользователю
            self.asr_failed.emit(str(error))
            return
        self.asr_done.emit(str(path))

    def _on_asr_progress(self, downloaded, total):
        if total > 0:
            percent = int(downloaded * 100 / total)
            text = (
                f"СКАЧИВАЮ МОДЕЛЬ ASR: {percent}% "
                f"({downloaded / 1024 / 1024:.0f} из {total / 1024 / 1024:.0f} МБ)"
            )
        else:
            text = f"СКАЧИВАЮ МОДЕЛЬ ASR: {downloaded / 1024 / 1024:.0f} МБ"
        self._set_status(text, WARN_AMBER)

    def _on_asr_done(self, path):
        self.asr_button.setEnabled(True)
        self._set_status(f"МОДЕЛЬ ASR УСТАНОВЛЕНА: {Path(path).name}", NEON_GREEN)
        self.reload()

    def _on_asr_failed(self, message):
        self.asr_button.setEnabled(True)
        self._set_status(f"НЕ УДАЛОСЬ СКАЧАТЬ МОДЕЛЬ: {message}", ALERT_RED)


class HistoryScreen(QWidget):
    """Журнал синхронизации: только чтение, неоновый текст из chat_history.txt."""

    back_requested = Signal()

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)

        root.addWidget(create_title("ЖУРНАЛ СИНХРОНИЗАЦИИ", 13))

        self.text = QTextEdit()
        self.text.setReadOnly(True)
        root.addWidget(self.text, 1)

        self.counter = create_status_label("", MUTED_GREY, 28)
        root.addWidget(self.counter)

        back = create_back_button()
        back.clicked.connect(self.back_requested)
        root.addWidget(back)

    def reload(self):
        """Перечитывает chat_history.txt и выводит записи в формате [ВРЕМЯ] Говорящий: текст."""
        entries = read_chat_entries()
        lines = []
        for time_text, speaker, text in entries:
            lines.append(f"[{time_text}] {speaker}: {text}")
        if lines:
            self.text.setPlainText("\n".join(lines))
        else:
            self.text.setPlainText("[ЖУРНАЛ ПУСТ. ОЖИДАНИЕ ПЕРВОЙ СИНХРОНИЗАЦИИ.]")
        apply_status_style(self.counter, NEON_BLUE)
        self.counter.setText(f"ЗАПИСЕЙ В ЖУРНАЛЕ: {len(entries)}")


class ImageViewer(QDialog):
    """Окно просмотра скриншота во весь размер, с подгонкой под экран."""

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.setWindowTitle(os.path.basename(path))
        self.setStyleSheet(f"QDialog {{ background: #05080d; border: 2px solid {NEON_BLUE}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        pixmap = QPixmap(path)
        screen = self.screen().availableGeometry()
        max_width = int(screen.width() * 0.85)
        max_height = int(screen.height() * 0.85)
        if pixmap.isNull():
            label.setText("[НЕ УДАЛОСЬ ОТКРЫТЬ ИЗОБРАЖЕНИЕ]")
            label.setStyleSheet(f"color: {ALERT_RED}; font-size: 12pt;")
        else:
            label.setPixmap(pixmap.scaled(max_width, max_height, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(label)
        self.resize(min(pixmap.width(), max_width) + 20, min(pixmap.height(), max_height) + 20)


class GalleryScreen(QWidget):
    """Галерея скриншотов: сетка превью, клик открывает изображение во весь размер."""

    back_requested = Signal()

    def __init__(self):
        super().__init__()
        self.viewers = []
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)

        root.addWidget(create_title("АРХИВ ВИЗУАЛЬНЫХ ДАННЫХ", 13))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(8)
        self.grid.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.grid_host)
        root.addWidget(self.scroll, 1)

        self.counter = create_status_label("", MUTED_GREY, 28)
        root.addWidget(self.counter)

        back = create_back_button()
        back.clicked.connect(self.back_requested)
        root.addWidget(back)

    def reload(self):
        """Пересобирает сетку превью из shots/ и старых PNG в корне проекта."""
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        paths = list_screenshots()
        for index, path in enumerate(paths):
            card = PreviewCard(path, os.path.basename(path))
            card.clicked.connect(self.open_viewer)
            self.grid.addWidget(card, index // 2, index % 2)

        apply_status_style(self.counter, NEON_BLUE)
        self.counter.setText(f"СНИМКОВ ЭКРАНА НА ДИСКЕ: {len(paths)}")

    def open_viewer(self, path):
        """Открывает скриншот во весь размер в отдельном окне лаунчера."""
        viewer = ImageViewer(path, self)
        self.viewers.append(viewer)
        viewer.exec()


class VideoScreen(QWidget):
    """Список видео из clips/ и старых файлов в корне. Клик запускает видео."""

    back_requested = Signal()
    video_requested = Signal(str)

    def __init__(self):
        super().__init__()
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)

        root.addWidget(create_title("АРХИВ ВИДЕОПОТОКА", 13))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setSpacing(6)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.list_host)
        root.addWidget(self.scroll, 1)

        self.counter = create_status_label("", MUTED_GREY, 28)
        root.addWidget(self.counter)

        back = create_back_button()
        back.clicked.connect(self.back_requested)
        root.addWidget(back)

    def reload(self):
        """Пересобирает список видео с датами создания файлов."""
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        paths = list_videos()
        for path in paths:
            row = VideoRow(path, os.path.basename(path), format_mtime(path))
            row.clicked.connect(self.video_requested)
            self.list_layout.addWidget(row)

        apply_status_style(self.counter, NEON_BLUE)
        self.counter.setText(f"ВИДЕОКЛИПОВ НА ДИСКЕ: {len(paths)}")
