"""Tests for local OCR stage."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from contract_pipeline.extract_deterministic import extract_deterministic
from contract_pipeline.image_ocr import (
    IMAGE_REF_RE,
    build_image_page_map,
    merge_ocr_into_contract,
    ocr_image,
    reconstruct_table_rows,
    run_ocr_stage,
    stitch_ocr_table_rows,
    tesseract_available,
)
from contract_pipeline.page_scope import extraction_scope, ocr_scope_for_page, should_ocr_page
from contract_pipeline.schemas import OcrImageResult, OcrTableRows, ParsedContract, ParsedPage


def _make_table_image(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (600, 200), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    lines = [
        "Brand  Store Discount  Year End Bonus",
        "Ray-Ban  10%  18%",
    ]
    y = 20
    for line in lines:
        draw.text((20, y), line, fill="black", font=font)
        y += 40
    img.save(path)


def test_image_ref_regex() -> None:
    md = "![image 23](<contract_images/imageFile23.png>)"
    m = IMAGE_REF_RE.search(md)
    assert m is not None
    assert m.group(1) == "imageFile23.png"


def test_build_image_page_map() -> None:
    parsed = ParsedContract(
        document_id="test",
        source_file_name="test.pdf",
        page_count=2,
        pages=[
            ParsedPage(page_number=1, text="intro", markdown=""),
            ParsedPage(
                page_number=24,
                text="",
                markdown="![image 23](<contract_images/imageFile23.png>)",
            ),
        ],
    )
    mapping = build_image_page_map(parsed)
    assert mapping["imageFile23.png"] == 24


def test_reconstruct_table_rows_from_words() -> None:
    words = [
        {"text": "Brand", "left": 10, "top": 10, "width": 40, "height": 12, "conf": 90},
        {"text": "Discount", "left": 120, "top": 10, "width": 60, "height": 12, "conf": 90},
        {"text": "Ray-Ban", "left": 10, "top": 40, "width": 50, "height": 12, "conf": 90},
        {"text": "10%", "left": 120, "top": 40, "width": 30, "height": 12, "conf": 90},
    ]
    rows = reconstruct_table_rows(words)
    assert len(rows) >= 2
    assert any("Ray" in cell or "Ban" in cell for row in rows for cell in row)


def test_merge_ocr_into_contract() -> None:
    parsed = ParsedContract(
        document_id="test",
        source_file_name="test.pdf",
        page_count=1,
        pages=[ParsedPage(page_number=24, text="", markdown="")],
    )
    result = OcrImageResult(
        image_file="imageFile23.png",
        page_number=24,
        source_page=24,
        source_image_file="imageFile23.png",
        block_type="ocr_image",
        confidence=80.0,
        ocr_engine="tesseract",
        psm_mode=6,
        raw_text="Store Discount 10% Year End Bonus 18%",
        ocr_table_rows=OcrTableRows(
            rows=[
                ["Brand", "Store Discount", "Year End Bonus"],
                ["Ray-Ban", "10%", "18%"],
            ],
            confidence=80.0,
        ),
        discount_signals=["store discount", "year end bonus"],
        has_percentages=True,
    )
    enriched = merge_ocr_into_contract(parsed, [result])
    page = enriched.pages[0]
    assert any(b.block_type == "ocr_image" for b in page.blocks)
    assert len(page.tables) == 1
    assert page.tables[0].source_image_file == "imageFile23.png"


def test_merge_and_extract_yields_cells() -> None:
    parsed = ParsedContract(
        document_id="test",
        source_file_name="test.pdf",
        page_count=1,
        pages=[ParsedPage(page_number=24, text="", markdown="")],
    )
    result = OcrImageResult(
        image_file="imageFile23.png",
        page_number=24,
        source_page=24,
        source_image_file="imageFile23.png",
        block_type="ocr_image",
        confidence=80.0,
        ocr_engine="tesseract",
        psm_mode=6,
        raw_text=(
            "Brand Store Discount Central Discount Year End Bonus\n"
            "FakeBrand Alpha 10% 5% 18%\n"
        ),
        ocr_table_rows=OcrTableRows(
            rows=[
                ["Brand", "Store Discount", "Central Discount", "Year End Bonus"],
                ["FakeBrand Alpha", "10%", "5%", "18%"],
            ],
            confidence=80.0,
        ),
        discount_signals=["store discount", "central discount", "year end bonus"],
        has_percentages=True,
    )
    enriched = merge_ocr_into_contract(parsed, [result])
    populated, unresolved = extract_deterministic(enriched)
    dtypes = {c.discount_type for c in populated.cells}
    assert "commercial_discount" in dtypes
    assert "target_discount" in dtypes
    ambiguous = [u for u in unresolved.items if u.reason == "ambiguous_discount_type"]
    assert len(ambiguous) >= 1
    for cell in populated.cells:
        assert cell.source_ref.page == 24
        if cell.source_ref.source_image_file:
            assert cell.source_ref.source_image_file == "imageFile23.png"


def test_ocr_line_extraction_from_block_text() -> None:
    from contract_pipeline.extract_deterministic import _extract_from_ocr_block
    from contract_pipeline.schemas import ParsedBlock

    block = ParsedBlock(
        block_id=900001,
        page_number=22,
        block_type="ocr_image",
        text=(
            "On invoice Central discount Total discount\n"
            "store discount (Marketing contribution)\n"
            "Ray-Ban vista 3,00% 22,00% 25,00%\n"
        ),
        source_image_file="imageFile23.png",
    )
    cells, unresolved = _extract_from_ocr_block(block, {"ray-ban": "Ray-Ban", "rba": "Ray-Ban"})
    assert any(c.discount_type == "commercial_discount" and c.value == 3.0 for c in cells)
    assert any(u.reason == "ambiguous_discount_type" for u in unresolved)
    assert all(c.source_ref.source_image_file == "imageFile23.png" for c in cells)


@pytest.mark.skipif(not tesseract_available(), reason="Tesseract not installed")
def test_ocr_synthetic_table_image(tmp_path: Path) -> None:
    png = tmp_path / "imageFile99.png"
    _make_table_image(png)
    result = ocr_image(png)
    assert result.raw_text
    assert result.confidence >= 0


@pytest.mark.skipif(not tesseract_available(), reason="Tesseract not installed")
def test_stitch_ocr_table_rows_merges_brand_fragments() -> None:
    rows = [
        ["Luxottica Group"],
        ["Ray-Ban", "Oakley"],
        ["3,00%", "22,00%", "25,00%"],
    ]
    stitched, indexes = stitch_ocr_table_rows(rows)
    assert len(stitched) == 1
    assert "Luxottica" in stitched[0][0]
    assert any("%" in c for c in stitched[0])
    assert indexes[0] == [0, 1, 2]


def test_ocr_scopes_include_commercial_and_joint_marketing() -> None:
    assert ocr_scope_for_page(24) == "commercial_conditions"
    assert ocr_scope_for_page(8) == "joint_marketing"
    assert ocr_scope_for_page(7) == "joint_marketing"
    assert ocr_scope_for_page(5) is None
    assert should_ocr_page(24)
    assert should_ocr_page(8)
    assert not should_ocr_page(5)
    assert extraction_scope(8, 30) == "joint_marketing"


@pytest.mark.skipif(not tesseract_available(), reason="Tesseract not installed")
def test_ocr_stage_skips_non_commercial_by_default(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "contract_test"
    images_dir = fixture_dir / "parse_raw" / "contract_images"
    images_dir.mkdir(parents=True)
    for name in ("imageFile1.png", "imageFile2.png"):
        Image.new("RGB", (100, 50), "white").save(images_dir / name)

    parsed = {
        "document_id": "contract_test",
        "source_file_name": "test.pdf",
        "page_count": 2,
        "pages": [
            {
                "page_number": 5,
                "text": "legal terms",
                "markdown": "![image 1](<contract_images/imageFile1.png>)",
                "blocks": [],
                "tables": [],
            },
            {
                "page_number": 24,
                "text": "appendix 1 commercial conditions",
                "markdown": "![image 2](<contract_images/imageFile2.png>)",
                "blocks": [],
                "tables": [],
            },
        ],
    }
    (fixture_dir / "parsed_contract.json").write_text(
        json.dumps(parsed), encoding="utf-8",
    )

    enriched_path, _ = run_ocr_stage(fixture_dir, tmp_path / "output", ocr_all_images=False)
    assert enriched_path.is_file()
    review = (tmp_path / "output" / "contract_test" / "ocr" / "ocr_review.md").read_text(encoding="utf-8")
    assert "targeted" in review.lower() or "commercial_conditions" in review
    assert "out_of_scope" in review or "Images skipped" in review


@pytest.mark.skipif(not tesseract_available(), reason="Tesseract not installed")
def test_ocr_stage_fixture_contract(tmp_path: Path) -> None:
    fixture_dir = tmp_path / "contract_test"
    images_dir = fixture_dir / "parse_raw" / "contract_images"
    images_dir.mkdir(parents=True)
    png = images_dir / "imageFile23.png"
    _make_table_image(png)

    parsed = {
        "document_id": "contract_test",
        "source_file_name": "test.pdf",
        "page_count": 1,
        "pages": [{
            "page_number": 24,
            "text": "",
            "markdown": "![image 23](<contract_images/imageFile23.png>)",
            "blocks": [],
            "tables": [],
        }],
    }
    (fixture_dir / "parsed_contract.json").write_text(
        json.dumps(parsed), encoding="utf-8",
    )

    enriched_path, _ = run_ocr_stage(fixture_dir, tmp_path / "output")
    assert enriched_path.is_file()
    assert (tmp_path / "output" / "contract_test" / "ocr" / "ocr_blocks.json").is_file()
