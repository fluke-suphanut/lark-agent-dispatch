from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Callable, ClassVar, Dict, FrozenSet, Iterable, List, Optional, Tuple, Union, get_args


EXPIRY = timedelta(days=7)
REMINDER = timedelta(days=7)
CORRECTION_ROUNDS = 2
INSTRUCTION_LIMIT = 2000
UUID_LIMIT = 50


class PlanState(str, Enum):
    DRAFTING = "drafting"
    AWAITING_APPROVAL = "awaiting_approval"
    IN_PROGRESS = "in_progress"
    AWAITING_ACCEPTANCE = "awaiting_acceptance"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DECLINED = "declined"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class SubtaskState(str, Enum):
    WAITING = "waiting"
    RUNNING = "running"
    VERIFYING = "verifying"
    CORRECTING = "correcting"
    PASSED = "passed"
    FAILED = "failed"
    UNVERIFIABLE = "unverifiable"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    NEEDS_REVIEW = "needs_review"
    CANCELLED = "cancelled"


class Pending(str, Enum):
    DRAFT = "draft"
    SCOPE = "scope"


class Trigger(str, Enum):
    ASK = "ask"
    NEW = "new"
    APPROVE = "approve"
    DECLINE = "decline"
    EDIT = "edit"
    ACCEPT = "accept"
    REJECT = "reject"
    CANCEL = "cancel"
    RESUME = "resume"
    STATUS = "status"
    HELP = "help"
    SENSITIVE = "sensitive"
    DRAFT_READY = "draft_ready"
    DRAFT_FAILED = "draft_failed"
    SCOPE_IN = "scope_in"
    SCOPE_OUT = "scope_out"
    REVISE = "revise"
    EXPIRE = "expire"
    REMIND = "remind"
    ALL_SETTLED = "all_settled"
    START = "start"
    COMMIT = "commit"
    PASS = "pass"
    FAIL = "fail"
    UNVERIFIABLE = "unverifiable"
    CORRECT = "correct"
    FAIL_FINAL = "fail_final"
    UNVERIFIABLE_FINAL = "unverifiable_final"
    CORRECTED = "corrected"
    BLOCK = "block"
    UNCERTAIN = "uncertain"
    RECONCILE = "reconcile"
    SCOPE_EXPANSION = "scope_expansion"
    RESTART = "restart"
    SKIP = "skip"


FINAL_PLAN = frozenset({PlanState.ACCEPTED, PlanState.REJECTED, PlanState.DECLINED,
                        PlanState.CANCELLED, PlanState.EXPIRED})
SETTLED = frozenset({SubtaskState.PASSED, SubtaskState.FAILED, SubtaskState.UNVERIFIABLE,
                     SubtaskState.SKIPPED})
LIVE = frozenset(SubtaskState) - SETTLED - {SubtaskState.CANCELLED}
DEAD_PREREQUISITE = frozenset({SubtaskState.FAILED, SubtaskState.UNVERIFIABLE, SubtaskState.SKIPPED})

P, S, T = PlanState, SubtaskState, Trigger

PLAN_TRANSITIONS: Dict[Tuple[PlanState, Trigger], PlanState] = {
    (P.DRAFTING, T.DRAFT_READY): P.AWAITING_APPROVAL,
    (P.DRAFTING, T.SCOPE_IN): P.IN_PROGRESS,
    (P.DRAFTING, T.SCOPE_OUT): P.DRAFTING,
    (P.DRAFTING, T.DRAFT_FAILED): P.CANCELLED,
    (P.DRAFTING, T.CANCEL): P.CANCELLED,
    (P.AWAITING_APPROVAL, T.APPROVE): P.IN_PROGRESS,
    (P.AWAITING_APPROVAL, T.DECLINE): P.DECLINED,
    (P.AWAITING_APPROVAL, T.EDIT): P.DRAFTING,
    (P.AWAITING_APPROVAL, T.REVISE): P.DRAFTING,
    (P.AWAITING_APPROVAL, T.EXPIRE): P.EXPIRED,
    (P.AWAITING_APPROVAL, T.CANCEL): P.CANCELLED,
    (P.IN_PROGRESS, T.ALL_SETTLED): P.AWAITING_ACCEPTANCE,
    (P.IN_PROGRESS, T.CANCEL): P.CANCELLED,
    (P.AWAITING_ACCEPTANCE, T.ACCEPT): P.ACCEPTED,
    (P.AWAITING_ACCEPTANCE, T.REJECT): P.REJECTED,
    (P.AWAITING_ACCEPTANCE, T.EDIT): P.DRAFTING,
    (P.AWAITING_ACCEPTANCE, T.REMIND): P.AWAITING_ACCEPTANCE,
    (P.AWAITING_ACCEPTANCE, T.CANCEL): P.CANCELLED,
}

