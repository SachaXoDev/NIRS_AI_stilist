"""Аккаунты, сессии, переписка и избранное — таблицы в той же SQLite-базе, что и `AppStore`.

Пароль хранится только в виде хеша, пропуск (токен сессии) — только в виде SHA-256:
по содержимому базы нельзя ни войти, ни восстановить пароль.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UserRecord:
    id: str
    email: str
    name: str
    role: str
    password_hash: str
    created_at: float


@dataclass(frozen=True)
class SessionRecord:
    user_id: str
    kind: str  # "account" | "guest"
    expires_at: float


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AccountStore:
    """Работает поверх соединения `AppStore`: одна база, один замок."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.Lock) -> None:
        self._conn = conn
        self._lock = lock
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id            TEXT PRIMARY KEY,
                    email         TEXT NOT NULL UNIQUE,
                    name          TEXT NOT NULL,
                    role          TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at    REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id    TEXT NOT NULL,
                    kind       TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_user ON sessions (user_id);
                CREATE TABLE IF NOT EXISTS chats (
                    user_id    TEXT NOT NULL,
                    id         TEXT NOT NULL,
                    saved_at   INTEGER NOT NULL,
                    payload    TEXT NOT NULL,
                    PRIMARY KEY (user_id, id)
                );
                CREATE TABLE IF NOT EXISTS saved_outfits (
                    user_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    # --- пользователи ---------------------------------------------------------------

    @staticmethod
    def _user(row: tuple | None) -> UserRecord | None:
        return UserRecord(*row) if row else None

    _USER_COLUMNS = "id, email, name, role, password_hash, created_at"

    def count_users(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def get_user(self, user_id: str) -> UserRecord | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._USER_COLUMNS} FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        return self._user(row)

    def get_user_by_email(self, email: str) -> UserRecord | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._USER_COLUMNS} FROM users WHERE email = ?", (email,)
            ).fetchone()
        return self._user(row)

    def list_users(self) -> list[UserRecord]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._USER_COLUMNS} FROM users ORDER BY created_at, id"
            ).fetchall()
        return [UserRecord(*row) for row in rows]

    def create_user(self, user: UserRecord) -> bool:
        """False — почта или id уже заняты."""
        with self._lock:
            try:
                self._conn.execute(
                    f"INSERT INTO users ({self._USER_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)",
                    (user.id, user.email, user.name, user.role, user.password_hash, user.created_at),
                )
            except sqlite3.IntegrityError:
                self._conn.rollback()
                return False
            self._conn.commit()
        return True

    def delete_user(self, user_id: str) -> None:
        """Удалить аккаунт вместе с его сессиями, перепиской и избранным."""
        with self._lock:
            for table in ("sessions", "chats", "saved_outfits"):
                self._conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._conn.commit()

    def set_role(self, user_id: str, role: str) -> bool:
        with self._lock:
            changed = self._conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id)).rowcount
            self._conn.commit()
        return bool(changed)

    # --- сессии ---------------------------------------------------------------------

    def create_session(self, token: str, user_id: str, kind: str, ttl_s: float) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            self._conn.execute(
                "INSERT INTO sessions (token_hash, user_id, kind, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                (token_digest(token), user_id, kind, now, now + ttl_s),
            )
            self._conn.commit()

    def get_session(self, token: str) -> SessionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT user_id, kind, expires_at FROM sessions WHERE token_hash = ?", (token_digest(token),)
            ).fetchone()
        if row is None or row[2] <= time.time():
            return None
        return SessionRecord(*row)

    def delete_session(self, token: str) -> SessionRecord | None:
        """Удалить сессию и вернуть её, если она была."""
        digest = token_digest(token)
        with self._lock:
            row = self._conn.execute(
                "SELECT user_id, kind, expires_at FROM sessions WHERE token_hash = ?", (digest,)
            ).fetchone()
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
            self._conn.commit()
        return SessionRecord(*row) if row else None

    # --- переписка ------------------------------------------------------------------

    def list_chats(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM chats WHERE user_id = ? ORDER BY saved_at DESC, id", (user_id,)
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def count_chats(self, user_id: str) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM chats WHERE user_id = ?", (user_id,)).fetchone()[0]

    def has_chat(self, user_id: str, chat_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM chats WHERE user_id = ? AND id = ?", (user_id, chat_id)
            ).fetchone()
        return row is not None

    def put_chat(self, user_id: str, chat_id: str, payload: dict[str, Any]) -> None:
        """Порядок выдачи — по времени сохранения на сервере: `updatedAt` интерфейса — это
        подпись для человека («14:05», «Только что»), сортировать по ней нельзя."""
        encoded = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO chats (user_id, id, saved_at, payload) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id, id) DO UPDATE SET saved_at = excluded.saved_at, payload = excluded.payload",
                (user_id, chat_id, time.time_ns(), encoded),
            )
            self._conn.commit()

    def delete_chat(self, user_id: str, chat_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM chats WHERE user_id = ? AND id = ?", (user_id, chat_id))
            self._conn.commit()

    # --- избранное ------------------------------------------------------------------

    def get_saved_outfits(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM saved_outfits WHERE user_id = ?", (user_id,)).fetchone()
        return json.loads(row[0]) if row else []

    def put_saved_outfits(self, user_id: str, outfits: list[dict[str, Any]]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO saved_outfits (user_id, payload) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET payload = excluded.payload",
                (user_id, json.dumps(outfits, ensure_ascii=False)),
            )
            self._conn.commit()
