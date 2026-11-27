import unittest
from datetime import datetime, timedelta, timezone

from lark_dispatch.chief_backend import parse_body
from lark_dispatch.chief_domain import (
    Accept, Approve, Ask, Block, Cancel, Commit, Corrected, Decline, DraftFailed, DraftReady, Edit, Expire, Fail,
    LegacyStatus, NewPlan, Notify, Pass, Pending, Plan, PlanBody, PlanState, Reconcile, Reject, Remind,
    RequestDraft, RequestScopeJudgment, Resume, Revise, ScopeExpansion, ScopeIn, ScopeOut, Start, StartPlan,
    Status, StopAgents, Subtask, SubtaskEdge, SubtaskSpec, SubtaskState, Trigger, Uncertain, Unverifiable, Verdict, decide,
    due_timers, message_uuid, parse_command,
)

NOW = datetime(2026, 10, 28, 9, 0, tzinfo=timezone.utc)
P, S, T = PlanState, SubtaskState, Trigger
WIRE_BODY = {"goal": "ตรวจเอกสารสังเคราะห์", "acceptance": ["รายงานครบ"],
             "subtasks": [{"repo": "docs", "title": "อ่านเอกสาร", "depends_on": []}]}
BODY = PlanBody("ตรวจเอกสารสังเคราะห์", ("รายงานครบ",), (SubtaskSpec("docs", "อ่านเอกสาร"),))


def plan(state, revision=1, pending=None, **extra):
    return Plan(7, revision, state, extra.pop("changed", NOW), pending, **extra)


def subs(*states, deps=None):
    deps = deps or {}
    return tuple(Subtask(no, state, "docs", f"t{no}", tuple(deps.get(no, ()))) for no, state in enumerate(states, 1))


def owner(cls, revision=1, text="x"):
    if cls is Cancel:
        return Cancel(7)
    return Edit(7, revision, text) if cls is Edit else cls(7, revision)


def run(p, s, cmd, now=NOW):
    return decide(p, s, cmd, now, {1: BODY})


def approve(old, body, ran=BODY, drafts=None):
    """Approves r2 of a plan whose Subtasks old ran under the approved r1 body ran."""
    revision = 2 + len(drafts or ())
    bodies = {1: ran, **{n: draft for n, draft in enumerate(drafts or (), 2)}, revision: body}
    return decide(plan(P.AWAITING_APPROVAL, revision=revision, approved_revision=1), old, Approve(7, revision), NOW,
                  bodies)


class ParseCommandTests(unittest.TestCase):
    def test_every_owner_command_in_the_spec_table(self):
        cases = {
            "ถาม ทดสอบ": Ask("ทดสอบ"),
            "งาน ตรวจ api-service inspect": NewPlan("ตรวจ api-service inspect"),
            "ยืนยัน P12-r2": Approve(12, 2),
            "ปฏิเสธ P12-r2": Decline(12, 2),
            "แก้ P12-r2 เพิ่มข้อสอง": Edit(12, 2, "เพิ่มข้อสอง"),
            "รับงาน P12-r2": Accept(12, 2),
            "ไม่รับ P12-r2": Reject(12, 2),
            "ยกเลิก P12": Cancel(12),
            "ทำต่อ P12-S3": Resume(12, 3),
            "สถานะ": Status(),
            "สถานะ P12": Status(12),
            "  ยืนยัน p12-R2 ": Approve(12, 2),
            "สถานะ om_legacy1234": LegacyStatus("om_legacy1234"),
        }
        for text, expected in cases.items():
            self.assertEqual(parse_command(text), expected, text)

    def test_unknown_or_malformed_text_is_help(self):
        for text in ("สวัสดี", "ยืนยัน P12", "ยืนยัน om_1234567890", "งาน", "ยกเลิก P12-r1", "ทำต่อ P1", ""):
            self.assertEqual(parse_command(text).trigger, T.HELP, text)

    def test_legacy_repo_mode_form_is_plain_instruction_text(self):
        command = parse_command("งาน api-service draft เขียนสรุป")
        self.assertEqual((command.trigger, command.text), (T.NEW, "api-service draft เขียนสรุป"))

    def test_overlong_instruction_is_help(self):
        self.assertEqual(parse_command("งาน " + "ก" * 2001).trigger, T.HELP)
        self.assertEqual(parse_command("งาน " + "ก" * 2000).trigger, T.NEW)


