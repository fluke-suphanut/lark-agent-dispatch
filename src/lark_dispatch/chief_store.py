from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

from .chief_domain import (
    CHIEF_RESULTS, OWNER_COMMANDS, PENDING_SATISFIED_BY_TRIGGER, SUBTASK_REPORTS, UNPROMPTED, FINAL_PLAN, Approve,
    Ask, ChiefResult, Inform, NewPlan, Notify, Outcome, OwnerCommand, Pending, Plan, PlanBody, PlanState, Reply,
    RequestDraft, RequestScopeJudgment, StartPlan, StopAgents, Subtask, SubtaskReport, SubtaskSpec, SubtaskState,
    Unprompted, Verdict, decide, due_timers, inform, message_uuid, open_plan,
)

STAMP = "%Y-%m-%dT%H:%M:%SZ"
RETRY_AFTER = timedelta(minutes=1)
RETRY_CAP = timedelta(minutes=60)
REPEAT_AFTER = timedelta(hours=1)
REPEAT_LABEL = "[ส่งซ้ำ] "

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    plan_id INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL, state TEXT NOT NULL,
    pending TEXT, reason TEXT NOT NULL DEFAULT '', instruction TEXT NOT NULL, created_at TEXT NOT NULL,
    state_changed_at TEXT NOT NULL, final_decision_at TEXT, last_reminder_at TEXT,
    approved_revision INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS plan_revisions (
    plan_id INTEGER NOT NULL, revision INTEGER NOT NULL, body_json TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (plan_id, revision)
);
CREATE TABLE IF NOT EXISTS subtasks (
    plan_id INTEGER NOT NULL, subtask_no INTEGER NOT NULL, state TEXT NOT NULL, prior_state TEXT,
    correction_rounds INTEGER NOT NULL DEFAULT 0, depends_on_json TEXT NOT NULL, repo TEXT NOT NULL,
    title TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (plan_id, subtask_no)
);
CREATE TABLE IF NOT EXISTS subtask_verdicts (
    verdict_id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, revision INTEGER NOT NULL,
    subtask_no INTEGER NOT NULL, round INTEGER NOT NULL, verdict TEXT NOT NULL, verifier TEXT NOT NULL DEFAULT '',
    degraded INTEGER NOT NULL DEFAULT 0, work_ref TEXT NOT NULL DEFAULT '', evidence_ref TEXT NOT NULL DEFAULT '',
    event_id TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, revision INTEGER NOT NULL,
    event TEXT NOT NULL, from_state TEXT, to_state TEXT, detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subtask_audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, revision INTEGER NOT NULL,
    subtask_no INTEGER NOT NULL, from_state TEXT NOT NULL, to_state TEXT NOT NULL, cause TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    uuid TEXT PRIMARY KEY, plan_id INTEGER NOT NULL, revision INTEGER NOT NULL, kind TEXT NOT NULL,
    text TEXT NOT NULL, created_at TEXT NOT NULL, first_attempt_at TEXT, last_attempt_at TEXT, sent_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS received_messages (message_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS chief_requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id INTEGER NOT NULL, revision INTEGER NOT NULL,
    kind TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL, done_at TEXT
);
"""


STALE_REQUEST = {"ok": False, "event": "stale_request", "refusal": "request is not open"}


@dataclass(frozen=True)
class OwnerMessage:
    """A Lark message from the Owner, applied once per message_id. A refusal is replied to the Owner."""
    message_id: str
    command: OwnerCommand


@dataclass(frozen=True)
class ChiefAnswer:
    """Chief's answer to one chief_requests row, applied only while that row is the plan's newest open
    draft or scope request and its kind suits the result."""
    request_id: int
    result: ChiefResult


@dataclass(frozen=True)
class AgentReport:
    """A subtask event from an agent or the verifier, applied once per event_id."""
    event_id: str
    event: SubtaskReport


Input = Union[OwnerMessage, ChiefAnswer, AgentReport, Unprompted]


class StaleVersion(RuntimeError):
    pass


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(STAMP)


def unstamp(value: Optional[str]) -> Optional[datetime]:
    return datetime.strptime(value, STAMP).replace(tzinfo=timezone.utc) if value else None


def _command(item: Input) -> Any:
    if isinstance(item, OwnerMessage) and isinstance(item.command, OWNER_COMMANDS):
        return item.command
    if isinstance(item, ChiefAnswer) and isinstance(item.result, CHIEF_RESULTS):
        return item.result
    if isinstance(item, AgentReport) and isinstance(item.event, SUBTASK_REPORTS):
        return item.event
    if isinstance(item, UNPROMPTED):
        return item
    raise ValueError("Not a deliverable Chief input")


def _delivery_key(item: Input) -> Optional[str]:
    if isinstance(item, OwnerMessage):
        return item.message_id
    if isinstance(item, AgentReport):
        return f"event:{item.event_id}"
    return None


class ChiefStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.executescript(SCHEMA)

    def close(self) -> None:
        self.connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        self.connection.execute("BEGIN")
        try:
            yield
        finally:
            self.connection.execute("ROLLBACK")

    def plan(self, plan_id: int) -> Optional[Plan]:
        loaded = self._load(plan_id)
        return loaded[0] if loaded else None

    def subtasks(self, plan_id: int) -> Tuple[Subtask, ...]:
        rows = self.connection.execute(
            "SELECT * FROM subtasks WHERE plan_id=? ORDER BY subtask_no", (plan_id,)).fetchall()
        return tuple(Subtask(r["subtask_no"], SubtaskState(r["state"]), r["repo"], r["title"],
                             tuple(json.loads(r["depends_on_json"])), r["correction_rounds"],
                             SubtaskState(r["prior_state"]) if r["prior_state"] else None, r["reason"])
                     for r in rows)

    def open_plans(self) -> List[Plan]:
        marks = ",".join("?" * len(FINAL_PLAN))
        rows = self.connection.execute(
            f"SELECT plan_id FROM plans WHERE state NOT IN ({marks}) ORDER BY plan_id",
            tuple(s.value for s in FINAL_PLAN)).fetchall()
        return [self.plan(r["plan_id"]) for r in rows]

    def request(self, request_id: int) -> Optional[Dict[str, Any]]:
        row = self.connection.execute("SELECT * FROM chief_requests WHERE request_id=?", (request_id,)).fetchone()
        return {**dict(row), "payload": json.loads(row["payload_json"])} if row else None

    def _load(self, plan_id: int) -> Optional[Tuple[Plan, int]]:
        row = self.connection.execute("SELECT * FROM plans WHERE plan_id=?", (plan_id,)).fetchone()
        if not row:
            return None
        plan = Plan(row["plan_id"], row["revision"], PlanState(row["state"]), unstamp(row["state_changed_at"]),
                    Pending(row["pending"]) if row["pending"] else None, row["reason"],
                    unstamp(row["final_decision_at"]), unstamp(row["last_reminder_at"]), row["approved_revision"])
        return plan, row["version"]

    def _bodies(self, plan_id: int) -> Dict[int, PlanBody]:
        bodies = {}
        for row in self.connection.execute("SELECT revision, body_json FROM plan_revisions WHERE plan_id=?",
                                           (plan_id,)):
            body = json.loads(row["body_json"])
            bodies[row["revision"]] = PlanBody(body["goal"], tuple(body["acceptance"]), tuple(
                SubtaskSpec(s["repo"], s["title"], tuple(s["depends_on"])) for s in body["subtasks"]))
        return bodies

    def _is_current_request(self, answer: ChiefAnswer) -> bool:
        plan_id = answer.result.plan_id
        row = self.connection.execute(
            "SELECT kind FROM chief_requests WHERE request_id=? AND plan_id=? AND status='open' AND request_id="
            "(SELECT MAX(request_id) FROM chief_requests WHERE plan_id=? AND kind IN ('draft','scope') "
            "AND status='open')", (answer.request_id, plan_id, plan_id)).fetchone()
        return row is not None and Pending(row["kind"]) in PENDING_SATISFIED_BY_TRIGGER[answer.result.trigger]

    def apply(self, item: Input, now: datetime) -> Dict[str, Any]:
        command = _command(item)
        with self._transaction():
            key = _delivery_key(item)
            if key is not None and self.connection.execute(
                    "INSERT OR IGNORE INTO received_messages VALUES (?)", (key,)).rowcount == 0:
                return {"duplicate": True}
            if isinstance(item, ChiefAnswer) and not self._is_current_request(item):
                return dict(STALE_REQUEST)
            if isinstance(command, Ask):
                return {"question": command.text}
            if isinstance(command, NewPlan):
                plan_id = self.connection.execute(
                    "INSERT INTO plans (revision,state,pending,instruction,created_at,state_changed_at) "
                    "VALUES (0,?,?,?,?,?)",
                    (PlanState.DRAFTING.value, Pending.DRAFT.value, command.text, stamp(now), stamp(now))).lastrowid
                before, version, old = self._load(plan_id)[0], 0, ()
                outcome = open_plan(plan_id, command.text, now)
            elif isinstance(command, Inform):
                before, version, old = None, 0, ()
                outcome = inform(command)
            else:
                loaded = self._load(command.plan_id)
                before, version = loaded if loaded else (None, 0)
                old = self.subtasks(before.plan_id) if before else ()
                outcome = decide(before, old, command, now,
                                 self._bodies(command.plan_id) if isinstance(command, Approve) else None)
            self._persist(before, version, old, outcome, item, now)
        plan = outcome.plan
        return {"ok": outcome.ok, "event": outcome.event, "plan_id": plan.plan_id if plan else None,
                "revision": plan.revision if plan else None, "state": plan.state.value if plan else None,
                "refusal": outcome.effects[0].text if not outcome.ok else None}

    def _persist(self, before: Optional[Plan], version: int, old: Tuple[Subtask, ...], outcome: Outcome,
                 item: Input, now: datetime) -> None:
        plan = outcome.plan
        db = self.connection
        if outcome.ok and plan is not None and plan != before:
            changed = db.execute(
                "UPDATE plans SET revision=?, state=?, pending=?, reason=?, state_changed_at=?, "
                "final_decision_at=?, last_reminder_at=?, approved_revision=?, version=version+1 "
                "WHERE plan_id=? AND version=?",
                (plan.revision, plan.state.value, plan.pending.value if plan.pending else None, plan.reason,
                 stamp(plan.state_changed_at), plan.final_decision_at and stamp(plan.final_decision_at),
                 plan.last_reminder_at and stamp(plan.last_reminder_at), plan.approved_revision, plan.plan_id,
                 version)).rowcount
            if changed != 1:
                raise StaleVersion(f"Plan {plan.plan_id} changed during the command")
        if outcome.body is not None:
            db.execute("INSERT INTO plan_revisions VALUES (?,?,?,?)", (
                plan.plan_id, plan.revision, json.dumps(asdict(outcome.body), ensure_ascii=False), stamp(now)))
        if outcome.ok and outcome.subtasks != old:
            self._sync_subtasks(plan.plan_id, old, outcome.subtasks)
        if outcome.ok:
            self._audit_subtasks(plan, outcome, now)
        if outcome.ok and isinstance(item, AgentReport) and isinstance(item.event, Verdict):
            verdict, record = item.event, item.event.record
            db.execute("INSERT INTO subtask_verdicts (plan_id,revision,subtask_no,round,verdict,verifier,degraded,"
                       "work_ref,evidence_ref,event_id,recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                           plan.plan_id, plan.revision, verdict.subtask_no, verdict.judged_round,
                           verdict.trigger.value, record.verifier, int(record.degraded), record.work_ref,
                           record.evidence_ref, item.event_id, stamp(now)))
        db.execute("INSERT INTO audit_events (plan_id,revision,event,from_state,to_state,detail,created_at) "
                   "VALUES (?,?,?,?,?,?,?)", (
                       plan.plan_id if plan else 0, plan.revision if plan else 0, outcome.event,
                       before.state.value if before else None, plan.state.value if plan else None,
                       outcome.detail, stamp(now)))
        if outcome.ok and before is not None and before.pending is not None:
            if isinstance(item, ChiefAnswer):
                status, which, args = "done", "request_id=?", (item.request_id,)
            else:
                status, which, args = "cancelled", "plan_id=? AND kind IN ('draft','scope') AND status='open'", (
                    plan.plan_id,)
            db.execute(f"UPDATE chief_requests SET status=?, done_at=? WHERE {which}", (status, stamp(now), *args))
        if outcome.ok or isinstance(item, OwnerMessage):
            for effect in outcome.effects:
                self._record(effect, plan, now)

    def _sync_subtasks(self, plan_id: int, old: Tuple[Subtask, ...], new: Tuple[Subtask, ...]) -> None:
        before = {s.no: s for s in old}
        for no in set(before) - {s.no for s in new}:
            self.connection.execute("DELETE FROM subtasks WHERE plan_id=? AND subtask_no=?", (plan_id, no))
        for s in new:
            if before.get(s.no) != s:
                self.connection.execute(
                    "INSERT OR REPLACE INTO subtasks VALUES (?,?,?,?,?,?,?,?,?)",
                    (plan_id, s.no, s.state.value, s.prior_state.value if s.prior_state else None, s.rounds,
                     json.dumps(list(s.depends_on)), s.repo, s.title, s.reason))

    def _audit_subtasks(self, plan: Plan, outcome: Outcome, now: datetime) -> None:
        for edge in outcome.edges:
            cause = f"{outcome.event}: {edge.reason}" if edge.target is SubtaskState.SKIPPED else outcome.event
            self.connection.execute(
                "INSERT INTO subtask_audit_events (plan_id,revision,subtask_no,from_state,to_state,cause,"
                "created_at) VALUES (?,?,?,?,?,?,?)",
                (plan.plan_id, plan.revision, edge.no, edge.source.value, edge.target.value, cause, stamp(now)))

    def _record(self, effect: Any, plan: Optional[Plan], now: datetime) -> None:
        plan_id, revision = (plan.plan_id, plan.revision) if plan else (0, 0)
        if isinstance(effect, (Reply, Notify)):
            seq = self.connection.execute(
                "SELECT COUNT(*) FROM outbox WHERE plan_id=? AND revision=? AND kind=?",
                (plan_id, revision, effect.kind)).fetchone()[0] + 1
            self.connection.execute(
                "INSERT INTO outbox (uuid,plan_id,revision,kind,text,created_at) VALUES (?,?,?,?,?,?)",
                (message_uuid(plan_id, revision, effect.kind, seq), plan_id, revision, effect.kind,
                 effect.text, stamp(now)))
            return
        kind, payload = {
            RequestDraft: lambda e: ("draft", {"mode": e.mode, "text": e.text}),
            RequestScopeJudgment: lambda e: ("scope", {"text": e.text}),
            StopAgents: lambda e: ("stop", {}),
            StartPlan: lambda e: ("start", {}),
        }[type(effect)](effect)
        self.connection.execute(
            "INSERT INTO chief_requests (plan_id,revision,kind,payload_json,created_at) VALUES (?,?,?,?,?)",
            (plan_id, revision, kind, json.dumps(payload, ensure_ascii=False), stamp(now)))

    def tick(self, now: datetime) -> List[Dict[str, Any]]:
        return [self.apply(timer, now) for timer in due_timers(self.open_plans(), now)]

    def next_outbox(self, now: datetime) -> Optional[Dict[str, str]]:
        """Lark dedupes a repeated uuid within an hour."""
        with self._transaction():
            row = self.connection.execute(
                "SELECT * FROM outbox WHERE sent_at IS NULL ORDER BY rowid LIMIT 1").fetchone()
            if not row or (row["last_attempt_at"] and unstamp(row["last_attempt_at"])
                           + min(RETRY_CAP, RETRY_AFTER * 2 ** min(row["attempts"] - 1, 6)) > now):
                return None
            self.connection.execute(
                "UPDATE outbox SET attempts=attempts+1, first_attempt_at=COALESCE(first_attempt_at, ?), "
                "last_attempt_at=? WHERE uuid=?", (stamp(now), stamp(now), row["uuid"]))
        repeated = row["first_attempt_at"] and now - unstamp(row["first_attempt_at"]) >= REPEAT_AFTER
        return {"uuid": row["uuid"], "kind": row["kind"], "text": (REPEAT_LABEL if repeated else "") + row["text"]}

    def ack_outbox(self, uuid: str, now: datetime) -> bool:
        with self._transaction():
            return self.connection.execute(
                "UPDATE outbox SET sent_at=? WHERE uuid=? AND sent_at IS NULL AND attempts > 0",
                (stamp(now), uuid)).rowcount == 1
