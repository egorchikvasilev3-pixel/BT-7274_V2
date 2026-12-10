"""Тесты управления контекстом Ollama: num_ctx и бюджет истории."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main  # noqa: E402


class BrainContextTest(unittest.TestCase):
    def test_num_ctx_is_explicit_and_reasonable(self):
        self.assertGreaterEqual(main.OLLAMA_NUM_CTX, 2048)
        self.assertLessEqual(main.OLLAMA_NUM_CTX, 32768)
        self.assertGreaterEqual(main.OLLAMA_HISTORY_CHAR_BUDGET, 1200)

    def test_history_budget_keeps_newest_turns(self):
        brain = main.OllamaBrain()
        brain.reset_conversation()
        for index in range(6):
            brain.remember_turn(f"вопрос {index} " + "х" * 200, f"ответ {index}")
        selected = brain._history_within_budget(600)
        self.assertLess(len(selected), 12, "история не была урезана")
        self.assertEqual(selected[-1]["content"], "ответ 5")
        self.assertLessEqual(
            sum(len(item["content"]) for item in selected), 600
        )

    def test_zero_budget_returns_empty(self):
        brain = main.OllamaBrain()
        brain.remember_turn("вопрос", "ответ")
        self.assertEqual(brain._history_within_budget(0), [])


if __name__ == "__main__":
    unittest.main()
