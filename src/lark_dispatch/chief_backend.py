from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Optional, Union

from .chief_domain import (
    SENSITIVE_TEXT, Block, Commit, Corrected, DraftFailed, DraftReady, Edit, Fail, InfoKind, Inform, LegacyStatus,
    NewPlan, Parsed, Pass, PlanBody, Reconcile, Revise, ScopeExpansion, ScopeIn, ScopeOut, Start, Status,
    SubtaskSpec, SubtaskState, Uncertain, Unverifiable, Verdict, VerdictRecord, open_plans_text, parse_command,
    plan_ref, status_text,
)
from .chief_store import STALE_REQUEST, AgentReport, ChiefAnswer, ChiefStore, OwnerMessage
from .direct_backend import MESSAGE_ID, DirectConfig
from .sensitive import SENSITIVE_RESULT

TEXT_LIMIT = 2300
MAX_SUBTASKS = 20
IN_FLIGHT = ("pending_review", "approved", "dispatching", "dispatched")
SUBTASK_EVENTS = {"started": Start, "committed": Commit, "corrected": Corrected, "blocked": Block,
                  "uncertain": Uncertain, "reconciled": Reconcile, "scope_expansion": ScopeExpansion}
VERDICTS = {"pass": Pass, "fail": Fail, "unverifiable": Unverifiable}


def _legacy(config: DirectConfig) -> Optional[sqlite3.Connection]:
    path = config.state_dir / "direct_requests.sqlite3"
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5) if path.exists() else None


def cutover_check(config: DirectConfig) -> Dict[str, Any]:
    try:
        connection = _legacy(config)
        if connection is None:
            return {"ok": True, "in_flight": {}}
        try:
            marks = ",".join("?" * len(IN_FLIGHT))
            in_flight = dict(connection.execute(
                f"SELECT status, COUNT(*) FROM requests WHERE status IN ({marks}) GROUP BY status",
                IN_FLIGHT).fetchall())
            in_flight.update({f"{status}_unnotified": count for status, count in connection.execute(
                "SELECT status, COUNT(*) FROM requests WHERE status IN ('finished','needs_review') "
                "AND notified_at IS NULL AND notification_attempts < 3 "
                "AND NOT (status='needs_review' AND finished_at IS NULL AND error_code IS NOT NULL) "
                "GROUP BY status")})
        finally:
            connection.close()
    except sqlite3.Error as exc:
        if not (isinstance(exc, sqlite3.OperationalError) and str(exc).startswith("no such table")):
            return {"ok": False, "in_flight": {}, "error": f"legacy database unreadable: {type(exc).__name__}"}
        in_flight = {}
    return {"ok": not in_flight, "in_flight": in_flight}


def _legacy_status(config: DirectConfig, request_id: str) -> str:
    connection = _legacy(config)
    row = None
    if connection is not None:
        try:
            row = connection.execute("SELECT status FROM requests WHERE request_id=?", (request_id,)).fetchone()
        except sqlite3.OperationalError:
            pass
        finally:
            connection.close()
    return f"คำขอเดิม {request_id}: {row[0]} (ระบบเดิม ยังไม่ผ่านการตรวจอิสระ)" if row else "ไม่พบคำขอนี้"


def _status(store: ChiefStore, config: DirectConfig, query: Union[Status, LegacyStatus]) -> str:
    if isinstance(query, LegacyStatus):
        return _legacy_status(config, query.message_id)
    with store.snapshot():
        if query.plan_id is not None:
            plan = store.plan(query.plan_id)
            return status_text(plan, store.subtasks(plan.plan_id)) if plan else f"ไม่พบ {plan_ref(query.plan_id)}"
        return open_plans_text((plan, store.subtasks(plan.plan_id)) for plan in store.open_plans())


def _resolve(store: ChiefStore, config: DirectConfig, parsed: Parsed):
    if isinstance(parsed, (NewPlan, Edit)) and SENSITIVE_RESULT.search(parsed.text):
        return Inform(InfoKind.SENSITIVE, SENSITIVE_TEXT)
    if isinstance(parsed, (Status, LegacyStatus)):
        return Inform(InfoKind.STATUS, _status(store, config, parsed))
    return parsed


