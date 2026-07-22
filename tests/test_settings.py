from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from settings import _expected_profile, _session_name


class SettingsTests(unittest.TestCase):
    def test_defaults_follow_local_app_data_and_default_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            environ = {"LOCALAPPDATA": directory}
            session_name = _session_name(environ)
            self.assertEqual(session_name, "blackcat2-control")
            self.assertEqual(
                _expected_profile(session_name, environ),
                Path(directory) / "Codex" / "playwright-profiles" / session_name,
            )

    def test_environment_overrides_session_and_profile(self) -> None:
        environ = {
            "TAOBAO_SESSION_NAME": "custom-session",
            "TAOBAO_PROFILE_PATH": "custom-profile",
        }
        self.assertEqual(_session_name(environ), "custom-session")
        self.assertEqual(
            _expected_profile(_session_name(environ), environ),
            Path("custom-profile"),
        )


if __name__ == "__main__":
    unittest.main()
