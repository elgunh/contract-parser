#!/usr/bin/env python3
"""
CLI for deterministic extraction and Presidio anonymization stages.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import click

_ROOT = Path(__file__).resolve().parent.parent
_PIPELINE_DIR = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from contract_pipeline.env_loader import load_dotenv
from contract_pipeline.extract_deterministic import (
    extract_from_json_path,
    write_extraction_outputs,
)
from contract_pipeline.image_ocr import run_ocr_stage
from contract_pipeline.map_store import validate_encryption_key
from contract_pipeline.presidio_service import anonymize_json_artifacts
from contract_pipeline.reference_loaders import ReferenceLoadError, validate_reference_paths
from contract_pipeline.schemas import SessionContext

load_dotenv(_PIPELINE_DIR / ".env")

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def _ensure_env(stage: str) -> None:
    """Fail fast with a helpful message when reference paths are missing."""
    try:
        validate_reference_paths()
    except ReferenceLoadError as exc:
        env_file = _PIPELINE_DIR / ".env"
        raise click.ClickException(
            f"{exc}\n\n"
            f"Stage '{stage}' needs brand/entity reference files.\n"
            f"1. Copy {_PIPELINE_DIR / '.env.example'} to {env_file}\n"
            f"2. Set CMFA_BRANDS_PATH and EL_ENTITIES_PATH to your CSV/JSON files\n"
            f"   (for a quick local test, point at tests/fixtures/reference/)"
        ) from exc


def _resolve_parsed_contract(in_dir: Path) -> Path:
    direct = in_dir / "parsed_contract.json"
    if direct.is_file():
        return direct
    raise click.ClickException(f"parsed_contract.json not found in {in_dir}")


def _contract_id_from_input(in_dir: Path, parsed_path: Path) -> str:
    data = json.loads(parsed_path.read_text(encoding="utf-8"))
    doc_id = data.get("document_id") or in_dir.name
    if doc_id in ("contract", "unknown") and in_dir.name not in ("", "."):
        return in_dir.name
    return doc_id


def _load_session(session_path: Path | None) -> SessionContext:
    if session_path is None:
        raise click.ClickException(
            "--session is required for anonymize/all (path to session_context.json)"
        )
    if not session_path.is_file():
        raise click.ClickException(f"Session context not found: {session_path}")
    data = json.loads(session_path.read_text(encoding="utf-8"))
    return SessionContext.from_dict(data)


def run_ocr(in_dir: Path, output_dir: Path, *, ocr_all_images: bool = False) -> tuple[Path, Path]:
    parsed_path = _resolve_parsed_contract(in_dir)
    contract_id = _contract_id_from_input(in_dir, parsed_path)
    enriched_path, _ = run_ocr_stage(
        in_dir, output_dir, contract_id=contract_id, ocr_all_images=ocr_all_images,
    )
    out_dir = output_dir / contract_id
    logger.info("OCR complete → %s", out_dir / "ocr")
    return out_dir, enriched_path


def run_extract(
    in_dir: Path,
    output_dir: Path,
    *,
    with_ocr: bool = False,
    ocr_all_images: bool = False,
) -> Path:
    parsed_path = _resolve_parsed_contract(in_dir)
    contract_id = _contract_id_from_input(in_dir, parsed_path)
    out_dir = output_dir / contract_id
    enriched_path: Path | None = None

    if with_ocr:
        _, enriched_path = run_ocr(in_dir, output_dir, ocr_all_images=ocr_all_images)
    else:
        candidate = out_dir / "parsed_contract.enriched.json"
        if candidate.is_file():
            enriched_path = candidate

    populated, unresolved = extract_from_json_path(
        parsed_path,
        enriched_path=enriched_path,
    )
    write_extraction_outputs(
        out_dir,
        populated,
        unresolved,
        parsed_contract_path=enriched_path or parsed_path,
    )
    logger.info("Extract complete → %s", out_dir)
    return out_dir


def run_anonymize(in_dir: Path, session: SessionContext, maps_dir: Path) -> None:
    parsed_path = in_dir / "parsed_contract.json"
    enriched = in_dir / "parsed_contract.enriched.json"
    if enriched.is_file():
        parsed_path = enriched
    cells_path = in_dir / "populated_cells.json"
    if not parsed_path.is_file():
        raise click.ClickException(f"Missing {parsed_path}")
    if not cells_path.is_file():
        raise click.ClickException(f"Missing {cells_path}")

    parsed_contract = json.loads(parsed_path.read_text(encoding="utf-8"))
    populated_cells = json.loads(cells_path.read_text(encoding="utf-8"))

    result = anonymize_json_artifacts(
        parsed_contract,
        populated_cells,
        session,
        user_id="cli",
        maps_dir=maps_dir,
        reports_dir=in_dir,
        out_dir=in_dir,
    )
    logger.info(
        "Anonymize complete → session %s, %d tokens",
        result.session_id,
        len(result.token_map),
    )


@click.command()
@click.option("--extract", "do_extract", is_flag=True, help="Run deterministic extraction.")
@click.option("--ocr", "do_ocr", is_flag=True, help="Run local OCR on embedded contract images.")
@click.option("--with-ocr", "with_ocr", is_flag=True, help="Run OCR before extract (with --extract or --all).")
@click.option(
    "--ocr-all-images",
    "ocr_all_images",
    is_flag=True,
    help="OCR all referenced page images (default: commercial pages only).",
)
@click.option("--anonymize", "do_anonymize", is_flag=True, help="Run Presidio anonymization.")
@click.option("--all", "do_all", is_flag=True, help="Run extract then anonymize.")
@click.option("--in", "in_path", required=True, type=click.Path(exists=True, path_type=Path),
              help="Input directory (gazetteer_review/contract_001 or output/contract_001).")
@click.option("--output-dir", default="output", type=click.Path(path_type=Path),
              show_default=True, help="Base output directory for extract stage.")
@click.option("--session", type=click.Path(exists=True, path_type=Path),
              help="session_context.json for anonymize stage.")
@click.option("--maps-dir", default="maps", type=click.Path(path_type=Path),
              show_default=True, help="Directory for encrypted token maps.")
def main(
    do_extract: bool,
    do_ocr: bool,
    with_ocr: bool,
    ocr_all_images: bool,
    do_anonymize: bool,
    do_all: bool,
    in_path: Path,
    output_dir: Path,
    session: Path | None,
    maps_dir: Path,
) -> None:
    """Run local extraction and/or anonymization stages."""
    if not (do_extract or do_ocr or do_anonymize or do_all):
        raise click.ClickException(
            "Specify at least one of --extract, --ocr, --anonymize, or --all"
        )

    if do_all or do_anonymize:
        validate_encryption_key()

    if do_extract or do_all or do_ocr or with_ocr:
        _ensure_env("extract")

    if do_all or do_anonymize:
        _ensure_env("anonymize")

    if do_ocr and not do_extract and not do_all:
        run_ocr(in_path, output_dir, ocr_all_images=ocr_all_images)
        return

    if do_all:
        out_dir = run_extract(in_path, output_dir, with_ocr=with_ocr, ocr_all_images=ocr_all_images)
        ctx = _load_session(session)
        run_anonymize(out_dir, ctx, maps_dir)
        return

    if do_extract:
        run_extract(in_path, output_dir, with_ocr=with_ocr, ocr_all_images=ocr_all_images)

    if do_anonymize:
        ctx = _load_session(session)
        run_anonymize(in_path, ctx, maps_dir)


if __name__ == "__main__":
    main()
