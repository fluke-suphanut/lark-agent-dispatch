from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


def _n8n_settings() -> tuple[str, str]:
    url = os.environ.get("LARK_DISPATCH_N8N_URL")
    key = os.environ.get("LARK_DISPATCH_N8N_API_KEY")
    source = os.environ.get("LARK_DISPATCH_N8N_SECRETS_FILE")
    if source and (not url or not key):
        path = Path(source).expanduser()
        if path.stat().st_mode & 0o077:
            raise ValueError("n8n secrets file must be readable only by its owner")
        values: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and name in {"N8N_URL", "N8N_API_KEY"}:
                values[name] = value.strip().strip('"').strip("'")
        url = url or values.get("N8N_URL")
        key = key or values.get("N8N_API_KEY")
    missing = []
    if not url:
        missing.append("LARK_DISPATCH_N8N_URL or N8N_URL in LARK_DISPATCH_N8N_SECRETS_FILE")
    if not key:
        missing.append("LARK_DISPATCH_N8N_API_KEY or N8N_API_KEY in LARK_DISPATCH_N8N_SECRETS_FILE")
    if missing:
        raise ValueError("Missing n8n configuration: " + ", ".join(missing))
    return url, key


@dataclass(frozen=True)
class Config:
    n8n_url: str
    n8n_api_key: str
    table_id: str
    allowed_open_id: str
    state_dir: Path
    repos: dict[str, str]
    orca_bin: str = "orca"

    @classmethod
    def from_env(cls) -> "Config":
        required = ("LARK_DISPATCH_TABLE_ID", "LARK_DISPATCH_ALLOWED_OPEN_ID")
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise ValueError("Missing environment variables: " + ", ".join(missing))
        n8n_url, n8n_api_key = _n8n_settings()
        n8n_url = n8n_url.rstrip("/")
        if not n8n_url.startswith("https://"):
            raise ValueError("LARK_DISPATCH_N8N_URL must use HTTPS")
        repo_file = Path(os.environ.get("LARK_DISPATCH_REPOS_FILE", "repos.json"))
        repos = json.loads(repo_file.read_text(encoding="utf-8"))
        if not isinstance(repos, dict) or not repos:
            raise ValueError("Repository allowlist must be a non-empty JSON object")
        for name, path in repos.items():
            if not isinstance(name, str) or not isinstance(path, str) or not Path(path).is_absolute():
                raise ValueError("Repository allowlist must map names to absolute paths")
        state_dir = Path(os.environ.get("LARK_DISPATCH_STATE_DIR", "state")).expanduser().resolve()
        return cls(
            n8n_url=n8n_url,
            n8n_api_key=n8n_api_key,
            table_id=os.environ["LARK_DISPATCH_TABLE_ID"],
            allowed_open_id=os.environ["LARK_DISPATCH_ALLOWED_OPEN_ID"],
            state_dir=state_dir,
            repos=repos,
            orca_bin=os.environ.get("LARK_DISPATCH_ORCA_BIN", "orca"),
        )