SUBTASK_TRANSITIONS: Dict[Tuple[SubtaskState, Trigger], FrozenSet[SubtaskState]] = {
    (S.WAITING, T.START): frozenset({S.RUNNING}),
    (S.WAITING, T.SKIP): frozenset({S.SKIPPED}),
    (S.RUNNING, T.COMMIT): frozenset({S.VERIFYING}),
    (S.VERIFYING, T.PASS): frozenset({S.PASSED}),
    (S.VERIFYING, T.CORRECT): frozenset({S.CORRECTING}),
    (S.VERIFYING, T.FAIL_FINAL): frozenset({S.FAILED}),
    (S.VERIFYING, T.UNVERIFIABLE_FINAL): frozenset({S.UNVERIFIABLE}),
    (S.CORRECTING, T.CORRECTED): frozenset({S.VERIFYING}),
    (S.BLOCKED, T.RESUME): LIVE - {S.BLOCKED},
    (S.NEEDS_REVIEW, T.RECONCILE): frozenset({S.RUNNING, S.VERIFYING, S.CORRECTING}),
    (S.NEEDS_REVIEW, T.UNCERTAIN): frozenset({S.NEEDS_REVIEW}),
}
for _state in LIVE:
    SUBTASK_TRANSITIONS[(_state, T.CANCEL)] = frozenset({S.CANCELLED})
    if _state is not S.BLOCKED:
        SUBTASK_TRANSITIONS[(_state, T.BLOCK)] = frozenset({S.BLOCKED})
for _state in (S.RUNNING, S.VERIFYING, S.CORRECTING):
    SUBTASK_TRANSITIONS[(_state, T.UNCERTAIN)] = frozenset({S.NEEDS_REVIEW})
    SUBTASK_TRANSITIONS[(_state, T.SCOPE_EXPANSION)] = frozenset({S.FAILED})
for _state in SETTLED:
    SUBTASK_TRANSITIONS[(_state, T.RESTART)] = frozenset({S.WAITING})

PENDING_SATISFIED_BY_TRIGGER: Dict[Trigger, FrozenSet[Pending]] = {
    T.DRAFT_READY: frozenset({Pending.DRAFT}),
    T.DRAFT_FAILED: frozenset({Pending.DRAFT, Pending.SCOPE}),
    T.SCOPE_IN: frozenset({Pending.SCOPE}),
    T.SCOPE_OUT: frozenset({Pending.SCOPE}),
}


@dataclass(frozen=True)
class Plan:
    plan_id: int
    revision: int
    state: PlanState
    state_changed_at: datetime
    pending: Optional[Pending] = None
    reason: str = ""
    final_decision_at: Optional[datetime] = None
    last_reminder_at: Optional[datetime] = None
    # The Subtasks belong to this revision until the Owner approves a later one; 0 before the first approval.
    approved_revision: int = 0


@dataclass(frozen=True)
class Subtask:
    no: int
    state: SubtaskState
    repo: str = ""
    title: str = ""
    depends_on: Tuple[int, ...] = ()
    rounds: int = 0
    prior_state: Optional[SubtaskState] = None
    reason: str = ""


@dataclass(frozen=True)
class SubtaskEdge:
    """reason is only the prerequisite a cascaded skip names; it never carries an event's free text."""
    no: int
    source: SubtaskState
    target: SubtaskState
    reason: str = ""


@dataclass(frozen=True)
class SubtaskSpec:
    """depends_on names earlier subtasks only (1-based, no repeats); chief_backend.parse_body enforces it."""
    repo: str
    title: str
    depends_on: Tuple[int, ...] = ()


@dataclass(frozen=True)
class PlanBody:
    """Field order is the key order of plan_revisions.body_json, so json.dumps(asdict(body)) is the stored text."""
    goal: str
    acceptance: Tuple[str, ...]
    subtasks: Tuple[SubtaskSpec, ...]


@dataclass(frozen=True)
class VerdictRecord:
    verifier: str = ""
    degraded: bool = False
    work_ref: str = ""
    evidence_ref: str = ""


class InfoKind(str, Enum):
    HELP = "help"
    STATUS = "status"
    SENSITIVE = "sensitive"


# One frozen dataclass per input. `trigger` is a ClassVar, so it names the PLAN_TRANSITIONS or
# SUBTASK_TRANSITIONS column and cannot disagree with the fields the class carries.
@dataclass(frozen=True)
class Ask:
    trigger: ClassVar[Trigger] = Trigger.ASK
    text: str


@dataclass(frozen=True)
class NewPlan:
    trigger: ClassVar[Trigger] = Trigger.NEW
    text: str


@dataclass(frozen=True)
class Inform:
    """A reply that needs no plan; the backend computes the text, since status reads stores."""
    kind: InfoKind
    reply: str

    @property
    def trigger(self) -> Trigger:
        return Trigger(self.kind.value)


