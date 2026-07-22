from __future__ import annotations

from taobao_scraper.browser import ReadOnlyPlaywrightCLI
from taobao_scraper.monitor import PassiveMonitor, configure_console_utf8
from taobao_scraper.storage import TaobaoStore
from settings import (
    CLI_TIMEOUT_SECONDS,
    DATABASE_PATH,
    EXPECTED_PROFILE,
    EXPORT_INTERVAL_SECONDS,
    JSONL_PATH,
    LOG_PATH,
    POLL_INTERVAL_SECONDS,
    PROBE_PATH,
    SESSION_NAME,
    SUMMARY_INTERVAL_SECONDS,
    WAIT_INTERVAL_SECONDS,
)


def main() -> None:
    configure_console_utf8()
    store = TaobaoStore(DATABASE_PATH)
    browser = ReadOnlyPlaywrightCLI(
        session_name=SESSION_NAME,
        project_root=DATABASE_PATH.parent.parent,
        probe_path=PROBE_PATH,
        expected_profile=EXPECTED_PROFILE,
        timeout_seconds=CLI_TIMEOUT_SECONDS,
    )
    monitor = PassiveMonitor(
        browser=browser,
        store=store,
        jsonl_path=JSONL_PATH,
        log_path=LOG_PATH,
        poll_interval=POLL_INTERVAL_SECONDS,
        wait_interval=WAIT_INTERVAL_SECONDS,
        summary_interval=SUMMARY_INTERVAL_SECONDS,
        export_interval=EXPORT_INTERVAL_SECONDS,
    )
    monitor.run_forever()


if __name__ == "__main__":
    main()
