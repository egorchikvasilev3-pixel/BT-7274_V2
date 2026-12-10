"""Тесты новогодней темы: окно дат, поздравления, настройка."""

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import festive  # noqa: E402
import preferences  # noqa: E402


class FestiveWindowTest(unittest.TestCase):
    def test_inside_window(self):
        self.assertTrue(festive.active("auto", date(2026, 12, 20)))
        self.assertTrue(festive.active("auto", date(2026, 12, 31)))
        self.assertTrue(festive.active("auto", date(2027, 1, 1)))
        self.assertTrue(festive.active("auto", date(2027, 1, 14)))

    def test_outside_window(self):
        self.assertFalse(festive.active("auto", date(2026, 12, 19)))
        self.assertFalse(festive.active("auto", date(2027, 1, 15)))
        self.assertFalse(festive.active("auto", date(2026, 7, 1)))

    def test_manual_override(self):
        self.assertTrue(festive.active("on", date(2026, 7, 1)))
        self.assertFalse(festive.active("off", date(2026, 12, 31)))
        # Неизвестное значение ведёт себя как «авто».
        self.assertTrue(festive.active("чепуха", date(2026, 12, 25)))


class GreetingTest(unittest.TestCase):
    def test_new_year_night(self):
        self.assertIn("С Новым годом", festive.greeting(date(2027, 1, 1)))
        self.assertIn("С Новым годом", festive.greeting(date(2026, 12, 31)))

    def test_christmas(self):
        self.assertIn("Рождеством", festive.greeting(date(2027, 1, 7)))

    def test_before_holiday(self):
        self.assertIn("наступающим", festive.greeting(date(2026, 12, 24)))


class FestiveSettingsTest(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(preferences.normalize_festive("ON"), "on")
        self.assertEqual(preferences.normalize_festive("выкл"), "auto")
        self.assertEqual(preferences.festive_label("off"), "Выключена")
        self.assertEqual(preferences.DEFAULT_SETTINGS["festive_theme"], "auto")

    def test_wake_sensitivity_default(self):
        self.assertEqual(preferences.DEFAULT_SETTINGS["wake_sensitivity"], "normal")
        self.assertEqual(preferences.normalize_wake_sensitivity(""), "normal")


if __name__ == "__main__":
    unittest.main()