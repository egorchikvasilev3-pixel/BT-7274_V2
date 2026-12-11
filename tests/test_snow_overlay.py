"""Тесты новогоднего снега: окно-фон, клики сквозь, плотность и анимация."""

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import snow_overlay  # noqa: E402

app = QApplication.instance() or QApplication([])


def flags_of(widget) -> int:
    return int(widget.windowFlags())


class SnowWindowTest(unittest.TestCase):
    def test_is_background_layer(self):
        """Снег — фон: снизу z-порядка и точно не поверх окон."""
        overlay = snow_overlay.SnowOverlay()
        flags = flags_of(overlay)
        self.assertTrue(flags & int(Qt.WindowType.WindowStaysOnBottomHint))
        self.assertFalse(
            flags & int(Qt.WindowType.WindowStaysOnTopHint),
            "снег не должен висеть поверх вкладок и окон",
        )
        self.assertTrue(flags & int(Qt.WindowType.WindowTransparentForInput))
        self.assertTrue(flags & int(Qt.WindowType.WindowDoesNotAcceptFocus))
        self.assertTrue(
            overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        )

    def test_flakes_appear_and_move(self):
        overlay = snow_overlay.SnowOverlay()
        overlay.setGeometry(0, 0, 800, 600)
        overlay._flakes = [snow_overlay.Snowflake(800, 600) for _ in range(80)]
        before = [(f.x, f.y) for f in overlay._flakes[:5]]
        for _ in range(30):
            overlay._tick()
        after = [(f.x, f.y) for f in overlay._flakes[:5]]
        self.assertNotEqual(before, after, "снежинки должны падать")
        for flake in overlay._flakes:
            self.assertGreater(flake.y, -200)
            self.assertLess(flake.y, 620)

    def test_flake_leaves_screen_and_respawns_on_top(self):
        overlay = snow_overlay.SnowOverlay()
        overlay.setGeometry(0, 0, 400, 300)
        overlay._flakes = [snow_overlay.Snowflake(400, 300)]
        flake = overlay._flakes[0]
        flake.y = 400.0
        overlay._tick()
        self.assertLess(flake.y, 10.0, "снежинка должна вернуться сверху")

    def test_start_stop_timer(self):
        overlay = snow_overlay.SnowOverlay()
        overlay.start()
        try:
            self.assertTrue(overlay.active)
            self.assertTrue(overlay._timer.isActive())
            self.assertGreaterEqual(len(overlay._flakes), 60)
        finally:
            overlay.stop()
        self.assertFalse(overlay.active)
        self.assertFalse(overlay._timer.isActive())


if __name__ == "__main__":
    unittest.main()