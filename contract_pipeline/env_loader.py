"""Load contract_pipeline/.env into os.environ (no extra dependency)."""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(env_path: Path | None = None) -> bool:
    """
    Load KEY=VALUE pairs from .env if present.
    Does not override variables already set in the environment.
    Returns True if the file was found and read.
    """
    path = env_path or Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return False

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)
    return True
