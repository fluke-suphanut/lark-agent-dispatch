from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS task_audit (
                request_id TEXT PRIMARY KEY,
                repo TEXT NOT NULL,
                status TEXT NOT NULL,
                worktree TEXT,
                updated_at TEXT NOT NULL
            )"""
        )
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS memory (
                request_id TEXT PRIMARY KEY,
                repo TEXT NOT NULL,
                summary TEXT NOT NULL,
                worktree TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        self.connection.commit()

    def record_task(self, request_id: str, repo: str, status: str, worktree: str | None = None) -> None:
        self.connection.execute(
            """INSERT INTO task_audit (request_id, repo, status, worktree, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(request_id) DO UPDATE SET
                 status=excluded.status, worktree=excluded.worktree, updated_at=excluded.updated_at""",
            (request_id, repo, status, worktree, utc_now()),
        )
        self.connection.commit()

    def remember(self, request_id: str, repo: str, summary: str, worktree: str | None) -> None:
        self.connection.execute(
            """INSERT OR REPLACE INTO memory (request_id, repo, summary, worktree, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (request_id, repo, summary, worktree, utc_now()),
        )
        self.connection.commit()

    def search(self, text: str, limit: int = 10) -> list[tuple[str, str, str, str | None]]:
        cursor = self.connection.execute(
            """SELECT request_id, repo, summary, worktree FROM memory
               WHERE summary LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT ?""",
            ("%" + text.replace("%", "\\%").replace("_", "\\_") + "%", limit),
        )
        return cursor.fetchall()

    def close(self) -> None:
        self.connection.close()
