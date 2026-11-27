from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import Config
from .n8n import N8nDataTable, N8nError
from .store import Store, utc_now


REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,100}$")
KINDS = {"inspect", "draft"}
MAX_TASK_CHARS = 2000


def validate_request(row: dict[str, Any], config: Config) -> tuple[str, str, str, str]:
    request_id = row.get("request_id")
    repo = row.get("repo")
    kind = row.get("kind")
    task = row.get("task_text")
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise ValueError("Invalid request ID")
    if row.get("status") != "approved":
        raise ValueError("Request was not approved")
    if row.get("sender_open_id") != config.allowed_open_id or row.get("approved_by") != config.allowed_open_id:
        raise ValueError("Sender or reviewer is not the configured Lark user")
    if not isinstance(row.get("approved_at"), str) or not row["approved_at"]:
        raise ValueError("Approval timestamp is missing")
    if repo not in config.repos or not Path(config.repos[repo]).is_dir():
        raise ValueError("Repository is outside the allowlist")
    if kind not in KINDS:
        raise ValueError("Unsupported command kind")
    if not isinstance(task, str) or not (1 <= len(task.strip()) <= MAX_TASK_CHARS):
        raise ValueError("Task text is empty or too long")
    return request_id, repo, kind, task.strip()


def task_file(config: Config, request_id: str, repo: str, kind: str, task: str) -> Path:
    task_dir = config.state_dir / "tasks"
    task_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = task_dir / f"{request_id}.md"
    if path.exists():
        raise FileExistsError("Task file already exists; refusing a duplicate dispatch")
    content = (
        f"# Reviewed Lark request {request_id}\n\n"
        f"Repository: {repo}\nKind: {kind}\n\n"
        "The request was reviewed by the configured Lark user before dispatch. "
        "Work only in this repository and follow its AGENTS.md/CLAUDE.md. "
        "Produce a reviewable result. Do not merge, deploy, change server state, "
        "call production APIs, access shared servers, or alter GPU workloads. "
        "If those are necessary, prepare a plan and stop for the existing human approval gate. "
        "Your final response may be delivered to the owner's private Lark DM; keep it concise "
        "and exclude credentials, personal identifiers, and document excerpts.\n\n"
        "## Request\n\n" + task + "\n"
    )
    with path.open("x", encoding="utf-8") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(content)
    return path


def orca_command(config: Config, request_id: str, repo: str, kind: str, path: Path) -> list[str]:
    digest = hashlib.sha256(request_id.encode("ascii")).hexdigest()[:12]
    prompt = (
        f"Read {path} and complete the reviewed {kind} request. "
        "Follow repository rules. Leave a reviewable result and stop before any merge, "
        "deployment, server access, or GPU action."
    )
    return [
        config.orca_bin,
        "worktree",
        "create",
        "--repo",
        f"path:{config.repos[repo]}",
        "--name",
        f"lark-{digest}",
        "--no-parent",
        "--agent",
        "codex",
        "--setup",
        "skip",
        "--prompt",
        prompt,
        "--json",
    ]


def dispatch(config: Config, row: dict[str, Any], table: N8nDataTable, store: Store) -> bool:
    request_id, repo, kind, task = validate_request(row, config)
    if not table.update_if_status(request_id, "approved", {"status": "dispatching", "started_at": utc_now()}):
        return False
    path: Path | None = None
    try:
        path = task_file(config, request_id, repo, kind, task)
        command = orca_command(config, request_id, repo, kind, path)
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"Orca exited with status {result.returncode}")
        response = json.loads(result.stdout)
        if not response.get("ok"):
            raise RuntimeError("Orca did not accept the worktree request")
        value = response.get("result", {})
        worktree = value.get("path") or value.get("worktree", {}).get("path")
        if not isinstance(worktree, str) or not worktree:
            raise RuntimeError("Orca returned no worktree path")
        store.record_task(request_id, repo, "dispatched", worktree)
        store.remember(request_id, repo, task[:180], worktree)
        table.update_if_status(request_id, "dispatching", {"status": "dispatched", "worktree": worktree})
        return True
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        store.record_task(request_id, repo, "needs_review")
        table.update_if_status(request_id, "dispatching", {"status": "needs_review", "error_code": type(exc).__name__})
        return False


def run_once(config: Config) -> int:
    config.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = config.state_dir / "runner.lock"
    with lock_path.open("a+", encoding="utf-8") as lock:
        os.fchmod(lock.fileno(), 0o600)
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        table = N8nDataTable(config.n8n_url, config.n8n_api_key, config.table_id)
        store = Store(config.state_dir / "memory.sqlite3")
        try:
            count = 0
            for row in table.approved(limit=20):
                try:
                    count += int(dispatch(config, row, table, store))
                except ValueError:
                    # Invalid rows cannot start agents. Leave them for manual inspection.
                    continue
            return count
        finally:
            store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Dispatch reviewed Lark requests to Orca")
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    parser.add_argument("--search", metavar="TEXT", help="Search local Lark task memory")
    args = parser.parse_args()
    try:
        config = Config.from_env()
        if args.search is not None:
            store = Store(config.state_dir / "memory.sqlite3")
            try:
                for request_id, repo, summary, worktree in store.search(args.search):
                    print(json.dumps({"request_id": request_id, "repo": repo, "summary": summary, "worktree": worktree}, ensure_ascii=False))
            finally:
                store.close()
        else:
            print(f"dispatched={run_once(config)}")
    except (ValueError, N8nError, OSError) as exc:
        print(f"lark-dispatch-runner: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