def _process(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    message_id, text = command.get("message_id"), command.get("text")
    if (command.get("sender_open_id") != config.allowed_open_id or not isinstance(message_id, str)
            or not MESSAGE_ID.fullmatch(message_id) or not isinstance(text, str) or len(text) > TEXT_LIMIT):
        raise ValueError("Unauthorized or invalid Lark message")
    return store.apply(OwnerMessage(message_id, _resolve(store, config, parse_command(text))), now)


def _integer(value: Any) -> int:
    if type(value) is not int:
        raise ValueError("Invalid identifier")
    return value


def _short(value: Any, limit: int = 300) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid text")
    return value


def _bounded(value: Any, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Invalid plan text")
    return value.strip()


def parse_body(raw: Any, repos: Optional[Iterable[str]] = None) -> PlanBody:
    if not isinstance(raw, dict):
        raise ValueError("Invalid plan body")
    items = raw.get("subtasks")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_SUBTASKS:
        raise ValueError("Invalid plan subtasks")
    allowed = None if repos is None else set(repos)
    acceptance = raw.get("acceptance", [])
    if not isinstance(acceptance, list) or len(acceptance) > 10:
        raise ValueError("Invalid acceptance criteria")
    subtasks = []
    for no, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError("Invalid subtask")
        repo = _bounded(item.get("repo"), 100)
        if allowed is not None and repo not in allowed:
            raise ValueError("Repository is not allowed")
        depends_on = item.get("depends_on", [])
        if (not isinstance(depends_on, list) or len(set(depends_on)) != len(depends_on)
                or any(type(d) is not int or not 1 <= d < no for d in depends_on)):
            raise ValueError("Invalid subtask dependency")
        subtasks.append(SubtaskSpec(repo, _bounded(item.get("title"), 120), tuple(depends_on)))
    return PlanBody(_bounded(raw.get("goal"), 1000), tuple(_bounded(a, 300) for a in acceptance), tuple(subtasks))


def _open_request(store: ChiefStore, command: Dict[str, Any], kinds: tuple) -> Optional[Dict[str, Any]]:
    request = store.request(_integer(command.get("request_id")))
    return request if request and request["status"] == "open" and request["kind"] in kinds else None


def _draft_result(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    request = _open_request(store, command, ("draft",))
    if request is None:
        return dict(STALE_REQUEST)
    if command.get("ok") is True:
        result = DraftReady(request["plan_id"], parse_body(command.get("body"), config.repos))
    elif command.get("ok") is False:
        result = DraftFailed(request["plan_id"])
    else:
        raise ValueError("Invalid draft result")
    return store.apply(ChiefAnswer(request["request_id"], result), now)


def _scope_result(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    request = _open_request(store, command, ("scope",))
    if request is None:
        return dict(STALE_REQUEST)
    plan_id, reason = request["plan_id"], _short(command.get("reason"))
    if command.get("ok") is False:
        result = DraftFailed(plan_id)
    elif command.get("ok") is not True or type(command.get("in_scope")) is not bool:
        raise ValueError("Invalid scope result")
    elif command["in_scope"]:
        affected = command.get("affected")
        if not isinstance(affected, list):
            raise ValueError("Invalid affected subtasks")
        result = ScopeIn(plan_id, tuple(_integer(n) for n in affected), reason)
    else:
        result = ScopeOut(plan_id, request["payload"]["text"], reason)
    return store.apply(ChiefAnswer(request["request_id"], result), now)


def _revise(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    text = _short(command.get("text"), 2000)
    return store.apply(Revise(_integer(command.get("plan_id")), text), now)


def _verdict_record(command: Dict[str, Any]) -> VerdictRecord:
    degraded = command.get("degraded") or False
    if type(degraded) is not bool:
        raise ValueError("Invalid degraded flag")
    return VerdictRecord(_short(command.get("verifier")), degraded, _short(command.get("work_ref")),
                         _short(command.get("evidence_ref")))


def _subtask_event(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    event = command.get("event")
    report = VERDICTS.get(command.get("verdict")) if event == "verdict" else SUBTASK_EVENTS.get(event)
    if report is None:
        raise ValueError("Unsupported subtask event")
    event_id = command.get("event_id")
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 100:
        raise ValueError("Invalid event id")
    extra: Dict[str, Any] = {}
    if issubclass(report, Verdict):
        judged_round = _integer(command.get("round"))
        if judged_round < 0:
            raise ValueError("Invalid correction round")
        extra = {"judged_round": judged_round, "record": _verdict_record(command)}
    elif report is Reconcile:
        extra = {"target": SubtaskState(command["state"])}
    elif report is Uncertain:
        extra = {"unresolved": command.get("unresolved") is True}
    return store.apply(AgentReport(event_id, report(
        plan_id=_integer(command.get("plan_id")), subtask_no=_integer(command.get("subtask_no")),
        reason=_short(command.get("reason")), **extra)), now)


def _tick(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    return {"events": [result["event"] for result in store.tick(now) if result["ok"]]}


def _next_outbox(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    return {"message": store.next_outbox(now)}


def _ack_outbox(store: ChiefStore, config: DirectConfig, command: Dict[str, Any], now: datetime):
    uuid = command.get("uuid")
    if not isinstance(uuid, str) or not uuid:
        raise ValueError("Invalid message uuid")
    return {"acknowledged": store.ack_outbox(uuid, now)}


_OPS: Dict[str, Callable[..., Dict[str, Any]]] = {
    "process": _process, "draft_result": _draft_result, "scope_result": _scope_result, "revise": _revise,
    "subtask_event": _subtask_event, "tick": _tick, "next_outbox": _next_outbox, "ack_outbox": _ack_outbox,
}


def handle(command: Dict[str, Any], config: DirectConfig, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    if command.get("op") == "cutover_check":
        return cutover_check(config)
    operation = _OPS.get(command.get("op"))
    if operation is None:
        raise ValueError("Unsupported operation")
    store = ChiefStore(config.state_dir / "chief.sqlite3")
    try:
        return operation(store, config, command, now)
    finally:
        store.close()


def main() -> None:
    os.umask(0o077)
    try:
        config = DirectConfig.from_env()
        print(json.dumps(handle(json.load(sys.stdin), config), ensure_ascii=False))
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(json.dumps({"error": type(exc).__name__}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
