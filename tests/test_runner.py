import json
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from lark_dispatch.config import Config
from lark_dispatch.runner import dispatch, orca_command, task_file, validate_request
from lark_dispatch.store import Store


class FakeTable:
    def __init__(self):
        self.status = "approved"
        self.updates = []

    def update_if_status(self, request_id, old_status, data):
        if self.status != old_status:
            return False
        self.status = data["status"]
        self.updates.append((request_id, old_status, data))
        return True


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = Config(
            n8n_url="https://example.invalid",
            n8n_api_key="test-only",
            table_id="ABCDEFGHIJKLMNOP",
            allowed_open_id="ou_owner",
            state_dir=root / "state",
            repos={"team-notes": str(root)},
        )
        self.row = {
            "request_id": "om_1234567890",
            "status": "approved",
            "sender_open_id": "ou_owner",
            "approved_by": "ou_owner",
            "approved_at": "2026-10-27T00:00:00Z",
            "repo": "team-notes",
            "kind": "draft",
            "task_text": "Write a short draft plan",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_rejects_other_reviewer(self):
        self.row["approved_by"] = "ou_other"
        with self.assertRaisesRegex(ValueError, "reviewer"):
            validate_request(self.row, self.config)

    def test_rejects_unlisted_repo(self):
        self.row["repo"] = "secret-repo"
        with self.assertRaisesRegex(ValueError, "allowlist"):
            validate_request(self.row, self.config)

    def test_task_path_is_not_command_text(self):
        path = task_file(self.config, "om_1234567890", "team-notes", "draft", "Task with $(bad)")
        command = orca_command(self.config, "om_1234567890", "team-notes", "draft", path)
        self.assertEqual(command[0], "orca")
        self.assertNotIn("$(bad)", " ".join(command))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    @patch("lark_dispatch.runner.subprocess.run")
    def test_dispatch_requires_claim_and_records_result(self, run):
        run.return_value = CompletedProcess([], 0, json.dumps({"ok": True, "result": {"path": "/worktree/draft"}}), "")
        table = FakeTable()
        store = Store(self.config.state_dir / "memory.sqlite3")
        try:
            self.assertTrue(dispatch(self.config, self.row, table, store))
            self.assertEqual(table.status, "dispatched")
            self.assertEqual(store.search("draft")[0][0], "om_1234567890")
            self.assertFalse(dispatch(self.config, self.row, table, store))
            self.assertEqual(run.call_count, 1)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