@dataclass(frozen=True)
class Status:
    """plan_id None asks for every open plan."""
    trigger: ClassVar[Trigger] = Trigger.STATUS
    plan_id: Optional[int] = None


@dataclass(frozen=True)
class LegacyStatus:
    trigger: ClassVar[Trigger] = Trigger.STATUS
    message_id: str


@dataclass(frozen=True)
class _Decision:
    """Refused unless revision is the plan's current one."""
    plan_id: int
    revision: int


@dataclass(frozen=True)
class Approve(_Decision):
    trigger: ClassVar[Trigger] = Trigger.APPROVE


@dataclass(frozen=True)
class Decline(_Decision):
    trigger: ClassVar[Trigger] = Trigger.DECLINE


@dataclass(frozen=True)
class Accept(_Decision):
    trigger: ClassVar[Trigger] = Trigger.ACCEPT


@dataclass(frozen=True)
class Reject(_Decision):
    trigger: ClassVar[Trigger] = Trigger.REJECT


@dataclass(frozen=True)
class Edit(_Decision):
    trigger: ClassVar[Trigger] = Trigger.EDIT
    text: str


@dataclass(frozen=True)
class Cancel:
    trigger: ClassVar[Trigger] = Trigger.CANCEL
    plan_id: int


@dataclass(frozen=True)
class DraftReady:
    trigger: ClassVar[Trigger] = Trigger.DRAFT_READY
    plan_id: int
    body: PlanBody


@dataclass(frozen=True)
class DraftFailed:
    trigger: ClassVar[Trigger] = Trigger.DRAFT_FAILED
    plan_id: int


@dataclass(frozen=True)
class ScopeIn:
    trigger: ClassVar[Trigger] = Trigger.SCOPE_IN
    plan_id: int
    affected: Tuple[int, ...]
    reason: str = ""


@dataclass(frozen=True)
class ScopeOut:
    """text is the Owner's edit request, copied from the scope request into the next draft."""
    trigger: ClassVar[Trigger] = Trigger.SCOPE_OUT
    plan_id: int
    text: str
    reason: str = ""


@dataclass(frozen=True)
class Revise:
    trigger: ClassVar[Trigger] = Trigger.REVISE
    plan_id: int
    text: str


@dataclass(frozen=True)
class Expire:
    trigger: ClassVar[Trigger] = Trigger.EXPIRE
    plan_id: int


@dataclass(frozen=True)
class Remind:
    trigger: ClassVar[Trigger] = Trigger.REMIND
    plan_id: int


@dataclass(frozen=True)
class Resume:
    trigger: ClassVar[Trigger] = Trigger.RESUME
    plan_id: int
    subtask_no: int


@dataclass(frozen=True)
class _Reported:
    plan_id: int
    subtask_no: int
    reason: str = ""


@dataclass(frozen=True)
class Start(_Reported):
    trigger: ClassVar[Trigger] = Trigger.START


@dataclass(frozen=True)
class Commit(_Reported):
    trigger: ClassVar[Trigger] = Trigger.COMMIT


@dataclass(frozen=True)
class Corrected(_Reported):
    trigger: ClassVar[Trigger] = Trigger.CORRECTED


@dataclass(frozen=True)
class Block(_Reported):
    trigger: ClassVar[Trigger] = Trigger.BLOCK


@dataclass(frozen=True)
class ScopeExpansion(_Reported):
    trigger: ClassVar[Trigger] = Trigger.SCOPE_EXPANSION


@dataclass(frozen=True)
class Uncertain(_Reported):
    """unresolved: Orca reconciliation could not settle it, so the Owner is notified."""
    trigger: ClassVar[Trigger] = Trigger.UNCERTAIN
    unresolved: bool = False


@dataclass(frozen=True)
class Reconcile:
    trigger: ClassVar[Trigger] = Trigger.RECONCILE
    plan_id: int
    subtask_no: int
    target: SubtaskState
    reason: str = ""


@dataclass(frozen=True)
class Verdict:
    """Refused unless judged_round is the subtask's current round."""
    plan_id: int
    subtask_no: int
    judged_round: int
    reason: str = ""
    record: VerdictRecord = VerdictRecord()


@dataclass(frozen=True)
class Pass(Verdict):
    trigger: ClassVar[Trigger] = Trigger.PASS


@dataclass(frozen=True)
class Fail(Verdict):
    trigger: ClassVar[Trigger] = Trigger.FAIL


@dataclass(frozen=True)
class Unverifiable(Verdict):
    trigger: ClassVar[Trigger] = Trigger.UNVERIFIABLE


Timer = Union[Expire, Remind]
TIMERS: Dict[type, timedelta] = {Expire: EXPIRY, Remind: REMINDER}

