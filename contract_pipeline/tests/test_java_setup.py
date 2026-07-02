"""Tests for Java auto-detection used by OpenDataLoader."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from contract_pipeline import config
from contract_pipeline.parser import _assign_java_env, _java_available, _resolve_java_home


def test_resolve_java_home_finds_install():
    home = _resolve_java_home()
    if home is None:
        pytest.skip("No Java 11+ install found on this machine")
    assert (home / "bin" / ("java.exe" if sys.platform == "win32" else "java")).is_file()


def test_assign_java_env_sets_path_and_java_home(monkeypatch):
    home = _resolve_java_home()
    if home is None:
        pytest.skip("No Java 11+ install found on this machine")

    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.setenv("PATH", "")
    assert shutil.which("java") is None

    assert _assign_java_env(home) is True
    assert os.environ["JAVA_HOME"] == str(home)
    assert shutil.which("java") is not None


def test_java_available_without_path_entry(monkeypatch):
    home = _resolve_java_home()
    if home is None:
        pytest.skip("No Java 11+ install found on this machine")

    monkeypatch.setattr(config, "JAVA_HOME", str(home))
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.setenv("PATH", "")
    assert _java_available() is True
