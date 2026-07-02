"""
Fernet-encrypted token maps — server-side only, never returned to client.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_ENV_KEY = "ENCRYPTION_KEY"
_DEFAULT_MAPS_DIR = Path("maps")


class MapStoreError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = os.environ.get(_ENV_KEY, "").strip()
    if not key:
        raise MapStoreError("ENCRYPTION_KEY is not set")
    return Fernet(key.encode() if isinstance(key, str) else key)


def validate_encryption_key() -> None:
    _fernet()


def new_session_id() -> str:
    return uuid.uuid4().hex


def _map_path(maps_dir: Path, user_id: str, session_id: str) -> Path:
    return maps_dir / user_id / f"{session_id}.enc"


def save_map(
    user_id: str,
    session_id: str,
    token_map: dict[str, str],
    maps_dir: Path | None = None,
) -> Path:
    """Save placeholder_token -> original (server-side only)."""
    base = maps_dir or _DEFAULT_MAPS_DIR
    path = _map_path(base, user_id, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(token_map, ensure_ascii=False).encode("utf-8")
    path.write_bytes(_fernet().encrypt(payload))
    return path


def load_map(
    user_id: str,
    session_id: str,
    maps_dir: Path | None = None,
) -> dict[str, str]:
    base = maps_dir or _DEFAULT_MAPS_DIR
    path = _map_path(base, user_id, session_id)
    if not path.is_file():
        raise MapStoreError(f"No map for session {session_id}")
    try:
        raw = _fernet().decrypt(path.read_bytes())
    except InvalidToken as exc:
        raise MapStoreError("Invalid encryption key or corrupted map") from exc
    return json.loads(raw.decode("utf-8"))


def reidentify_text(text: str, token_map: dict[str, str]) -> str:
    """Swap placeholders back into text (longest tokens first)."""
    result = text
    for token in sorted(token_map, key=len, reverse=True):
        result = result.replace(token, token_map[token])
    return result


def reidentify_json(data: dict | list, token_map: dict[str, str]) -> dict | list:
    if isinstance(data, dict):
        return {k: reidentify_json(v, token_map) for k, v in data.items()}
    if isinstance(data, list):
        return [reidentify_json(item, token_map) for item in data]
    if isinstance(data, str):
        return reidentify_text(data, token_map)
    return data
