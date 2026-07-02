"""Append-only audit log — never logs raw text or map contents."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

_DEFAULT_LOG = Path("logs") / "audit.jsonl"


def audit_log(
    *,
    user_id: str,
    endpoint: str,
    session_id: str | None = None,
    byte_count: int = 0,
    status: str = "ok",
    log_path: Path | None = None,
) -> None:
    path = log_path or _DEFAULT_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_id": user_id,
        "endpoint": endpoint,
        "session_id": session_id,
        "byte_count": byte_count,
        "status": status,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
