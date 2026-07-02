"""Tests for suggest_gazetteer parse helper."""

from __future__ import annotations

from pathlib import Path

import pytest

from contract_pipeline.schemas import ParsedContract, ParsedPage
from contract_pipeline.suggest_gazetteer import contract_to_markdown, validate_input_path


def test_validate_input_path_rejects_key_files(tmp_path: Path) -> None:
    enc = tmp_path / "entity_mapping.enc"
    enc.write_bytes(b"secret")
    with pytest.raises(ValueError, match="Refusing to read sensitive file"):
        validate_input_path(enc)


def test_validate_input_path_requires_pdf(tmp_path: Path) -> None:
    md = tmp_path / "contract.md"
    md.write_text("# not a pdf", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected a .pdf"):
        validate_input_path(md)


def test_contract_to_markdown() -> None:
    parsed = ParsedContract(
        document_id="test",
        source_file_name="test.pdf",
        page_count=2,
        pages=[
            ParsedPage(page_number=1, text="Party A", markdown="Party A"),
            ParsedPage(page_number=2, text="Terms", markdown=None),
        ],
    )
    md = contract_to_markdown(parsed)
    assert "--- PAGE 1 ---" in md
    assert "Party A" in md
