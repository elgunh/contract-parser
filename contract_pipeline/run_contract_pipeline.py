#!/usr/bin/env python
"""
Parse-only CLI for contract PDFs (local, no LLM).

python run_contract_pipeline.py --pdf path/to/contract.pdf --out output/run_001
python run_contract_pipeline.py --fixture tests/fixtures/synthetic_contract.md --out output/test
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from contract_pipeline.parser import (
    parse_contract_from_fixture,
    parse_contract_with_opendataloader,
)

logger = logging.getLogger("contract_pipeline.parse")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def run_parse(
    pdf_path: str | None,
    fixture_path: str | None,
    out_dir: Path,
) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)

    if fixture_path:
        parsed = parse_contract_from_fixture(Path(fixture_path), Path(fixture_path).stem)
    elif pdf_path:
        parsed = parse_contract_with_opendataloader(pdf_path, out_dir)
    else:
        logger.error("Provide --pdf or --fixture")
        return 1

    _write_json(out_dir / "parsed_contract.json", parsed.to_dict())
    logger.info(
        "Parsed %s -> %s (%d pages)",
        parsed.source_file_name,
        out_dir / "parsed_contract.json",
        parsed.page_count,
    )
    if parsed.parse_warnings:
        for w in parsed.parse_warnings:
            logger.warning("Parse: %s", w)
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    parser = argparse.ArgumentParser(description="Parse contract PDF locally (no LLM)")
    parser.add_argument("--pdf", help="Path to contract PDF")
    parser.add_argument("--fixture", help="Synthetic markdown fixture (tests)")
    parser.add_argument("--out", required=True, help="Output directory")
    args = parser.parse_args(argv)

    if not args.pdf and not args.fixture:
        parser.error("Provide --pdf or --fixture")

    return run_parse(args.pdf, args.fixture, Path(args.out))


if __name__ == "__main__":
    raise SystemExit(main())
