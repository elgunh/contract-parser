"""Tests for deterministic extraction (stage 1)."""

from __future__ import annotations

import json
from pathlib import Path

from contract_pipeline.extract_deterministic import (
    _extract_discount_grid_from_ocr_block,
    _extract_from_ocr_block,
    _extract_joint_marketing_from_block,
    _is_total_discount_header,
    _make_policy_unresolved,
    _normalize_european_amount,
    _find_all_eur_amounts,
    build_extract_review,
    extract_deterministic,
    write_extraction_outputs,
)
from contract_pipeline.page_scope import extraction_scope, ocr_scope_for_page, should_ocr_page
from contract_pipeline.parser import parse_contract_from_fixture
from contract_pipeline.schemas import ParsedBlock, ParsedContract, ParsedPage, SourceRef

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_contract.md"


def test_extract_synthetic_fixture() -> None:
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    populated, unresolved = extract_deterministic(parsed)

    assert populated.document_id == "synthetic_contract"
    assert populated.contract_metadata.territory is not None

    discount_types = {c.discount_type for c in populated.cells}
    assert "commercial_discount" in discount_types
    assert "target_discount" in discount_types
    assert "financial_discount" in discount_types
    assert "joint_marketing_investment" in discount_types

    pct_cells = [c for c in populated.cells if c.value is not None and c.pl_line_code == "d"]
    assert any(c.value == 8.0 for c in pct_cells)
    assert any(c.value == 10.0 for c in pct_cells)

    jm = [c for c in populated.cells if c.pl_line_code == "u"]
    assert len(jm) >= 1
    assert any(c.value == 50000.0 for c in jm)

    for cell in populated.cells:
        assert cell.source_ref.page >= 1
        assert cell.pl_line_code in {"d", "f", "h", "i", "j", "k", "l", "m", "u"}


def test_extract_from_json_roundtrip(tmp_path: Path) -> None:
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    json_path = tmp_path / "parsed_contract.json"
    json_path.write_text(json.dumps(parsed.to_dict()), encoding="utf-8")
    data = json.loads(json_path.read_text())
    populated, _ = extract_deterministic(ParsedContract.from_dict(data))
    assert len(populated.cells) >= 2


def test_write_extraction_outputs(tmp_path: Path) -> None:
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    populated, unresolved = extract_deterministic(parsed)
    json_path = tmp_path / "parsed_contract.json"
    json_path.write_text(json.dumps(parsed.to_dict()), encoding="utf-8")

    out_dir = tmp_path / "output" / "synthetic_contract"
    write_extraction_outputs(
        out_dir, populated, unresolved, parsed_contract_path=json_path,
    )

    assert (out_dir / "populated_cells.json").is_file()
    assert (out_dir / "unresolved.json").is_file()
    assert (out_dir / "EXTRACT_REVIEW.md").is_file()
    assert (out_dir / "parsed_contract.json").is_file()

    review = build_extract_review(populated, unresolved)
    assert "commercial_discount" in review
    assert "Total cells extracted" in review


def test_total_discount_header_detection() -> None:
    assert _is_total_discount_header("Total discount")
    assert not _is_total_discount_header("Store discount")


def test_total_discount_emits_structured_unresolved() -> None:
    block = ParsedBlock(
        block_id=900002,
        page_number=24,
        block_type="ocr_image",
        text="Brand Store discount Total discount\nRay-Ban 10% 25%\n",
        source_image_file="imageFile23.png",
    )
    cells, unresolved = _extract_discount_grid_from_ocr_block(block, {"ray-ban": "Ray-Ban"})
    total_items = [u for u in unresolved if u.reason == "total_discount_not_mapped"]
    assert len(total_items) >= 1
    assert total_items[0].detected_label == "total discount"
    assert total_items[0].brand == "Ray-Ban"
    assert total_items[0].context == "policy"


def test_structured_ambiguous_central_discount() -> None:
    item = _make_policy_unresolved(
        reason="ambiguous_discount_type",
        source_ref=SourceRef(page=24, source_image_file="img.png"),
        raw_text="Ray-Ban | central discount | 22.00%",
        detected_label="central discount",
        possible_mappings=["commercial_discount", "trade_discount"],
        brand="Ray-Ban",
        value=22.0,
    )
    assert item.possible_mappings is not None
    assert "commercial_discount" in item.possible_mappings
    assert item.detected_label == "central discount"


def test_page_gating_skips_legal_pages() -> None:
    parsed = ParsedContract(
        document_id="gating_test",
        source_file_name="test.pdf",
        page_count=30,
        pages=[
            ParsedPage(
                page_number=10,
                text="General liability and indemnification terms",
                markdown="",
            ),
            ParsedPage(
                page_number=24,
                text="appendix 1 commercial conditions",
                markdown="Store discount 10% Ray-Ban",
            ),
        ],
    )
    assert extraction_scope(10, 30) == "legal"
    assert extraction_scope(24, 30) == "commercial_conditions"
    assert extraction_scope(8, 30) == "joint_marketing"
    populated, unresolved = extract_deterministic(parsed)
    pages = {c.source_ref.page for c in populated.cells}
    assert 10 not in pages
    assert all(u.source_ref.page != 10 for u in unresolved.items)


def test_normalize_european_amounts() -> None:
    assert _normalize_european_amount("1.000.000") == 1_000_000
    assert _normalize_european_amount("4.050.000") == 4_050_000
    assert _normalize_european_amount("1,80") == 1.80
    assert _normalize_european_amount("1.80") == 1.80
    amounts = _find_all_eur_amounts("EUR 1.000.000 and EUR 4.050.000 for 2026/2027")
    values = sorted(v for v, _ in amounts)
    assert values == [1_000_000, 4_050_000]


def test_joint_marketing_requires_strong_context() -> None:
    weak_block = ParsedBlock(
        block_id=1,
        page_number=7,
        block_type="ocr_image",
        text="5.4 All accepted Orders are subject to EUR 1.80 delivery terms.",
        source_image_file="imageFile7.png",
    )
    cells, unresolved = _extract_joint_marketing_from_block(weak_block)
    assert not cells
    assert not unresolved

    strong_block = ParsedBlock(
        block_id=2,
        page_number=8,
        block_type="ocr_image",
        text=(
            "6. Joint Marketing Investments and Campaigns\n"
            "6.1 total marketing investment for 2026 of EUR 1.000.000 and "
            "for 2027 of EUR 4.050.000"
        ),
        source_image_file="imageFile8.png",
    )
    cells, unresolved = _extract_joint_marketing_from_block(strong_block)
    assert len(cells) == 2
    values = sorted(c.value for c in cells)
    assert values == [1_000_000, 4_050_000]
    assert not unresolved

