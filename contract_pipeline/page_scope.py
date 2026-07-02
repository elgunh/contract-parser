"""Page classification for targeted OCR scopes and extraction routing."""

from __future__ import annotations

from typing import Literal, Optional

from . import config

ExtractionScope = Literal[
    "commercial_conditions",
    "joint_marketing",
    "metadata",
    "legal",
]
OcrScope = Literal["commercial_conditions", "joint_marketing"]


def _in_range(page_number: int, page_range: tuple[int, int]) -> bool:
    lo, hi = page_range
    return lo <= page_number <= hi


def ocr_scope_for_page(page_number: int) -> Optional[OcrScope]:
    """Return OCR scope for a page, or None if out of default OCR scope."""
    if _in_range(page_number, config.OCR_SCOPE_JOINT_MARKETING):
        return "joint_marketing"
    if _in_range(page_number, config.OCR_SCOPE_COMMERCIAL_CONDITIONS):
        return "commercial_conditions"
    return None


def should_ocr_page(page_number: int, *, ocr_all_images: bool = False) -> bool:
    """True if page should be OCR'd under the current mode."""
    if ocr_all_images:
        return True
    return ocr_scope_for_page(page_number) is not None


def extraction_scope(page_number: int, page_count: int) -> ExtractionScope:
    """Route pages to commercial discount, joint marketing, metadata, or legal."""
    ocr_scope = ocr_scope_for_page(page_number)
    if ocr_scope == "joint_marketing":
        return "joint_marketing"
    if ocr_scope == "commercial_conditions":
        return "commercial_conditions"
    head = config.METADATA_PAGE_HEAD_COUNT
    tail = config.METADATA_PAGE_TAIL_COUNT
    if page_number <= head or page_number > max(page_count - tail, head):
        return "metadata"
    return "legal"


def build_page_text_map(parsed) -> dict[int, str]:
    """page_number → combined markdown/text."""
    return {
        p.page_number: f"{p.markdown or ''}\n{p.text or ''}"
        for p in parsed.pages
    }


# Backward-compatible helpers (deprecated — use ocr_scope_for_page / extraction_scope)
def is_commercial_page(page_number: int, page_text: str = "") -> bool:
    """True if page is in a default OCR/extraction scope (not keyword-based)."""
    return ocr_scope_for_page(page_number) is not None


def page_context(page_number: int, page_text: str, page_count: int) -> str:
    """Return commercial | metadata | legal (legacy alias for extraction_scope)."""
    scope = extraction_scope(page_number, page_count)
    if scope in ("commercial_conditions", "joint_marketing"):
        return "commercial"
    return scope
