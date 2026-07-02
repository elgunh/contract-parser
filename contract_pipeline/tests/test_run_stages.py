"""Integration tests for run_stages.py CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from contract_pipeline.parser import parse_contract_from_fixture
from contract_pipeline.run_stages import main

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic_contract.md"
SESSION_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "session_context.json"


def test_run_stages_extract(tmp_path: Path) -> None:
    in_dir = tmp_path / "synthetic_contract"
    in_dir.mkdir()
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    (in_dir / "parsed_contract.json").write_text(
        json.dumps(parsed.to_dict()), encoding="utf-8",
    )

    output_dir = tmp_path / "output"
    runner = CliRunner()
    result = runner.invoke(main, ["--extract", "--in", str(in_dir), "--output-dir", str(output_dir)])
    assert result.exit_code == 0, result.output

    out_dir = output_dir / "synthetic_contract"
    assert (out_dir / "populated_cells.json").is_file()
    assert (out_dir / "unresolved.json").is_file()
    assert (out_dir / "EXTRACT_REVIEW.md").is_file()


def test_run_stages_ocr(tmp_path: Path) -> None:
    from contract_pipeline.image_ocr import tesseract_available

    if not tesseract_available():
        pytest.skip("Tesseract not installed")

    in_dir = tmp_path / "contract_test"
    images_dir = in_dir / "parse_raw" / "contract_images"
    images_dir.mkdir(parents=True)

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (400, 100), "white")
    draw = ImageDraw.Draw(img)
    draw.text((10, 10), "Store Discount 10%", fill="black")
    img.save(images_dir / "imageFile1.png")

    parsed = parse_contract_from_fixture(FIXTURE, "contract_test")
    data = parsed.to_dict()
    data["pages"] = [{
        "page_number": 1,
        "text": "",
        "markdown": "![image 1](<contract_images/imageFile1.png>)",
        "blocks": [],
        "tables": [],
    }]
    (in_dir / "parsed_contract.json").write_text(
        json.dumps(data), encoding="utf-8",
    )

    output_dir = tmp_path / "output"
    runner = CliRunner()
    result = runner.invoke(main, [
        "--ocr",
        "--in", str(in_dir),
        "--output-dir", str(output_dir),
    ])
    assert result.exit_code == 0, result.output
    assert (output_dir / "contract_test" / "ocr" / "ocr_blocks.json").is_file()


def test_run_stages_ocr_all_images_flag(tmp_path: Path) -> None:
    from contract_pipeline.image_ocr import tesseract_available

    if not tesseract_available():
        pytest.skip("Tesseract not installed")

    in_dir = tmp_path / "contract_test"
    images_dir = in_dir / "parse_raw" / "contract_images"
    images_dir.mkdir(parents=True)

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (400, 100), "white")
    draw = ImageDraw.Draw(img)
    draw.text((10, 10), "Store Discount 10%", fill="black")
    img.save(images_dir / "imageFile1.png")

    parsed = parse_contract_from_fixture(FIXTURE, "contract_test")
    data = parsed.to_dict()
    data["pages"] = [{
        "page_number": 5,
        "text": "legal page only",
        "markdown": "![image 1](<contract_images/imageFile1.png>)",
        "blocks": [],
        "tables": [],
    }]
    (in_dir / "parsed_contract.json").write_text(
        json.dumps(data), encoding="utf-8",
    )

    output_dir = tmp_path / "output"
    runner = CliRunner()
    result = runner.invoke(main, [
        "--ocr",
        "--ocr-all-images",
        "--in", str(in_dir),
        "--output-dir", str(output_dir),
    ])
    assert result.exit_code == 0, result.output
    review = (output_dir / "contract_test" / "ocr" / "ocr_review.md").read_text(encoding="utf-8")
    assert "all" in review.lower()


def test_run_stages_all(tmp_path: Path) -> None:
    in_dir = tmp_path / "synthetic_contract"
    in_dir.mkdir()
    parsed = parse_contract_from_fixture(FIXTURE, "synthetic_contract")
    (in_dir / "parsed_contract.json").write_text(
        json.dumps(parsed.to_dict()), encoding="utf-8",
    )

    output_dir = tmp_path / "output"
    maps_dir = tmp_path / "maps"
    runner = CliRunner()
    result = runner.invoke(main, [
        "--all",
        "--in", str(in_dir),
        "--output-dir", str(output_dir),
        "--session", str(SESSION_FIXTURE),
        "--maps-dir", str(maps_dir),
    ])
    assert result.exit_code == 0, result.output

    out_dir = output_dir / "synthetic_contract"
    assert (out_dir / "parsed_contract.anonymized.json").is_file()
    assert (out_dir / "populated_cells.anonymized.json").is_file()
    assert (out_dir / "ANONYMIZE_REVIEW.md").is_file()