class PlanTransitionTests(unittest.TestCase):
    def test_every_plan_transition_in_the_spec_table(self):
        two = subs(S.PASSED, S.PASSED)
        rows = [
            (P.DRAFTING, Pending.DRAFT, DraftReady(7, BODY), P.AWAITING_APPROVAL),
            (P.DRAFTING, Pending.SCOPE, ScopeIn(7, (1,)), P.IN_PROGRESS),
            (P.DRAFTING, Pending.SCOPE, ScopeOut(7, ""), P.DRAFTING),
            (P.DRAFTING, Pending.DRAFT, DraftFailed(7), P.CANCELLED),
            (P.DRAFTING, Pending.SCOPE, DraftFailed(7), P.CANCELLED),
            (P.DRAFTING, Pending.DRAFT, owner(Cancel), P.CANCELLED),
            (P.AWAITING_APPROVAL, None, owner(Approve), P.IN_PROGRESS),
            (P.AWAITING_APPROVAL, None, owner(Decline), P.DECLINED),
            (P.AWAITING_APPROVAL, None, owner(Edit, text="เปลี่ยน"), P.DRAFTING),
            (P.AWAITING_APPROVAL, None, Revise(7, ""), P.DRAFTING),
            (P.AWAITING_APPROVAL, None, Expire(7), P.EXPIRED),
            (P.AWAITING_APPROVAL, None, owner(Cancel), P.CANCELLED),
            (P.IN_PROGRESS, None, owner(Cancel), P.CANCELLED),
            (P.AWAITING_ACCEPTANCE, None, owner(Accept), P.ACCEPTED),
            (P.AWAITING_ACCEPTANCE, None, owner(Reject), P.REJECTED),
            (P.AWAITING_ACCEPTANCE, None, owner(Edit, text="แก้เพิ่ม"), P.DRAFTING),
            (P.AWAITING_ACCEPTANCE, None, owner(Cancel), P.CANCELLED),
        ]
        for state, pending, cmd, expected in rows:
            with self.subTest(state=state.value, trigger=cmd.trigger.value):
                work = subs(S.WAITING, S.WAITING) if state is P.AWAITING_APPROVAL else two
                result = run(plan(state, pending=pending), work, cmd, NOW + timedelta(days=7))
                self.assertTrue(result.ok, result.effects)
                self.assertEqual(result.plan.state, expected)

    def test_in_progress_reaches_awaiting_acceptance_when_every_subtask_is_settled(self):
        passing = Pass(7, 2, 0)
        result = run(plan(P.IN_PROGRESS), subs(S.PASSED, S.VERIFYING), passing)
        self.assertEqual(result.plan.state, P.AWAITING_ACCEPTANCE)
        for settled in (S.PASSED, S.FAILED, S.UNVERIFIABLE, S.SKIPPED):
            result = run(plan(P.IN_PROGRESS), subs(settled, S.VERIFYING), passing)
            self.assertEqual(result.plan.state, P.AWAITING_ACCEPTANCE, settled)
        result = run(plan(P.IN_PROGRESS), subs(S.BLOCKED, S.VERIFYING), passing)
        self.assertEqual(result.plan.state, P.IN_PROGRESS)

    def test_command_in_the_wrong_state_is_refused_naming_the_current_state(self):
        valid = {
            Approve: {P.AWAITING_APPROVAL}, Decline: {P.AWAITING_APPROVAL},
            Edit: {P.AWAITING_APPROVAL, P.AWAITING_ACCEPTANCE},
            Accept: {P.AWAITING_ACCEPTANCE}, Reject: {P.AWAITING_ACCEPTANCE},
            Cancel: {P.DRAFTING, P.AWAITING_APPROVAL, P.IN_PROGRESS, P.AWAITING_ACCEPTANCE},
        }
        for command, states in valid.items():
            for state in PlanState:
                if state in states:
                    continue
                with self.subTest(trigger=command.trigger.value, state=state.value):
                    result = run(plan(state), subs(S.WAITING), owner(command, text="x"))
                    self.assertFalse(result.ok)
                    self.assertEqual(result.plan, plan(state))
                    self.assertIn(state.value, result.effects[0].text)

    def test_superseded_revision_is_refused_with_the_current_revision(self):
        for command in (Approve, Decline, Edit):
            result = run(plan(P.AWAITING_APPROVAL, revision=2), subs(S.WAITING), owner(command, revision=1, text="x"))
            self.assertFalse(result.ok)
            self.assertIn("P7-r2", result.effects[0].text)
            self.assertEqual(result.plan.state, P.AWAITING_APPROVAL)
        for command in (Accept, Reject):
            result = run(plan(P.AWAITING_ACCEPTANCE, revision=3), subs(S.PASSED), owner(command, revision=2))
            self.assertIn("P7-r3", result.effects[0].text)

    def test_unknown_plan_is_refused(self):
        result = decide(None, (), owner(Approve), NOW)
        self.assertFalse(result.ok)
        self.assertIn("P7", result.effects[0].text)

    def test_approval_starts_the_plan_exactly_once(self):
        first = run(plan(P.AWAITING_APPROVAL), subs(S.WAITING), owner(Approve))
        self.assertEqual(sum(isinstance(e, StartPlan) for e in first.effects), 1)
        again = run(first.plan, first.subtasks, owner(Approve))
        self.assertFalse(again.ok)
        self.assertFalse(any(isinstance(e, StartPlan) for e in again.effects))

    def test_draft_ready_bumps_revision_and_the_subtasks_appear_on_approval(self):
        first = run(plan(P.DRAFTING, revision=0, pending=Pending.DRAFT), (), DraftReady(7, BODY))
        self.assertEqual((first.plan.revision, first.plan.pending, first.subtasks), (1, None, ()))
        edited = run(first.plan, first.subtasks, owner(Edit, text="เปลี่ยน"))
        self.assertEqual((edited.plan.revision, edited.plan.pending), (1, Pending.DRAFT))
        self.assertIsInstance(edited.effects[0], RequestDraft)
        second = run(edited.plan, edited.subtasks, DraftReady(7, BODY))
        self.assertEqual(second.plan.revision, 2)
        approved = decide(second.plan, second.subtasks, Approve(7, 2), NOW, {2: BODY})
        self.assertEqual(approved.subtasks, (Subtask(1, S.WAITING, "docs", "อ่านเอกสาร"),))
        self.assertEqual(approved.plan.approved_revision, 2)

    def test_a_draft_leaves_the_subtasks_of_the_approved_revision_as_they_are(self):
        ran = subs(S.PASSED, S.FAILED)
        ready = run(plan(P.DRAFTING, pending=Pending.DRAFT, approved_revision=1), ran, DraftReady(7, BODY))
        self.assertEqual((ready.plan.revision, ready.subtasks, ready.edges), (2, ran, ()))

    def test_approval_carries_a_passed_subtask_with_the_same_number_and_an_equal_spec(self):
        old = (Subtask(1, S.PASSED, "docs", "อ่านเอกสาร", (), 1), Subtask(2, S.PASSED, "docs", "สรุปผล", (1,)),
               Subtask(3, S.FAILED, "docs", "ตรวจรูปแบบ"))
        body = PlanBody("ตรวจเอกสารสังเคราะห์", ("รายงานครบ",), (
            SubtaskSpec("docs", "อ่านเอกสาร"), SubtaskSpec("docs", "สรุปผลใหม่", (1,)),
            SubtaskSpec("docs", "ตรวจรูปแบบ")))
        approved = approve(old, body)
        self.assertEqual(approved.subtasks, (old[0], Subtask(2, S.WAITING, "docs", "สรุปผลใหม่", (1,)),
                                             Subtask(3, S.WAITING, "docs", "ตรวจรูปแบบ")))
        self.assertEqual(approved.edges, ())

    def test_approval_does_not_carry_a_pass_when_its_prerequisite_is_not_carried(self):
        old = (Subtask(1, S.PASSED, "docs", "อ่านเอกสาร"), Subtask(2, S.PASSED, "docs", "สรุปผล", (1,)))
        body = PlanBody("ตรวจเอกสารสังเคราะห์", ("รายงานครบ",), (
            SubtaskSpec("docs", "อ่านเอกสารใหม่"), SubtaskSpec("docs", "สรุปผล", (1,))))
        self.assertEqual([s.state for s in approve(old, body).subtasks], [S.WAITING, S.WAITING])

    def test_approval_carries_nothing_when_the_acceptance_criteria_changed(self):
        old = (Subtask(1, S.PASSED, "docs", "อ่านเอกสาร"),)
        body = PlanBody(BODY.goal, ("รายงานครบและตรวจแล้ว",), BODY.subtasks)
        self.assertEqual([s.state for s in approve(old, body).subtasks], [S.WAITING])

    def test_approval_compares_with_the_revision_the_subtasks_ran_under_not_the_previous_draft(self):
        old = (Subtask(1, S.PASSED, "docs", "อ่านเอกสาร"),)
        reworded = PlanBody(BODY.goal, ("รายงานครบและตรวจแล้ว",), BODY.subtasks)
        approved = approve(old, BODY, drafts=(reworded,))
        self.assertEqual((approved.plan.revision, approved.plan.state), (3, P.AWAITING_ACCEPTANCE))
        self.assertEqual(approved.subtasks, old)

    def test_a_first_approval_carries_nothing(self):
        old = (Subtask(1, S.PASSED, "docs", "อ่านเอกสาร"),)
        approved = decide(plan(P.AWAITING_APPROVAL), old, Approve(7, 1), NOW, {1: BODY})
        self.assertEqual([s.state for s in approved.subtasks], [S.WAITING])

    def test_chief_results_need_a_matching_pending_request(self):
        stale = run(plan(P.DRAFTING, pending=Pending.SCOPE), subs(S.PASSED), DraftReady(7, BODY))
        self.assertFalse(stale.ok)
        stale = run(plan(P.DRAFTING, pending=Pending.DRAFT), subs(S.PASSED), ScopeIn(7, (1,)))
        self.assertFalse(stale.ok)

    def test_revision_request_after_verification_waits_for_scope_judgment(self):
        result = run(plan(P.AWAITING_ACCEPTANCE), subs(S.PASSED), owner(Edit, text="เพิ่มรายงาน"))
        self.assertEqual((result.plan.state, result.plan.pending), (P.DRAFTING, Pending.SCOPE))
        self.assertTrue(any(isinstance(e, RequestScopeJudgment) for e in result.effects))

    def test_in_scope_revision_keeps_revision_and_resets_budget_of_affected_subtasks(self):
        work = (Subtask(1, S.FAILED, "docs", "a", (), 2), Subtask(2, S.SKIPPED, "docs", "b", (1,), 0),
                Subtask(3, S.PASSED, "docs", "c", (), 1))
        result = run(plan(P.DRAFTING, revision=2, pending=Pending.SCOPE), work, ScopeIn(7, (1,)))
        self.assertEqual((result.plan.state, result.plan.revision), (P.IN_PROGRESS, 2))
        self.assertEqual([(s.state, s.rounds) for s in result.subtasks],
                         [(S.WAITING, 0), (S.WAITING, 0), (S.PASSED, 1)])

    def test_the_outcome_lists_every_subtask_edge_in_the_order_it_was_applied(self):
        work = (Subtask(1, S.FAILED, "docs", "a", (), 2), Subtask(2, S.SKIPPED, "docs", "b", (1,), 0),
                Subtask(3, S.PASSED, "docs", "c", (), 1))
        cases = (
            ((1,), [SubtaskEdge(1, S.FAILED, S.WAITING), SubtaskEdge(2, S.SKIPPED, S.WAITING)]),
            ((2,), [SubtaskEdge(2, S.SKIPPED, S.WAITING),
                    SubtaskEdge(2, S.WAITING, S.SKIPPED, "prerequisite S1 failed")]),
        )
        for affected, edges in cases:
            with self.subTest(affected=affected):
                result = run(plan(P.DRAFTING, revision=2, pending=Pending.SCOPE), work, ScopeIn(7, affected))
                self.assertEqual(list(result.edges), edges)

    def test_cancel_records_an_edge_for_each_live_subtask_and_a_refusal_records_none(self):
        result = run(plan(P.IN_PROGRESS), subs(S.PASSED, S.RUNNING, S.BLOCKED), Cancel(7))
        self.assertEqual(list(result.edges), [SubtaskEdge(2, S.RUNNING, S.CANCELLED),
                                              SubtaskEdge(3, S.BLOCKED, S.CANCELLED)])
        self.assertEqual(run(plan(P.ACCEPTED), subs(S.PASSED), Cancel(7)).edges, ())

    def test_a_subtask_command_records_its_edge_but_staying_in_needs_review_records_none(self):
        moved = run(plan(P.IN_PROGRESS), subs(S.RUNNING, S.WAITING), Block(7, 1, "ระบบภายนอกไม่พร้อม"))
        self.assertEqual(list(moved.edges), [SubtaskEdge(1, S.RUNNING, S.BLOCKED)])
        stayed = run(plan(P.IN_PROGRESS), subs(S.NEEDS_REVIEW), Uncertain(7, 1, "ยังเทียบไม่ได้"))
        self.assertEqual((stayed.edges, stayed.subtasks[0].state), ((), S.NEEDS_REVIEW))

    def test_out_of_scope_revision_drafts_the_next_revision(self):
        judged = run(plan(P.DRAFTING, revision=2, pending=Pending.SCOPE), subs(S.PASSED),
                     ScopeOut(7, "ขยายไป repo อื่น"))
        self.assertEqual((judged.plan.state, judged.plan.pending), (P.DRAFTING, Pending.DRAFT))
        self.assertEqual(judged.effects[0], RequestDraft("revise", "ขยายไป repo อื่น"))
        ready = run(judged.plan, judged.subtasks, DraftReady(7, BODY))
        self.assertEqual((ready.plan.state, ready.plan.revision), (P.AWAITING_APPROVAL, 3))

    def test_failed_draft_cancels_with_a_reason_and_final_decision(self):
        result = run(plan(P.DRAFTING, pending=Pending.DRAFT), (), DraftFailed(7))
        self.assertEqual((result.plan.state, result.plan.reason, result.plan.final_decision_at),
                         (P.CANCELLED, "draft_failed", NOW))

    def test_final_decision_is_stamped_only_on_final_states(self):
        later = NOW + timedelta(hours=1)
        self.assertEqual(run(plan(P.AWAITING_ACCEPTANCE), subs(S.PASSED), owner(Accept), later).plan.final_decision_at, later)
        self.assertIsNone(run(plan(P.AWAITING_APPROVAL), subs(S.WAITING), owner(Approve), later).plan.final_decision_at)

    def test_cancel_stops_agents_and_cancels_live_subtasks_only(self):
        result = run(plan(P.IN_PROGRESS), subs(S.PASSED, S.RUNNING, S.WAITING, S.BLOCKED), Cancel(7))
        self.assertTrue(any(isinstance(e, StopAgents) for e in result.effects))
        self.assertEqual([s.state for s in result.subtasks], [S.PASSED, S.CANCELLED, S.CANCELLED, S.CANCELLED])
        idle = run(plan(P.AWAITING_APPROVAL), subs(S.WAITING), Cancel(7))
        self.assertFalse(any(isinstance(e, StopAgents) for e in idle.effects))


