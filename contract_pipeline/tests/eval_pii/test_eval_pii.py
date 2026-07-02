"""CI gate: PII recall must meet threshold on synthetic fixtures."""

from __future__ import annotations

import json

import pytest

from .run_eval import RECALL_THRESHOLD, compute_recall


@pytest.mark.eval_pii
def test_pii_recall_meets_threshold() -> None:
    scores = compute_recall()
    for label, score in scores.items():
        assert score >= RECALL_THRESHOLD, f"{label} recall {score:.3f} < {RECALL_THRESHOLD}"


@pytest.mark.eval_pii
def test_map_store_roundtrip(tmp_path) -> None:
    from contract_pipeline.map_store import load_map, reidentify_text, save_map

    token_map = {"<CUSTOMER_001>": "Fake Retail Nordics AB"}
    save_map("testuser", "sess1", token_map, tmp_path)
    loaded = load_map("testuser", "sess1", tmp_path)
    assert loaded == token_map
    assert "Fake Retail Nordics AB" in reidentify_text("Party: <CUSTOMER_001>", loaded)


@pytest.mark.eval_pii
def test_anonymize_json_preserves_structure() -> None:
    from contract_pipeline.presidio_service import anonymize_json_artifacts
    from contract_pipeline.schemas import SessionContext

    parsed_contract = {
        "document_id": "test",
        "source_file_name": "test.pdf",
        "page_count": 1,
        "pages": [{
            "page_number": 1,
            "text": "Agreement between Fake Retail Nordics AB and Fake EL Entity Nordics AB.",
            "markdown": "",
            "blocks": [],
            "tables": [],
        }],
    }
    populated_cells = {
        "document_id": "test",
        "contract_metadata": {"customer": "Fake Retail Nordics AB"},
        "cells": [{
            "brand": "FakeBrand Alpha",
            "category": "frames",
            "discount_type": "commercial_discount",
            "pl_line_code": "d",
            "value": 8.0,
            "basis": "on-invoice",
            "condition": None,
            "source_ref": {"page": 2, "table_id": 1},
        }],
    }
    ctx = SessionContext(
        customer_name="Fake Retail Nordics AB",
        customer_code="CUST-FAKE-001",
        el_entity="Fake EL Entity Nordics AB",
        territory="Sweden and Norway",
    )
    result = anonymize_json_artifacts(
        parsed_contract,
        populated_cells,
        ctx,
        "testuser",
    )
    assert result.parsed_contract_anonymized["document_id"] == "test"
    assert result.populated_cells_anonymized["cells"][0]["value"] == 8.0
    assert "Fake Retail Nordics AB" not in json.dumps(result.parsed_contract_anonymized)
    assert len(result.token_map) >= 1
