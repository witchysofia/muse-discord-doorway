from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class WakeQueue:
    """SQLite wake queue. Bodies live here, never in the public wake flag."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wakes (
                    id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    available_at REAL NOT NULL,
                    reason TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    is_dm INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    ack_json TEXT
                )
                """
            )
            self._conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self._conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('version', '0')")

    def _bump_version(self) -> int:
        row = self._conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        version = int(row["value"]) + 1
        self._conn.execute("UPDATE meta SET value=? WHERE key='version'", (str(version),))
        return version

    def version(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
            return int(row["value"]) if row else 0

    def enqueue(self, payload: dict[str, Any], now: float | None = None) -> str:
        stamp = now if now is not None else time.time()
        wake_id = uuid.uuid4().hex
        delay = float(payload.get("delay_seconds") or 0)
        stored = dict(payload)
        stored["wake_id"] = wake_id
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO wakes(id, created_at, available_at, reason, channel_id, is_dm, payload_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (wake_id, stamp, stamp + delay, str(payload.get("reason") or ""),
                 str(payload.get("channel_id") or ""), 1 if payload.get("is_dm") else 0,
                 json.dumps(stored, sort_keys=True)),
            )
            self._bump_version()
        return wake_id

    def wake_flag(self, now: float | None = None) -> dict[str, Any]:
        stamp = now if now is not None else time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM wakes WHERE status='pending' AND available_at<=?",
                (stamp,),
            ).fetchone()
            version_row = self._conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        count = int(row["n"])
        # Public shape is deliberately only boolean/count/version.
        return {"wake": count > 0, "count": count, "version": int(version_row["value"])}

    def fetch_pending(self, limit: int = 10, now: float | None = None,
                      channel_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Pending wakes, optionally only for a worker's shard of channel/DM ids.

        channel_ids=None means every room (legacy/fallback). An empty list
        means an empty shard and returns nothing, never everything.
        """
        stamp = now if now is not None else time.time()
        limit = max(1, min(int(limit), 50))
        if channel_ids is not None and not channel_ids:
            return []
        sql = ("SELECT payload_json FROM wakes WHERE status='pending' AND available_at<=?")
        params: list[Any] = [stamp]
        if channel_ids is not None:
            sql += " AND channel_id IN (%s)" % ",".join("?" * len(channel_ids))
            params.extend(str(c) for c in channel_ids)
        sql += " ORDER BY created_at ASC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def volume(self, window_seconds: float = 3600, now: float | None = None) -> dict[str, Any]:
        """Inbound wake volume per channel over the window, for shard sizing."""
        stamp = now if now is not None else time.time()
        window = max(60.0, min(float(window_seconds), 86400.0))
        with self._lock:
            rows = self._conn.execute(
                "SELECT channel_id, COUNT(*) AS n FROM wakes WHERE created_at>? "
                "GROUP BY channel_id", (stamp - window,)).fetchall()
        per_channel = {row["channel_id"]: int(row["n"]) for row in rows}
        return {"window_seconds": window, "total": sum(per_channel.values()),
                "per_channel": per_channel}

    def ack(self, wake_id: str, decision: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT payload_json, status FROM wakes WHERE id=?", (wake_id,)
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                return {"ok": True, "already_acked": True, "wake_id": wake_id}
            self._conn.execute(
                "UPDATE wakes SET status='acked', ack_json=? WHERE id=?",
                (json.dumps(decision, sort_keys=True), wake_id),
            )
            version = self._bump_version()
            payload = json.loads(row["payload_json"])
        return {"ok": True, "already_acked": False, "wake_id": wake_id,
                "version": version, "payload": payload}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
