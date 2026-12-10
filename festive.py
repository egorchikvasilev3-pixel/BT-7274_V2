"""
festive.py — новогодняя тема БТ-7274: даты, палитра и праздничные реплики.

Тема включается автоматически с 20 декабря по 14 января, но её можно
принудительно включить или выключить настройкой «НОВОГОДНЯЯ ТЕМА»
(`festive_theme`: auto / on / off).

Модуль не зависит от PySide6: его используют и лаунчер (оформление), и агент
(поздравление голосом), и тесты.
"""

from __future__ import annotations

from datetime import date

# Окно праздника: с 20 декабря по 14 января включительно.
FESTIVE_START = (12, 20)
FESTIVE_END = (1, 14)

FESTIVE_OPTIONS = ("auto", "on", "off")

# Палитра: тёплое золото на фоне прежнего неона.
GOLD = "#ffcf6b"
GOLD_DIM = "#c9a24a"
SNOW = "#eaf6ff"
DARK_ON_GOLD = "#1a1206"

# Что БТ говорит при запуске в праздничные дни.
GREETINGS = {
    "new_year": "С Новым годом, пилот. Все системы в норме, шампанское — по желанию.",
    "eve": "С наступающим, пилот. Системы готовы к празднику.",
    "epiphany": "С Рождеством, пилот. Системы в норме.",
}

# Короткие праздничные вставки: используются как «настроение» в ответах.
QUIPS = (
    "Ёлка на месте, гирлянды мигают, нейролинк празднует.",
    "Снег за окном, титан в строю.",
    "Новогоднее дежурство — самое спокойное, пилот.",
)

BADGE_TEXT = "С НОВЫМ ГОДОМ"
SUBTITLE_FESTIVE = "HUD MENU  •  ПРАЗДНИЧНЫЙ РЕЖИМ  •  ЛОКАЛЬНЫЙ НЕЙРОЛИНК"


def _in_window(today: date) -> bool:
    """Попадает ли дата в новогоднее окно (переход через год)."""
    month_day = (today.month, today.day)
    if FESTIVE_START <= FESTIVE_END:
        return FESTIVE_START <= month_day <= FESTIVE_END
    # Окно переходит через 31 декабря.
    return month_day >= FESTIVE_START or month_day <= FESTIVE_END


def active(value: str | None = None, today: date | None = None) -> bool:
    """Включена ли новогодняя тема с учётом настройки и даты."""
    text = " ".join(str(value or "auto").split()).strip().lower()
    if text == "on":
        return True
    if text == "off":
        return False
    return _in_window(today or date.today())


def greeting(today: date | None = None) -> str:
    """Поздравление под текущую дату."""
    day = today or date.today()
    month_day = (day.month, day.day)
    if month_day >= (12, 31) or month_day <= (1, 2):
        return GREETINGS["new_year"]
    if (1, 3) <= month_day <= FESTIVE_END:
        return GREETINGS["epiphany"]
    return GREETINGS["eve"]