from __future__ import annotations

import re


SENSITIVE_RESULT = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|\bBearer\s+\S+"
    r"|\b[A-Za-z0-9_]*(?:api[_-]?key|password|secret|token)[A-Za-z0-9_]*\s*[:=]\s*\S+"
    r"|\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{13}\b|\b0[689]\d{8}\b)", re.IGNORECASE
)
