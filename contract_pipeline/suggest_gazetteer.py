#!/usr/bin/env python
"""
Local PDF parse helper — no network, no LLM.

Writes parsed_contract.json + parsed_contract.md for offline review.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from contract_pipeline.parser import parse_contract_with_opendataloader
from contract_pipeline.schemas import ParsedContract

logger = logging.getLogger("contract_pipeline.suggest_gazetteer")

BLOCKED_BASENAMES = frozenset({
    "entity_mapping.enc",
    "entity.key",
})


def validate_input_path(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Input file not found: {resolved}")
    if resolved.name.lower() in BLOCKED_BASENAMES or resolved.suffix.lower() == ".key":
        raise ValueError(f"Refusing to read sensitive file: {resolved.name}")
    if resolved.suffix.lower() != ".pdf":
        raise ValueError(f"Expected a .pdf file, got: {resolved.suffix or '(none)'}")
    return resolved


def contract_to_markdown(parsed: ParsedContract) -> str:
    parts: list[str] = []
    for page in parsed.pages:
        body = page.markdown or page.text
        parts.append(f"--- PAGE {page.page_number} ---\n{body}")
    return "\n\n".join(parts)


def write_parse_artifacts(out_dir: Path, *, source_pdf: Path, parsed: ParsedContract) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "parsed_contract.json").write_text(
        json.dumps(parsed.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_dir / "parsed_contract.md").write_text(
        contract_to_markdown(parsed), encoding="utf-8",
    )
    summary = (
        f"# Local parse complete\n\n"
        f"Generated: {datetime.now(timezone.utc).isoformat()}\n"
        f"Pages: {parsed.page_count}\n"
    )
    (out_dir / "PARSE_REVIEW.md").write_text(summary, encoding="utf-8")
    logger.info("Wrote parse artifacts to %s", out_dir)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Parse contract PDF locally")
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("gazetteer_review"))
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        pdf = validate_input_path(args.pdf)
        parsed = parse_contract_with_opendataloader(str(pdf), args.out)
        write_parse_artifacts(args.out, source_pdf=pdf, parsed=parsed)
        return 0
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