class SubtaskTransitionTests(unittest.TestCase):
    def sub(self, state, event, rounds=0, prior=None, **kw):
        work = (Subtask(1, state, "docs", "t", (), rounds, prior),)
        if issubclass(event, Verdict):
            kw.setdefault("judged_round", rounds)
        return run(plan(P.IN_PROGRESS), work + (Subtask(2, S.WAITING, "docs", "u", (1,)),),
                   event(plan_id=7, subtask_no=1, **kw))

    def test_every_subtask_transition_in_the_spec_table(self):
        rows = [
            (S.WAITING, Start, {}, S.RUNNING),
            (S.RUNNING, Commit, {}, S.VERIFYING),
            (S.VERIFYING, Pass, {}, S.PASSED),
            (S.VERIFYING, Fail, {}, S.CORRECTING),
            (S.VERIFYING, Unverifiable, {}, S.CORRECTING),
            (S.CORRECTING, Corrected, {}, S.VERIFYING),
        ]
        for state, event, kw, expected in rows:
            with self.subTest(state=state.value, trigger=event.trigger.value):
                rounds = 1 if state is S.CORRECTING else 0
                self.assertEqual(self.sub(state, event, rounds=rounds, **kw).subtasks[0].state, expected)
        for state in (S.WAITING, S.RUNNING, S.VERIFYING, S.CORRECTING, S.NEEDS_REVIEW):
            self.assertEqual(self.sub(state, Block).subtasks[0].state, S.BLOCKED, state)
        for state in (S.RUNNING, S.VERIFYING, S.CORRECTING):
            self.assertEqual(self.sub(state, Uncertain, rounds=1).subtasks[0].state, S.NEEDS_REVIEW, state)

    def test_subtask_event_in_the_wrong_state_is_refused_naming_the_state(self):
        for state, event in ((S.RUNNING, Start), (S.WAITING, Commit), (S.RUNNING, Pass),
                             (S.PASSED, Block), (S.WAITING, Corrected), (S.RUNNING, Resume)):
            result = self.sub(state, event)
            self.assertFalse(result.ok, (state, event))
            self.assertIn(state.value, result.effects[0].text)

    def test_two_correction_rounds_then_the_verdict_stands(self):
        for verdict, final in ((Fail, S.FAILED), (Unverifiable, S.UNVERIFIABLE)):
            first = self.sub(S.VERIFYING, verdict, rounds=0)
            self.assertEqual((first.subtasks[0].state, first.subtasks[0].rounds), (S.CORRECTING, 1))
            second = self.sub(S.VERIFYING, verdict, rounds=1)
            self.assertEqual((second.subtasks[0].state, second.subtasks[0].rounds), (S.CORRECTING, 2))
            last = self.sub(S.VERIFYING, verdict, rounds=2)
            self.assertEqual((last.subtasks[0].state, last.subtasks[0].rounds), (final, 2))

    def test_a_verdict_for_another_round_is_refused_and_spends_nothing(self):
        for verdict in (Pass, Fail, Unverifiable):
            for judged in (0, 2, None):
                result = self.sub(S.VERIFYING, verdict, rounds=1, judged_round=judged)
                self.assertFalse(result.ok, (verdict, judged))
                self.assertEqual((result.subtasks[0].state, result.subtasks[0].rounds), (S.VERIFYING, 1))
                self.assertIn("รอบที่ 1", result.effects[0].text)

    def test_dependents_of_a_dead_prerequisite_are_skipped_and_independents_continue(self):
        work = (Subtask(1, S.VERIFYING, "docs", "a", (), 2), Subtask(2, S.WAITING, "docs", "b", (1,)),
                Subtask(3, S.WAITING, "docs", "c", (2,)), Subtask(4, S.RUNNING, "docs", "d", ()))
        result = run(plan(P.IN_PROGRESS), work, Fail(7, 1, 2))
        self.assertEqual([s.state for s in result.subtasks], [S.FAILED, S.SKIPPED, S.SKIPPED, S.RUNNING])
        self.assertEqual(result.plan.state, P.IN_PROGRESS)
        done = run(result.plan, result.subtasks, Commit(7, 4))
        passed = run(done.plan, done.subtasks, Pass(7, 4, 0))
        self.assertEqual(passed.plan.state, P.AWAITING_ACCEPTANCE)

    def test_a_subtask_cannot_start_before_every_prerequisite_passed(self):
        work = (Subtask(1, S.RUNNING, "docs", "a"), Subtask(2, S.WAITING, "docs", "b", (1,)))
        refused = run(plan(P.IN_PROGRESS), work, Start(7, 2))
        self.assertFalse(refused.ok)
        work = (Subtask(1, S.PASSED, "docs", "a"), Subtask(2, S.WAITING, "docs", "b", (1,)))
        self.assertTrue(run(plan(P.IN_PROGRESS), work, Start(7, 2)).ok)

    def test_subtask_events_need_an_in_progress_plan(self):
        result = run(plan(P.AWAITING_ACCEPTANCE), subs(S.WAITING), Start(7, 1))
        self.assertFalse(result.ok)
        self.assertIn("awaiting_acceptance", result.effects[0].text)

    def test_scope_expansion_fails_the_subtask_without_a_correction_round(self):
        for state in (S.RUNNING, S.VERIFYING, S.CORRECTING):
            result = self.sub(state, ScopeExpansion, rounds=1)
            failed, dependent = result.subtasks
            self.assertEqual((failed.state, failed.reason, failed.rounds), (S.FAILED, "scope_expansion", 1), state)
            self.assertEqual(dependent.state, S.SKIPPED)

    def test_blocked_returns_to_its_prior_state_only_on_resume(self):
        blocked = self.sub(S.RUNNING, Block, reason="Orca ไม่ตอบ")
        self.assertEqual((blocked.subtasks[0].state, blocked.subtasks[0].prior_state), (S.BLOCKED, S.RUNNING))
        for event in (Start(7, 1), Commit(7, 1), Pass(7, 1, judged_round=None), Corrected(7, 1)):
            self.assertFalse(run(blocked.plan, blocked.subtasks, event).ok, event)
        resumed = run(blocked.plan, blocked.subtasks, Resume(7, 1))
        self.assertEqual((resumed.subtasks[0].state, resumed.subtasks[0].prior_state), (S.RUNNING, None))

    def test_needs_review_is_reconciled_to_a_named_state(self):
        flagged = self.sub(S.VERIFYING, Uncertain)
        self.assertEqual(flagged.subtasks[0].prior_state, S.VERIFYING)
        fixed = run(flagged.plan, flagged.subtasks, Reconcile(7, 1, S.RUNNING))
        self.assertEqual(fixed.subtasks[0].state, S.RUNNING)
        for bad in (None, S.PASSED, S.WAITING):
            self.assertFalse(run(flagged.plan, flagged.subtasks,
                                 Reconcile(7, 1, bad)).ok, bad)

    def test_owner_is_notified_only_on_acceptance_blocked_and_unresolved_review(self):
        def kinds(result):
            return [e.kind for e in result.effects if isinstance(e, Notify)]
        self.assertEqual(kinds(self.sub(S.RUNNING, Block)), ["blocked"])
        self.assertEqual(kinds(self.sub(S.RUNNING, Uncertain)), [])
        self.assertEqual(kinds(self.sub(S.RUNNING, Uncertain, unresolved=True)), ["review"])
        self.assertEqual(kinds(self.sub(S.RUNNING, Commit)), [])
        self.assertEqual(kinds(self.sub(S.VERIFYING, Fail)), [])
        self.assertEqual(kinds(self.sub(S.WAITING, Start)), [])
        done = run(plan(P.IN_PROGRESS), subs(S.VERIFYING), Pass(7, 1, 0))
        self.assertEqual(kinds(done), ["acceptance"])
        for owner_command in (owner(Approve), owner(Decline), owner(Edit, text="x")):
            self.assertEqual(kinds(run(plan(P.AWAITING_APPROVAL), subs(S.WAITING), owner_command)), [])


