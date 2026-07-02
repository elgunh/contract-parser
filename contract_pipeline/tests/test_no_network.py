"""Assert shipped pipeline makes no outbound network connections."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import patch

import pytest

from contract_pipeline.extract_deterministic import extract_deterministic
from contract_pipeline.parser import parse_contract_from_fixture
from contract_pipeline.presidio_service import anonymize_json_artifacts
from contract_pipeline.schemas import SessionContext

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_contract.md"


class _NetworkBlockedError(RuntimeError):
    pass


def _blocking_connect(self, address):
    raise _NetworkBlockedError(f"Outbound network blocked: connect to {address}")


@pytest.fixture
def block_network():
    with patch.object(socket.socket, "connect", _blocking_connect):
        yield


def test_extract_no_network(block_network) -> None:
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    populated, unresolved = extract_deterministic(parsed)
    assert len(populated.cells) >= 1
    assert isinstance(unresolved.items, list)


def test_ocr_no_network(block_network, tmp_path: Path) -> None:
    from contract_pipeline.image_ocr import (
        build_image_page_map,
        merge_ocr_into_contract,
        tesseract_available,
    )
    from contract_pipeline.schemas import OcrImageResult, OcrTableRows, ParsedContract, ParsedPage

    if not tesseract_available():
        pytest.skip("Tesseract not installed")

    parsed = ParsedContract(
        document_id="net_test",
        source_file_name="test.pdf",
        page_count=30,
        pages=[ParsedPage(page_number=24, text="", markdown="")],
    )
    result = OcrImageResult(
        image_file="imageFile1.png",
        page_number=24,
        source_page=24,
        source_image_file="imageFile1.png",
        block_type="ocr_image",
        confidence=80.0,
        ocr_engine="tesseract",
        psm_mode=6,
        raw_text="Brand Store Discount Central Discount Year End Bonus\nFakeBrand Alpha 10% 5% 18%\n",
        ocr_table_rows=OcrTableRows(rows=[["Store Discount"], ["10%"]], confidence=80.0),
        discount_signals=["store discount"],
        has_percentages=True,
    )
    enriched = merge_ocr_into_contract(parsed, [result])
    populated, _ = extract_deterministic(enriched)
    assert len(populated.cells) >= 1
    mapping = build_image_page_map(parsed)
    assert isinstance(mapping, dict)


def test_anonymize_no_network(block_network) -> None:
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    populated, _ = extract_deterministic(parsed)
    ctx = SessionContext(
        customer_name="Fake Retail Nordics AB",
        customer_code="CUST-FAKE-001",
        el_entity="Fake EL Entity Nordics AB",
        territory="Sweden and Norway",
    )
    result = anonymize_json_artifacts(
        parsed.to_dict(),
        populated.to_dict(),
        ctx,
        "testuser",
    )
    assert result.session_id
    assert "Fake Retail Nordics AB" not in json.dumps(result.parsed_contract_anonymized)
