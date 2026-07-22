from __future__ import annotations

import json
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .browser import CapturedResponse
from .parser import (
    VERIFIED_MAIN_CREDIT_BADGES,
    canonical_json,
    comments_from_payload,
    credit_badge_id,
    fingerprint,
    flatten_reply_roots,
    normalize_comment,
    to_int,
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class IngestReport:
    new_comments: list[dict[str, Any]] = field(default_factory=list)
    completed_replies: list[dict[str, Any]] = field(default_factory=list)
    pending_replies: list[dict[str, Any]] = field(default_factory=list)
    replies_added: int = 0
    responses_added: int = 0
    changed: bool = False


class TaobaoStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self._migrate()

    def _migrate(self) -> None:
        self.conn.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS runs(
                run_id TEXT PRIMARY KEY,
                session_name TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL,
                item_id TEXT
            );
            CREATE TABLE IF NOT EXISTS items(
                item_id TEXT PRIMARY KEY,
                canonical_url TEXT NOT NULL,
                title TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS comments(
                item_id TEXT NOT NULL REFERENCES items(item_id),
                comment_id TEXT NOT NULL,
                nickname TEXT NOT NULL,
                comment_date TEXT NOT NULL,
                sku_json TEXT NOT NULL,
                content TEXT NOT NULL,
                media_json TEXT NOT NULL,
                append_json TEXT,
                declared_reply_count INTEGER NOT NULL,
                like_count INTEGER NOT NULL,
                rating REAL,
                user_info_json TEXT NOT NULL,
                credit_badge_url TEXT NOT NULL DEFAULT '',
                credit_badge_id TEXT NOT NULL DEFAULT '',
                user_credit_level INTEGER,
                credit_level_label TEXT NOT NULL DEFAULT '',
                credit_level_source TEXT NOT NULL DEFAULT 'unresolved',
                vip88_badge_url TEXT NOT NULL DEFAULT '',
                raw_hash TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                source TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY(item_id, comment_id)
            );
            CREATE TABLE IF NOT EXISTS comment_observations(
                observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                comment_id TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                raw_hash TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                UNIQUE(item_id, comment_id, raw_hash),
                FOREIGN KEY(item_id, comment_id) REFERENCES comments(item_id, comment_id)
            );
            CREATE TABLE IF NOT EXISTS replies(
                item_id TEXT NOT NULL,
                target_comment_id TEXT NOT NULL,
                reply_id TEXT NOT NULL,
                parent_reply_id TEXT,
                depth INTEGER NOT NULL,
                nickname TEXT NOT NULL,
                user_id TEXT NOT NULL,
                content TEXT NOT NULL,
                reply_date TEXT NOT NULL,
                published_at TEXT NOT NULL,
                address TEXT NOT NULL,
                like_count INTEGER NOT NULL,
                user_credit_level INTEGER,
                user_credit_score INTEGER,
                credit_badge_url TEXT NOT NULL DEFAULT '',
                credit_badge_id TEXT NOT NULL DEFAULT '',
                is_purchased INTEGER NOT NULL DEFAULT 0,
                is_author INTEGER NOT NULL DEFAULT 0,
                raw_hash TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY(item_id, target_comment_id, reply_id),
                FOREIGN KEY(item_id, target_comment_id) REFERENCES comments(item_id, comment_id)
            );
            CREATE TABLE IF NOT EXISTS reply_observations(
                observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id TEXT NOT NULL,
                target_comment_id TEXT NOT NULL,
                reply_id TEXT NOT NULL,
                observed_at TEXT NOT NULL,
                raw_hash TEXT NOT NULL,
                raw_json TEXT NOT NULL,
                UNIQUE(item_id, target_comment_id, reply_id, raw_hash),
                FOREIGN KEY(item_id, target_comment_id, reply_id)
                    REFERENCES replies(item_id, target_comment_id, reply_id)
            );
            CREATE TABLE IF NOT EXISTS reply_status(
                item_id TEXT NOT NULL,
                comment_id TEXT NOT NULL,
                declared_count INTEGER NOT NULL,
                loaded_unique_count INTEGER NOT NULL,
                status TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                PRIMARY KEY(item_id, comment_id),
                FOREIGN KEY(item_id, comment_id) REFERENCES comments(item_id, comment_id)
            );
            CREATE TABLE IF NOT EXISTS raw_responses(
                capture_id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                status INTEGER NOT NULL,
                page_url TEXT NOT NULL,
                safe_context_json TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                captured_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events(
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT,
                created_at TEXT NOT NULL,
                level TEXT NOT NULL,
                event_type TEXT NOT NULL,
                detail_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS credit_badge_map(
                badge_id TEXT PRIMARY KEY,
                badge_url TEXT NOT NULL,
                surface TEXT NOT NULL,
                user_credit_level INTEGER,
                level_label TEXT,
                source TEXT NOT NULL,
                sample_count INTEGER NOT NULL DEFAULT 0,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            COMMIT;
            """
        )
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_column("comments", "credit_badge_url", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("comments", "credit_badge_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("comments", "user_credit_level", "INTEGER")
            self._ensure_column(
                "comments", "credit_level_label", "TEXT NOT NULL DEFAULT ''"
            )
            self._ensure_column(
                "comments", "credit_level_source", "TEXT NOT NULL DEFAULT 'unresolved'"
            )
            self._ensure_column("comments", "vip88_badge_url", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("replies", "user_credit_level", "INTEGER")
            self._ensure_column("replies", "user_credit_score", "INTEGER")
            self._ensure_column("replies", "credit_badge_url", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("replies", "credit_badge_id", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("replies", "is_purchased", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column("replies", "is_author", "INTEGER NOT NULL DEFAULT 0")
            self._backfill_credit_fields()
        except Exception:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {
            str(row[1]) for row in self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _backfill_credit_fields(self) -> None:
        timestamp = now_iso()
        comment_rows = self.conn.execute(
            "SELECT item_id,comment_id,user_info_json FROM comments "
            "WHERE credit_badge_id='' OR credit_badge_url=''"
        ).fetchall()
        for row in comment_rows:
            try:
                user = json.loads(row["user_info_json"])
            except (TypeError, json.JSONDecodeError):
                user = {}
            url = str(user.get("credit") or "") if isinstance(user, dict) else ""
            badge = credit_badge_id(url)
            self.conn.execute(
                "UPDATE comments SET credit_badge_url=?,credit_badge_id=?,vip88_badge_url=? "
                "WHERE item_id=? AND comment_id=?",
                (
                    url,
                    badge,
                    str(user.get("vip88Pic") or "") if isinstance(user, dict) else "",
                    row["item_id"],
                    row["comment_id"],
                ),
            )
        reply_rows = self.conn.execute(
            "SELECT item_id,target_comment_id,reply_id,raw_json FROM replies "
            "WHERE credit_badge_id='' OR user_credit_level IS NULL"
        ).fetchall()
        for row in reply_rows:
            try:
                raw = json.loads(row["raw_json"])
            except (TypeError, json.JSONDecodeError):
                raw = {}
            features = raw.get("features") if isinstance(raw, dict) else {}
            features = features if isinstance(features, dict) else {}
            url = str(features.get("userCreditPic") or "")
            self.conn.execute(
                "UPDATE replies SET user_credit_level=?,user_credit_score=?,"
                "credit_badge_url=?,credit_badge_id=?,is_purchased=?,is_author=? "
                "WHERE item_id=? AND target_comment_id=? AND reply_id=?",
                (
                    _nullable_int(features.get("userCreditLevel")),
                    _nullable_int(features.get("userCreditScore")),
                    url,
                    credit_badge_id(url),
                    int(_to_bool(features.get("purchased"))),
                    int(bool(str(features.get("isAuthor") or "").strip())),
                    row["item_id"],
                    row["target_comment_id"],
                    row["reply_id"],
                ),
            )
        self._refresh_badge_map(timestamp)
        self._seed_verified_credit_badges(timestamp)
        self._apply_credit_mappings()

    def start_run(self, session_name: str) -> str:
        run_id = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO runs(run_id,session_name,started_at,status) VALUES(?,?,?,'running')",
            (run_id, session_name, now_iso()),
        )
        return run_id

    def lock_run_item(self, run_id: str, item_id: str) -> None:
        self.conn.execute("UPDATE runs SET item_id=? WHERE run_id=?", (item_id, run_id))

    def finish_run(self, run_id: str, status: str) -> None:
        self.conn.execute(
            "UPDATE runs SET ended_at=?,status=? WHERE run_id=?",
            (now_iso(), status, run_id),
        )

    def record_event(
        self, run_id: str, level: str, event_type: str, detail: dict[str, Any]
    ) -> None:
        self.conn.execute(
            "INSERT INTO events(run_id,created_at,level,event_type,detail_json) VALUES(?,?,?,?,?)",
            (run_id, now_iso(), level, event_type, canonical_json(detail)),
        )

    def ingest(
        self,
        *,
        run_id: str,
        item_id: str,
        page_url: str,
        title: str,
        comments: list[dict[str, Any]],
        reply_panels: list[dict[str, Any]],
        responses: list[CapturedResponse],
    ) -> IngestReport:
        report = IngestReport()
        timestamp = now_iso()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                INSERT INTO items(item_id,canonical_url,title,first_seen_at,last_seen_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(item_id) DO UPDATE SET
                    canonical_url=excluded.canonical_url,
                    title=excluded.title,
                    last_seen_at=excluded.last_seen_at
                """,
                (item_id, _canonical_item_url(page_url, item_id), title, timestamp, timestamp),
            )
            all_comments: dict[str, tuple[dict[str, Any], str]] = {}
            for raw in comments:
                normalized = normalize_comment(raw)
                if normalized["comment_id"]:
                    all_comments.setdefault(normalized["comment_id"], (raw, "react_state"))
            for response in responses:
                if self._insert_response(item_id, response):
                    report.responses_added += 1
                    report.changed = True
                for raw in comments_from_payload(response.payload):
                    normalized = normalize_comment(raw)
                    if normalized["comment_id"]:
                        all_comments.setdefault(normalized["comment_id"], (raw, "api_response"))
            for raw, source in all_comments.values():
                added, changed, normalized = self._upsert_comment(
                    item_id, raw, source, timestamp
                )
                report.changed |= changed
                if added:
                    report.new_comments.append(normalized)

            for panel in reply_panels:
                target_id = str(panel.get("target_id") or "").strip()
                roots = panel.get("list")
                if not target_id or not isinstance(roots, list):
                    continue
                if not self._comment_exists(item_id, target_id):
                    self.record_event(
                        run_id,
                        "warning",
                        "reply_target_missing",
                        {"item_id": item_id, "target_comment_id": target_id},
                    )
                    continue
                declared = max(
                    to_int(panel.get("declared_count")),
                    self._declared_count(item_id, target_id),
                )
                before_status = self._reply_status(item_id, target_id)
                for reply in flatten_reply_roots(roots):
                    if reply["target_comment_id"] and reply["target_comment_id"] != target_id:
                        continue
                    reply["target_comment_id"] = target_id
                    added, changed = self._upsert_reply(item_id, reply, timestamp)
                    report.replies_added += int(added)
                    report.changed |= changed
                status = self._refresh_reply_status(item_id, target_id, declared, timestamp)
                if status["status"] == "complete" and before_status != "complete":
                    report.completed_replies.append(status)

            self._ensure_all_reply_statuses(item_id, timestamp)
            self._refresh_badge_map(timestamp)
            self._seed_verified_credit_badges(timestamp)
            self._apply_credit_mappings()
            report.pending_replies = self.pending_replies(item_id)
        except Exception:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()
        return report

    def _upsert_comment(
        self, item_id: str, raw: dict[str, Any], source: str, timestamp: str
    ) -> tuple[bool, bool, dict[str, Any]]:
        normalized = normalize_comment(raw)
        comment_id = normalized["comment_id"]
        raw_hash = fingerprint(raw)
        mapping = self.conn.execute(
            "SELECT user_credit_level,level_label,source FROM credit_badge_map WHERE badge_id=?",
            (normalized["credit_badge_id"],),
        ).fetchone() if normalized["credit_badge_id"] else None
        existing = self.conn.execute(
            "SELECT raw_hash FROM comments WHERE item_id=? AND comment_id=?",
            (item_id, comment_id),
        ).fetchone()
        added = existing is None
        changed = added or str(existing["raw_hash"]) != raw_hash
        self.conn.execute(
            """
            INSERT INTO comments(
                item_id,comment_id,nickname,comment_date,sku_json,content,media_json,
                append_json,declared_reply_count,like_count,rating,user_info_json,
                credit_badge_url,credit_badge_id,user_credit_level,credit_level_label,
                credit_level_source,
                vip88_badge_url,raw_hash,raw_json,source,first_seen_at,last_seen_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(item_id,comment_id) DO UPDATE SET
                nickname=excluded.nickname,
                comment_date=excluded.comment_date,
                sku_json=excluded.sku_json,
                content=excluded.content,
                media_json=excluded.media_json,
                append_json=excluded.append_json,
                declared_reply_count=MAX(comments.declared_reply_count,excluded.declared_reply_count),
                like_count=excluded.like_count,
                user_info_json=excluded.user_info_json,
                credit_badge_url=excluded.credit_badge_url,
                credit_badge_id=excluded.credit_badge_id,
                user_credit_level=COALESCE(excluded.user_credit_level,comments.user_credit_level),
                credit_level_label=CASE WHEN excluded.user_credit_level IS NOT NULL
                    THEN excluded.credit_level_label ELSE comments.credit_level_label END,
                credit_level_source=CASE WHEN excluded.user_credit_level IS NOT NULL
                    THEN excluded.credit_level_source ELSE comments.credit_level_source END,
                vip88_badge_url=excluded.vip88_badge_url,
                raw_hash=excluded.raw_hash,
                raw_json=excluded.raw_json,
                source=CASE WHEN comments.source='react_state' THEN comments.source ELSE excluded.source END,
                last_seen_at=excluded.last_seen_at
            """,
            (
                item_id,
                comment_id,
                normalized["nickname"],
                normalized["date"],
                canonical_json(normalized["sku"]),
                normalized["content"],
                canonical_json(normalized["media"]),
                canonical_json(normalized["append_review"])
                if normalized["append_review"] is not None
                else None,
                normalized["declared_reply_count"],
                normalized["like_count"],
                normalized["rating"],
                canonical_json(normalized["user_info"]),
                normalized["credit_badge_url"],
                normalized["credit_badge_id"],
                int(mapping["user_credit_level"]) if mapping and mapping["user_credit_level"] is not None else None,
                str(mapping["level_label"] or "") if mapping and mapping["user_credit_level"] is not None else "",
                str(mapping["source"]) if mapping and mapping["user_credit_level"] is not None else "unresolved",
                normalized["vip88_badge_url"],
                raw_hash,
                canonical_json(raw),
                source,
                timestamp,
                timestamp,
            ),
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO comment_observations("
            "item_id,comment_id,observed_at,raw_hash,raw_json) VALUES(?,?,?,?,?)",
            (item_id, comment_id, timestamp, raw_hash, canonical_json(raw)),
        )
        return added, changed, normalized

    def _upsert_reply(
        self, item_id: str, reply: dict[str, Any], timestamp: str
    ) -> tuple[bool, bool]:
        raw = reply["raw"]
        raw_hash = fingerprint(raw)
        key = (item_id, reply["target_comment_id"], reply["reply_id"])
        existing = self.conn.execute(
            "SELECT raw_hash FROM replies WHERE item_id=? AND target_comment_id=? AND reply_id=?",
            key,
        ).fetchone()
        added = existing is None
        changed = added or str(existing["raw_hash"]) != raw_hash
        self.conn.execute(
            """
            INSERT INTO replies(
                item_id,target_comment_id,reply_id,parent_reply_id,depth,nickname,user_id,
                content,reply_date,published_at,address,like_count,user_credit_level,
                user_credit_score,credit_badge_url,credit_badge_id,is_purchased,is_author,raw_hash,raw_json,
                first_seen_at,last_seen_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(item_id,target_comment_id,reply_id) DO UPDATE SET
                parent_reply_id=excluded.parent_reply_id,
                depth=excluded.depth,
                nickname=excluded.nickname,
                user_id=excluded.user_id,
                content=excluded.content,
                reply_date=excluded.reply_date,
                published_at=excluded.published_at,
                address=excluded.address,
                like_count=excluded.like_count,
                user_credit_level=excluded.user_credit_level,
                user_credit_score=excluded.user_credit_score,
                credit_badge_url=excluded.credit_badge_url,
                credit_badge_id=excluded.credit_badge_id,
                is_purchased=excluded.is_purchased,
                is_author=excluded.is_author,
                raw_hash=excluded.raw_hash,
                raw_json=excluded.raw_json,
                last_seen_at=excluded.last_seen_at
            """,
            (
                *key,
                reply["parent_reply_id"],
                reply["depth"],
                reply["nickname"],
                reply["user_id"],
                reply["content"],
                reply["date"],
                reply["published_at"],
                reply["address"],
                reply["like_count"],
                reply["user_credit_level"],
                reply["user_credit_score"],
                reply["credit_badge_url"],
                reply["credit_badge_id"],
                int(reply["is_purchased"]),
                int(reply["is_author"]),
                raw_hash,
                canonical_json(raw),
                timestamp,
                timestamp,
            ),
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO reply_observations("
            "item_id,target_comment_id,reply_id,observed_at,raw_hash,raw_json) "
            "VALUES(?,?,?,?,?,?)",
            (*key, timestamp, raw_hash, canonical_json(raw)),
        )
        return added, changed

    def _refresh_badge_map(self, timestamp: str) -> None:
        for row in self.conn.execute(
            "SELECT credit_badge_id AS badge_id,MAX(credit_badge_url) AS badge_url,"
            "COUNT(*) AS sample_count FROM comments WHERE credit_badge_id<>'' "
            "GROUP BY credit_badge_id"
        ).fetchall():
            self._observe_badge(
                badge_id=str(row["badge_id"]), badge_url=str(row["badge_url"]),
                surface="main_comment", level=None, source="unresolved",
                sample_count=int(row["sample_count"]), timestamp=timestamp,
            )
        for row in self.conn.execute(
            "SELECT credit_badge_id AS badge_id,MAX(credit_badge_url) AS badge_url,"
            "MIN(user_credit_level) AS min_level,MAX(user_credit_level) AS max_level,"
            "COUNT(*) AS sample_count FROM replies WHERE credit_badge_id<>'' "
            "GROUP BY credit_badge_id"
        ).fetchall():
            level = row["min_level"] if row["min_level"] == row["max_level"] else None
            source = "reply_explicit" if level is not None else "conflict"
            self._observe_badge(
                badge_id=str(row["badge_id"]), badge_url=str(row["badge_url"]),
                surface="reply", level=int(level) if level is not None else None,
                source=source, sample_count=int(row["sample_count"]), timestamp=timestamp,
            )

    def _observe_badge(
        self, *, badge_id: str, badge_url: str, surface: str, level: int | None,
        source: str, sample_count: int, timestamp: str
    ) -> None:
        existing = self.conn.execute(
            "SELECT user_credit_level,source FROM credit_badge_map WHERE badge_id=?",
            (badge_id,),
        ).fetchone()
        if existing and existing["source"] in {"manual_verified", "badge_visual_verified"}:
            level = existing["user_credit_level"]
            source = "manual_verified"
        elif existing and existing["user_credit_level"] is not None and level is None:
            level = existing["user_credit_level"]
            source = str(existing["source"])
        self.conn.execute(
            """
            INSERT INTO credit_badge_map(
                badge_id,badge_url,surface,user_credit_level,level_label,source,
                sample_count,first_seen_at,last_seen_at
            ) VALUES(?,?,?,?,NULL,?,?,?,?)
            ON CONFLICT(badge_id) DO UPDATE SET
                badge_url=excluded.badge_url,surface=excluded.surface,
                user_credit_level=excluded.user_credit_level,source=excluded.source,
                sample_count=excluded.sample_count,last_seen_at=excluded.last_seen_at
            """,
            (badge_id, badge_url, surface, level, source, sample_count, timestamp, timestamp),
        )

    def _seed_verified_credit_badges(self, timestamp: str) -> None:
        """Apply only mappings whose badge image content was visually verified."""
        for badge_id, (level, label) in VERIFIED_MAIN_CREDIT_BADGES.items():
            self.conn.execute(
                """
                UPDATE credit_badge_map SET
                    user_credit_level=?,level_label=?,source='badge_visual_verified',
                    last_seen_at=?
                WHERE badge_id=?
                """,
                (level, label, timestamp, badge_id),
            )

    def _apply_credit_mappings(self) -> None:
        self.conn.execute(
            """
            UPDATE comments SET
                user_credit_level=(SELECT user_credit_level FROM credit_badge_map m
                    WHERE m.badge_id=comments.credit_badge_id),
                credit_level_label=COALESCE((SELECT level_label FROM credit_badge_map m
                    WHERE m.badge_id=comments.credit_badge_id),''),
                credit_level_source=COALESCE((SELECT source FROM credit_badge_map m
                    WHERE m.badge_id=comments.credit_badge_id),'unresolved')
            WHERE credit_badge_id<>''
            """
        )

    def set_credit_mapping(
        self, badge_id: str, level: int, label: str, source: str = "manual_verified"
    ) -> None:
        if not badge_id or level < 0:
            raise ValueError("信用徽章映射参数无效")
        with self.conn:
            updated = self.conn.execute(
                "UPDATE credit_badge_map SET user_credit_level=?,level_label=?,source=?,"
                "last_seen_at=? WHERE badge_id=?",
                (level, label, source, now_iso(), badge_id),
            ).rowcount
            if updated != 1:
                raise KeyError(f"未知信用徽章：{badge_id}")
            self._apply_credit_mappings()

    def _insert_response(self, item_id: str, response: CapturedResponse) -> bool:
        existing = self.conn.execute(
            "SELECT 1 FROM raw_responses WHERE capture_id=?", (response.capture_id,)
        ).fetchone()
        if existing:
            return False
        self.conn.execute(
            "INSERT INTO raw_responses("
            "capture_id,item_id,endpoint,status,page_url,safe_context_json,payload_hash,"
            "payload_json,captured_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                response.capture_id,
                item_id,
                response.endpoint,
                response.status,
                _canonical_item_url(response.page_url, item_id),
                canonical_json(response.safe_context),
                fingerprint(response.payload),
                canonical_json(response.payload),
                response.captured_at or now_iso(),
            ),
        )
        return True

    def _ensure_all_reply_statuses(self, item_id: str, timestamp: str) -> None:
        rows = self.conn.execute(
            "SELECT comment_id,declared_reply_count FROM comments WHERE item_id=?",
            (item_id,),
        ).fetchall()
        for row in rows:
            self._refresh_reply_status(
                item_id, str(row["comment_id"]), int(row["declared_reply_count"]), timestamp
            )

    def _refresh_reply_status(
        self, item_id: str, comment_id: str, declared: int, timestamp: str
    ) -> dict[str, Any]:
        loaded = int(
            self.conn.execute(
                "SELECT COUNT(*) FROM replies WHERE item_id=? AND target_comment_id=?",
                (item_id, comment_id),
            ).fetchone()[0]
        )
        status = "complete" if declared == 0 or loaded >= declared else "pending"
        self.conn.execute(
            """
            INSERT INTO reply_status(
                item_id,comment_id,declared_count,loaded_unique_count,status,last_seen_at
            ) VALUES(?,?,?,?,?,?)
            ON CONFLICT(item_id,comment_id) DO UPDATE SET
                declared_count=MAX(reply_status.declared_count,excluded.declared_count),
                loaded_unique_count=excluded.loaded_unique_count,
                status=CASE
                    WHEN MAX(reply_status.declared_count,excluded.declared_count)=0
                      OR excluded.loaded_unique_count>=MAX(reply_status.declared_count,excluded.declared_count)
                    THEN 'complete' ELSE 'pending' END,
                last_seen_at=excluded.last_seen_at
            """,
            (item_id, comment_id, declared, loaded, status, timestamp),
        )
        row = self.conn.execute(
            "SELECT c.nickname,s.* FROM reply_status s JOIN comments c USING(item_id,comment_id) "
            "WHERE s.item_id=? AND s.comment_id=?",
            (item_id, comment_id),
        ).fetchone()
        return dict(row)

    def _comment_exists(self, item_id: str, comment_id: str) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM comments WHERE item_id=? AND comment_id=?",
                (item_id, comment_id),
            ).fetchone()
            is not None
        )

    def _declared_count(self, item_id: str, comment_id: str) -> int:
        row = self.conn.execute(
            "SELECT declared_reply_count FROM comments WHERE item_id=? AND comment_id=?",
            (item_id, comment_id),
        ).fetchone()
        return int(row[0]) if row else 0

    def _reply_status(self, item_id: str, comment_id: str) -> str:
        row = self.conn.execute(
            "SELECT status FROM reply_status WHERE item_id=? AND comment_id=?",
            (item_id, comment_id),
        ).fetchone()
        return str(row[0]) if row else ""

    def pending_replies(self, item_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT s.comment_id,c.nickname,s.declared_count,s.loaded_unique_count,s.status
            FROM reply_status s JOIN comments c USING(item_id,comment_id)
            WHERE s.item_id=? AND s.status='pending'
            ORDER BY c.first_seen_at,c.rowid
            """,
            (item_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def stats(self, item_id: str) -> dict[str, int]:
        params = (item_id,)
        return {
            "comments": int(
                self.conn.execute("SELECT COUNT(*) FROM comments WHERE item_id=?", params).fetchone()[0]
            ),
            "replies": int(
                self.conn.execute("SELECT COUNT(*) FROM replies WHERE item_id=?", params).fetchone()[0]
            ),
            "complete": int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM reply_status WHERE item_id=? AND status='complete'", params
                ).fetchone()[0]
            ),
            "pending": int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM reply_status WHERE item_id=? AND status='pending'", params
                ).fetchone()[0]
            ),
            "responses": int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM raw_responses WHERE item_id=?", params
                ).fetchone()[0]
            ),
        }

    def export_jsonl(self, output: Path) -> int:
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = output.with_name(f".{output.name}.{os.getpid()}.tmp")
        rows = self.conn.execute(
            "SELECT c.*,i.canonical_url,i.title FROM comments c JOIN items i USING(item_id) "
            "ORDER BY c.first_seen_at,c.rowid"
        ).fetchall()
        count = 0
        try:
            with temp.open("w", encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    record = self._export_comment(row)
                    handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                    handle.write("\n")
                    count += 1
                handle.flush()
                os.fsync(handle.fileno())
            self._validate_jsonl(temp, count)
            os.replace(temp, output)
        finally:
            if temp.exists():
                temp.unlink()
        return count

    def _export_comment(self, row: sqlite3.Row) -> dict[str, Any]:
        replies = self.conn.execute(
            "SELECT * FROM replies WHERE item_id=? AND target_comment_id=? "
            "ORDER BY first_seen_at,rowid",
            (row["item_id"], row["comment_id"]),
        ).fetchall()
        nodes: dict[str, dict[str, Any]] = {}
        order: list[tuple[str, str | None]] = []
        for reply in replies:
            node = {
                "reply_id": reply["reply_id"],
                "parent_reply_id": reply["parent_reply_id"],
                "depth": reply["depth"],
                "nickname": reply["nickname"],
                "user_id": reply["user_id"],
                "content": reply["content"],
                "date": reply["reply_date"],
                "published_at": reply["published_at"],
                "address": reply["address"],
                "like_count": reply["like_count"],
                "user_credit_level": reply["user_credit_level"],
                "user_credit_score": reply["user_credit_score"],
                "credit_badge_url": reply["credit_badge_url"],
                "credit_badge_id": reply["credit_badge_id"],
                "is_purchased": bool(reply["is_purchased"]),
                "is_author": bool(reply["is_author"]),
                "raw_reply": json.loads(reply["raw_json"]),
                "children": [],
            }
            nodes[str(reply["reply_id"])] = node
            order.append((str(reply["reply_id"]), reply["parent_reply_id"]))
        roots: list[dict[str, Any]] = []
        for reply_id, parent_id in order:
            if parent_id and str(parent_id) in nodes and str(parent_id) != reply_id:
                nodes[str(parent_id)]["children"].append(nodes[reply_id])
            else:
                roots.append(nodes[reply_id])
        status = self.conn.execute(
            "SELECT * FROM reply_status WHERE item_id=? AND comment_id=?",
            (row["item_id"], row["comment_id"]),
        ).fetchone()
        return {
            "platform": "taobao_tmall",
            "item_id": row["item_id"],
            "product_url": row["canonical_url"],
            "product_title": row["title"],
            "comment_id": row["comment_id"],
            "nickname": row["nickname"],
            "date": row["comment_date"],
            "sku": json.loads(row["sku_json"]),
            "content": row["content"],
            "media": json.loads(row["media_json"]),
            "append_review": json.loads(row["append_json"]) if row["append_json"] else None,
            "like_count": row["like_count"],
            "rating": row["rating"],
            "user_credit": {
                "badge_url": row["credit_badge_url"],
                "badge_id": row["credit_badge_id"],
                "level": row["user_credit_level"],
                "label": row["credit_level_label"],
                "source": row["credit_level_source"],
                "vip88_badge_url": row["vip88_badge_url"],
            },
            "replies": roots,
            "reply_collection": {
                "declared_count": int(status["declared_count"]) if status else 0,
                "loaded_unique_count": int(status["loaded_unique_count"]) if status else 0,
                "integrity": str(status["status"]) if status else "unknown",
            },
            "source": row["source"],
            "raw_comment": json.loads(row["raw_json"]),
        }

    @staticmethod
    def _validate_jsonl(path: Path, expected: int) -> None:
        count = 0
        seen: set[tuple[str, str]] = set()
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                key = (str(record.get("item_id") or ""), str(record.get("comment_id") or ""))
                if not all(key) or key in seen:
                    raise ValueError("JSONL中出现空身份或重复评论")
                seen.add(key)
                count += 1
        if count != expected:
            raise ValueError(f"JSONL行数不一致：expected={expected}, actual={count}")

    def close(self) -> None:
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.close()


def _canonical_item_url(url: str, item_id: str) -> str:
    host = "detail.tmall.com" if "tmall.com" in url else "item.taobao.com"
    return f"https://{host}/item.htm?id={item_id}"


def _nullable_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes", "y"}
