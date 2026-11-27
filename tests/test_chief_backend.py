import json
import sqlite3
import stat
import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from lark_dispatch import chief_backend
from lark_dispatch.chief_backend import handle
from lark_dispatch.chief_domain import (
    Approve, DraftFailed, DraftReady, Pass, ScopeIn, ScopeOut, Status, due_timers,
)
from lark_dispatch.chief_store import AgentReport, ChiefAnswer, ChiefStore, OwnerMessage, StaleVersion
from lark_dispatch.direct_backend import DirectConfig, DirectTable

START = datetime(2026, 10, 28, 9, 0, tzinfo=timezone.utc)
BODY = {"goal": "ตรวจเอกสารสังเคราะห์", "acceptance": ["รายงานครบ"], "subtasks": [
    {"repo": "docs", "title": "อ่านเอกสาร", "depends_on": []},
    {"repo": "docs", "title": "สรุปผล", "depends_on": [1]},
    {"repo": "docs", "title": "ตรวจรูปแบบ", "depends_on": []},
]}
# Changed acceptance criteria make every Subtask of the previous revision run again.
REWORDED = {**BODY, "acceptance": ["รายงานครบและตรวจแล้ว"]}


class ChiefCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = DirectConfig("ou_owner", root / "state", {"docs": str(root)})
        self.now = START
        self.counter = 0

    def tearDown(self):
        self.temp.cleanup()

    def call(self, op, **fields):
        return handle({"op": op, **fields}, self.config, self.now)

    def say(self, text, sender="ou_owner"):
        self.counter += 1
        return self.call("process", sender_open_id=sender, message_id=f"om_{self.counter:010d}", text=text)

    def rows(self, sql, *args):
        connection = sqlite3.connect(self.config.state_dir / "chief.sqlite3")
        try:
            return connection.execute(sql, args).fetchall()
        finally:
            connection.close()

    def drain(self):
        sent = []
        while True:
            message = self.call("next_outbox")["message"]
            if not message:
                return sent
            sent.append(message)
            self.assertTrue(self.call("ack_outbox", uuid=message["uuid"])["acknowledged"])

    def request_id(self, kind):
        return self.rows("SELECT request_id FROM chief_requests WHERE kind=? AND status='open'", kind)[0][0]

    def state(self, plan_id=1):
        return self.rows("SELECT state, revision, pending FROM plans WHERE plan_id=?", plan_id)[0]

    def subtask_states(self, plan_id=1):
        return [r[0] for r in self.rows("SELECT state FROM subtasks WHERE plan_id=? ORDER BY subtask_no", plan_id)]

    def propose(self, instruction="ตรวจเอกสารสังเคราะห์"):
        self.say(f"งาน {instruction}")
        plan_id = self.rows("SELECT MAX(plan_id) FROM plans")[0][0]
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        return plan_id

    def start(self):
        plan_id = self.propose()
        self.say(f"ยืนยัน P{plan_id}-r1")
        return plan_id

    def event(self, no, name, plan_id=1, **fields):
        self.counter += 1
        if name == "verdict" and "round" not in fields:
            fields["round"] = self.rows("SELECT correction_rounds FROM subtasks WHERE plan_id=? AND subtask_no=?",
                                        plan_id, no)[0][0]
        return self.call("subtask_event", plan_id=plan_id, subtask_no=no, event=name,
                         event_id=f"ev-{self.counter}", **fields)

    def pass_subtask(self, no, plan_id=1):
        self.event(no, "started", plan_id)
        self.event(no, "committed", plan_id)
        return self.event(no, "verdict", plan_id, verdict="pass")

    def finish_all(self, plan_id=1):
        for no in (1, 2, 3):
            self.pass_subtask(no, plan_id)


class ParseBodyTests(unittest.TestCase):
    def test_stored_json_is_byte_identical_to_the_validated_dict(self):
        wire = {"goal": "  ตรวจเอกสารสังเคราะห์ ", "acceptance": [" รายงานครบ", "ไม่มีข้อมูลจริง "], "subtasks": [
            {"repo": "docs", "title": " อ่านเอกสาร", "depends_on": []},
            {"repo": " docs ", "title": "สรุปผล ", "depends_on": [1]},
            {"repo": "docs", "title": "ตรวจรูปแบบ"},
            {"repo": "docs", "title": "รวมผล", "depends_on": [2, 1]},
        ]}
        previous = {"goal": "ตรวจเอกสารสังเคราะห์", "acceptance": ["รายงานครบ", "ไม่มีข้อมูลจริง"], "subtasks": [
            {"repo": "docs", "title": "อ่านเอกสาร", "depends_on": []},
            {"repo": "docs", "title": "สรุปผล", "depends_on": [1]},
            {"repo": "docs", "title": "ตรวจรูปแบบ", "depends_on": []},
            {"repo": "docs", "title": "รวมผล", "depends_on": [2, 1]},
        ]}
        body = chief_backend.parse_body(wire, {"docs"})
        self.assertEqual(json.dumps(asdict(body), ensure_ascii=False), json.dumps(previous, ensure_ascii=False))
        self.assertEqual(json.dumps(asdict(chief_backend.parse_body(BODY)), ensure_ascii=False),
                         json.dumps(BODY, ensure_ascii=False))


class IngressTests(ChiefCase):
    def test_other_senders_and_malformed_messages_are_rejected_without_a_trace(self):
        with self.assertRaisesRegex(ValueError, "Unauthorized"):
            self.say("งาน ตรวจเอกสาร", sender="ou_other")
        with self.assertRaisesRegex(ValueError, "Unauthorized"):
            self.call("process", sender_open_id="ou_owner", message_id="bad id", text="งาน x")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plans")[0][0], 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM received_messages")[0][0], 0)

    def test_duplicate_lark_message_is_a_no_op(self):
        first = self.call("process", sender_open_id="ou_owner", message_id="om_1234567890", text="งาน ตรวจ")
        again = self.call("process", sender_open_id="ou_owner", message_id="om_1234567890", text="งาน ตรวจ")
        self.assertEqual(first["plan_id"], 1)
        self.assertEqual(again, {"duplicate": True})
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plans")[0][0], 1)
        self.assertEqual(len(self.drain()), 1)

    def test_question_is_handed_back_and_creates_no_plan(self):
        result = self.say("ถาม วันนี้วันอะไร")
        self.assertEqual(result, {"question": "วันนี้วันอะไร"})
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plans")[0][0], 0)
        self.assertEqual(self.drain(), [])

    def test_unknown_text_gets_the_help_reply(self):
        self.say("สวัสดี")
        (message,) = self.drain()
        self.assertIn("งาน <คำสั่ง>", message["text"])

    def test_store_file_is_owner_only(self):
        self.say("สวัสดี")
        mode = stat.S_IMODE((self.config.state_dir / "chief.sqlite3").stat().st_mode)
        self.assertEqual(mode & 0o077, 0)

    def test_legacy_repo_mode_form_becomes_a_chief_instruction(self):
        self.say("งาน docs draft เขียนสรุปสังเคราะห์")
        self.assertFalse((self.config.state_dir / "direct_requests.sqlite3").exists())
        self.assertEqual(self.rows("SELECT instruction FROM plans")[0][0], "docs draft เขียนสรุปสังเคราะห์")

    def test_sensitive_instruction_is_refused_before_any_chief_request(self):
        for text in ("งาน ส่งรายงานไป somchai@example.com", "งาน ใช้ api_key=example-private-value",
                     "งาน โทร 0812345678", "งาน บัตร 1234567890123"):
            self.say(text)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plans")[0][0], 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests")[0][0], 0)
        replies = self.drain()
        self.assertEqual(len(replies), 4)
        self.assertTrue(all("ข้อมูลอ่อนไหว" in m["text"] for m in replies))
        plan_id = self.propose()
        self.say(f"แก้ P{plan_id}-r1 ส่งผลไป somchai@example.com")
        self.assertEqual(self.state(), ("awaiting_approval", 1, None))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests WHERE kind IN ('draft','scope') "
                                   "AND status='open'")[0][0], 0)


