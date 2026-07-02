"""API key authentication."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_bearer = HTTPBearer(auto_error=False)
_api_keys: dict[str, str] | None = None


@dataclass
class AuthUser:
    user_id: str


def _load_api_keys() -> dict[str, str]:
    global _api_keys
    if _api_keys is not None:
        return _api_keys
    raw = os.environ.get("API_KEYS", "").strip()
    if not raw:
        raise RuntimeError("API_KEYS env var is not set (JSON map user_id -> key)")
    _api_keys = json.loads(raw)
    return _api_keys


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
) -> AuthUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    keys = _load_api_keys()
    token = credentials.credentials
    for user_id, key in keys.items():
        if key == token:
            return AuthUser(user_id=user_id)
    raise HTTPException(status_code=403, detail="Invalid API key")