# Each class sits in exactly one of the first five unions, grouped by who delivers it. The wider
# unions are built from them and the isinstance tuples are read back out with get_args.
OwnerDecision = Union[Approve, Decline, Edit, Accept, Reject, Cancel]
ChiefResult = Union[DraftReady, DraftFailed, ScopeIn, ScopeOut]
Unprompted = Union[Revise, Timer]
SubtaskReport = Union[Start, Commit, Corrected, Block, Uncertain, Reconcile, ScopeExpansion, Pass, Fail,
                      Unverifiable]
OwnerQuery = Union[Status, LegacyStatus]
OwnerCommand = Union[Ask, NewPlan, Inform, OwnerDecision, Resume]
SubtaskCommand = Union[Resume, SubtaskReport]
PlanCommand = Union[OwnerDecision, ChiefResult, Unprompted, SubtaskCommand]
Parsed = Union[OwnerCommand, OwnerQuery]

OWNER_COMMANDS = get_args(OwnerCommand)
CHIEF_RESULTS = get_args(ChiefResult)
UNPROMPTED = get_args(Unprompted)
SUBTASK_REPORTS = get_args(SubtaskReport)
SUBTASK_COMMANDS = get_args(SubtaskCommand)


@dataclass(frozen=True)
class Reply:
    text: str
    kind: str = "reply"


@dataclass(frozen=True)
class Notify:
    text: str
    kind: str


@dataclass(frozen=True)
class RequestDraft:
    mode: str
    text: str


@dataclass(frozen=True)
class RequestScopeJudgment:
    text: str


@dataclass(frozen=True)
class StopAgents:
    pass


@dataclass(frozen=True)
class StartPlan:
    pass


Effect = Union[Reply, Notify, RequestDraft, RequestScopeJudgment, StopAgents, StartPlan]


@dataclass(frozen=True)
class Outcome:
    event: str
    plan: Optional[Plan]
    subtasks: Tuple[Subtask, ...] = ()
    effects: Tuple[Effect, ...] = ()
    body: Optional[PlanBody] = None
    edges: Tuple[SubtaskEdge, ...] = ()
    detail: str = ""
    ok: bool = True


def plan_ref(plan_id: int, revision: Optional[int] = None) -> str:
    return f"P{plan_id}" if not revision else f"P{plan_id}-r{revision}"


def message_uuid(plan_id: int, revision: int, kind: str, seq: int) -> str:
    value = f"P{plan_id}-r{revision}-{kind}-{seq}"
    if len(value) > UUID_LIMIT:
        raise ValueError("Lark uuid is longer than 50 characters")
    return value


_ID = r"[Pp](\d{1,9})"
_REV = _ID + r"-[rR](\d{1,9})"
_SUB = _ID + r"-[sS](\d{1,9})"
_LEGACY_ID = r"(om_[A-Za-z0-9_-]{6,96})"


def _ids(cls):
    return lambda match: cls(*(int(g) for g in match.groups()))


def _with_text(cls):
    def build(match):
        text = match.group(match.lastindex).strip()
        if len(text) > INSTRUCTION_LIMIT:
            return Inform(InfoKind.HELP, OVERLONG_TEXT)
        return cls(*(int(g) for g in match.groups()[:-1]), text)
    return build


_COMMANDS = (
    (re.compile(r"ถาม\s+(\S[\s\S]*)"), lambda m: Ask(m.group(1).strip())),
    (re.compile(r"งาน\s+(\S[\s\S]*)"), _with_text(NewPlan)),
    (re.compile(r"แก้\s+" + _REV + r"\s+(\S[\s\S]*)"), _with_text(Edit)),
    (re.compile(r"ยืนยัน\s+" + _REV), _ids(Approve)),
    (re.compile(r"ปฏิเสธ\s+" + _REV), _ids(Decline)),
    (re.compile(r"รับงาน\s+" + _REV), _ids(Accept)),
    (re.compile(r"ไม่รับ\s+" + _REV), _ids(Reject)),
    (re.compile(r"ยกเลิก\s+" + _ID), _ids(Cancel)),
    (re.compile(r"ทำต่อ\s+" + _SUB), _ids(Resume)),
    (re.compile(r"สถานะ"), lambda m: Status()),
    (re.compile(r"สถานะ\s+" + _ID), _ids(Status)),
    (re.compile(r"สถานะ\s+" + _LEGACY_ID), lambda m: LegacyStatus(m.group(1))),
)


def parse_command(text: str) -> Parsed:
    stripped = text.strip()
    for pattern, build in _COMMANDS:
        match = pattern.fullmatch(stripped)
        if match:
            return build(match)
    return Inform(InfoKind.HELP, HELP_TEXT)


HELP_TEXT = ("รูปแบบ: ถาม <คำถาม> · งาน <คำสั่ง> · ยืนยัน P1-r1 · ปฏิเสธ P1-r1 · แก้ P1-r1 <ข้อความ>"
             " · รับงาน P1-r1 · ไม่รับ P1-r1 · ยกเลิก P1 · ทำต่อ P1-S1 · สถานะ [P1]")
