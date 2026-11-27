import tempfile
import unittest
import sqlite3
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from lark_dispatch.direct_backend import DirectConfig, DirectTable, handle, safe_result


class DirectBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = DirectConfig("ou_owner", root / "state", {"docs": str(root)})
        self.new = {
            "action": "new", "message_id": "om_1234567890", "request_id": "om_1234567890",
            "sender_open_id": "ou_owner", "repo": "docs", "kind": "draft",
            "task_text": "Write a reviewable draft", "reply_text": "รอตรวจ",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_request_waits_for_owner_approval_and_deduplicates_messages(self):
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            self.assertEqual(table.process(self.new, self.config)["reply_text"], "รอตรวจ")
            self.assertEqual(table.row("om_1234567890")["status"], "pending_review")
            self.assertTrue(table.process(self.new, self.config)["duplicate"])
            approve = {"action": "approve", "message_id": "om_2222222222", "request_id": "om_1234567890",
                       "sender_open_id": "ou_owner"}
            self.assertTrue(table.process(approve, self.config)["dispatch"])
            self.assertEqual(table.row("om_1234567890")["status"], "approved")
            self.assertTrue(table.process(approve, self.config)["duplicate"])
        finally:
            table.close()

    def test_other_sender_cannot_approve(self):
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            table.process(self.new, self.config)
            with self.assertRaisesRegex(ValueError, "Unauthorized"):
                table.process({"action": "approve", "message_id": "om_2222222222",
                               "request_id": "om_1234567890", "sender_open_id": "ou_other"}, self.config)
            self.assertEqual(table.row("om_1234567890")["status"], "pending_review")
        finally:
            table.close()

    @patch("lark_dispatch.runner.subprocess.run")
    def test_dispatch_approved_request_into_orca_worktree(self, run):
        run.return_value = CompletedProcess([], 0, '{"ok":true,"result":{"path":"/worktree/draft"}}', "")
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            table.process(self.new, self.config)
            table.process({"action": "approve", "message_id": "om_2222222222",
                           "request_id": "om_1234567890", "sender_open_id": "ou_owner"}, self.config)
        finally:
            table.close()
        result = handle({"op": "dispatch", "request_id": "om_1234567890"}, self.config)
        self.assertEqual(result["status"], "dispatched")
        self.assertEqual(result["worktree"], "/worktree/draft")
        self.assertEqual(run.call_count, 1)

    @patch("lark_dispatch.direct_backend.read_orca_worktrees")
    def test_completion_is_sent_once_and_status_becomes_finished(self, worktrees):
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            table.process(self.new, self.config)
            table.process({"action": "approve", "message_id": "om_2222222222",
                           "request_id": "om_1234567890", "sender_open_id": "ou_owner"}, self.config)
            table.update_if_status("om_1234567890", "approved",
                                   {"status": "dispatched", "worktree": "/worktree/draft"})
        finally:
            table.close()
        worktrees.return_value = {"/worktree/draft": {"agents": [
            {"agentType": "codex", "state": "done", "lastAssistantMessage": "อ่านและสรุปแล้ว"}
        ]}}
        notice = handle({"op": "poll_completions"}, self.config)["notification"]
        self.assertIn("อ่านและสรุปแล้ว", notice["reply_text"])
        self.assertEqual(notice["request_id"], "om_1234567890")
        self.assertIsNone(handle({"op": "poll_completions"}, self.config)["notification"])
        self.assertTrue(handle({"op": "ack_completion", "request_id": "om_1234567890"}, self.config)["acknowledged"])
        self.assertFalse(handle({"op": "ack_completion", "request_id": "om_1234567890"}, self.config)["acknowledged"])
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            self.assertEqual(table.row("om_1234567890")["status"], "finished")
            self.assertIsNotNone(table.row("om_1234567890")["notified_at"])
            status = table.process({"action": "status", "message_id": "om_3333333333",
                                    "request_id": "om_1234567890", "sender_open_id": "ou_owner"}, self.config)
            self.assertIn("finished", status["reply_text"])
        finally:
            table.close()

    def test_sensitive_result_is_withheld(self):
        self.assertEqual(safe_result("api_key=example-private-value"),
                         "ผลอาจมีข้อมูลอ่อนไหว กรุณาตรวจใน Orca")
        self.assertEqual(safe_result("ติดต่อ user@example.com"),
                         "ผลอาจมีข้อมูลอ่อนไหว กรุณาตรวจใน Orca")
        self.assertEqual(safe_result("LARK_APP_SECRET=example-private-value"),
                         "ผลอาจมีข้อมูลอ่อนไหว กรุณาตรวจใน Orca")

    @patch("lark_dispatch.direct_backend.read_orca_worktrees")
    def test_interrupted_agent_requires_review(self, worktrees):
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            table.process(self.new, self.config)
            table.process({"action": "approve", "message_id": "om_2222222222",
                           "request_id": "om_1234567890", "sender_open_id": "ou_owner"}, self.config)
            table.update_if_status("om_1234567890", "approved",
                                   {"status": "dispatched", "worktree": "/worktree/draft"})
        finally:
            table.close()
        worktrees.return_value = {"/worktree/draft": {"agents": [
            {"agentType": "codex", "state": "done", "interrupted": True,
             "lastAssistantMessage": "An old answer"}
        ]}}
        notice = handle({"op": "poll_completions"}, self.config)["notification"]
        self.assertIn("ต้องตรวจใน Orca", notice["reply_text"])
        self.assertNotIn("An old answer", notice["reply_text"])
        table = DirectTable(self.config.state_dir / "direct_requests.sqlite3")
        try:
            self.assertEqual(table.row("om_1234567890")["status"], "needs_review")
        finally:
            table.close()

    def test_existing_request_database_gains_completion_columns(self):
        path = self.config.state_dir / "direct_requests.sqlite3"
        path.parent.mkdir()
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE requests (request_id TEXT PRIMARY KEY, status TEXT NOT NULL, "
                           "sender_open_id TEXT NOT NULL, repo TEXT NOT NULL, kind TEXT NOT NULL, "
                           "task_text TEXT NOT NULL, approved_by TEXT, approved_at TEXT, "
                           "started_at TEXT, worktree TEXT, error_code TEXT, created_at TEXT NOT NULL)")
        connection.close()
        table = DirectTable(path)
        try:
            columns = {row[1] for row in table.connection.execute("PRAGMA table_info(requests)")}
            self.assertIn("result_text", columns)
            self.assertIn("notified_at", columns)
        finally:
            table.close()


if __name__ == "__main__":
    unittest.main()
