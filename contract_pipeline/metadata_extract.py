"""Contract metadata extraction from party/signature pages (no discount unresolved)."""

from __future__ import annotations

import re

from . import config
from .schemas import ContractMetadataExtract, ParsedContract

_TERRITORY_RE = re.compile(
    r"Territory:\s*([^\n.]+)|"
    r"(Sweden,\s*Norway,\s*Finland,\s*Denmark[^.\n]*)",
    re.IGNORECASE,
)
_CONTRACT_TYPE_RE = re.compile(
    r"(SUPPLY\s+AGREEMENT|Framework\s+Agreement|Contract\s+type:\s*(\w+))",
    re.IGNORECASE,
)
_DATE_RE = re.compile(
    r"\b(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+\d{4})\b",
    re.IGNORECASE,
)
_EFFECTIVE_DATE_RE = re.compile(
    r"Effective\s+Date[\"'\s]*means\s+([^\n.]+)",
    re.IGNORECASE,
)
_CONTRACT_YEAR_RE = re.compile(
    r"(?:Ist|1st|1)\s+of\s+January\s+(\d{4}).*?(?:31(?:st|°|\*)?\s+of\s+December\s+(\d{4}))",
    re.IGNORECASE | re.DOTALL,
)
_LENGTH_RE = re.compile(r"\((\dY|\d+\s+years?)\)", re.IGNORECASE)
_BETWEEN_RE = re.compile(
    r"between\s+(.+?)\s+and\s+(.+?)(?:\.|\n|,\s*hereinafter)",
    re.IGNORECASE | re.DOTALL,
)
_SYNSAM_RE = re.compile(r"Synsam\s+Group\s+AB[^.\n]*", re.IGNORECASE)
_LUXOTTICA_RE = re.compile(
    r"Luxottica\s+(?:North\s+Europe\s+Limited|Group)[^.\n]*",
    re.IGNORECASE,
)


def _metadata_pages_text(parsed: ParsedContract) -> str:
    pages = parsed.pages
    if not pages:
        return ""
    head = config.METADATA_PAGE_HEAD_COUNT
    tail = config.METADATA_PAGE_TAIL_COUNT
    selected = pages[:head]
    if len(pages) > head + tail:
        selected = selected + pages[-tail:]
    elif len(pages) > head:
        selected = selected + pages[head:]
    return "\n".join(p.markdown or p.text or "" for p in selected)


def extract_contract_metadata(parsed: ParsedContract) -> ContractMetadataExtract:
    meta = ContractMetadataExtract()
    full_text = _metadata_pages_text(parsed)

    m = _TERRITORY_RE.search(full_text)
    if m:
        meta.territory = (m.group(1) or m.group(2) or "").strip()

    m = _CONTRACT_TYPE_RE.search(full_text)
    if m:
        meta.contract_type = (m.group(2) or m.group(1) or "").strip()

    m = _EFFECTIVE_DATE_RE.search(full_text)
    if m:
        meta.start_date = m.group(1).strip()

    dates = _DATE_RE.findall(full_text)
    if not meta.start_date and dates:
        meta.start_date = dates[0]
    if len(dates) >= 2:
        meta.end_date = dates[1]
    elif len(dates) == 1 and not meta.end_date:
        meta.end_date = dates[0]

    m = _CONTRACT_YEAR_RE.search(full_text)
    if m:
        meta.start_date = meta.start_date or f"1 January {m.group(1)}"
        meta.end_date = meta.end_date or f"31 December {m.group(2)}"

    m = _LENGTH_RE.search(full_text)
    if m:
        meta.contract_length = m.group(1).strip()

    m = _BETWEEN_RE.search(full_text)
    if m:
        customer = m.group(1).strip()
        el_entity = m.group(2).strip()
        if len(customer) < 200:
            meta.customer = customer
        if len(el_entity) < 200:
            meta.el_entity = el_entity

    if not meta.customer:
        m = _SYNSAM_RE.search(full_text)
        if m:
            meta.customer = m.group(0).strip()
    if not meta.el_entity:
        m = _LUXOTTICA_RE.search(full_text)
        if m:
            meta.el_entity = m.group(0).strip()

    return meta
