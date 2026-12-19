"""SQLite storage for users, watch rules, deduplicated alerts, rate limits, and Stars payments."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat(timespec="seconds")


class RadarStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT DEFAULT '',
                    first_name TEXT DEFAULT '',
                    tier TEXT DEFAULT 'free',
                    pro_until TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS watches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    radar_type TEXT NOT NULL,
                    query TEXT NOT NULL,
                    params_json TEXT DEFAULT '{}',
                    active INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_watches_user ON watches(user_id, active);
                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id TEXT NOT NULL,
                    day_utc TEXT NOT NULL,
                    scans_used INTEGER DEFAULT 0,
                    PRIMARY KEY (user_id, day_utc)
                );
                CREATE TABLE IF NOT EXISTS sent_alerts (
                    user_id TEXT NOT NULL,
                    watch_id INTEGER NOT NULL,
                    item_hash TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, watch_id, item_hash)
                );
                CREATE TABLE IF NOT EXISTS payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    charge_id TEXT UNIQUE NOT NULL,
                    payload TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    def upsert_user(self, user_id: str, username: str = "", first_name: str = "") -> dict[str, Any]:
        uid = str(user_id).strip()
        now = _utc_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO users (user_id, username, first_name, tier, pro_until, created_at, updated_at)
                    VALUES (?, ?, ?, 'free', '', ?, ?)
                    """,
                    (uid, username, first_name, now, now),
                )
            else:
                conn.execute(
                    """
                    UPDATE users
                    SET username = CASE WHEN ? != '' THEN ? ELSE username END,
                        first_name = CASE WHEN ? != '' THEN ? ELSE first_name END,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (username, username, first_name, first_name, now, uid),
                )
        return self.get_user(uid)

    def get_user(self, user_id: str, admin_ids: tuple[str, ...] = ()) -> dict[str, Any]:
        uid = str(user_id).strip()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        if row is None:
            is_admin = uid in admin_ids
            return {
                "user_id": uid,
                "username": "",
                "first_name": "",
                "tier": "pro" if is_admin else "free",
                "is_pro": is_admin,
                "is_admin": is_admin,
                "pro_until": "",
            }
        pro_until = row["pro_until"] or ""
        is_pro = False
        if uid in admin_ids:
            is_pro = True
        elif row["tier"] == "pro" and pro_until:
            try:
                is_pro = datetime.fromisoformat(pro_until) > _utc_now()
            except ValueError:
                is_pro = False
        return {
            "user_id": uid,
            "username": row["username"] or "",
            "first_name": row["first_name"] or "",
            "tier": "pro" if is_pro else "free",
            "is_pro": is_pro,
            "is_admin": uid in admin_ids,
            "pro_until": pro_until if is_pro else "",
        }

    def grant_pro(
        self,
        user_id: str,
        days: int,
        *,
        provider: str,
        currency: str,
        amount: int,
        charge_id: str,
        payload: str = "",
    ) -> dict[str, Any]:
        uid = str(user_id).strip()
        self.upsert_user(uid)
        now = _utc_now()
        current = self.get_user(uid)
        base_dt = now
        if current["pro_until"]:
            try:
                existing_dt = datetime.fromisoformat(current["pro_until"])
                if existing_dt > now:
                    base_dt = existing_dt
            except ValueError:
                pass
        new_until = _utc_iso(base_dt + timedelta(days=max(1, int(days))))
        with self._connect() as conn:
            existing_pay = conn.execute(
                "SELECT id FROM payments WHERE charge_id = ?", (charge_id,)
            ).fetchone()
            if existing_pay is not None:
                return self.get_user(uid)
            conn.execute(
                """
                INSERT INTO payments (user_id, provider, currency, amount, charge_id, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uid, provider, currency, int(amount), charge_id, payload, _utc_iso(now)),
            )
            conn.execute(
                "UPDATE users SET tier = 'pro', pro_until = ?, updated_at = ? WHERE user_id = ?",
                (new_until, _utc_iso(now), uid),
            )
        return self.get_user(uid)

    def check_and_increment_scan(self, user_id: str, limit: int) -> tuple[bool, int, int]:
        uid = str(user_id).strip()
        day = _utc_now().strftime("%Y-%m-%d")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT scans_used FROM daily_usage WHERE user_id = ? AND day_utc = ?",
                (uid, day),
            ).fetchone()
            used = int(row["scans_used"]) if row else 0
            if used >= limit:
                return False, used, limit
            if row is None:
                conn.execute(
                    "INSERT INTO daily_usage (user_id, day_utc, scans_used) VALUES (?, ?, 1)",
                    (uid, day),
                )
            else:
                conn.execute(
                    "UPDATE daily_usage SET scans_used = scans_used + 1 WHERE user_id = ? AND day_utc = ?",
                    (uid, day),
                )
            return True, used + 1, limit

    def get_scans_used_today(self, user_id: str) -> int:
        uid = str(user_id).strip()
        day = _utc_now().strftime("%Y-%m-%d")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT scans_used FROM daily_usage WHERE user_id = ? AND day_utc = ?",
                (uid, day),
            ).fetchone()
        return int(row["scans_used"]) if row else 0

    def add_watch(
        self,
        user_id: str,
        radar_type: str,
        query: str,
        params: dict[str, Any] | None = None,
        max_watches: int = 1,
    ) -> dict[str, Any]:
        uid = str(user_id).strip()
        self.upsert_user(uid)
        existing = self.list_watches(uid)
        if len(existing) >= max_watches:
            raise ValueError(
                f"Watch limit reached ({len(existing)}/{max_watches}). Upgrade to Pro for up to 10 active radars."
            )
        clean_q = query.strip()[:120]
        params_str = json.dumps(params or {}, ensure_ascii=False)
        now = _utc_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO watches (user_id, radar_type, query, params_json, active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (uid, radar_type, clean_q, params_str, now),
            )
            wid = int(cur.lastrowid)
        return {
            "id": wid,
            "user_id": uid,
            "radar_type": radar_type,
            "query": clean_q,
            "params": params or {},
            "created_at": now,
        }

    def list_watches(self, user_id: str) -> list[dict[str, Any]]:
        uid = str(user_id).strip()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM watches WHERE user_id = ? AND active = 1 ORDER BY id DESC",
                (uid,),
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "id": int(r["id"]),
                    "user_id": r["user_id"],
                    "radar_type": r["radar_type"],
                    "query": r["query"],
                    "params": json.loads(r["params_json"] or "{}"),
                    "created_at": r["created_at"],
                }
            )
        return out

    def list_all_active_watches(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM watches WHERE active = 1 ORDER BY user_id, id"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "user_id": r["user_id"],
                "radar_type": r["radar_type"],
                "query": r["query"],
                "params": json.loads(r["params_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def delete_watch(self, user_id: str, watch_id: int) -> bool:
        uid = str(user_id).strip()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE watches SET active = 0 WHERE id = ? AND user_id = ? AND active = 1",
                (int(watch_id), uid),
            )
            return cur.rowcount > 0

    @staticmethod
    def item_hash(item: dict[str, Any]) -> str:
        key_fields = (
            str(item.get("id") or "")
            + "|"
            + str(item.get("title") or "")
            + "|"
            + str(item.get("url") or "")
            + "|"
            + str(item.get("subtitle") or "")
        )
        return hashlib.sha256(key_fields.encode("utf-8")).hexdigest()[:24]

    def filter_unseen_and_mark(
        self, user_id: str, watch_id: int, items: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        uid = str(user_id).strip()
        now = _utc_iso()
        fresh: list[dict[str, Any]] = []
        with self._connect() as conn:
            for item in items:
                h = self.item_hash(item)
                exists = conn.execute(
                    "SELECT 1 FROM sent_alerts WHERE user_id = ? AND watch_id = ? AND item_hash = ?",
                    (uid, int(watch_id), h),
                ).fetchone()
                if exists is None:
                    conn.execute(
                        "INSERT INTO sent_alerts (user_id, watch_id, item_hash, sent_at) VALUES (?, ?, ?, ?)",
                        (uid, int(watch_id), h, now),
                    )
                    fresh.append(item)
        return fresh