class TimerTests(unittest.TestCase):
    def test_unapproved_plan_expires_after_seven_days(self):
        waiting = plan(P.AWAITING_APPROVAL, changed=NOW)
        self.assertEqual(due_timers([waiting], NOW + timedelta(days=7) - timedelta(seconds=1)), [])
        (due,) = due_timers([waiting], NOW + timedelta(days=7))
        self.assertEqual((due.trigger, due.plan_id), (T.EXPIRE, 7))
        expired = run(waiting, subs(S.WAITING), due, NOW + timedelta(days=7))
        self.assertEqual((expired.plan.state, expired.plan.final_decision_at), (P.EXPIRED, NOW + timedelta(days=7)))

    def test_unaccepted_plan_is_reminded_every_seven_days_and_never_expires(self):
        waiting = plan(P.AWAITING_ACCEPTANCE, changed=NOW)
        self.assertEqual(due_timers([waiting], NOW + timedelta(days=6)), [])
        first = NOW + timedelta(days=7)
        (due,) = due_timers([waiting], first)
        self.assertEqual(due.trigger, T.REMIND)
        reminded = run(waiting, subs(S.PASSED), due, first)
        self.assertEqual(reminded.plan.state, P.AWAITING_ACCEPTANCE)
        self.assertEqual([e.kind for e in reminded.effects if isinstance(e, Notify)], ["reminder"])
        self.assertEqual(due_timers([reminded.plan], first + timedelta(days=6)), [])
        self.assertEqual(len(due_timers([reminded.plan], first + timedelta(days=7))), 1)
        self.assertEqual(due_timers([reminded.plan], NOW + timedelta(days=400))[0].trigger, T.REMIND)

    def test_a_late_reminder_is_followed_seven_days_later_not_thirteen(self):
        waiting = plan(P.AWAITING_ACCEPTANCE, changed=NOW)
        late = NOW + timedelta(days=8)
        reminded = run(waiting, subs(S.PASSED), Remind(7), late).plan
        self.assertEqual(due_timers([reminded], late + timedelta(days=7) - timedelta(seconds=1)), [])
        self.assertEqual(len(due_timers([reminded], late + timedelta(days=7))), 1)

    def test_one_reminder_after_an_outage_and_the_next_exactly_seven_days_after_it(self):
        waiting = plan(P.AWAITING_ACCEPTANCE, changed=NOW)
        outage = NOW + timedelta(days=30)
        self.assertEqual(len(due_timers([waiting], outage)), 1)
        reminded = run(waiting, subs(S.PASSED), Remind(7), outage).plan
        self.assertEqual(due_timers([reminded], outage), [])
        self.assertEqual(due_timers([reminded], outage + timedelta(days=7) - timedelta(seconds=1)), [])
        self.assertEqual(len(due_timers([reminded], outage + timedelta(days=7))), 1)

    def test_no_second_reminder_a_minute_after_the_first(self):
        waiting = plan(P.AWAITING_ACCEPTANCE, changed=NOW)
        sent = NOW + timedelta(days=14) - timedelta(minutes=1)
        reminded = run(waiting, subs(S.PASSED), Remind(7), sent).plan
        self.assertEqual(due_timers([reminded], NOW + timedelta(days=14)), [])
        self.assertFalse(run(reminded, subs(S.PASSED), Remind(7), NOW + timedelta(days=14)).ok)
        self.assertEqual(due_timers([reminded], sent + timedelta(days=7) - timedelta(seconds=1)), [])
        self.assertEqual(len(due_timers([reminded], sent + timedelta(days=7))), 1)

    def test_the_next_reminder_is_due_at_exactly_seven_days_after_the_last_but_not_a_second_before(self):
        sent = NOW + timedelta(days=7)
        reminded = plan(P.AWAITING_ACCEPTANCE, changed=NOW, last_reminder_at=sent)
        self.assertEqual(due_timers([reminded], sent + timedelta(days=7) - timedelta(seconds=1)), [])
        self.assertEqual(len(due_timers([reminded], sent + timedelta(days=7))), 1)

    def test_a_reminder_from_before_the_state_change_does_not_move_the_due_time(self):
        again = plan(P.AWAITING_ACCEPTANCE, changed=NOW + timedelta(days=20), last_reminder_at=NOW + timedelta(days=7))
        self.assertEqual(due_timers([again], NOW + timedelta(days=27) - timedelta(seconds=1)), [])
        self.assertEqual(len(due_timers([again], NOW + timedelta(days=27))), 1)

    def test_a_timer_command_applied_before_it_is_due_is_refused(self):
        waiting = plan(P.AWAITING_APPROVAL, changed=NOW)
        early = NOW + timedelta(days=7) - timedelta(seconds=1)
        self.assertFalse(run(waiting, subs(S.WAITING), Expire(7), early).ok)
        reminded = plan(P.AWAITING_ACCEPTANCE, changed=NOW, last_reminder_at=NOW + timedelta(days=7))
        self.assertFalse(run(reminded, subs(S.PASSED), Remind(7), NOW + timedelta(days=13)).ok)
        self.assertTrue(run(reminded, subs(S.PASSED), Remind(7), NOW + timedelta(days=14)).ok)

    def test_other_states_have_no_timers(self):
        others = [plan(s, changed=NOW) for s in PlanState
                  if s not in (P.AWAITING_APPROVAL, P.AWAITING_ACCEPTANCE)]
        self.assertEqual(due_timers(others, NOW + timedelta(days=100)), [])


