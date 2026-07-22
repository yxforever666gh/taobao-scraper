from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class BrowserError(RuntimeError):
    pass


class SessionUnavailable(BrowserError):
    pass


@dataclass(frozen=True)
class CapturedResponse:
    capture_id: str
    endpoint: str
    status: int
    page_url: str
    safe_context: dict[str, Any]
    payload: dict[str, Any]
    captured_at: str


@dataclass(frozen=True)
class ProbeResult:
    url: str
    title: str
    item_id: str
    is_product_page: bool
    risk: bool
    risk_reason: str
    comments: list[dict[str, Any]]
    reply_panels: list[dict[str, Any]]
    responses: list[CapturedResponse]
    queue_size: int


class ReadOnlyPlaywrightCLI:
    """Read an existing Playwright CLI session without changing browser state."""

    ALLOWED_COMMANDS = frozenset({"list", "run-code"})
    _CAPTURE_ID = re.compile(r"^[A-Za-z0-9_-]{1,180}$")

    def __init__(
        self,
        *,
        session_name: str,
        project_root: Path,
        probe_path: Path,
        expected_profile: Path,
        timeout_seconds: float = 25.0,
    ) -> None:
        self.session_name = session_name
        self.project_root = project_root
        self.probe_path = probe_path
        self.expected_profile = expected_profile.resolve()
        self.timeout_seconds = timeout_seconds
        self.command_prefix: list[str] | None = None

    def connect(self) -> dict[str, Any]:
        errors: list[str] = []
        for candidate in self._command_candidates():
            try:
                payload = self._invoke_with(candidate, "list", [], with_session=False)
            except BrowserError as exc:
                errors.append(str(exc))
                continue
            sessions = payload.get("browsers", []) if isinstance(payload, dict) else []
            for session in sessions:
                if not isinstance(session, dict) or session.get("name") != self.session_name:
                    continue
                profile = Path(str(session.get("userDataDir") or "")).resolve()
                valid = (
                    session.get("status") == "open"
                    and session.get("browserType") == "msedge"
                    and session.get("headed") is True
                    and session.get("persistent") is True
                    and session.get("compatible") is True
                    and profile == self.expected_profile
                )
                if not valid:
                    raise SessionUnavailable(
                        "会话存在但配置不符合要求："
                        f"status={session.get('status')} browser={session.get('browserType')} "
                        f"headed={session.get('headed')} persistent={session.get('persistent')} "
                        f"profile={profile}"
                    )
                self.command_prefix = candidate
                return session
        detail = "；".join(errors[-3:]) if errors else "没有可用的 playwright-cli"
        raise SessionUnavailable(
            f"未找到已打开的永久 Edge 会话 {self.session_name}：{detail}"
        )

    @property
    def connected(self) -> bool:
        return self.command_prefix is not None

    def probe(self) -> ProbeResult:
        if not self.probe_path.is_file():
            raise BrowserError(f"缺少只读探针：{self.probe_path}")
        payload = self._invoke("run-code", ["--filename", str(self.probe_path)])
        value = self._decode_result(payload)
        if not isinstance(value, dict):
            raise BrowserError("只读探针返回格式异常")
        responses: list[CapturedResponse] = []
        for item in value.get("responses") or []:
            if not isinstance(item, dict):
                continue
            capture_id = str(item.get("capture_id") or "")
            body = item.get("payload")
            safe_context = item.get("safe_context")
            if (
                self._CAPTURE_ID.fullmatch(capture_id)
                and isinstance(body, dict)
                and isinstance(safe_context, dict)
            ):
                responses.append(
                    CapturedResponse(
                        capture_id=capture_id,
                        endpoint=str(item.get("endpoint") or "unknown"),
                        status=_to_int(item.get("status")),
                        page_url=str(item.get("page_url") or ""),
                        safe_context=safe_context,
                        payload=body,
                        captured_at=str(item.get("captured_at") or ""),
                    )
                )
        return ProbeResult(
            url=str(value.get("url") or ""),
            title=str(value.get("title") or ""),
            item_id=str(value.get("item_id") or ""),
            is_product_page=bool(value.get("is_product_page")),
            risk=bool(value.get("risk")),
            risk_reason=str(value.get("risk_reason") or ""),
            comments=[x for x in value.get("comments") or [] if isinstance(x, dict)],
            reply_panels=[x for x in value.get("reply_panels") or [] if isinstance(x, dict)],
            responses=responses,
            queue_size=_to_int(value.get("queue_size")),
        )

    def acknowledge_responses(self, capture_ids: list[str]) -> int:
        values = list(dict.fromkeys(capture_ids))
        if not values:
            return 0
        if any(not self._CAPTURE_ID.fullmatch(value) for value in values):
            raise BrowserError("拒绝确认格式异常的响应ID")
        encoded = json.dumps(values, ensure_ascii=True, separators=(",", ":"))
        code = (
            "async (page) => {"
            "const s=page.context()['__codexTaobaoPassiveMonitorV1'];"
            "if(!s)return {acknowledged:0};"
            f"const ids=new Set({encoded});"
            "const before=s.queue.length;"
            "s.queue=s.queue.filter(x=>!ids.has(x.capture_id));"
            "return {acknowledged:before-s.queue.length};"
            "}"
        )
        value = self._decode_result(self._invoke("run-code", [code]))
        return _to_int(value.get("acknowledged")) if isinstance(value, dict) else 0

    def _invoke(self, command: str, args: list[str]) -> Any:
        if self.command_prefix is None:
            raise SessionUnavailable("Playwright CLI尚未连接")
        return self._invoke_with(self.command_prefix, command, args, with_session=True)

    def _invoke_with(
        self,
        prefix: list[str],
        command: str,
        args: list[str],
        *,
        with_session: bool,
    ) -> Any:
        if command not in self.ALLOWED_COMMANDS:
            raise BrowserError(f"只读适配器拒绝命令：{command}")
        call = list(prefix)
        if with_session:
            call.append(f"--session={self.session_name}")
        call.extend([command, *args, "--json"])
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            completed = subprocess.run(
                call,
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                check=False,
                creationflags=flags,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserError(f"playwright-cli执行失败：{command}：{exc}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()[:800]
            raise BrowserError(f"playwright-cli返回失败：{command}：{detail}")
        try:
            result = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise BrowserError(f"playwright-cli返回了无效JSON：{command}") from exc
        if isinstance(result, dict) and result.get("isError"):
            raise BrowserError(str(result.get("error") or "playwright-cli error"))
        return result

    @staticmethod
    def _decode_result(payload: Any) -> Any:
        value = payload.get("result") if isinstance(payload, dict) else payload
        for _ in range(3):
            if not isinstance(value, str):
                break
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                break
        return value

    def _command_candidates(self) -> list[list[str]]:
        paths: list[Path] = []
        local = self.project_root / "node_modules" / ".bin" / "playwright-cli.cmd"
        if local.is_file():
            paths.append(local)
        sibling = (
            self.project_root.parent.parent
            / "京东"
            / "jingdong-scraper"
            / "node_modules"
            / ".bin"
            / "playwright-cli.cmd"
        )
        if sibling.is_file():
            paths.append(sibling)
        paths.extend(self._cached_cli_paths())
        seen: set[str] = set()
        result: list[list[str]] = []
        for path in paths:
            key = str(path.resolve()).casefold()
            if key not in seen:
                seen.add(key)
                result.append([str(path)])
        return result

    @staticmethod
    def _cached_cli_paths() -> list[Path]:
        npm = shutil.which("npm") or shutil.which("npm.cmd")
        if not npm:
            return []
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            completed = subprocess.run(
                [npm, "config", "get", "cache"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                check=False,
                creationflags=flags,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        cache = Path(completed.stdout.strip())
        if completed.returncode != 0 or not cache.is_dir():
            return []
        return sorted(
            cache.glob("_npx/*/node_modules/.bin/playwright-cli.cmd"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
