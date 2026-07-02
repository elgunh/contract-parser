"""FastAPI routes for local contract parsing pipeline."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from contract_pipeline.api.audit import audit_log
from contract_pipeline.api.auth import AuthUser, get_current_user
from contract_pipeline.extract_deterministic import extract_deterministic
from contract_pipeline.map_store import validate_encryption_key
from contract_pipeline.parser import parse_contract_with_opendataloader
from contract_pipeline.presidio_service import anonymize_json_artifacts
from contract_pipeline.reference_loaders import validate_reference_paths
from contract_pipeline.schemas import ParsedContract, SessionContext

app = FastAPI(title="Contract Parsing Service", version="3.0.0")

MAPS_DIR = Path(os.environ.get("MAPS_DIR", "maps"))
REPORTS_DIR = Path(os.environ.get("REPORTS_DIR", "output/reports"))
WORK_DIR = Path(os.environ.get("WORK_DIR", "output/work"))


@app.on_event("startup")
def startup_validate() -> None:
    validate_encryption_key()
    validate_reference_paths()


class ExtractRequest(BaseModel):
    parsed_contract: dict


class AnonymizeRequest(BaseModel):
    parsed_contract: dict
    populated_cells: dict
    session_context: SessionContext


@app.post("/parse")
async def parse_pdf(
    file: UploadFile = File(...),
    user: AuthUser = Depends(get_current_user),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDF file required")

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        pdf_path = Path(tmp) / file.filename
        content = await file.read()
        pdf_path.write_bytes(content)
        parsed = parse_contract_with_opendataloader(str(pdf_path), Path(tmp))

    audit_log(
        user_id=user.user_id,
        endpoint="/parse",
        byte_count=len(content),
    )
    return parsed.to_dict()


@app.post("/extract")
async def extract(
    body: ExtractRequest,
    user: AuthUser = Depends(get_current_user),
):
    parsed = ParsedContract.from_dict(body.parsed_contract)
    populated, unresolved = extract_deterministic(parsed)
    audit_log(user_id=user.user_id, endpoint="/extract")
    return {
        "populated_cells": populated.to_dict(),
        "unresolved": unresolved.to_dict(),
    }


@app.post("/anonymize")
async def anonymize(
    body: AnonymizeRequest,
    user: AuthUser = Depends(get_current_user),
):
    result = anonymize_json_artifacts(
        body.parsed_contract,
        body.populated_cells,
        body.session_context,
        user.user_id,
        maps_dir=MAPS_DIR,
        reports_dir=REPORTS_DIR,
    )
    audit_log(
        user_id=user.user_id,
        endpoint="/anonymize",
        session_id=result.session_id,
    )
    return {
        "session_id": result.session_id,
        "review_report_id": result.review_report_id,
        "token_count": len(result.token_map),
        "parsed_contract_anonymized": result.parsed_contract_anonymized,
        "populated_cells_anonymized": result.populated_cells_anonymized,
    }


def create_app() -> FastAPI:
    return app
