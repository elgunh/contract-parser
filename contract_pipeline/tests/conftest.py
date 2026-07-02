"""Pytest configuration."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "reference"

os.environ.setdefault("ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("CMFA_BRANDS_PATH", str(FIXTURES / "cmfa_brands.csv"))
os.environ.setdefault("EL_ENTITIES_PATH", str(FIXTURES / "el_entities.json"))
os.environ.setdefault("API_KEYS", '{"testuser":"test-token-123"}')

from contract_pipeline.reference_loaders import enable_test_mode, reset_cache

enable_test_mode()
reset_cache()