class UuidAndBodyTests(unittest.TestCase):
    def test_uuid_is_deterministic_and_within_lark_limit(self):
        self.assertEqual(message_uuid(12, 2, "acceptance", 1), "P12-r2-acceptance-1")
        self.assertEqual(message_uuid(12, 2, "acceptance", 1), message_uuid(12, 2, "acceptance", 1))
        self.assertNotEqual(message_uuid(12, 2, "acceptance", 1), message_uuid(12, 3, "acceptance", 1))
        with self.assertRaises(ValueError):
            message_uuid(12, 2, "k" * 50, 1)

    def test_draft_body_is_validated_at_the_boundary(self):
        clean = parse_body(WIRE_BODY, {"docs"})
        self.assertEqual(clean.subtasks[0].depends_on, ())
        bad = [
            None, {}, {**WIRE_BODY, "goal": ""}, {**WIRE_BODY, "subtasks": []},
            {**WIRE_BODY, "subtasks": [{"repo": "other", "title": "x"}]},
            {**WIRE_BODY, "subtasks": [{"repo": "docs", "title": "x", "depends_on": [1]}]},
            {**WIRE_BODY, "subtasks": [{"repo": "docs", "title": "x", "depends_on": [True]}]},
            {**WIRE_BODY, "subtasks": [{"repo": "docs", "title": ""}]},
        ]
        for body in bad:
            with self.assertRaises(ValueError, msg=repr(body)):
                parse_body(body, {"docs"})


if __name__ == "__main__":
    unittest.main()