SENSITIVE_TEXT = "คำสั่งมีข้อมูลอ่อนไหว (รหัสผ่าน/โทเค็น/อีเมล/เบอร์โทร/เลข 13 หลัก) กรุณาส่งใหม่โดยไม่ใส่ข้อมูลจริง"
OVERLONG_TEXT = "คำขอยาวเกิน 2,000 ตัวอักษร"


def subtasks_from_body(body: PlanBody) -> Tuple[Subtask, ...]:
    return tuple(Subtask(no, S.WAITING, spec.repo, spec.title, spec.depends_on)
                 for no, spec in enumerate(body.subtasks, 1))


def render_plan(plan_id: int, revision: int, body: PlanBody) -> str:
    ref = plan_ref(plan_id, revision)
    lines = [f"{ref} รอตรวจ", f"เป้าหมาย: {body.goal}"]
    if body.acceptance:
        lines += ["เกณฑ์รับงาน:"] + [f"- {item}" for item in body.acceptance]
    lines.append("งานย่อย:")
    for no, spec in enumerate(body.subtasks, 1):
        after = f" (ต่อจาก {', '.join(f'S{d}' for d in spec.depends_on)})" if spec.depends_on else ""
        lines.append(f"S{no} [{spec.repo}] {spec.title}{after}")
    lines.append(f"ส่ง “ยืนยัน {ref}” เพื่อเริ่ม · “ปฏิเสธ {ref}” · หรือ “แก้ {ref} <ข้อความ>”")
    return "\n".join(lines)


def _earlier(plan: Plan, subtasks: Tuple[Subtask, ...]) -> str:
    if not subtasks or plan.approved_revision == plan.revision:
        return ""
    return f"ของ {plan_ref(plan.plan_id, plan.approved_revision)} "


def status_text(plan: Plan, subtasks: Tuple[Subtask, ...]) -> str:
    lines = [f"{plan_ref(plan.plan_id, plan.revision)}: {plan.state.value}"
             + (f" ({plan.reason})" if plan.reason else "")]
    earlier = _earlier(plan, subtasks)
    if earlier:
        lines.append(f"งานย่อย{earlier}ที่อนุมัติแล้ว:")
    lines += [f"S{s.no} {s.state.value} [{s.repo}] {s.title}" for s in subtasks]
    return "\n".join(lines)


def open_plans_text(entries: Iterable[Tuple[Plan, Tuple[Subtask, ...]]]) -> str:
    lines = [f"{plan_ref(p.plan_id, p.revision)}: {p.state.value} "
             f"(งานย่อย{_earlier(p, subs)}เสร็จ {sum(s.state in SETTLED for s in subs)}/{len(subs)})"
             for p, subs in entries]
    return "\n".join(lines) if lines else "ไม่มีแผนที่ค้างอยู่"


def _acceptance_text(plan: Plan, subtasks: Tuple[Subtask, ...]) -> str:
    ref = plan_ref(plan.plan_id, plan.revision)
    counts = {state: sum(s.state is state for s in subtasks) for state in
              (S.PASSED, S.FAILED, S.UNVERIFIABLE, S.SKIPPED)}
    summary = " · ".join(f"{state.value} {n}" for state, n in counts.items())
    return (f"{ref} พร้อมให้ตรวจรับ: {summary}\n"
            f"ส่ง “รับงาน {ref}” · “ไม่รับ {ref}” · หรือ “แก้ {ref} <ข้อความ>”")


def _refuse(plan: Optional[Plan], subtasks: Tuple[Subtask, ...], cmd: PlanCommand, text: str) -> Outcome:
    return Outcome(f"refused:{cmd.trigger.value}", plan, subtasks, (Reply(text, "refusal"),), ok=False)


def _wrong_state(plan: Plan) -> str:
    return f"ทำรายการนี้ไม่ได้ {plan_ref(plan.plan_id, plan.revision)} อยู่ในสถานะ {plan.state.value}"


def open_plan(plan_id: int, instruction: str, now: datetime) -> Outcome:
    plan = Plan(plan_id, 0, PlanState.DRAFTING, now, Pending.DRAFT)
    return Outcome("plan_opened", plan, (), (
        RequestDraft("new", instruction),
        Reply(f"รับงานแล้ว {plan_ref(plan_id)} กำลังร่างแผน จะส่งให้ตรวจเมื่อพร้อม"),
    ))


def inform(item: Inform) -> Outcome:
    return Outcome(item.kind.value, None, (), (Reply(item.reply, "info"),))


