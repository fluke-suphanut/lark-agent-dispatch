import re
import unittest
from pathlib import Path

from lark_dispatch.chief_domain import (
    FINAL_PLAN, PLAN_TRANSITIONS, SUBTASK_TRANSITIONS, PlanState, SubtaskState, Trigger,
)

SPEC = Path(__file__).resolve().parent.parent / "specs" / "lark-chief-specialist-orchestration.md"
P, S, T = PlanState, SubtaskState, Trigger

SPEC_SETTLED = frozenset({S.PASSED, S.FAILED, S.UNVERIFIABLE, S.SKIPPED, S.CANCELLED})
SPEC_LIVE = frozenset(SubtaskState) - SPEC_SETTLED
STATE_KEEPING_PAIRS = {(P.DRAFTING, P.DRAFTING), (P.AWAITING_ACCEPTANCE, P.AWAITING_ACCEPTANCE)}

PLAN_CODE = {(state, target) for (state, _), target in PLAN_TRANSITIONS.items()}
SUBTASK_CODE = {(state, target) for (state, _), targets in SUBTASK_TRANSITIONS.items() for target in targets}


def task_state_tables(text):
    lines = text.splitlines()
    tables, current = [], []
    for line in lines[lines.index("## Task states") + 1:]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            current.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return [table[2:] for table in tables]


def states_in(cell, enum, live):
    if cell.startswith("Any live state"):
        return set(live)
    names = re.findall(r"`(\w+)`", cell)
    if not names:
        raise ValueError(f"No state in cell: {cell!r}")
    return {enum(name) for name in names}


def spec_rows(rows, enum, live=frozenset()):
    """A continuation row inherits the state above; its key is the row's raw (state, next state, trigger) cells."""
    source = ""
    for state_cell, next_cell, trigger in rows:
        source = state_cell or source
        yield (source, next_cell, trigger), states_in(source, enum, live), states_in(next_cell, enum, live)


def is_wildcard(key):
    return key[0].startswith("Any live state")


def spec_edges(rows, enum, live=frozenset()):
    return {(a, b) for key, sources, targets in spec_rows(rows, enum, live) for a in sources for b in targets
            if not (is_wildcard(key) and a == b)}


def spec_triples(rows, enum, meanings, live=frozenset()):
    """(from, trigger, to) for every spec row, using what MEANINGS says its trigger text is in the code."""
    triples = set()
    for key, sources, targets in spec_rows(rows, enum, live):
        if key not in meanings:
            raise ValueError(f"No code trigger is mapped to this spec row: {key!r}")
        if {to for _, to in meanings[key]} != targets:
            raise ValueError(f"The mapped triggers do not reach the states in the next-state cell of {key!r}")
        triples |= {(a, trigger, to) for a in sources for trigger, to in meanings[key]
                    if not (is_wildcard(key) and a == to)}
    return triples


def plan_triples(transitions):
    return {(state, trigger, to) for (state, trigger), to in transitions.items()}


def subtask_triples(transitions):
    return {(state, trigger, to) for (state, trigger), targets in transitions.items() for to in targets}