class PlanFlowTests(ChiefCase):
    def test_new_instruction_is_drafted_presented_approved_and_started_once(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        self.assertEqual(self.state(), ("drafting", 0, "draft"))
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.assertEqual(self.state(), ("awaiting_approval", 1, None))
        texts = [m["text"] for m in self.drain()]
        self.assertIn("P1-r1", texts[-1])
        self.assertIn("S2 [docs] สรุปผล (ต่อจาก S1)", texts[-1])
        self.say("ยืนยัน P1-r1")
        self.assertEqual(self.state()[0], "in_progress")
        self.say("ยืนยัน P1-r1")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests WHERE kind='start'")[0][0], 1)
        self.assertIn("in_progress", self.drain()[-1]["text"])

    def test_wrong_state_and_superseded_revision_are_refused_with_current_facts(self):
        self.propose()
        self.say("รับงาน P1-r1")
        self.assertIn("awaiting_approval", self.drain()[-1]["text"])
        self.say("แก้ P1-r1 เพิ่มข้อกำหนด")
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.drain()
        self.say("ยืนยัน P1-r1")
        self.assertIn("P1-r2", self.drain()[-1]["text"])
        self.assertEqual(self.state()[0], "awaiting_approval")
        self.say("ยืนยัน P9-r1")
        self.assertIn("ไม่พบ P9", self.drain()[-1]["text"])

    def test_change_before_approval_creates_the_next_revision(self):
        self.propose()
        self.say("แก้ P1-r1 เพิ่มตรวจสอบรูปแบบ")
        self.assertEqual(self.state(), ("drafting", 1, "draft"))
        self.say("ยืนยัน P1-r1")
        self.assertIn("drafting", self.drain()[-1]["text"])
        self.call("draft_result", request_id=self.request_id("draft"), ok=True,
                  body={**BODY, "subtasks": BODY["subtasks"][:1]})
        self.assertEqual(self.state(), ("awaiting_approval", 2, None))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plan_revisions WHERE plan_id=1")[0][0], 2)
        self.say("ยืนยัน P1-r2")
        self.assertEqual(self.subtask_states(), ["waiting"])

    def test_decline_is_final(self):
        self.propose()
        self.say("ปฏิเสธ P1-r1")
        self.assertEqual(self.state()[0], "declined")
        self.assertIsNotNone(self.rows("SELECT final_decision_at FROM plans")[0][0])

    def test_failed_draft_cancels_with_draft_failed(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        self.call("draft_result", request_id=self.request_id("draft"), ok=False)
        self.assertEqual(self.rows("SELECT state, reason FROM plans")[0], ("cancelled", "draft_failed"))
        self.assertIsNotNone(self.rows("SELECT final_decision_at FROM plans")[0][0])

    def test_stale_or_malformed_chief_results_change_nothing(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        request = self.request_id("draft")
        with self.assertRaises(ValueError):
            self.call("draft_result", request_id=request, ok=True, body={"goal": "x", "subtasks": []})
        with self.assertRaises(ValueError):
            self.call("draft_result", request_id=request, ok=True,
                      body={**BODY, "subtasks": [{"repo": "elsewhere", "title": "x"}]})
        self.assertEqual(self.state()[0], "drafting")
        self.call("draft_result", request_id=request, ok=True, body=BODY)
        replay = self.call("draft_result", request_id=request, ok=True, body=BODY)
        self.assertFalse(replay["ok"])
        self.assertEqual(self.state()[1], 1)
        self.assertFalse(self.call("scope_result", request_id=request, ok=True, in_scope=True, affected=[1])["ok"])

    def test_draft_result_that_loses_a_race_with_an_owner_revision_changes_nothing(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        request = self.request_id("draft")
        real, raced = chief_backend._open_request, []

        def open_then_lose_the_race(store, command, kinds):
            found = real(store, command, kinds)
            if not raced:
                raced.append(True)
                self.call("draft_result", request_id=request, ok=True, body=BODY)
                self.say("แก้ P1-r1 เปลี่ยนเป้าหมาย")
            return found

        with mock.patch.object(chief_backend, "_open_request", open_then_lose_the_race):
            late = self.call("draft_result", request_id=request, ok=True, body={**BODY, "goal": "ร่างเก่า"})
        self.assertFalse(late["ok"])
        self.assertEqual(self.state(), ("drafting", 1, "draft"))
        self.assertEqual(self.rows("SELECT body_json FROM plan_revisions"), [(json.dumps(BODY, ensure_ascii=False),)])
        self.assertEqual(self.rows("SELECT kind, status FROM chief_requests WHERE request_id>?", request),
                         [("draft", "open")])

    def test_result_for_an_older_open_request_is_refused_and_closes_nothing(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        older = self.request_id("draft")
        connection = sqlite3.connect(self.config.state_dir / "chief.sqlite3")
        connection.execute("INSERT INTO chief_requests (plan_id,revision,kind,payload_json,created_at) "
                           "VALUES (1,0,'draft','{}','2026-10-28T09:00:00Z')")
        connection.commit()
        connection.close()
        late = self.call("draft_result", request_id=older, ok=True, body=BODY)
        self.assertFalse(late["ok"])
        self.assertEqual(self.state(), ("drafting", 0, "draft"))
        self.assertEqual(self.rows("SELECT status FROM chief_requests ORDER BY request_id"), [("open",), ("open",)])
        self.assertTrue(self.call("draft_result", request_id=older + 1, ok=True, body=BODY)["ok"])
        self.assertEqual(self.rows("SELECT status FROM chief_requests ORDER BY request_id"), [("open",), ("done",)])

    def test_a_chief_result_cannot_be_applied_without_naming_its_request(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        store = ChiefStore(self.config.state_dir / "chief.sqlite3")
        try:
            body = chief_backend.parse_body(BODY)
            for bare in (DraftReady(1, body), DraftFailed(1), ScopeIn(1, (1,)), ScopeOut(1, "x")):
                with self.assertRaises(ValueError):
                    store.apply(bare, self.now)
        finally:
            store.close()
        self.assertEqual(self.state(), ("drafting", 0, "draft"))

    def test_a_command_in_the_wrong_envelope_is_refused_before_it_reaches_the_database(self):
        self.say("งาน ตรวจเอกสารสังเคราะห์")
        store = ChiefStore(self.config.state_dir / "chief.sqlite3")
        try:
            for wrong in (OwnerMessage("om_9999999999", DraftFailed(1)), AgentReport("ev-wrong", Approve(1, 1)),
                          ChiefAnswer(1, Approve(1, 1)), OwnerMessage("om_9999999998", AgentReport("ev", Pass(1, 1, 0)))):
                with self.assertRaises(ValueError):
                    store.apply(wrong, self.now)
        finally:
            store.close()
        self.assertEqual(self.state(), ("drafting", 0, "draft"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM received_messages WHERE message_id LIKE 'om_99%' "
                                   "OR message_id LIKE 'event:%'")[0][0], 0)

    def test_chief_may_revise_a_draft_awaiting_approval(self):
        self.propose()
        self.call("revise", plan_id=1, text="ปรับตามกฎของ repo")
        self.assertEqual(self.state(), ("drafting", 1, "draft"))
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.assertEqual(self.state(), ("awaiting_approval", 2, None))

    def test_status_lists_open_plans_and_one_plan_with_subtasks(self):
        self.say("สถานะ")
        self.assertEqual(self.drain()[-1]["text"], "ไม่มีแผนที่ค้างอยู่")
        self.start()
        self.say("สถานะ")
        self.assertIn("P1-r1: in_progress", self.drain()[-1]["text"])
        self.say("สถานะ P1")
        detail = self.drain()[-1]["text"]
        self.assertIn("S2 waiting [docs] สรุปผล", detail)
        self.say("สถานะ P9")
        self.assertIn("ไม่พบ P9", self.drain()[-1]["text"])

    def status_with_a_writer_between_reads(self, command, write):
        self.start()
        case, fired = self, []

        class Interleaved(ChiefStore):
            def subtasks(self, plan_id):
                if not fired:
                    fired.append(True)
                    write(case)
                return super().subtasks(plan_id)

        store = Interleaved(self.config.state_dir / "chief.sqlite3")
        try:
            return chief_backend._status(store, self.config, command)
        finally:
            store.close()

    def test_status_of_one_plan_reads_a_single_snapshot(self):
        text = self.status_with_a_writer_between_reads(Status(1),
                                                       lambda case: case.say("ยกเลิก P1"))
        self.assertEqual(self.state()[0], "cancelled")
        self.assertEqual(text.splitlines()[0], "P1-r1: in_progress")
        self.assertEqual([line.split()[1] for line in text.splitlines()[1:]], ["waiting"] * 3)

    def test_status_of_all_open_plans_reads_a_single_snapshot(self):
        text = self.status_with_a_writer_between_reads(Status(), lambda case: case.finish_all())
        self.assertEqual(self.state()[0], "awaiting_acceptance")
        self.assertEqual(text, "P1-r1: in_progress (งานย่อยเสร็จ 0/3)")

    def test_cancel_from_every_non_final_state(self):
        def reach_drafting():
            self.say("งาน ตรวจเอกสารสังเคราะห์")
            return self.rows("SELECT MAX(plan_id) FROM plans")[0][0]

        def reach_awaiting_approval():
            return self.propose()

        def reach_in_progress():
            return self.start()

        def reach_awaiting_acceptance():
            plan_id = self.start()
            self.finish_all(plan_id)
            return plan_id

        for name, reach in (("drafting", reach_drafting), ("awaiting_approval", reach_awaiting_approval),
                            ("in_progress", reach_in_progress), ("awaiting_acceptance", reach_awaiting_acceptance)):
            with self.subTest(state=name):
                plan_id = reach()
                self.assertEqual(self.state(plan_id)[0], name)
                self.say(f"ยกเลิก P{plan_id}")
                self.assertEqual(self.state(plan_id)[0], "cancelled")
                self.assertIsNotNone(self.rows("SELECT final_decision_at FROM plans WHERE plan_id=?", plan_id)[0][0])
                self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests WHERE plan_id=? AND status='open' "
                                           "AND kind IN ('draft','scope')", plan_id)[0][0], 0)
                self.say(f"ยกเลิก P{plan_id}")
                self.assertIn("cancelled", self.drain()[-1]["text"])

    def test_cancel_stops_agents_and_keeps_the_work_records(self):
        self.start()
        self.event(1, "started")
        self.say("ยกเลิก P1")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests WHERE kind='stop'")[0][0], 1)
        self.assertEqual(self.subtask_states(), ["cancelled"] * 3)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plan_revisions")[0][0], 1)


class WorkflowTests(ChiefCase):
    def test_dependents_are_skipped_while_independent_subtasks_finish(self):
        self.start()
        self.event(1, "started")
        self.event(1, "committed")
        self.event(3, "started")
        for _ in range(2):
            self.event(1, "verdict", verdict="fail")
            self.event(1, "corrected")
        self.event(1, "verdict", verdict="unverifiable")
        self.assertEqual(self.subtask_states(), ["unverifiable", "skipped", "running"])
        self.assertEqual(self.state()[0], "in_progress")
        self.event(3, "committed")
        self.event(3, "verdict", verdict="pass")
        self.assertEqual(self.state()[0], "awaiting_acceptance")

    def test_late_duplicate_verdict_does_not_burn_a_correction_round(self):
        self.start()
        self.event(1, "started")
        self.event(1, "committed")
        self.assertTrue(self.event(1, "verdict", verdict="fail", round=0)["ok"])
        self.event(1, "corrected")
        replay = self.event(1, "verdict", verdict="fail", round=0)
        self.assertFalse(replay["ok"])
        self.assertEqual(self.rows("SELECT state, correction_rounds FROM subtasks WHERE subtask_no=1"),
                         [("verifying", 1)])
        self.assertTrue(self.event(1, "verdict", verdict="pass", round=1)["ok"])

    def test_repeated_event_id_is_a_no_op(self):
        self.start()
        fields = dict(plan_id=1, subtask_no=1, event_id="ev-same")
        self.assertTrue(self.call("subtask_event", event="started", **fields)["ok"])
        self.assertTrue(self.call("subtask_event", event="committed", plan_id=1, subtask_no=1, event_id="ev-2")["ok"])
        self.assertEqual(self.call("subtask_event", event="started", **fields), {"duplicate": True})
        self.assertEqual(self.subtask_states()[0], "verifying")

    def test_events_need_an_event_id_and_verdicts_the_round_they_judge(self):
        self.start()
        self.event(1, "started")
        self.event(1, "committed")
        with self.assertRaises(ValueError):
            self.call("subtask_event", plan_id=1, subtask_no=1, event="blocked")
        with self.assertRaises(ValueError):
            self.call("subtask_event", plan_id=1, subtask_no=1, event="verdict", verdict="pass", event_id="ev-x")
        with self.assertRaises(ValueError):
            self.call("subtask_event", plan_id=1, subtask_no=1, event="verdict", verdict="pass", event_id="ev-x",
                      round=-1)
        self.assertEqual(self.subtask_states()[0], "verifying")

    def test_start_is_refused_until_the_prerequisite_passed(self):
        self.start()
        self.assertFalse(self.event(2, "started")["ok"])
        self.pass_subtask(1)
        self.assertTrue(self.event(2, "started")["ok"])

    def test_owner_is_messaged_only_for_acceptance_block_unresolved_review_and_reminders(self):
        self.start()
        self.drain()
        self.event(1, "started")
        self.event(1, "committed")
        self.event(1, "verdict", verdict="fail")
        self.event(1, "corrected")
        self.event(1, "uncertain")
        self.event(1, "reconciled", state="verifying")
        self.event(1, "verdict", verdict="pass")
        self.assertEqual(self.drain(), [])
        self.event(3, "started")
        self.event(3, "uncertain", unresolved=True)
        self.event(3, "reconciled", state="running")
        self.event(3, "blocked", reason="Orca ไม่ตอบ")
        kinds = [r[0] for r in self.rows("SELECT kind FROM outbox ORDER BY rowid")]
        self.assertEqual(kinds[-2:], ["review", "blocked"])
        self.assertNotIn("acceptance", kinds)
        self.say("ทำต่อ P1-S3")
        self.event(3, "committed")
        self.pass_subtask(2)
        self.event(3, "verdict", verdict="pass")
        self.assertEqual(self.rows("SELECT kind FROM outbox ORDER BY rowid")[-1][0], "acceptance")
        self.assertEqual(self.state()[0], "awaiting_acceptance")

    def test_blocked_subtask_resumes_only_on_the_owner_command(self):
        self.start()
        self.event(1, "started")
        self.event(1, "blocked", reason="Lark ไม่พร้อม")
        self.assertEqual(self.subtask_states()[0], "blocked")
        self.assertFalse(self.event(1, "committed")["ok"])
        self.call("tick")
        self.assertEqual(self.subtask_states()[0], "blocked")
        self.say("ทำต่อ P1-S2")
        self.assertIn("waiting", self.drain()[-1]["text"])
        self.say("ทำต่อ P1-S1")
        self.assertEqual(self.subtask_states()[0], "running")

    def test_scope_expansion_fails_the_subtask_and_skips_its_dependents(self):
        self.start()
        self.event(1, "started")
        self.event(1, "scope_expansion")
        self.assertEqual(self.subtask_states(), ["failed", "skipped", "waiting"])
        self.assertEqual(self.rows("SELECT correction_rounds, reason FROM subtasks WHERE subtask_no=1")[0],
                         (0, "scope_expansion"))

    def test_revision_after_verification_in_scope_keeps_the_revision_and_resets_the_budget(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 ปรับสรุปให้สั้นลง")
        self.assertEqual(self.state(), ("drafting", 1, "scope"))
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[2])
        self.assertEqual(self.state(), ("in_progress", 1, None))
        self.assertEqual(self.subtask_states(), ["passed", "waiting", "passed"])
        self.assertEqual(self.rows("SELECT correction_rounds FROM subtasks WHERE subtask_no=2")[0][0], 0)
        self.say("ยืนยัน P1-r1")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM chief_requests WHERE kind='start'")[0][0], 1)

    def test_revision_after_verification_out_of_scope_drafts_the_next_revision(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 เพิ่ม repo ใหม่")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.assertEqual(self.state(), ("drafting", 1, "draft"))
        self.assertEqual(json.loads(self.rows("SELECT payload_json FROM chief_requests WHERE kind='draft' "
                                              "AND status='open'")[0][0])["text"], "เพิ่ม repo ใหม่")
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=REWORDED)
        self.assertEqual(self.state(), ("awaiting_approval", 2, None))
        self.say("ยืนยัน P1-r1")
        self.assertIn("P1-r2", self.drain()[-1]["text"])
        self.say("ยืนยัน P1-r2")
        self.assertEqual(self.state()[0], "in_progress")

    def test_invalid_scope_result_leaves_the_plan_waiting(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 ปรับสรุป")
        with self.assertRaises(ValueError):
            self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[])
        with self.assertRaises(ValueError):
            self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[9])
        self.assertEqual(self.state(), ("drafting", 1, "scope"))
        self.call("scope_result", request_id=self.request_id("scope"), ok=False)
        self.assertEqual(self.rows("SELECT state, reason FROM plans")[0], ("cancelled", "draft_failed"))

    def test_acceptance_and_rejection_apply_to_the_whole_plan(self):
        for text, final in (("รับงาน P1-r1", "accepted"), ("ไม่รับ P2-r1", "rejected")):
            plan_id = self.start()
            self.finish_all(plan_id)
            self.say(text)
            self.assertEqual(self.state(plan_id)[0], final)
            self.say(text)
            self.assertIn(final, self.drain()[-1]["text"])


class VerdictHistoryTests(ChiefCase):
    VERDICTS = ("SELECT plan_id, revision, subtask_no, round, verdict, verifier, degraded, work_ref, "
                "evidence_ref, event_id, recorded_at FROM subtask_verdicts ORDER BY verdict_id")

    def judged(self, no=1, **fields):
        self.event(no, "started")
        self.event(no, "committed")
        return self.event(no, "verdict", **fields)

    def test_a_verdict_is_kept_with_who_judged_it_and_what_it_cited(self):
        self.start()
        self.judged(verdict="fail", verifier="verifier-a", degraded=True, work_ref="run-1",
                    evidence_ref="evidence/s1-r0")
        self.assertEqual(self.rows(self.VERDICTS), [
            (1, 1, 1, 0, "fail", "verifier-a", 1, "run-1", "evidence/s1-r0", f"ev-{self.counter}",
             "2026-10-28T09:00:00Z")])

    def test_the_identity_and_evidence_fields_are_optional(self):
        self.start()
        self.judged(verdict="pass")
        self.assertEqual(self.rows("SELECT verdict, verifier, degraded, work_ref, evidence_ref "
                                   "FROM subtask_verdicts"), [("pass", "", 0, "", "")])

    def test_every_round_of_a_subtask_leaves_a_row(self):
        self.start()
        self.judged(verdict="fail")
        self.event(1, "corrected")
        self.event(1, "verdict", verdict="unverifiable")
        self.event(1, "corrected")
        self.event(1, "verdict", verdict="pass")
        self.assertEqual(self.rows("SELECT round, verdict FROM subtask_verdicts ORDER BY verdict_id"),
                         [(0, "fail"), (1, "unverifiable"), (2, "pass")])

    def test_refused_and_replayed_verdicts_leave_no_row(self):
        self.start()
        self.judged(verdict="fail", round=0)
        self.event(1, "corrected")
        self.assertFalse(self.event(1, "verdict", verdict="fail", round=0)["ok"])
        self.call("subtask_event", plan_id=1, subtask_no=1, event="verdict", verdict="pass", round=1,
                  event_id="ev-same")
        self.assertEqual(self.call("subtask_event", plan_id=1, subtask_no=1, event="verdict", verdict="pass",
                                   round=1, event_id="ev-same"), {"duplicate": True})
        self.assertEqual(self.rows("SELECT round, verdict FROM subtask_verdicts ORDER BY verdict_id"),
                         [(0, "fail"), (1, "pass")])

    def test_malformed_identity_or_evidence_fields_change_nothing(self):
        self.start()
        self.event(1, "started")
        self.event(1, "committed")
        for fields in ({"degraded": "yes"}, {"verifier": "v" * 301}, {"work_ref": 7}, {"evidence_ref": ["x"]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.event(1, "verdict", verdict="pass", **fields)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM subtask_verdicts")[0][0], 0)
        self.assertEqual(self.subtask_states()[0], "verifying")

    def test_a_verdict_rolled_back_with_its_command_leaves_no_row(self):
        self.start()
        for no in (1, 2):
            self.pass_subtask(no)
        self.event(3, "started")
        self.event(3, "committed")

        class Stale(ChiefStore):
            def _load(self, plan_id):
                loaded = super()._load(plan_id)
                return (loaded[0], loaded[1] - 1) if loaded else None

        store = Stale(self.config.state_dir / "chief.sqlite3")
        try:
            with self.assertRaises(StaleVersion):
                store.apply(AgentReport("ev-lost", Pass(1, 3, judged_round=0)), self.now)
        finally:
            store.close()
        self.assertEqual(self.rows("SELECT COUNT(*) FROM subtask_verdicts WHERE event_id='ev-lost'")[0][0], 0)

    def test_verdicts_of_a_superseded_revision_survive_the_next_one(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 เพิ่ม repo ใหม่")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=REWORDED)
        self.say("ยืนยัน P1-r2")
        self.assertEqual(self.subtask_states(), ["waiting", "waiting", "waiting"])
        self.pass_subtask(1)
        self.assertEqual(self.rows("SELECT revision, subtask_no, verdict FROM subtask_verdicts ORDER BY verdict_id"),
                         [(1, 1, "pass"), (1, 2, "pass"), (1, 3, "pass"), (2, 1, "pass")])

    def test_a_subtask_restarted_in_scope_keeps_its_earlier_verdict(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 ปรับสรุปให้สั้นลง")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[2])
        self.pass_subtask(2)
        self.assertEqual(self.rows("SELECT revision, subtask_no, round, verdict FROM subtask_verdicts "
                                   "WHERE subtask_no=2 ORDER BY verdict_id"), [(1, 2, 0, "pass"), (1, 2, 0, "pass")])


class CarriedPassTests(ChiefCase):
    """Identity rule: a passed Subtask is carried into the approved revision when the new revision has the same
    subtask number with an equal repo, title, and dependencies, equal plan acceptance criteria, and every
    prerequisite also carried."""

    def revise_to(self, **changes):
        body = json.loads(json.dumps(BODY))
        for key, value in changes.items():
            if key.startswith("s"):
                body["subtasks"][int(key[1:]) - 1].update(value)
            else:
                body[key] = value
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 เปลี่ยนแผน")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=body)
        self.say("ยืนยัน P1-r2")

    def test_an_identical_revision_keeps_every_passed_subtask_and_awaits_acceptance(self):
        self.revise_to()
        self.assertEqual(self.state(), ("awaiting_acceptance", 2, None))
        self.assertEqual(self.subtask_states(), ["passed", "passed", "passed"])

    def test_only_the_changed_subtask_and_its_dependents_run_again(self):
        self.revise_to(s1={"title": "อ่านเอกสารใหม่"})
        self.assertEqual(self.subtask_states(), ["waiting", "waiting", "passed"])

    def test_a_dependent_of_a_carried_subtask_starts_as_usual(self):
        self.revise_to(s2={"title": "สรุปผลใหม่"})
        self.assertEqual(self.subtask_states(), ["passed", "waiting", "passed"])
        self.assertEqual(self.event(2, "started")["event"], "start")
        self.event(2, "committed")
        self.event(2, "verdict", verdict="pass")
        self.assertEqual(self.state(), ("awaiting_acceptance", 2, None))

    def test_changed_acceptance_criteria_run_every_subtask_again(self):
        self.revise_to(acceptance=["รายงานครบและตรวจแล้ว"])
        self.assertEqual(self.subtask_states(), ["waiting", "waiting", "waiting"])

    def test_changed_dependencies_run_the_subtask_again(self):
        self.revise_to(s3={"depends_on": [1]})
        self.assertEqual(self.subtask_states(), ["passed", "passed", "waiting"])

    def test_a_subtask_that_did_not_pass_is_not_carried(self):
        self.start()
        self.pass_subtask(1)
        self.event(2, "started")
        self.event(2, "committed")
        for _ in range(2):
            self.event(2, "verdict", verdict="fail")
            self.event(2, "corrected")
        self.event(2, "verdict", verdict="fail")
        self.pass_subtask(3)
        self.assertEqual(self.subtask_states(), ["passed", "failed", "passed"])
        self.say("แก้ P1-r1 เปลี่ยนแผน")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.say("ยืนยัน P1-r2")
        self.assertEqual(self.subtask_states(), ["passed", "waiting", "passed"])

    def test_a_carried_subtask_keeps_its_verdict_history_and_records_no_restart_edge(self):
        self.revise_to(s1={"title": "อ่านเอกสารใหม่"})
        self.assertEqual(self.rows("SELECT revision, subtask_no, verdict FROM subtask_verdicts ORDER BY verdict_id"),
                         [(1, 1, "pass"), (1, 2, "pass"), (1, 3, "pass")])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM subtask_audit_events WHERE subtask_no=3 "
                                   "AND to_state='waiting'")[0][0], 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM subtask_audit_events WHERE revision=2")[0][0], 0)

    def test_a_revision_edited_again_before_approval_still_carries_the_earlier_pass(self):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 เปลี่ยนแผน")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.say("แก้ P1-r2 เปลี่ยนอีกครั้ง")
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.assertEqual(self.state(), ("awaiting_approval", 3, None))
        self.say("ยืนยัน P1-r3")
        self.assertEqual(self.subtask_states(), ["passed", "passed", "passed"])

    def revise_out_of_scope(self, *bodies):
        self.start()
        self.finish_all()
        self.say("แก้ P1-r1 เปลี่ยนแผน")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        for revision, body in enumerate(bodies, 2):
            if revision > 2:
                self.say(f"แก้ P1-r{revision - 1} เปลี่ยนอีกครั้ง")
            self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=body)
        self.drain()

    def test_an_unapproved_draft_with_other_criteria_does_not_erase_a_pass_the_approved_revision_carries(self):
        self.revise_out_of_scope(REWORDED, BODY)
        self.say("ยืนยัน P1-r3")
        self.assertEqual(self.state(), ("awaiting_acceptance", 3, None))
        self.assertEqual(self.subtask_states(), ["passed", "passed", "passed"])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM subtask_audit_events WHERE revision > 1")[0][0], 0)
        self.assertIn("P1-r3 พร้อมให้ตรวจรับ", self.drain()[-1]["text"])

    def test_a_declined_draft_leaves_the_results_of_the_approved_revision_in_place(self):
        self.revise_out_of_scope(REWORDED)
        self.say("ปฏิเสธ P1-r2")
        self.assertEqual(self.state()[0], "declined")
        self.assertEqual(self.subtask_states(), ["passed", "passed", "passed"])

    def test_status_names_the_approved_revision_whose_subtasks_it_shows_while_a_draft_awaits_approval(self):
        self.revise_out_of_scope(BODY)
        self.say("สถานะ P1")
        lines = self.drain()[-1]["text"].splitlines()
        self.assertEqual(lines[0], "P1-r2: awaiting_approval")
        self.assertIn("P1-r1", lines[1])
        self.assertEqual(lines[2], "S1 passed [docs] อ่านเอกสาร")
        self.say("สถานะ")
        self.assertIn("P1-r1", self.drain()[-1]["text"])


class TimerTests(ChiefCase):
    def test_unapproved_plan_expires_after_seven_days_silently(self):
        self.propose()
        self.drain()
        self.now = START + timedelta(days=7) - timedelta(seconds=1)
        self.call("tick")
        self.assertEqual(self.state()[0], "awaiting_approval")
        self.now = START + timedelta(days=7)
        self.assertEqual(self.call("tick"), {"events": ["expire"]})
        self.assertEqual(self.state()[0], "expired")
        self.assertIsNotNone(self.rows("SELECT final_decision_at FROM plans")[0][0])
        self.assertEqual(self.drain(), [])
        self.say("ยืนยัน P1-r1")
        self.assertIn("expired", self.drain()[-1]["text"])

    def test_unaccepted_plan_is_reminded_every_seven_days_and_never_expires(self):
        self.start()
        self.finish_all()
        self.drain()
        for week in (1, 2, 3):
            self.now = START + timedelta(days=7 * week)
            self.assertEqual(self.call("tick"), {"events": ["remind"]})
            self.assertEqual(self.call("tick"), {"events": []})
            (reminder,) = self.drain()
            self.assertIn("P1-r1", reminder["text"])
        self.assertEqual(self.state()[0], "awaiting_acceptance")
        self.assertEqual(self.rows("SELECT uuid FROM outbox WHERE kind='reminder' ORDER BY rowid"),
                         [("P1-r1-reminder-1",), ("P1-r1-reminder-2",), ("P1-r1-reminder-3",)])

    def test_a_late_tick_is_followed_by_a_reminder_seven_days_later(self):
        self.start()
        self.finish_all()
        self.drain()
        for day, events in ((8, ["remind"]), (14, []), (14.99, []), (15, ["remind"]), (21, []), (22, ["remind"]),
                            (40, ["remind"]), (46, []), (47, ["remind"])):
            self.now = START + timedelta(days=day)
            self.assertEqual(self.call("tick"), {"events": events}, day)
        self.assertEqual(len(self.drain()), 5)

    def test_a_reminder_sent_late_in_an_outage_is_not_followed_by_one_a_minute_later(self):
        self.start()
        self.finish_all()
        self.drain()
        sent = timedelta(days=14, minutes=-1)
        for at, events in ((sent, ["remind"]), (timedelta(days=14), []),
                           (sent + timedelta(days=7, seconds=-1), []), (sent + timedelta(days=7), ["remind"])):
            self.now = START + at
            self.assertEqual(self.call("tick"), {"events": events}, at)

    def test_two_ticks_reading_the_same_due_plan_send_one_reminder(self):
        self.start()
        self.finish_all()
        self.drain()
        self.now = START + timedelta(days=8)
        path = self.config.state_dir / "chief.sqlite3"
        first, second = ChiefStore(path), ChiefStore(path)
        try:
            due = [due_timers(store.open_plans(), self.now) for store in (first, second)]
            results = [store.apply(cmd, self.now) for store, cmds in zip((first, second), due) for cmd in cmds]
        finally:
            first.close()
            second.close()
        self.assertEqual([r["event"] for r in results if r["ok"]], ["remind"])
        self.assertEqual(self.rows("SELECT uuid FROM outbox WHERE kind='reminder'"), [("P1-r1-reminder-1",)])

    def test_expiry_read_before_the_owner_revised_does_not_expire_the_new_draft(self):
        self.propose()
        stale = ChiefStore(self.config.state_dir / "chief.sqlite3")
        try:
            self.now = START + timedelta(days=8)
            (expire,) = due_timers(stale.open_plans(), self.now)
            self.now = START + timedelta(days=7, hours=23)
            self.say("แก้ P1-r1 เปลี่ยนเป้าหมาย")
            self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
            self.now = START + timedelta(days=8)
            self.assertFalse(stale.apply(expire, self.now)["ok"])
        finally:
            stale.close()
        self.assertEqual(self.state(), ("awaiting_approval", 2, None))

    def test_timer_ignores_a_plan_that_moved_on(self):
        self.propose()
        self.say("ยืนยัน P1-r1")
        self.now = START + timedelta(days=30)
        self.assertEqual(self.call("tick"), {"events": []})
        self.assertEqual(self.state()[0], "in_progress")


class OutboxTests(ChiefCase):
    def test_uuid_is_stable_across_retries_and_distinct_per_message(self):
        self.propose()
        first = self.call("next_outbox")["message"]
        self.assertEqual(first["uuid"], "P1-r0-reply-1")
        self.assertIsNone(self.call("next_outbox")["message"])
        self.now += timedelta(seconds=61)
        again = self.call("next_outbox")["message"]
        self.assertEqual((again["uuid"], again["text"]), (first["uuid"], first["text"]))
        self.call("ack_outbox", uuid=first["uuid"])
        second = self.call("next_outbox")["message"]
        self.assertEqual(second["uuid"], "P1-r1-plan-1")
        self.assertTrue(len(second["uuid"]) <= 50)

    def test_redelivery_after_an_hour_keeps_the_uuid_and_is_labelled(self):
        self.say("สวัสดี")
        first = self.call("next_outbox")["message"]
        self.now += timedelta(minutes=59)
        within = self.call("next_outbox")["message"]
        self.assertEqual(within["text"], first["text"])
        self.now += timedelta(minutes=2)
        late = self.call("next_outbox")["message"]
        self.assertEqual(late["uuid"], first["uuid"])
        self.assertEqual(late["text"], "[ส่งซ้ำ] " + first["text"])

    def test_ack_needs_an_attempt(self):
        self.say("สวัสดี")
        self.assertFalse(self.call("ack_outbox", uuid="P0-r0-info-1")["acknowledged"])

    def test_a_message_the_channel_keeps_refusing_is_retried_with_growing_gaps_and_never_dropped(self):
        self.say("สวัสดี")
        for gap in (1, 2, 4, 8, 16, 32, 60, 60, 60, 60):
            self.assertIsNotNone(self.call("next_outbox")["message"], gap)
            self.now += timedelta(minutes=gap) - timedelta(seconds=1)
            self.assertIsNone(self.call("next_outbox")["message"], gap)
            self.now += timedelta(seconds=1)
        self.now += timedelta(days=30)
        message = self.call("next_outbox")["message"]
        self.assertTrue(self.call("ack_outbox", uuid=message["uuid"])["acknowledged"])
        self.assertIsNone(self.call("next_outbox")["message"])

    def test_messages_leave_in_order_and_an_ack_is_single_use(self):
        self.propose()
        sent = self.drain()
        self.assertEqual([m["kind"] for m in sent], ["reply", "plan"])
        self.assertFalse(self.call("ack_outbox", uuid=sent[0]["uuid"])["acknowledged"])


class PersistenceTests(ChiefCase):
    def reopened(self):
        return ChiefStore(self.config.state_dir / "chief.sqlite3")

    def test_state_survives_closing_and_reopening_the_store_mid_flow(self):
        plan_id = self.start()
        store = self.reopened()
        try:
            self.assertEqual((store.plan(plan_id).state.value, store.plan(plan_id).revision), ("in_progress", 1))
            self.assertEqual([(s.state.value, s.rounds) for s in store.subtasks(plan_id)],
                             [("waiting", 0), ("waiting", 0), ("waiting", 0)])
            (start_id,) = self.rows("SELECT request_id FROM chief_requests WHERE kind='start'")[0]
            self.assertEqual(store.request(start_id)["status"], "open")
        finally:
            store.close()
        self.event(1, "started")
        self.event(1, "committed")
        self.event(1, "verdict", verdict="fail")
        store = self.reopened()
        try:
            self.assertEqual(store.plan(plan_id).state.value, "in_progress")
            self.assertEqual([(s.state.value, s.rounds) for s in store.subtasks(plan_id)],
                             [("correcting", 1), ("waiting", 0), ("waiting", 0)])
            self.assertEqual([p.plan_id for p in store.open_plans()], [plan_id])
        finally:
            store.close()
        self.event(1, "corrected")
        self.assertEqual(self.subtask_states()[0], "verifying")
        self.assertEqual(self.call("tick"), {"events": []})
        self.assertEqual([m["kind"] for m in self.drain()], ["reply", "plan", "reply"])

    def test_a_decision_made_on_a_stale_plan_version_is_rolled_back(self):
        self.propose()

        class Stale(ChiefStore):
            def _load(self, plan_id):
                loaded = super()._load(plan_id)
                return (loaded[0], loaded[1] - 1) if loaded else None

        store = Stale(self.config.state_dir / "chief.sqlite3")
        try:
            with self.assertRaises(StaleVersion):
                store.apply(OwnerMessage("om_9999999999", Approve(1, 1)), self.now)
        finally:
            store.close()
        self.assertEqual(self.state()[0], "awaiting_approval")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM received_messages WHERE message_id='om_9999999999'")[0][0], 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM audit_events WHERE event='approve'")[0][0], 0)

    def test_audit_records_transitions_without_instruction_text(self):
        self.start()
        trail = self.rows("SELECT event, from_state, to_state FROM audit_events ORDER BY event_id")
        self.assertEqual(trail, [("plan_opened", "drafting", "drafting"), ("draft_ready", "drafting", "awaiting_approval"),
                                 ("approve", "awaiting_approval", "in_progress")])
        self.assertNotIn("ตรวจเอกสารสังเคราะห์", json.dumps(self.rows("SELECT * FROM audit_events"), ensure_ascii=False))


class SubtaskAuditTests(ChiefCase):
    EDGES = ("SELECT revision, subtask_no, from_state, to_state, cause FROM subtask_audit_events "
             "ORDER BY event_id")

    def edges(self, since=0):
        return self.rows(self.EDGES)[since:]

    def test_each_step_of_a_subtask_is_recorded_with_its_cause(self):
        self.start()
        self.event(1, "started")
        self.event(1, "committed")
        self.event(1, "verdict", verdict="fail")
        self.event(1, "corrected")
        self.event(1, "verdict", verdict="pass")
        self.assertEqual(self.edges(), [
            (1, 1, "waiting", "running", "start"), (1, 1, "running", "verifying", "commit"),
            (1, 1, "verifying", "correcting", "fail"), (1, 1, "correcting", "verifying", "corrected"),
            (1, 1, "verifying", "passed", "pass")])

    def test_a_cascaded_skip_names_the_prerequisite_that_caused_it(self):
        self.start()
        self.event(1, "started")
        self.event(1, "scope_expansion")
        self.assertEqual(self.edges(), [
            (1, 1, "waiting", "running", "start"), (1, 1, "running", "failed", "scope_expansion"),
            (1, 2, "waiting", "skipped", "scope_expansion: prerequisite S1 failed")])

    def test_cancel_restart_block_and_resume_are_edges_too(self):
        self.start()
        self.event(3, "started")
        self.event(3, "blocked", reason="ระบบภายนอกไม่พร้อม")
        self.say("ทำต่อ P1-S3")
        self.assertEqual(self.edges(), [
            (1, 3, "waiting", "running", "start"), (1, 3, "running", "blocked", "block"),
            (1, 3, "blocked", "running", "resume")])
        for no in (1, 2):
            self.pass_subtask(no)
        self.event(3, "committed")
        self.event(3, "verdict", verdict="pass")
        seen = len(self.edges())
        self.say("แก้ P1-r1 ปรับสรุปให้สั้นลง")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[1])
        self.assertEqual(self.edges(seen), [
            (1, 1, "passed", "waiting", "scope_in"), (1, 2, "passed", "waiting", "scope_in")])
        seen = len(self.edges())
        self.say("ยกเลิก P1")
        self.assertEqual(self.edges(seen), [
            (1, 1, "waiting", "cancelled", "cancel"), (1, 2, "waiting", "cancelled", "cancel")])

    def test_a_subtask_restarted_and_skipped_again_by_one_command_records_both_edges(self):
        self.start()
        self.event(1, "started")
        self.event(1, "scope_expansion")
        self.pass_subtask(3)
        seen = len(self.edges())
        self.say("แก้ P1-r1 ปรับสรุปให้สั้นลง")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=True, affected=[2])
        self.assertEqual(self.edges(seen), [
            (1, 2, "skipped", "waiting", "scope_in"),
            (1, 2, "waiting", "skipped", "scope_in: prerequisite S1 failed")])
        self.assertEqual(self.subtask_states(), ["failed", "skipped", "passed"])

    def test_a_replacement_draft_and_refused_commands_record_no_edge(self):
        self.start()
        self.finish_all()
        seen = len(self.edges())
        self.say("แก้ P1-r1 เพิ่ม repo ใหม่")
        self.call("scope_result", request_id=self.request_id("scope"), ok=True, in_scope=False)
        self.call("draft_result", request_id=self.request_id("draft"), ok=True, body=BODY)
        self.assertEqual(self.edges(seen), [])
        self.event(1, "committed")
        self.assertEqual(self.edges(seen), [])

    def test_the_cause_never_carries_the_free_text_of_an_event(self):
        self.start()
        self.event(1, "started")
        self.event(1, "blocked", reason="ข้อความอิสระจากผู้รายงาน")
        self.assertNotIn("ข้อความอิสระ", json.dumps(self.rows("SELECT * FROM subtask_audit_events"), ensure_ascii=False))


class CutoverTests(ChiefCase):
    def legacy(self, status, notified_at=None, finished_at="2026-10-27T00:30:00Z", attempts=0, error_code=None):
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            table.connection.execute(
                "INSERT OR REPLACE INTO requests (request_id,status,sender_open_id,repo,kind,task_text,created_at,"
                "finished_at,notified_at,notification_attempts,error_code) VALUES ('om_1234567890',?, 'ou_owner',"
                "'docs','draft','synthetic','2026-10-27T00:00:00Z',?,?,?,?)",
                (status, finished_at, notified_at, attempts, error_code))
            table.connection.commit()
        finally:
            table.close()

    def test_cutover_is_allowed_without_a_legacy_queue(self):
        self.assertEqual(self.call("cutover_check"), {"ok": True, "in_flight": {}})
        self.assertFalse((self.config.state_dir / "chief.sqlite3").exists())

    def test_cutover_is_refused_while_a_legacy_request_is_in_flight(self):
        for status in ("pending_review", "approved", "dispatching", "dispatched"):
            self.legacy(status)
            self.assertEqual(self.call("cutover_check"), {"ok": False, "in_flight": {status: 1}}, status)

    def test_cutover_is_allowed_when_legacy_requests_are_settled(self):
        for status in ("declined", "failed"):
            self.legacy(status)
            self.assertTrue(self.call("cutover_check")["ok"], status)
        for status in ("finished", "needs_review"):
            self.legacy(status, notified_at="2026-10-27T01:00:00Z")
            self.assertTrue(self.call("cutover_check")["ok"], status)

    def test_cutover_is_refused_while_a_legacy_result_has_not_reached_the_owner(self):
        for status in ("finished", "needs_review"):
            self.legacy(status)
            self.assertEqual(self.call("cutover_check"), {"ok": False, "in_flight": {f"{status}_unnotified": 1}}, status)

    def test_cutover_is_refused_while_the_legacy_notifier_can_still_retry(self):
        for status in ("finished", "needs_review"):
            self.legacy(status, attempts=2)
            self.assertEqual(self.call("cutover_check"), {"ok": False, "in_flight": {f"{status}_unnotified": 1}}, status)

    def test_cutover_counts_a_result_the_legacy_notifier_gave_up_on_as_delivered(self):
        for status in ("finished", "needs_review"):
            for attempts in (3, 4):
                self.legacy(status, attempts=attempts)
                self.assertEqual(self.call("cutover_check"), {"ok": True, "in_flight": {}}, (status, attempts))

    def test_cutover_counts_a_dispatch_failure_reported_in_the_approval_reply_as_delivered(self):
        self.legacy("needs_review", finished_at=None, error_code="RuntimeError")
        self.assertEqual(self.call("cutover_check"), {"ok": True, "in_flight": {}})

    def test_cutover_is_refused_for_an_unfinished_needs_review_result_that_is_not_a_dispatch_failure(self):
        self.legacy("needs_review", finished_at=None)
        self.assertEqual(self.call("cutover_check"), {"ok": False, "in_flight": {"needs_review_unnotified": 1}})

    def test_cutover_is_allowed_when_the_legacy_database_never_created_the_table(self):
        self.config.state_dir.mkdir(parents=True)
        sqlite3.connect(self.config.state_dir / "direct_requests.sqlite3").close()
        self.assertEqual(self.call("cutover_check"), {"ok": True, "in_flight": {}})

    def test_cutover_is_refused_when_the_legacy_database_cannot_be_read(self):
        self.config.state_dir.mkdir(parents=True)
        (self.config.state_dir / "direct_requests.sqlite3").write_bytes(b"not a database" * 100)
        result = self.call("cutover_check")
        self.assertFalse(result["ok"])
        self.assertIn("DatabaseError", result["error"])

    def test_cutover_is_refused_on_any_other_query_error(self):
        self.config.state_dir.mkdir(parents=True)
        connection = sqlite3.connect(self.config.state_dir / "direct_requests.sqlite3")
        connection.execute("CREATE TABLE requests (request_id TEXT)")
        connection.commit()
        connection.close()
        result = self.call("cutover_check")
        self.assertFalse(result["ok"])
        self.assertIn("OperationalError", result["error"])

    def test_legacy_records_stay_readable_through_status(self):
        self.legacy("finished")
        before = (self.config.state_dir / "direct_requests.sqlite3").read_bytes()
        self.say("สถานะ om_1234567890")
        self.say("สถานะ om_0000000000")
        texts = [m["text"] for m in self.drain()]
        self.assertIn("finished", texts[0])
        self.assertIn("ไม่ผ่านการตรวจอิสระ", texts[0])
        self.assertEqual(texts[1], "ไม่พบคำขอนี้")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM plans")[0][0], 0)
        self.assertEqual(sqlite3.connect(self.config.state_dir / "direct_requests.sqlite3").execute(
            "SELECT status FROM requests").fetchall(), [("finished",)])
        self.assertTrue(before)


if __name__ == "__main__":
    unittest.main()