def decide(plan: Optional[Plan], subtasks: Tuple[Subtask, ...], cmd: PlanCommand, now: datetime,
           bodies: Optional[Dict[int, PlanBody]] = None) -> Outcome:
    """bodies maps the plan's revisions to their drafted bodies; Approve needs the approved one and the
    one the Subtasks ran under."""
    if plan is None:
        return _refuse(None, (), cmd, f"ไม่พบ {plan_ref(cmd.plan_id)}")
    if isinstance(cmd, SUBTASK_COMMANDS):
        return _decide_subtask(plan, subtasks, cmd, now)
    return _decide_plan(plan, subtasks, cmd, now, bodies or {})


def _decide_plan(plan: Plan, subtasks: Tuple[Subtask, ...], cmd: PlanCommand, now: datetime,
                 bodies: Dict[int, PlanBody]) -> Outcome:
    trigger = cmd.trigger
    current = plan_ref(plan.plan_id, plan.revision)
    if isinstance(cmd, _Decision) and cmd.revision != plan.revision:
        return _refuse(plan, subtasks, cmd, f"{plan_ref(plan.plan_id, cmd.revision)} ไม่ใช่ revision ปัจจุบัน "
                       f"ปัจจุบันคือ {current} สถานะ {plan.state.value}")
    state = PLAN_TRANSITIONS.get((plan.state, trigger))
    if state is None:
        return _refuse(plan, subtasks, cmd, _wrong_state(plan))
    if type(cmd) in TIMERS and not timer_due(plan, type(cmd), now):
        return _refuse(plan, subtasks, cmd, f"{current} ยังไม่ถึงกำหนด")
    if trigger in PENDING_SATISFIED_BY_TRIGGER and plan.pending not in PENDING_SATISFIED_BY_TRIGGER[trigger]:
        return _refuse(plan, subtasks, cmd, f"{current} ไม่ได้รอผลนี้จาก Chief")

    revision = plan.revision + 1 if trigger is Trigger.DRAFT_READY else plan.revision
    body, edges = None, []
    if trigger is Trigger.DRAFT_READY:
        body = cmd.body
    elif trigger is Trigger.APPROVE:
        subtasks = _carry_passed(subtasks, bodies[plan.revision], bodies.get(plan.approved_revision))
    elif trigger is Trigger.CANCEL:
        subtasks = tuple(_step(s, Trigger.CANCEL, edges) if s.state in LIVE else s for s in subtasks)
    elif trigger is Trigger.SCOPE_IN:
        subtasks = _restart(subtasks, cmd.affected, edges)
    effects = _PLAN_EFFECTS[trigger](plan, revision, cmd, subtasks)
    pending = None
    if any(isinstance(e, RequestDraft) for e in effects):
        pending = Pending.DRAFT
    elif any(isinstance(e, RequestScopeJudgment) for e in effects):
        pending = Pending.SCOPE
    updated = Plan(
        plan.plan_id, revision, state, now if state is not plan.state else plan.state_changed_at, pending,
        "draft_failed" if trigger is Trigger.DRAFT_FAILED else plan.reason,
        now if state in FINAL_PLAN else plan.final_decision_at,
        now if trigger is Trigger.REMIND else plan.last_reminder_at,
        revision if trigger is Trigger.APPROVE else plan.approved_revision,
    )
    updated, subtasks, effects = _settle(updated, subtasks, now, effects, edges)
    return Outcome(trigger.value, updated, subtasks, tuple(effects), body, tuple(edges))


def _carry_passed(old: Tuple[Subtask, ...], body: PlanBody, ran: Optional[PlanBody]) -> Tuple[Subtask, ...]:
    """old are the Subtasks that ran under the approved body ran. A passed one keeps its Verdict when its number
    holds an equal spec and every prerequisite is carried too, because its Verdict judged the prerequisite's work."""
    fresh = subtasks_from_body(body)
    if ran is None or ran.acceptance != body.acceptance:
        return fresh
    before = {s.no: s for s in old}
    kept: Dict[int, Subtask] = {}
    for sub in fresh:
        earlier = before.get(sub.no)
        if (earlier is not None and earlier.state is S.PASSED
                and (earlier.repo, earlier.title, earlier.depends_on) == (sub.repo, sub.title, sub.depends_on)
                and all(d in kept for d in sub.depends_on)):
            kept[sub.no] = earlier
    return tuple(kept.get(sub.no, sub) for sub in fresh)


def _restart(subtasks: Tuple[Subtask, ...], affected: Tuple[int, ...], edges: List[SubtaskEdge]) -> Tuple[Subtask, ...]:
    known = {s.no for s in subtasks}
    if not affected or not set(affected) <= known:
        raise ValueError("Invalid affected subtasks")
    redo = set(affected)
    grew = True
    while grew:
        grew = False
        for s in subtasks:
            if s.no not in redo and redo & set(s.depends_on):
                redo.add(s.no)
                grew = True
    return tuple(_step(s, Trigger.RESTART, edges, rounds=0, prior_state=None, reason="") if s.no in redo else s
                 for s in subtasks)


