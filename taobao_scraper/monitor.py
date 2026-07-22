from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from pathlib import Path

from .browser import BrowserError, ReadOnlyPlaywrightCLI, SessionUnavailable
from .storage import IngestReport, TaobaoStore


def configure_console_utf8() -> None:
    if os.name == "nt":
        try:
            os.system("chcp 65001 >NUL")
        except OSError:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


class PassiveMonitor:
    def __init__(
        self,
        *,
        browser: ReadOnlyPlaywrightCLI,
        store: TaobaoStore,
        jsonl_path: Path,
        log_path: Path,
        poll_interval: float,
        wait_interval: float,
        summary_interval: float,
        export_interval: float,
    ) -> None:
        self.browser = browser
        self.store = store
        self.jsonl_path = jsonl_path
        self.log_path = log_path
        self.poll_interval = poll_interval
        self.wait_interval = wait_interval
        self.summary_interval = summary_interval
        self.export_interval = export_interval
        self.run_id = ""
        self.locked_item_id = ""
        self.last_summary = 0.0
        self.last_export = 0.0
        self.last_wait_message = ""
        self.pending_announced: set[str] = set()

    def run_forever(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = self.store.start_run(self.browser.session_name)
        self._log(
            "INFO",
            f"创建被动监控任务 {self.run_id}；会话={self.browser.session_name}；自动识别已展开的商品评论区",
        )
        status = "interrupted"
        try:
            while True:
                if not self.browser.connected:
                    try:
                        session = self.browser.connect()
                        self._log(
                            "INFO",
                            "已连接永久Edge；程序不会点击、滚动、刷新、导航、切换或关闭标签 "
                            f"(pid/session={session.get('name')})",
                        )
                    except SessionUnavailable as exc:
                        self._wait(str(exc))
                        time.sleep(self.wait_interval)
                        continue
                try:
                    probe = self.browser.probe()
                except BrowserError as exc:
                    self.browser.command_prefix = None
                    self._wait(f"浏览器暂不可读：{exc}")
                    time.sleep(self.wait_interval)
                    continue
                if not probe.is_product_page:
                    self._wait(
                        "尚未识别到已打开评论区的淘宝/天猫商品页；请手动打开商品的全部评价。"
                        f"当前候选标题={probe.title or '<空>'} | URL={probe.url or '<空>'}"
                    )
                    time.sleep(self.wait_interval)
                    continue
                if not self.locked_item_id:
                    self.locked_item_id = probe.item_id
                    self.store.lock_run_item(self.run_id, self.locked_item_id)
                    self._log(
                        "INFO",
                        f"已锁定商品 itemId={self.locked_item_id} | {probe.title}",
                    )
                elif probe.item_id != self.locked_item_id:
                    self._wait(
                        f"索引0已切换为itemId={probe.item_id}，当前任务锁定={self.locked_item_id}；"
                        "请返回原商品或重启Python后采集新商品"
                    )
                    time.sleep(self.wait_interval)
                    continue
                if probe.risk:
                    self._wait(f"检测到页面风控/登录异常，暂停解析：{probe.risk_reason}")
                    time.sleep(self.wait_interval)
                    continue
                self.last_wait_message = ""
                report = self.store.ingest(
                    run_id=self.run_id,
                    item_id=self.locked_item_id,
                    page_url=probe.url,
                    title=probe.title,
                    comments=probe.comments,
                    reply_panels=probe.reply_panels,
                    responses=probe.responses,
                )
                if probe.responses:
                    acknowledged = self.browser.acknowledge_responses(
                        [response.capture_id for response in probe.responses]
                    )
                    if acknowledged != len(probe.responses):
                        self._log(
                            "WARNING",
                            f"响应已安全入库，但队列确认={acknowledged}/{len(probe.responses)}；下轮将去重",
                        )
                self._print_report(report)
                now = time.monotonic()
                if report.changed and now - self.last_export >= self.export_interval:
                    count = self.store.export_jsonl(self.jsonl_path)
                    self.last_export = now
                    self._log("INFO", f"JSONL已原子更新：{count}条主评论 -> {self.jsonl_path}")
                if now - self.last_summary >= self.summary_interval:
                    self._print_summary(probe.queue_size)
                    self.last_summary = now
                time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            status = "stopped_by_user"
            self._log("INFO", "收到Ctrl+C，正在提交数据库并执行最终JSONL导出")
        except Exception as exc:
            status = "error"
            self._log("ERROR", f"监控器异常：{type(exc).__name__}: {exc}")
            self.store.record_event(
                self.run_id, "error", "monitor_exception", {"type": type(exc).__name__, "message": str(exc)}
            )
            raise
        finally:
            try:
                count = self.store.export_jsonl(self.jsonl_path)
                self._log("INFO", f"最终JSONL：{count}条主评论 -> {self.jsonl_path}")
                self.store.finish_run(self.run_id, status)
            finally:
                self.store.close()
            self._log("INFO", "Python已停止；Edge及其永久Profile保持打开")

    def _print_report(self, report: IngestReport) -> None:
        for comment in report.new_comments:
            self._log(
                "INFO",
                f"[主评论新增] {comment['nickname'] or '<匿名>'} | id={comment['comment_id']} | "
                f"回复=0/{comment['declared_reply_count']}",
            )
        for value in report.completed_replies:
            self.pending_announced.discard(str(value["comment_id"]))
            self._log(
                "INFO",
                f"[回复完成] 主评论={value['comment_id']} | 昵称={value['nickname']} | "
                f"唯一回复={value['loaded_unique_count']}/{value['declared_count']}",
            )
        for value in report.pending_replies:
            key = str(value["comment_id"])
            if key in self.pending_announced:
                continue
            self.pending_announced.add(key)
            self._log(
                "INFO",
                f"[待手动展开] 主评论={key} | 昵称={value['nickname']} | "
                f"回复={value['loaded_unique_count']}/{value['declared_count']}",
            )

    def _print_summary(self, queue_size: int) -> None:
        if not self.locked_item_id:
            return
        stats = self.store.stats(self.locked_item_id)
        self._log(
            "INFO",
            f"监控：itemId={self.locked_item_id} | 评论={stats['comments']} | "
            f"回复完整={stats['complete']} | 待展开={stats['pending']} | "
            f"唯一回复={stats['replies']} | 原始响应={stats['responses']} | 待入库队列={queue_size}",
        )

    def _wait(self, message: str) -> None:
        if message != self.last_wait_message:
            self.last_wait_message = message
            self._log("WARNING", message)

    def _log(self, level: str, message: str) -> None:
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        line = f"[{timestamp}] {level:<7} {message}"
        print(line, flush=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")