# The code Trigger a spec row means. The spec writes "fail" and "unverifiable" for the Verdict and the code
# turns them into CORRECT or the two *_FINAL triggers by the round budget, so those rows name the code's triggers.
PLAN_MEANINGS = {
    ("`drafting`", "`awaiting_approval` (r1 or rN+1)",
     "Chief finishes a draft for a new `งาน`, a pre-approval change, or an out-of-scope Revision request."):
        ((T.DRAFT_READY, P.AWAITING_APPROVAL),),
    ("`drafting`", "`in_progress` (same rN)",
     "Chief judges a Revision request in scope. Affected Subtasks restart with a new two-round budget."):
        ((T.SCOPE_IN, P.IN_PROGRESS),),
    ("`drafting`", "`cancelled`",
     "Chief cannot produce a draft or judgment (reason `draft_failed`), or the Owner cancels."):
        ((T.DRAFT_FAILED, P.CANCELLED), (T.CANCEL, P.CANCELLED)),
    ("`awaiting_approval` (rN)", "`in_progress`", "The Owner approves rN."): ((T.APPROVE, P.IN_PROGRESS),),
    ("`awaiting_approval` (rN)", "`declined`", "The Owner declines rN."): ((T.DECLINE, P.DECLINED),),
    ("`awaiting_approval` (rN)", "`drafting`", "The Owner requests a change to the draft, or Chief revises it."):
        ((T.EDIT, P.DRAFTING), (T.REVISE, P.DRAFTING)),
    ("`awaiting_approval` (rN)", "`expired`", "Seven days pass without a decision."): ((T.EXPIRE, P.EXPIRED),),
    ("`awaiting_approval` (rN)", "`cancelled`", "The Owner cancels the plan."): ((T.CANCEL, P.CANCELLED),),
    ("`in_progress`", "`awaiting_acceptance`",
     "Every Subtask is `passed`, `failed`, `unverifiable`, or `skipped`."):
        ((T.ALL_SETTLED, P.AWAITING_ACCEPTANCE),),
    ("`in_progress`", "`cancelled`", "The Owner cancels the plan."): ((T.CANCEL, P.CANCELLED),),
    ("`awaiting_acceptance`", "`accepted` or `rejected`", "The Owner accepts or rejects the result."):
        ((T.ACCEPT, P.ACCEPTED), (T.REJECT, P.REJECTED)),
    ("`awaiting_acceptance`", "`drafting`", "The Owner sends a Revision request; Chief judges its scope."):
        ((T.EDIT, P.DRAFTING),),
    ("`awaiting_acceptance`", "`cancelled`", "The Owner cancels the plan."): ((T.CANCEL, P.CANCELLED),),
}

SUBTASK_MEANINGS = {
    ("`waiting`", "`running`",
     "Every prerequisite Subtask is `passed` and the repository has no active writer."):
        ((T.START, S.RUNNING),),
    ("`waiting`", "`skipped`", "A prerequisite Subtask is `failed`, `unverifiable`, or `skipped`."):
        ((T.SKIP, S.SKIPPED),),
    ("`running`", "`verifying`", "The Specialist's commit or report file exists."): ((T.COMMIT, S.VERIFYING),),
    ("`verifying`", "`passed`", "The Verdict is `pass`."): ((T.PASS, S.PASSED),),
    ("`verifying`", "`correcting` (n+1)",
     "The Verdict is `fail` or `unverifiable` and fewer than two correction rounds have run."):
        ((T.CORRECT, S.CORRECTING),),
    ("`verifying`", "`failed` or `unverifiable`", "Two correction rounds have run."):
        ((T.FAIL_FINAL, S.FAILED), (T.UNVERIFIABLE_FINAL, S.UNVERIFIABLE)),
    ("`correcting` (n)", "`verifying`", "A new Specialist run has committed its fix."):
        ((T.CORRECTED, S.VERIFYING),),
    ("Any live state", "`blocked`",
     "An external system is unavailable or a security control blocked the work."): ((T.BLOCK, S.BLOCKED),),
    ("`blocked`", "`waiting`, `running`, `verifying`, `correcting`, or `needs_review`",
     "The Owner's `ทำต่อ` returns it to the state it left."):
        tuple((T.RESUME, state) for state in (S.WAITING, S.RUNNING, S.VERIFYING, S.CORRECTING, S.NEEDS_REVIEW)),
    ("`running`, `verifying`, `correcting`", "`needs_review`", "The outcome is uncertain."):
        ((T.UNCERTAIN, S.NEEDS_REVIEW),),
    ("`running`, `verifying`, `correcting`", "`failed`", "Scope expansion (Decision 39)."):
        ((T.SCOPE_EXPANSION, S.FAILED),),
    ("`needs_review`", "`running`, `verifying`, or `correcting`",
     "Chief reconciles the outcome with Orca and finds the correct state."):
        tuple((T.RECONCILE, state) for state in (S.RUNNING, S.VERIFYING, S.CORRECTING)),
    ("`needs_review`", "`needs_review`", "Reconciliation cannot settle the outcome; Chief reports to the Owner."):
        ((T.UNCERTAIN, S.NEEDS_REVIEW),),
    ("Any live state", "`cancelled`", "The plan is cancelled."): ((T.CANCEL, S.CANCELLED),),
    ("`passed`, `failed`, `unverifiable`, `skipped`", "`waiting`",
     "An in-scope Revision request restarts this Subtask, or a Subtask it depends on, with a new two-round budget."):
        ((T.RESTART, S.WAITING),),
}