def _step(sub: Subtask, trigger: Trigger, edges: List[SubtaskEdge], **changes: Any) -> Subtask:
    (target,) = SUBTASK_TRANSITIONS[(sub.state, trigger)]
    edges.append(SubtaskEdge(sub.no, sub.state, target, changes.get("reason", "") if target is S.SKIPPED else ""))
    return replace(sub, state=target, **changes)


def _settle(plan: Plan, subtasks: Tuple[Subtask, ...], now: datetime, effects: List[Effect],
            edges: List[SubtaskEdge]):
    if plan.state is not PlanState.IN_PROGRESS:
        return plan, subtasks, effects
    by_no = {s.no: s for s in subtasks}
    grew = True
    while grew:
        grew = False
        for s in list(by_no.values()):
            dead = [d for d in s.depends_on if by_no[d].state in DEAD_PREREQUISITE]
            if s.state is S.WAITING and dead:
                by_no[s.no] = _step(s, Trigger.SKIP, edges,
                                    reason=f"prerequisite S{dead[0]} {by_no[dead[0]].state.value}")
                grew = True
    subtasks = tuple(by_no[no] for no in sorted(by_no))
    if all(s.state in SETTLED for s in subtasks):
        plan = replace(plan, state=PLAN_TRANSITIONS[(plan.state, Trigger.ALL_SETTLED)], state_changed_at=now)
        effects.append(Notify(_acceptance_text(plan, subtasks), "acceptance"))
    return plan, subtasks, effects


def _after_draft(plan: Plan, revision: int, cmd: DraftReady, subtasks: Tuple[Subtask, ...]) -> List[Effect]:
    return [Reply(render_plan(plan.plan_id, revision, cmd.body), "plan")]


def _after_edit(plan: Plan, revision: int, cmd: Edit, subtasks: Tuple[Subtask, ...]) -> List[Effect]:
    ref = plan_ref(plan.plan_id, revision)
    if plan.state is PlanState.AWAITING_APPROVAL:
        return [RequestDraft("edit", cmd.text), Reply(f"รับคำขอแก้ {ref} แล้ว กำลังร่างใหม่")]
    return [RequestScopeJudgment(cmd.text), Reply(f"รับคำขอแก้ {ref} แล้ว กำลังพิจารณาขอบเขต")]


def _after_scope(plan: Plan, revision: int, cmd: Union[ScopeIn, ScopeOut], subtasks: Tuple[Subtask, ...]) -> List[Effect]:
    ref = plan_ref(plan.plan_id, revision)
    why = f"\nเหตุผล: {cmd.reason}" if cmd.reason else ""
    if cmd.trigger is Trigger.SCOPE_IN:
        return [Reply(f"{ref}: คำขอแก้อยู่ในขอบเขตเดิม ทำต่อใน revision เดิม{why}")]
    return [RequestDraft("revise", cmd.text), Reply(f"{ref}: คำขอแก้เกินขอบเขตเดิม กำลังร่าง revision ใหม่{why}")]


def _after_cancel(plan: Plan, revision: int, cmd: Cancel, subtasks: Tuple[Subtask, ...]) -> List[Effect]:
    stop: List[Effect] = [StopAgents()] if plan.state is PlanState.IN_PROGRESS else []
    return stop + [Reply(f"ยกเลิก {plan_ref(plan.plan_id)} แล้ว")]


def _reply(text: str) -> Callable[..., List[Effect]]:
    return lambda plan, revision, cmd, subtasks: [Reply(f"{text} {plan_ref(plan.plan_id, revision)} แล้ว")]


def _remind(plan: Plan, revision: int, cmd: Remind, subtasks: Tuple[Subtask, ...]) -> List[Effect]:
    ref = plan_ref(plan.plan_id, revision)
    return [Notify(f"{ref} รอการตัดสินใจรับงานอยู่ ส่ง “รับงาน {ref}” หรือ “ไม่รับ {ref}”", "reminder")]


_PLAN_EFFECTS: Dict[Trigger, Callable[..., List[Effect]]] = {
    T.APPROVE: lambda plan, revision, cmd, subtasks: [
        StartPlan(), Reply(f"อนุมัติ {plan_ref(plan.plan_id, revision)} แล้ว เริ่มงาน")],
    T.DECLINE: _reply("ปฏิเสธ"),
    T.ACCEPT: _reply("รับงาน"),
    T.REJECT: _reply("ไม่รับ"),
    T.EDIT: _after_edit,
    T.REVISE: lambda plan, revision, cmd, subtasks: [RequestDraft("revise", cmd.text)],
    T.CANCEL: _after_cancel,
    T.DRAFT_READY: _after_draft,
    T.DRAFT_FAILED: lambda plan, revision, cmd, subtasks: [
        Reply(f"ร่างหรือพิจารณา {plan_ref(plan.plan_id)} ไม่สำเร็จ จึงยกเลิกแผน (draft_failed)")],
    T.SCOPE_IN: _after_scope,
    T.SCOPE_OUT: _after_scope,
    T.EXPIRE: lambda plan, revision, cmd, subtasks: [],
    T.REMIND: _remind,
}


