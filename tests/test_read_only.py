from __future__ import annotations

import unittest
from pathlib import Path

from taobao_scraper.browser import ReadOnlyPlaywrightCLI


class ReadOnlySafetyTests(unittest.TestCase):
    def test_only_list_and_run_code_are_allowed(self) -> None:
        self.assertEqual(ReadOnlyPlaywrightCLI.ALLOWED_COMMANDS, {"list", "run-code"})

    def test_probe_contains_no_browser_actions(self) -> None:
        source = (Path(__file__).parents[1] / "playwright" / "passive_probe.js").read_text(
            encoding="utf-8"
        )
        forbidden = [
            ".click(", ".dblclick(", ".fill(", ".type(", ".press(",
            ".goto(", ".reload(", ".close(", ".bringToFront(",
            "tab-select", "mouse.wheel", "window.scroll", "scrollIntoView"
        ]
        for token in forbidden:
            self.assertNotIn(token, source)

    def test_probe_scans_without_selecting_tabs(self) -> None:
        source = (Path(__file__).parents[1] / "playwright" / "passive_probe.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("productCandidates", source)
        self.assertNotIn("tab-select", source)
        self.assertNotIn("bringToFront", source)


if __name__ == "__main__":
    unittest.main()