STATE_KEEPING_TRIGGERS = {(P.DRAFTING, T.SCOPE_OUT, P.DRAFTING),
                          (P.AWAITING_ACCEPTANCE, T.REMIND, P.AWAITING_ACCEPTANCE)}


class SpecTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SPEC.read_text(encoding="utf-8")
        cls.plan_rows, cls.subtask_rows = task_state_tables(cls.text)
        cls.plan_spec = spec_edges(cls.plan_rows, PlanState)
        cls.subtask_spec = spec_edges(cls.subtask_rows, SubtaskState, SPEC_LIVE)

    def test_the_spec_has_the_two_tables_this_test_reads(self):
        self.assertEqual((len(self.plan_rows), len(self.subtask_rows)), (13, 15))
        self.assertEqual((len(self.plan_spec), len(self.subtask_spec)), (14, 37))

    def test_the_spec_still_defines_settled_the_way_this_test_does(self):
        self.assertIn("`passed`, `failed`, `unverifiable`, `skipped`, and `cancelled` are settled", self.text)

    def test_every_plan_edge_in_the_spec_is_allowed_by_the_code(self):
        self.assertEqual(self.plan_spec - PLAN_CODE, set())

    def test_the_code_allows_no_plan_state_change_the_spec_lacks(self):
        self.assertEqual(PLAN_CODE - self.plan_spec, STATE_KEEPING_PAIRS)

    def test_every_subtask_edge_in_the_spec_is_allowed_by_the_code(self):
        self.assertEqual(self.subtask_spec - SUBTASK_CODE, set())

    def test_the_code_allows_no_subtask_transition_the_spec_lacks(self):
        self.assertEqual(SUBTASK_CODE - self.subtask_spec, set())

    def test_wildcard_and_list_rows_expand_to_every_state_they_name(self):
        for state in SPEC_LIVE - {S.BLOCKED}:
            self.assertIn((state, S.BLOCKED), self.subtask_spec)
        for state in SPEC_LIVE:
            self.assertIn((state, S.CANCELLED), self.subtask_spec)
        for state in (S.RUNNING, S.VERIFYING, S.CORRECTING):
            self.assertIn((state, S.NEEDS_REVIEW), self.subtask_spec)
        for state in (S.PASSED, S.FAILED, S.UNVERIFIABLE, S.SKIPPED):
            self.assertIn((state, S.WAITING), self.subtask_spec)
        self.assertNotIn((S.BLOCKED, S.BLOCKED), self.subtask_spec)
        self.assertNotIn((S.CANCELLED, S.CANCELLED), self.subtask_spec)
        self.assertTrue({(P.AWAITING_APPROVAL, P.CANCELLED), (P.AWAITING_ACCEPTANCE, P.ACCEPTED),
                         (P.AWAITING_ACCEPTANCE, P.REJECTED), (P.DRAFTING, P.AWAITING_APPROVAL)} <= self.plan_spec)
        self.assertEqual({b for a, b in self.plan_spec if a in FINAL_PLAN}, set())

    def test_continuation_rows_inherit_the_state_above_and_cells_may_list_several_states(self):
        for target in (S.WAITING, S.RUNNING, S.VERIFYING, S.CORRECTING, S.NEEDS_REVIEW):
            self.assertIn((S.BLOCKED, target), self.subtask_spec)
        for state in (S.RUNNING, S.VERIFYING, S.CORRECTING):
            self.assertIn((state, S.FAILED), self.subtask_spec)
            self.assertIn((S.NEEDS_REVIEW, state), self.subtask_spec)
        self.assertIn((S.VERIFYING, S.UNVERIFIABLE), self.subtask_spec)

    def test_a_named_state_keeps_its_row_back_to_itself_but_a_wildcard_does_not(self):
        self.assertEqual({(a, b) for a, b in self.subtask_spec if a == b}, {(S.NEEDS_REVIEW, S.NEEDS_REVIEW)})

    def test_a_row_the_code_does_not_allow_is_reported(self):
        text = self.text.replace(
            "| | `declined` |", "| | `accepted` | The Owner skips the review. |\n| | `declined` |", 1)
        drifted = spec_edges(task_state_tables(text)[0], PlanState)
        self.assertEqual(drifted - PLAN_CODE, {(P.AWAITING_APPROVAL, P.ACCEPTED)})

    def test_a_code_transition_the_spec_lacks_is_reported(self):
        text = self.text.replace("| Any live state | `cancelled` | The plan is cancelled. |\n", "", 1)
        drifted = spec_edges(task_state_tables(text)[1], SubtaskState, SPEC_LIVE)
        self.assertEqual(SUBTASK_CODE - drifted - (SUBTASK_CODE - self.subtask_spec),
                         {(state, S.CANCELLED) for state in SPEC_LIVE})

    def test_a_continuation_row_under_the_wrong_state_is_reported(self):
        text = self.text.replace(
            "| | `skipped` |", "| | `verifying` | A prerequisite is late. |\n| | `skipped` |", 1)
        drifted = spec_edges(task_state_tables(text)[1], SubtaskState, SPEC_LIVE)
        self.assertEqual(drifted - SUBTASK_CODE, {(S.WAITING, S.VERIFYING)})

    def test_a_dropped_subtask_row_the_code_relies_on_is_reported(self):
        for row, lost in (
            ("| | `needs_review` | Reconciliation cannot settle", {(S.NEEDS_REVIEW, S.NEEDS_REVIEW)}),
            ("| | `failed` | Scope expansion", {(S.RUNNING, S.FAILED), (S.CORRECTING, S.FAILED)}),
        ):
            with self.subTest(row=row):
                start = self.text.index(row)
                text = self.text[:start] + self.text[self.text.index("\n", start) + 1:]
                drifted = spec_edges(task_state_tables(text)[1], SubtaskState, SPEC_LIVE)
                self.assertTrue(lost <= SUBTASK_CODE - drifted)

    def test_a_state_the_code_does_not_know_stops_the_parse(self):
        text = self.text.replace("| | `expired` |", "| | `lapsed` |", 1)
        with self.assertRaises(ValueError):
            spec_edges(task_state_tables(text)[0], PlanState)


class SpecTriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SPEC.read_text(encoding="utf-8")
        cls.plan_rows, cls.subtask_rows = task_state_tables(cls.text)
        cls.plan_spec = spec_triples(cls.plan_rows, PlanState, PLAN_MEANINGS)
        cls.subtask_spec = spec_triples(cls.subtask_rows, SubtaskState, SUBTASK_MEANINGS, SPEC_LIVE)

    def test_every_spec_row_is_mapped_to_a_code_trigger_and_no_mapping_is_left_over(self):
        for rows, enum, meanings, live in ((self.plan_rows, PlanState, PLAN_MEANINGS, frozenset()),
                                           (self.subtask_rows, SubtaskState, SUBTASK_MEANINGS, SPEC_LIVE)):
            keys = {key for key, _, _ in spec_rows(rows, enum, live)}
            self.assertEqual((keys - set(meanings), set(meanings) - keys), (set(), set()))

    def test_every_plan_transition_the_spec_names_is_in_the_code_with_that_trigger(self):
        self.assertEqual(self.plan_spec - plan_triples(PLAN_TRANSITIONS), set())

    def test_the_code_has_no_plan_transition_the_spec_lacks_except_staying_in_a_state(self):
        self.assertEqual(plan_triples(PLAN_TRANSITIONS) - self.plan_spec, STATE_KEEPING_TRIGGERS)

    def test_every_subtask_transition_the_spec_names_is_in_the_code_with_that_trigger(self):
        self.assertEqual(self.subtask_spec - subtask_triples(SUBTASK_TRANSITIONS), set())

    def test_the_code_has_no_subtask_transition_the_spec_lacks(self):
        self.assertEqual(subtask_triples(SUBTASK_TRANSITIONS) - self.subtask_spec, set())

    def test_swapping_the_triggers_of_pass_and_final_fail_is_reported(self):
        swapped = dict(SUBTASK_TRANSITIONS)
        swapped[(S.VERIFYING, T.PASS)] = frozenset({S.FAILED})
        swapped[(S.VERIFYING, T.FAIL_FINAL)] = frozenset({S.PASSED})
        self.assertEqual({(a, b) for a, _, b in subtask_triples(swapped)}, SUBTASK_CODE)
        self.assertEqual(self.subtask_spec - subtask_triples(swapped),
                         {(S.VERIFYING, T.PASS, S.PASSED), (S.VERIFYING, T.FAIL_FINAL, S.FAILED)})
        self.assertEqual(subtask_triples(swapped) - self.subtask_spec,
                         {(S.VERIFYING, T.PASS, S.FAILED), (S.VERIFYING, T.FAIL_FINAL, S.PASSED)})

    def test_swapping_the_triggers_of_accept_and_reject_is_reported(self):
        swapped = dict(PLAN_TRANSITIONS)
        swapped[(P.AWAITING_ACCEPTANCE, T.ACCEPT)] = P.REJECTED
        swapped[(P.AWAITING_ACCEPTANCE, T.REJECT)] = P.ACCEPTED
        self.assertEqual({(a, b) for a, _, b in plan_triples(swapped)}, PLAN_CODE)
        self.assertEqual(self.plan_spec - plan_triples(swapped),
                         {(P.AWAITING_ACCEPTANCE, T.ACCEPT, P.ACCEPTED), (P.AWAITING_ACCEPTANCE, T.REJECT, P.REJECTED)})
        self.assertEqual(plan_triples(swapped) - self.plan_spec - STATE_KEEPING_TRIGGERS,
                         {(P.AWAITING_ACCEPTANCE, T.ACCEPT, P.REJECTED), (P.AWAITING_ACCEPTANCE, T.REJECT, P.ACCEPTED)})

    def test_a_spec_row_with_no_mapped_trigger_is_reported(self):
        added = self.text.replace(
            "| | `declined` |", "| | `accepted` | The Owner skips the review. |\n| | `declined` |", 1)
        with self.assertRaises(ValueError):
            spec_triples(task_state_tables(added)[0], PlanState, PLAN_MEANINGS)
        reworded = self.text.replace("The Owner approves rN.", "The Owner signs off rN.", 1)
        with self.assertRaises(ValueError):
            spec_triples(task_state_tables(reworded)[0], PlanState, PLAN_MEANINGS)

    def test_a_mapping_whose_states_differ_from_the_next_state_cell_is_reported(self):
        key = ("`awaiting_acceptance`", "`accepted` or `rejected`", "The Owner accepts or rejects the result.")
        for meaning in (((T.ACCEPT, P.ACCEPTED),), ((T.ACCEPT, P.ACCEPTED), (T.REJECT, P.DECLINED))):
            with self.subTest(meaning=meaning), self.assertRaises(ValueError):
                spec_triples(self.plan_rows, PlanState, {**PLAN_MEANINGS, key: meaning})

    def test_a_mapping_left_over_after_its_spec_row_is_removed_is_reported(self):
        start = self.text.index("| | `expired` |")
        text = self.text[:start] + self.text[self.text.index("\n", start) + 1:]
        keys = {key for key, _, _ in spec_rows(task_state_tables(text)[0], PlanState)}
        self.assertEqual(set(PLAN_MEANINGS) - keys,
                         {("`awaiting_approval` (rN)", "`expired`", "Seven days pass without a decision.")})


if __name__ == "__main__":
    unittest.main()