def _budgeted(trigger: Trigger, sub: Subtask) -> Trigger:
    if trigger not in (Trigger.FAIL, Trigger.UNVERIFIABLE):
        return trigger
    if sub.rounds < CORRECTION_ROUNDS:
        return Trigger.CORRECT
    return Trigger.FAIL_FINAL if trigger is Trigger.FAIL else Trigger.UNVERIFIABLE_FINAL


def _decide_subtask(plan: Plan, subtasks: Tuple[Subtask, ...], cmd: SubtaskCommand, now: datetime) -> Outcome:
    if plan.state is not PlanState.IN_PROGRESS:
        return _refuse(plan, subtasks, cmd, _wrong_state(plan))
    sub = next((s for s in subtasks if s.no == cmd.subtask_no), None)
    ref = f"{plan_ref(plan.plan_id)}-S{cmd.subtask_no}"
    if sub is None:
        return _refuse(plan, subtasks, cmd, f"ไม่พบ {ref}")
    trigger = _budgeted(cmd.trigger, sub)
    allowed = SUBTASK_TRANSITIONS.get((sub.state, trigger))
    if allowed is None:
        return _refuse(plan, subtasks, cmd, f"ทำรายการนี้ไม่ได้ {ref} อยู่ในสถานะ {sub.state.value}")
    if isinstance(cmd, Verdict) and cmd.judged_round != sub.rounds:
        return _refuse(plan, subtasks, cmd, f"{ref} คำตัดสินนี้ไม่ใช่ของรอบปัจจุบัน (รอบที่ {sub.rounds})")
    wanted = None
    if isinstance(cmd, Resume):
        wanted = sub.prior_state
    elif isinstance(cmd, Reconcile):
        wanted = cmd.target
    target = wanted if wanted is not None else (next(iter(allowed)) if len(allowed) == 1 else None)
    if target not in allowed or (trigger is Trigger.RECONCILE and target is S.CORRECTING and sub.rounds == 0):
        return _refuse(plan, subtasks, cmd, f"{ref} ไม่มีสถานะปลายทางที่ใช้ได้")
    waiting_for = [d for d in sub.depends_on if next(s for s in subtasks if s.no == d).state is not S.PASSED]
    if trigger is Trigger.START and waiting_for:
        return _refuse(plan, subtasks, cmd, f"{ref} ยังเริ่มไม่ได้ ต้องรอ S{waiting_for[0]} ผ่านก่อน")

    prior = {Trigger.BLOCK: sub.state,
             Trigger.UNCERTAIN: sub.prior_state if sub.state is S.NEEDS_REVIEW else sub.state}.get(trigger)
    if isinstance(cmd, ScopeExpansion):
        reason = "scope_expansion"
    else:
        reason = "" if isinstance(cmd, Resume) else cmd.reason[:200]
    updated = replace(sub, state=target, prior_state=prior, reason=reason,
                      rounds=sub.rounds + (trigger is Trigger.CORRECT))
    effects: List[Effect] = []
    if trigger is Trigger.BLOCK:
        effects.append(Notify(f"{ref} ติดขัด: {reason or 'ระบบภายนอกไม่พร้อม'}\nส่ง “ทำต่อ {ref}” เมื่อพร้อม", "blocked"))
    if isinstance(cmd, Uncertain) and cmd.unresolved:
        effects.append(Notify(f"{ref} ผลไม่แน่ชัดและยังเทียบกับ Orca ไม่ได้ กรุณาตรวจ", "review"))
    subtasks = tuple(updated if s.no == sub.no else s for s in subtasks)
    edges = [SubtaskEdge(sub.no, sub.state, target)] if target is not sub.state else []
    plan, subtasks, effects = _settle(plan, subtasks, now, effects, edges)
    return Outcome(cmd.trigger.value, plan, subtasks, tuple(effects), edges=tuple(edges), detail=f"S{sub.no}")


def next_due_at(plan: Plan, period: timedelta) -> datetime:
    return max(plan.state_changed_at, plan.last_reminder_at or plan.state_changed_at) + period


def timer_due(plan: Plan, timer: type, now: datetime) -> bool:
    return now >= next_due_at(plan, TIMERS[timer])


def due_timers(plans: Iterable[Plan], now: datetime) -> List[Timer]:
    return [timer(plan.plan_id) for plan in plans for timer in TIMERS
            if (plan.state, timer.trigger) in PLAN_TRANSITIONS and timer_due(plan, timer, now)]
