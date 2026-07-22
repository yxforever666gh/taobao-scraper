from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path


def _session_name(environ: Mapping[str, str]) -> str:
    return environ.get("TAOBAO_SESSION_NAME", "").strip() or "blackcat2-control"


def _expected_profile(session_name: str, environ: Mapping[str, str]) -> Path:
    override = environ.get("TAOBAO_PROFILE_PATH", "").strip()
    if override:
        return Path(override).expanduser()

    local_app_data = environ.get("LOCALAPPDATA", "").strip()
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "Codex" / "playwright-profiles" / session_name


PROJECT_ROOT = Path(__file__).resolve().parent
SESSION_NAME = _session_name(os.environ)
EXPECTED_PROFILE = _expected_profile(SESSION_NAME, os.environ)
DATABASE_PATH = PROJECT_ROOT / "data" / "taobao_comments.sqlite3"
JSONL_PATH = PROJECT_ROOT / "data" / "taobao_comments.jsonl"
LOG_PATH = PROJECT_ROOT / "logs" / "monitor.log"
PROBE_PATH = PROJECT_ROOT / "playwright" / "passive_probe.js"
POLL_INTERVAL_SECONDS = 1.5
WAIT_INTERVAL_SECONDS = 5.0
SUMMARY_INTERVAL_SECONDS = 15.0
EXPORT_INTERVAL_SECONDS = 2.0
CLI_TIMEOUT_SECONDS = 25.0
