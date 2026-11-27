import dataclasses
import inspect
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import get_args
from unittest import mock

from lark_dispatch import chief_backend, chief_domain
from lark_dispatch.chief_domain import (
    CORRECTION_ROUNDS, PENDING_SATISFIED_BY_TRIGGER, PLAN_TRANSITIONS, SUBTASK_TRANSITIONS, TIMERS, ChiefResult,
    InfoKind, OwnerCommand, OwnerDecision, OwnerQuery, Plan, PlanState, Subtask, SubtaskCommand, SubtaskReport,
    SubtaskState, Timer, Trigger, Unprompted, _PLAN_EFFECTS, _budgeted, due_timers,
)
from lark_dispatch.chief_store import ChiefStore
from lark_dispatch.direct_backend import DirectConfig

NOW = datetime(2026, 10, 28, 9, 0, tzinfo=timezone.utc)

# Answered by the store without decide(), so no transition table names them.
UNTABLED = frozenset({Trigger.ASK, Trigger.NEW, Trigger.STATUS, Trigger.HELP, Trigger.SENSITIVE})
# Derived inside decide() from an input, so no sender can deliver them.
DERIVED = frozenset({Trigger.CORRECT, Trigger.FAIL_FINAL, Trigger.UNVERIFIABLE_FINAL, Trigger.SKIP,
                     Trigger.RESTART, Trigger.ALL_SETTLED})
# The union an envelope accepts, or the parser-only queries the backend resolves into an Inform.
DELIVERIES = {"OwnerMessage": OwnerCommand, "ChiefAnswer": ChiefResult, "AgentReport": SubtaskReport,
              "bare": Unprompted, "resolved by the backend": OwnerQuery}
PLAN_LEVEL = frozenset(get_args(OwnerDecision) + get_args(ChiefResult) + get_args(Unprompted))

OWNER_TEXTS = ("ถาม ทดสอบ", "งาน ตรวจเอกสาร", "แก้ P1-r1 เพิ่มข้อสอง", "ยืนยัน P1-r1", "ปฏิเสธ P1-r1", "รับงาน P1-r1",
               "ไม่รับ P1-r1", "ยกเลิก P1", "ทำต่อ P1-S1", "สถานะ", "สถานะ P1", "สถานะ om_1234567890", "สวัสดี",
               "งาน ใช้ api_key=example-private-value")


def input_classes():
    return {cls for cls in vars(chief_domain).values()
            if inspect.isclass(cls) and dataclasses.is_dataclass(cls) and hasattr(cls, "trigger")}


def triggers_of(cls):
    return {Trigger(kind.value) for kind in InfoKind} if cls is chief_domain.Inform else {cls.trigger}


class InputRegistryTests(unittest.TestCase):
    def test_every_input_class_belongs_to_exactly_one_delivery(self):
        classes = input_classes()
        for cls in classes:
            homes = [name for name, union in DELIVERIES.items() if cls in get_args(union)]
            self.assertEqual(len(homes), 1, f"{cls.__name__} is in {homes}")
        listed = {cls for union in DELIVERIES.values() for cls in get_args(union)}
        self.assertEqual(listed - classes, set())

    def test_every_input_trigger_is_in_a_transition_table_or_the_untabled_allowlist(self):
        plan_triggers = {trigger for _, trigger in PLAN_TRANSITIONS}
        subtask_triggers = {trigger for _, trigger in SUBTASK_TRANSITIONS}
        for cls in input_classes():
            with self.subTest(cls=cls.__name__):
                if cls in PLAN_LEVEL:
                    self.assertIn(cls.trigger, plan_triggers)
                    self.assertIn(cls.trigger, _PLAN_EFFECTS)
                elif cls in get_args(SubtaskCommand):
                    for rounds in (0, CORRECTION_ROUNDS):
                        budgeted = _budgeted(cls.trigger, Subtask(1, SubtaskState.WAITING, rounds=rounds))
                        self.assertIn(budgeted, subtask_triggers)
                else:
                    self.assertLessEqual(triggers_of(cls), UNTABLED)

    def test_every_trigger_has_an_input_class_or_is_derived(self):
        delivered = {trigger for cls in input_classes() for trigger in triggers_of(cls)}
        self.assertEqual(set(Trigger) - delivered, DERIVED)

    def test_chief_results_are_exactly_the_triggers_that_satisfy_a_pending_request(self):
        self.assertEqual({cls.trigger for cls in get_args(ChiefResult)}, set(PENDING_SATISFIED_BY_TRIGGER))

    def test_timers_are_the_unprompted_commands_that_the_plan_table_ticks(self):
        self.assertEqual(set(TIMERS), set(get_args(Timer)))
        for timer in TIMERS:
            self.assertIn(timer.trigger, {trigger for _, trigger in PLAN_TRANSITIONS})


class WireConstructionTests(unittest.TestCase):
    def test_the_backend_parsers_construct_every_input_class(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = DirectConfig("ou_owner", root / "state", {"docs": str(root)})
            built = set()

            def deliver(_store, item, _now):
                built.add(type(next((getattr(item, field) for field in ("command", "result", "event")
                                     if hasattr(item, field)), item)))
                return {"ok": True}

            real_parse = chief_backend.parse_command

            def parse(text):
                built.add(type(parsed := real_parse(text)))
                return parsed

            def call(op, **fields):
                return chief_backend.handle({"op": op, **fields}, config, NOW)

            request = {"request_id": 1, "plan_id": 1, "status": "open", "payload": {"text": "x"}}
            body = {"goal": "ตรวจ", "subtasks": [{"repo": "docs", "title": "อ่าน"}]}
            with mock.patch.object(ChiefStore, "apply", deliver), \
                    mock.patch.object(chief_backend, "parse_command", parse), \
                    mock.patch.object(chief_backend, "_open_request", lambda *_: request):
                for number, text in enumerate(OWNER_TEXTS, 1):
                    call("process", sender_open_id="ou_owner", message_id=f"om_{number:010d}", text=text)
                call("draft_result", request_id=1, ok=True, body=body)
                call("draft_result", request_id=1, ok=False)
                call("scope_result", request_id=1, ok=False)
                call("scope_result", request_id=1, ok=True, in_scope=True, affected=[1])
                call("scope_result", request_id=1, ok=True, in_scope=False)
                call("revise", plan_id=1, text="x")
                events = [(name, {}) for name in chief_backend.SUBTASK_EVENTS]
                events += [("verdict", {"verdict": verdict, "round": 0}) for verdict in chief_backend.VERDICTS]
                for number, (name, extra) in enumerate(events):
                    call("subtask_event", plan_id=1, subtask_no=1, event=name, event_id=f"ev-{number}",
                         state="running", **extra)
                waiting = Plan(1, 1, PlanState.AWAITING_APPROVAL, NOW)
                accepting = Plan(2, 1, PlanState.AWAITING_ACCEPTANCE, NOW)
                built.update(type(timer) for timer in due_timers([waiting, accepting], NOW + timedelta(days=8)))
            self.assertEqual(input_classes() - built, set(), "no backend parser builds these")
            self.assertEqual(built - input_classes(), set())


if __name__ == "__main__":
    unittest.main()
