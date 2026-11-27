import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lark_dispatch.config import Config


class ConfigTests(unittest.TestCase):
    def test_reads_only_existing_n8n_keys_from_owner_only_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secrets = root / "secrets.env"
            secrets.write_text("N8N_URL=https://example.invalid\nN8N_API_KEY=test-only\nOTHER_SECRET=untouched\n", encoding="utf-8")
            secrets.chmod(0o600)
            repos = root / "repos.json"
            repos.write_text('{"docs":"' + directory + '"}', encoding="utf-8")
            env = {
                "LARK_DISPATCH_N8N_SECRETS_FILE": str(secrets),
                "LARK_DISPATCH_TABLE_ID": "ABCDEFGHIJKLMNOP",
                "LARK_DISPATCH_ALLOWED_OPEN_ID": "ou_owner",
                "LARK_DISPATCH_REPOS_FILE": str(repos),
                "LARK_DISPATCH_STATE_DIR": str(root / "state"),
            }
            with patch.dict(os.environ, env, clear=True):
                config = Config.from_env()
                self.assertEqual(config.n8n_url, "https://example.invalid")
                self.assertEqual(config.n8n_api_key, "test-only")

                secrets.chmod(0o644)
                with self.assertRaisesRegex(ValueError, "readable only by its owner"):
                    Config.from_env()


if __name__ == "__main__":
    unittest.main()
