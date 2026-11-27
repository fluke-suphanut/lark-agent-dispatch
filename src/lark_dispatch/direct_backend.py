"""Local review queue for the Lark WebSocket bot; no n8n dependency."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .runner import dispatch, validate_request
from .sensitive import SENSITIVE_RESULT
from .store import Store, utc_now


MESSAGE_ID = re.compile(r"^om_[A-Za-z0-9_-]{6,96}$")
RESULT_LIMIT = 1200


@dataclass(frozen=True)
class DirectConfig:
    allowed_open_id: str
    state_dir: Path
    repos: dict[str, str]
    orca_bin: str = "orca"

    @classmethod
    def from_env(cls) -> "DirectConfig":
        owner = os.environ.get("LARK_DISPATCH_ALLOWED_OPEN_ID", "")
        if not owner.startswith("ou_") or owner == "ou_owner":
            raise ValueError("Configure the real LARK_DISPATCH_ALLOWED_OPEN_ID")
        repo_file = Path(os.environ.get("LARK_DISPATCH_REPOS_FILE", "repos.json"))
        repos = json.loads(repo_file.read_text(encoding="utf-8"))
        if not isinstance(repos, dict) or not repos:
            raise ValueError("Repository allowlist is missing")
        for name, path in repos.items():
            if not isinstance(name, str) or not isinstance(path, str) or not Path(path).is_absolute():
                raise ValueError("Repository allowlist must use absolute paths")
        return cls(owner, Path(os.environ.get("LARK_DISPATCH_STATE_DIR", "state")).expanduser().resolve(), repos,
                   os.environ.get("LARK_DISPATCH_ORCA_BIN", "orca"))


class DirectTable:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=5)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.execute("""CREATE TABLE IF NOT EXISTS requests (
            request_id TEXT PRIMARY KEY, status TEXT NOT NULL, sender_open_id TEXT NOT NULL,
            repo TEXT NOT NULL, kind TEXT NOT NULL, task_text TEXT NOT NULL,
            approved_by TEXT, approved_at TEXT, started_at TEXT, worktree TEXT,
            error_code TEXT, created_at TEXT NOT NULL
        )""")
        self.connection.execute("CREATE TABLE IF NOT EXISTS received_messages (message_id TEXT PRIMARY KEY)")
        columns = {item[1] for item in self.connection.execute("PRAGMA table_info(requests)")}
        for name, definition in (
            ("result_text", "TEXT"),
            ("finished_at", "TEXT"),
            ("notified_at", "TEXT"),
            ("notification_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("last_notification_attempt_at", "TEXT"),
        ):
            if name not in columns:
                self.connection.execute(f"ALTER TABLE requests ADD COLUMN {name} {definition}")
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def row(self, request_id: str) -> dict[str, Any] | None:
        found = self.connection.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        return dict(found) if found else None

    def update_if_status(self, request_id: str, old_status: str, data: dict[str, Any]) -> bool:
        allowed = {"status", "started_at", "worktree", "error_code"}
        if not data or not set(data).issubset(allowed):
            raise ValueError("Unsupported status update")
        columns = ", ".join(f"{name}=?" for name in data)
        with self.connection:
            result = self.connection.execute(
                f"UPDATE requests SET {columns} WHERE request_id=? AND status=?",
                (*data.values(), request_id, old_status),
            )
        return result.rowcount == 1

    def pending_worktrees(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.connection.execute(
            "SELECT request_id, worktree FROM requests WHERE status='dispatched' AND worktree IS NOT NULL LIMIT 20"
        )]

    def finish(self, request_id: str, result_text: str, status: str = "finished") -> None:
        if status not in {"finished", "needs_review"}:
            raise ValueError("Invalid completion status")
        with self.connection:
            self.connection.execute(
                "UPDATE requests SET status=?, result_text=?, finished_at=? "
                "WHERE request_id=? AND status='dispatched'",
                (status, result_text, utc_now(), request_id),
            )

    def next_notification(self) -> dict[str, Any] | None:
        # One delivery per poll keeps retries bounded and avoids a burst after a long offline period.
        with self.connection:
            row = self.connection.execute(
                "SELECT request_id, status, result_text, worktree FROM requests "
                "WHERE status IN ('finished','needs_review') AND finished_at IS NOT NULL "
                "AND notified_at IS NULL AND notification_attempts < 3 "
                "AND (last_notification_attempt_at IS NULL OR "
                "last_notification_attempt_at <= datetime('now', '-60 seconds')) "
                "ORDER BY finished_at LIMIT 1"
            ).fetchone()
            if not row:
                return None
            self.connection.execute(
                "UPDATE requests SET notification_attempts=notification_attempts+1, "
                "last_notification_attempt_at=datetime('now') WHERE request_id=?",
                (row["request_id"],),
            )
        return dict(row)

    def acknowledge_notification(self, request_id: str) -> bool:
        with self.connection:
            updated = self.connection.execute(
                "UPDATE requests SET notified_at=? WHERE request_id=? "
                "AND status IN ('finished','needs_review') AND finished_at IS NOT NULL "
                "AND notified_at IS NULL AND notification_attempts > 0",
                (utc_now(), request_id),
            )
        return updated.rowcount == 1

    def process(self, request: dict[str, Any], config: DirectConfig) -> dict[str, Any]:
        action = request.get("action")
        if action == "ignore":
            return {"reply_text": ""}
        message_id = request.get("message_id")
        if request.get("sender_open_id") != config.allowed_open_id or not isinstance(message_id, str) or not MESSAGE_ID.fullmatch(message_id):
            raise ValueError("Unauthorized or invalid Lark message")
        if action not in {"new", "approve", "decline", "status", "chat", "help"}:
            raise ValueError("Unsupported Lark action")
        with self.connection:
            claimed = self.connection.execute("INSERT OR IGNORE INTO received_messages VALUES (?)", (message_id,))
            if claimed.rowcount == 0:
                return {"reply_text": "", "duplicate": True}
            if action == "new":
                row = {**request, "status": "approved", "approved_by": config.allowed_open_id,
                       "approved_at": utc_now()}
                validate_request(row, config)
                self.connection.execute(
                    "INSERT INTO requests (request_id,status,sender_open_id,repo,kind,task_text,created_at) VALUES (?,?,?,?,?,?,?)",
                    (request["request_id"], "pending_review", config.allowed_open_id,
                     request["repo"], request["kind"], request["task_text"], utc_now()),
                )
                return {"reply_text": request["reply_text"]}
            if action in {"approve", "decline", "status"}:
                request_id = request.get("request_id")
                if not isinstance(request_id, str) or not MESSAGE_ID.fullmatch(request_id):
                    raise ValueError("Invalid request ID")
                existing = self.row(request_id)
                if not existing or existing["sender_open_id"] != config.allowed_open_id:
                    return {"reply_text": "ไม่พบคำขอนี้"}
                if action == "status":
                    return {"reply_text": f"คำขอ {request_id}: {existing['status']}"}
                if existing["status"] != "pending_review":
                    return {"reply_text": f"คำขอ {request_id}: {existing['status']}"}
                status = "approved" if action == "approve" else "declined"
                self.connection.execute(
                    "UPDATE requests SET status=?, approved_by=?, approved_at=? WHERE request_id=? AND status='pending_review'",
                    (status, config.allowed_open_id if action == "approve" else None,
                     utc_now() if action == "approve" else None, request_id),
                )
                return {"reply_text": f"คำขอ {request_id}: {status}", "dispatch": action == "approve",
                        "request_id": request_id}
            if action == "chat":
                question = request.get("question")
                if not isinstance(question, str) or not question.strip() or len(question) > 2300:
                    raise ValueError("Invalid question")
                return {"reply_text": "", "question": question}
            return {"reply_text": request.get("reply_text", "")}


def handle(command: dict[str, Any], config: DirectConfig) -> dict[str, Any]:
    table = DirectTable(config.state_dir / "direct_requests.sqlite3")
    try:
        if command.get("op") == "process":
            return table.process(command.get("request", {}), config)
        if command.get("op") == "dispatch":
            request_id = command.get("request_id")
            if not isinstance(request_id, str) or not MESSAGE_ID.fullmatch(request_id):
                raise ValueError("Invalid request ID")
            row = table.row(request_id)
            if not row or row["status"] != "approved":
                return {"status": row["status"] if row else "missing"}
            store = Store(config.state_dir / "memory.sqlite3")
            try:
                dispatched = dispatch(config, row, table, store)
            finally:
                store.close()
            current = table.row(request_id)
            return {"status": current["status"], "worktree": current["worktree"] if dispatched else None}
        if command.get("op") == "poll_completions":
            pending = table.pending_worktrees()
            if pending:
                worktrees = read_orca_worktrees(config.orca_bin)
                for row in pending:
                    worktree = worktrees.get(row["worktree"])
                    if not worktree:
                        continue
                    agents = worktree.get("agents") or []
                    agent = next((item for item in agents if item.get("agentType") == "codex"), None)
                    if agent and agent.get("interrupted"):
                        table.finish(row["request_id"], "agent ถูกหยุดก่อนจบ กรุณาตรวจใน Orca", "needs_review")
                    elif agent and agent.get("state") == "done":
                        table.finish(row["request_id"], safe_result(agent.get("lastAssistantMessage")))
            notice = table.next_notification()
            if not notice:
                return {"notification": None}
            label = "agent จบรอบแล้ว" if notice["status"] == "finished" else "ต้องตรวจใน Orca"
            reply = f"คำขอ {notice['request_id']}: {label}\n{notice['result_text']}\nWorktree: {notice['worktree']}"
            return {"notification": {"request_id": notice["request_id"], "reply_text": reply}}
        if command.get("op") == "ack_completion":
            request_id = command.get("request_id")
            if not isinstance(request_id, str) or not MESSAGE_ID.fullmatch(request_id):
                raise ValueError("Invalid request ID")
            return {"acknowledged": table.acknowledge_notification(request_id)}
        raise ValueError("Unsupported operation")
    finally:
        table.close()


def safe_result(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return "ผลพร้อมตรวจใน Orca"
    normalized = value.strip()
    if SENSITIVE_RESULT.search(normalized):
        return "ผลอาจมีข้อมูลอ่อนไหว กรุณาตรวจใน Orca"
    if len(normalized) > RESULT_LIMIT:
        return normalized[:RESULT_LIMIT].rsplit(" ", 1)[0] + "… (ผลฉบับเต็มอยู่ใน Orca)"
    return normalized


def read_orca_worktrees(orca_bin: str) -> dict[str, dict[str, Any]]:
    try:
        result = subprocess.run([orca_bin, "worktree", "ps", "--limit", "100", "--json"],
                                capture_output=True, text=True, timeout=8, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Orca status timed out") from exc
    if result.returncode != 0 or len(result.stdout) > 2_000_000:
        raise ValueError("Orca status unavailable")
    parsed = json.loads(result.stdout)
    if not parsed.get("ok"):
        raise ValueError("Orca status unavailable")
    worktrees = parsed.get("result", {}).get("worktrees", [])
    return {item["path"]: item for item in worktrees if isinstance(item, dict) and isinstance(item.get("path"), str)}


def main() -> None:
    os.umask(0o077)
    try:
        config = DirectConfig.from_env()
        command = json.load(sys.stdin)
        result = handle(command, config)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(json.dumps({"error": type(exc).__name__}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
