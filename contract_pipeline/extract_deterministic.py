"""
Stage 1: deterministic extraction from parsed_contract.json (no LLM).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections import Counter
from pathlib import Path
from typing import Literal, Optional

from dataclasses import replace

from . import config
from .metadata_extract import extract_contract_metadata
from .page_scope import extraction_scope
from .reference_loaders import get_brand_lookup, get_category_aliases
from .schemas import (
    ContractMetadataExtract,
    ParsedContract,
    PopulatedCell,
    PopulatedCellsResult,
    SourceRef,
    UnresolvedBundle,
    UnresolvedItem,
)

logger = logging.getLogger(__name__)

_PERCENT_RE = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%")
_AMOUNT_RE = re.compile(
    r"(?:(?:€|£|\$|EUR|GBP|SEK|USD)\s?(\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{1,2})?)"
    r"|(\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{1,2})?)\s?(?:€|£|\$|EUR|GBP|SEK|USD))",
    re.IGNORECASE,
)
_AMOUNT_NUM = (
    r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?"
    r"|\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?"
    r"|\d+[.,]\d{1,2}"
    r"|\d+"
)
_CURRENCY_AMOUNT_RE = re.compile(
    rf"(?:"
    rf"(?:€|£|\$|EUR|GBP|SEK|USD)\s*(?P<prefixed>{_AMOUNT_NUM})"
    rf"|(?P<suffixed>{_AMOUNT_NUM})\s*(?:€|£|\$|EUR|GBP|SEK|USD)"
    rf")"
    rf"(?:\s+per\s+SKU)?",
    re.IGNORECASE,
)
_JOINT_MARKETING_AMOUNT_RE = _CURRENCY_AMOUNT_RE


def _synonym_in_text(keyword: str, text_lower: str) -> bool:
    kw = keyword.lower().strip()
    if not kw:
        return False
    if len(kw) <= 4 or " " not in kw:
        return bool(re.search(rf"(?<![\w]){re.escape(kw)}(?![\w])", text_lower))
    return kw in text_lower


def _normalize_header(cell: str) -> str:
    return " ".join(cell.lower().strip().split())


def _pl_line_code(discount_type: str) -> str:
    return config.PL_LINE_CODES.get(discount_type, "")


def _source_ref(
    page: int,
    *,
    block_id: Optional[int] = None,
    table_id: Optional[int] = None,
    source_image_file: Optional[str] = None,
) -> SourceRef:
    return SourceRef(
        page=page,
        block_id=block_id,
        table_id=table_id,
        source_image_file=source_image_file,
    )


def _get_source_image_file(obj) -> Optional[str]:
    return getattr(obj, "source_image_file", None)


def _header_is_ambiguous(header: str) -> bool:
    h = _normalize_header(header)
    return any(_synonym_in_text(term, h) for term in config.AMBIGUOUS_DISCOUNT_TERMS)


def _is_total_discount_header(header: str) -> bool:
    h = _normalize_header(header)
    return any(_synonym_in_text(term, h) for term in config.TOTAL_DISCOUNT_TERMS)


def _detected_ambiguous_label(text: str) -> Optional[str]:
    text_lower = text.lower()
    for term in config.AMBIGUOUS_DISCOUNT_TERMS:
        if _synonym_in_text(term, text_lower):
            return term
    return None


def _make_policy_unresolved(
    *,
    reason: str,
    source_ref: SourceRef,
    raw_text: str,
    detected_label: Optional[str] = None,
    possible_mappings: Optional[list[str]] = None,
    brand: Optional[str] = None,
    category: Optional[str] = None,
    value: Optional[float] = None,
    source_row_index: Optional[int] = None,
    context: str = "policy",
) -> UnresolvedItem:
    return UnresolvedItem(
        source_ref=source_ref,
        raw_text=raw_text[:300],
        reason=reason,
        context=context,
        detected_label=detected_label,
        possible_mappings=possible_mappings,
        brand=brand,
        category=category,
        value=value,
        source_row_index=source_row_index,
    )


def _match_discount_types(header: str, *, commercial_only: bool = False) -> list[str]:
    h = _normalize_header(header)
    matched: list[str] = []
    for dtype, keywords in config.DISCOUNT_TYPE_SYNONYMS.items():
        if commercial_only and dtype == "joint_marketing_investment":
            continue
        if any(_synonym_in_text(kw, h) for kw in keywords):
            matched.append(dtype)
    return matched


def _match_discount_type(header: str) -> Optional[str]:
    matched = _match_discount_types(header)
    if len(matched) == 1:
        return matched[0]
    return None


def _find_column(headers: list[str], aliases: list[str]) -> Optional[int]:
    for i, h in enumerate(headers):
        nh = _normalize_header(h)
        if any(a in nh for a in aliases):
            return i
    return None


def _parse_brand(raw: str, brand_lookup: dict[str, str]) -> Optional[str]:
    key = raw.strip().lower()
    if key in brand_lookup:
        return brand_lookup[key]
    if raw.strip():
        return raw.strip()
    return None


def _parse_category(raw: str) -> str:
    key = raw.strip().lower()
    return config.CATEGORY_ALIASES.get(key, get_category_aliases().get(key, key or "unknown"))


def _parse_percent(text: str) -> Optional[float]:
    m = _PERCENT_RE.search(text)
    if not m:
        return None
    return float(m.group(1).replace(",", "."))


def _normalize_european_amount(raw: str) -> Optional[float]:
    """Parse European numeric formats (1.000.000 → 1000000, 1,80 → 1.80)."""
    cleaned = raw.strip().replace(" ", "")
    if not cleaned:
        return None

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif has_dot:
        parts = cleaned.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            cleaned = cleaned.replace(".", "")
    elif has_comma:
        parts = cleaned.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            cleaned = cleaned.replace(",", "")
        else:
            cleaned = cleaned.replace(",", ".")

    try:
        return float(cleaned)
    except ValueError:
        return None


def _find_all_eur_amounts(text: str) -> list[tuple[float, str]]:
    """Return (value, matched_text) for each currency amount in text."""
    results: list[tuple[float, str]] = []
    seen_values: set[float] = set()
    for match in _CURRENCY_AMOUNT_RE.finditer(text):
        raw = match.group("prefixed") or match.group("suffixed") or ""
        value = _normalize_european_amount(raw)
        if value is None or value == 0:
            continue
        if value in seen_values:
            continue
        seen_values.add(value)
        results.append((value, match.group(0).strip()))
    return results


def _parse_amount(text: str) -> Optional[float]:
    amounts = _find_all_eur_amounts(text)
    return amounts[0][0] if amounts else None


def _parse_joint_marketing_amount(text: str) -> Optional[float]:
    amounts = _find_all_eur_amounts(text)
    return amounts[0][0] if amounts else None


def _joint_marketing_context_strength(text: str) -> Literal["strong", "weak", "none"]:
    text_lower = text.lower()
    for phrase in config.JOINT_MARKETING_STRONG_CONTEXT:
        if phrase in text_lower:
            return "strong"
    for phrase in config.JOINT_MARKETING_WEAK_CONTEXT:
        if _synonym_in_text(phrase, text_lower):
            return "weak"
    return "none"


def _has_joint_marketing_context(text: str) -> bool:
    return _joint_marketing_context_strength(text) != "none"

def _detect_basis(text: str) -> Optional[str]:
    for basis, pattern in config.BASIS_PATTERNS:
        if pattern.search(text):
            return basis
    return None


def _make_cell(
    *,
    brand: Optional[str],
    category: Optional[str],
    discount_type: str,
    value: Optional[float],
    basis: Optional[str],
    condition: Optional[str],
    source_ref: SourceRef,
    source_quote: Optional[str],
) -> PopulatedCell:
    return PopulatedCell(
        brand=brand,
        category=category,
        discount_type=discount_type,
        pl_line_code=_pl_line_code(discount_type),
        value=value,
        basis=basis,
        condition=condition,
        source_ref=source_ref,
        source_quote=source_quote,
    )


def _discount_types_in_text(text: str) -> list[str]:
    text_lower = text.lower()
    matched: list[tuple[int, str]] = []
    for dtype, keywords in config.DISCOUNT_TYPE_SYNONYMS.items():
        for kw in keywords:
            if _synonym_in_text(kw, text_lower):
                matched.append((len(kw), dtype))
    if not matched:
        return []
    matched.sort(key=lambda x: x[0], reverse=True)
    # Drop types subsumed by a longer keyword match on the same dtype or a more specific dtype
    best_len = matched[0][0]
    top = [dtype for length, dtype in matched if length == best_len]
    if len(set(top)) == 1:
        return [top[0]]
    # Prefer the longest keyword; if still ambiguous, return all at that length
    return list(dict.fromkeys(top))


def _has_ambiguous_discount_term(text: str) -> bool:
    text_lower = text.lower()
    return any(_synonym_in_text(term, text_lower) for term in config.AMBIGUOUS_DISCOUNT_TERMS)


def _ambiguous_unresolved(text: str, source_ref: SourceRef) -> Optional[UnresolvedItem]:
    label = _detected_ambiguous_label(text)
    if not label:
        return None
    return _make_policy_unresolved(
        reason="ambiguous_discount_type",
        source_ref=source_ref,
        raw_text=text[:200],
        detected_label=label,
        possible_mappings=config.AMBIGUOUS_DISCOUNT_CANDIDATES.get(label, []),
        context="policy",
    )

def _has_discount_signal(text: str) -> bool:
    if _PERCENT_RE.search(text) or _AMOUNT_RE.search(text):
        return True
    return bool(_discount_types_in_text(text))


def _resolve_brand_from_text(text: str, brand_lookup: dict[str, str]) -> Optional[str]:
    text_lower = text.lower()
    matched: list[tuple[int, str]] = []
    for alias, canonical in brand_lookup.items():
        if _synonym_in_text(alias, text_lower):
            matched.append((len(alias), canonical))
    if not matched:
        return None
    matched.sort(key=lambda x: x[0], reverse=True)
    best_len = matched[0][0]
    top = [c for length, c in matched if length == best_len]
    if len(set(top)) == 1:
        return top[0]
    return None


def _resolve_brands_from_text(text: str, brand_lookup: dict[str, str]) -> list[str]:
    text_lower = text.lower()
    hits: list[tuple[int, int, str]] = []
    for alias, canonical in brand_lookup.items():
        if not _synonym_in_text(alias, text_lower):
            continue
        alias_lower = alias.lower()
        if len(alias_lower) <= 4 or " " not in alias_lower:
            for m in re.finditer(rf"(?<![\w]){re.escape(alias_lower)}(?![\w])", text_lower):
                hits.append((len(alias_lower), m.start(), canonical))
        else:
            pos = text_lower.find(alias_lower)
            if pos >= 0:
                hits.append((len(alias_lower), pos, canonical))
    hits.sort(key=lambda x: (-x[0], x[1]))
    seen: set[str] = set()
    result: list[str] = []
    for _length, _pos, canonical in hits:
        if canonical not in seen:
            seen.add(canonical)
            result.append(canonical)
    return result


def _resolve_category_from_text(text: str) -> str:
    text_lower = text.lower()
    for alias, cat in config.CATEGORY_ALIASES.items():
        if alias in text_lower:
            return cat
    return "unknown"


def _resolve_dtype_from_match_group(group: str) -> Optional[str]:
    return _match_discount_type(group)


def _collect_discount_columns_from_rows(
    rows: list[list[str]],
    max_rows: int = 12,
) -> tuple[dict[int, str], list[int]]:
    """Scan multiple header rows for discount column mappings (OCR tables)."""
    discount_cols: dict[int, str] = {}
    ambiguous_cols: list[int] = []
    for row in rows[:max_rows]:
        for i, cell in enumerate(row):
            if _is_total_discount_header(cell):
                continue
            if _header_is_ambiguous(cell):
                discount_cols.pop(i, None)
                if i not in ambiguous_cols:
                    ambiguous_cols.append(i)
                continue
            matched = _match_discount_types(cell, commercial_only=True)
            if len(matched) == 1:
                discount_cols[i] = matched[0]
            elif len(matched) > 1 and i not in ambiguous_cols:
                ambiguous_cols.append(i)
    return discount_cols, ambiguous_cols


def _ordered_discount_slots(header_text: str, n_cols: int) -> list[Optional[str]]:
    """Infer discount type per percentage column from OCR header text."""
    text_lower = header_text.lower()
    found: list[tuple[int, int, str]] = []

    for term in config.TOTAL_DISCOUNT_TERMS:
        for m in re.finditer(re.escape(term), text_lower):
            found.append((m.start(), len(term), "total_discount"))

    for term in config.AMBIGUOUS_DISCOUNT_TERMS:
        for m in re.finditer(re.escape(term), text_lower):
            found.append((m.start(), len(term), "ambiguous"))

    for dtype, keywords in config.DISCOUNT_TYPE_SYNONYMS.items():
        if dtype == "joint_marketing_investment":
            continue
        for kw in keywords:
            if len(kw) <= 4 or " " not in kw:
                pattern = rf"(?<![\w]){re.escape(kw)}(?![\w])"
            else:
                pattern = re.escape(kw)
            for m in re.finditer(pattern, text_lower):
                found.append((m.start(), len(kw), dtype))

    found.sort(key=lambda x: (x[0], -x[1]))
    slots: list[Optional[str]] = []
    seen_positions: set[int] = set()
    for pos, _length, label in found:
        if any(abs(pos - s) < 8 for s in seen_positions):
            continue
        seen_positions.add(pos)
        if label == "ambiguous":
            slots.append("ambiguous")
        elif label == "total_discount":
            slots.append("total_discount")
        else:
            slots.append(label)
        if len(slots) >= n_cols:
            break

    while len(slots) < n_cols:
        slots.append(None)
    return slots[:n_cols]


def _emit_slot_result(
    *,
    slot: Optional[str],
    pct: float,
    col_index: int,
    line: str,
    header_text: str,
    brands: list[str],
    source_ref: SourceRef,
    brand_lookup: dict[str, str],
    line_index: int,
    cells: list[PopulatedCell],
    unresolved: list[UnresolvedItem],
) -> None:
    category = _resolve_category_from_text(line)
    label_from_header = _detected_ambiguous_label(header_text) or "central discount"

    if slot == "total_discount":
        if config.TOTAL_DISCOUNT_HANDLING != "unresolved":
            return
        for brand in brands or [None]:
            unresolved.append(_make_policy_unresolved(
                reason="total_discount_not_mapped",
                source_ref=source_ref,
                raw_text=f"{brand or '?'} | total discount | {pct}%",
                detected_label="total discount",
                brand=brand,
                category=category,
                value=pct,
                source_row_index=line_index,
                context="policy",
            ))
        return

    if slot == "ambiguous":
        for brand in brands or [None]:
            unresolved.append(_make_policy_unresolved(
                reason="ambiguous_discount_type",
                source_ref=source_ref,
                raw_text=f"{brand or '?'} | {label_from_header} | {pct}%",
                detected_label=label_from_header,
                possible_mappings=config.AMBIGUOUS_DISCOUNT_CANDIDATES.get(label_from_header, []),
                brand=brand,
                category=category,
                value=pct,
                source_row_index=line_index,
                context="policy",
            ))
        return

    if slot:
        if not brands:
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=line[:200],
                reason="brand_unresolved_in_ocr_row",
                context="commercial",
                value=pct,
                source_row_index=line_index,
            ))
            return
        for brand in brands:
            cells.append(_make_cell(
                brand=brand,
                category=category,
                discount_type=slot,
                value=pct,
                basis=_detect_basis(header_text),
                condition=None,
                source_ref=source_ref,
                source_quote=line[:200],
            ))


def _extract_joint_marketing_from_block(
    block,
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    """Extract joint marketing EUR amounts from OCR/text blocks on pages 7–8."""
    text = block.text
    cells: list[PopulatedCell] = []
    unresolved: list[UnresolvedItem] = []
    source_ref = _source_ref(
        block.page_number,
        block_id=block.block_id,
        source_image_file=_get_source_image_file(block),
    )

    strength = _joint_marketing_context_strength(text)
    if strength == "none":
        return cells, unresolved

    amounts = _find_all_eur_amounts(text)
    if strength == "weak":
        for value, quote in amounts:
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=quote[:300],
                reason="joint_marketing_amount_weak_context",
                context="commercial",
                value=value,
            ))
        return cells, unresolved

    if not amounts:
        if _CURRENCY_AMOUNT_RE.search(text):
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=text[:200],
                reason="joint_marketing_amount_unparseable",
                context="commercial",
            ))
        return cells, unresolved

    for value, quote in amounts:
        cells.append(_make_cell(
            brand=None,
            category="all_categories",
            discount_type="joint_marketing_investment",
            value=value,
            basis=None,
            condition=None,
            source_ref=source_ref,
            source_quote=quote[:200],
        ))
    return cells, unresolved


def _extract_discount_grid_from_ocr_block(
    block,
    brand_lookup: dict[str, str],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    """Line-based extraction for commercial discount grids (pages 22–28)."""
    text = block.text
    cells: list[PopulatedCell] = []
    unresolved: list[UnresolvedItem] = []
    source_ref = _source_ref(
        block.page_number,
        block_id=block.block_id,
        source_image_file=_get_source_image_file(block),
    )

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    header_lines: list[str] = []
    data_lines: list[tuple[int, str, list[float]]] = []

    for line_idx, line in enumerate(lines):
        if line.lower().startswith("calculated on"):
            header_lines.append(line)
            continue
        pcts_raw = _PERCENT_RE.findall(line)
        if len(pcts_raw) >= 2:
            pcts = [float(p.replace(",", ".")) for p in pcts_raw]
            data_lines.append((line_idx, line, pcts))
        elif not data_lines:
            header_lines.append(line)

    if not data_lines:
        return cells, unresolved

    header_text = " ".join(header_lines)
    max_cols = max(len(p) for _, _, p in data_lines)
    slots = _ordered_discount_slots(header_text, max_cols)

    for line_idx, line, pcts in data_lines:
        brands = _resolve_brands_from_text(line, brand_lookup)
        for i, pct in enumerate(pcts):
            if i >= len(slots):
                break
            _emit_slot_result(
                slot=slots[i],
                pct=pct,
                col_index=i,
                line=line,
                header_text=header_text,
                brands=brands,
                source_ref=source_ref,
                brand_lookup=brand_lookup,
                line_index=line_idx,
                cells=cells,
                unresolved=unresolved,
            )

    return cells, unresolved


def _extract_from_ocr_block(
    block,
    brand_lookup: dict[str, str],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    """Backward-compatible alias — routes by page scope."""
    scope = extraction_scope(block.page_number, block.page_number + 100)
    if scope == "joint_marketing":
        return _extract_joint_marketing_from_block(block)
    return _extract_discount_grid_from_ocr_block(block, brand_lookup)


def _extract_from_table(
    table,
    brand_lookup: dict[str, str],
    consumed_tables: set[int],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    cells: list[PopulatedCell] = []
    unresolved: list[UnresolvedItem] = []
    image_file = _get_source_image_file(table)
    source_ref = _source_ref(
        table.page_number,
        table_id=table.table_id,
        source_image_file=image_file,
    )

    if not table.rows or len(table.rows) < 2:
        return cells, unresolved

    is_ocr_table = image_file is not None
    total_discount_cols: list[int] = []
    if is_ocr_table:
        discount_cols, ambiguous_cols = _collect_discount_columns_from_rows(table.rows)
        headers = table.rows[0]
        for row in table.rows:
            if any(_match_discount_types(c) or _header_is_ambiguous(c) for c in row):
                headers = row
        brand_col = _find_column(headers, config.TABLE_HEADER_ALIASES["brand"])
        if brand_col is None:
            brand_col = 0
        total_discount_cols = sorted({
            i for row in table.rows[:12] for i, c in enumerate(row) if _is_total_discount_header(c)
        })
    else:
        headers = table.rows[0]
        brand_col = _find_column(headers, config.TABLE_HEADER_ALIASES["brand"])
        discount_cols = {}
        ambiguous_cols = []
        for i, h in enumerate(headers):
            if _is_total_discount_header(h):
                total_discount_cols.append(i)
                continue
            if _header_is_ambiguous(h):
                ambiguous_cols.append(i)
                continue
            matched = _match_discount_types(h, commercial_only=True)
            if len(matched) == 1:
                discount_cols[i] = matched[0]
            elif len(matched) > 1:
                ambiguous_cols.append(i)

    cat_col = _find_column(headers, config.TABLE_HEADER_ALIASES["category"])
    basis_col = _find_column(headers, config.TABLE_HEADER_ALIASES.get("basis", []))

    if is_ocr_table and not discount_cols:
        discount_cols, ambiguous_cols = _collect_discount_columns_from_rows(table.rows)

    table_context = " ".join(headers)
    if table.caption:
        table_context = f"{table.caption} {table_context}"
    default_basis = _detect_basis(table_context)

    if not discount_cols and not total_discount_cols:
        if _has_discount_signal(table_context):
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=(table.raw_markdown or "\n".join("|".join(r) for r in table.rows))[:300],
                reason="table_no_discount_headers",
                context="commercial",
            ))
        return cells, unresolved

    for col_idx in ambiguous_cols:
        unresolved.append(_make_policy_unresolved(
            reason="ambiguous_discount_header",
            source_ref=source_ref,
            raw_text=headers[col_idx],
            detected_label=_detected_ambiguous_label(headers[col_idx]) or headers[col_idx],
            possible_mappings=config.AMBIGUOUS_DISCOUNT_CANDIDATES.get(
                _detected_ambiguous_label(headers[col_idx]) or "", []
            ),
            context="policy",
        ))

    for row_idx, row in enumerate(table.rows[1:], start=1):
        row_text = " | ".join(row)
        brands = _resolve_brands_from_text(row_text, brand_lookup)
        brand = brands[0] if len(brands) == 1 else None
        if not brands and brand_col is not None and brand_col < len(row):
            brand = _parse_brand(row[brand_col], brand_lookup)
            brands = [brand] if brand else []
        category = _parse_category(row[cat_col]) if cat_col is not None and cat_col < len(row) else "unknown"
        row_basis = default_basis
        if basis_col is not None and basis_col < len(row):
            row_basis = _detect_basis(row[basis_col]) or row_basis

        row_matched = False
        for col_idx in ambiguous_cols:
            if col_idx >= len(row):
                continue
            cell_text = row[col_idx].strip()
            pct = _parse_percent(cell_text)
            if pct is not None:
                label = _detected_ambiguous_label(headers[col_idx]) or "central discount"
                for b in brands or [None]:
                    unresolved.append(_make_policy_unresolved(
                        reason="ambiguous_discount_type",
                        source_ref=source_ref,
                        raw_text=f"{b or '?'} | {headers[col_idx]} | {cell_text}",
                        detected_label=label,
                        possible_mappings=config.AMBIGUOUS_DISCOUNT_CANDIDATES.get(label, []),
                        brand=b,
                        category=category,
                        value=pct,
                        source_row_index=row_idx,
                        context="policy",
                    ))
                row_matched = True

        for col_idx in total_discount_cols:
            if col_idx >= len(row):
                continue
            cell_text = row[col_idx].strip()
            pct = _parse_percent(cell_text)
            if pct is not None and config.TOTAL_DISCOUNT_HANDLING == "unresolved":
                for b in brands or [None]:
                    unresolved.append(_make_policy_unresolved(
                        reason="total_discount_not_mapped",
                        source_ref=source_ref,
                        raw_text=f"{b or '?'} | total discount | {cell_text}",
                        detected_label="total discount",
                        brand=b,
                        category=category,
                        value=pct,
                        source_row_index=row_idx,
                        context="policy",
                    ))
                row_matched = True

        for col_idx, dtype in discount_cols.items():
            if col_idx >= len(row):
                continue
            cell_text = row[col_idx].strip()
            if not cell_text:
                continue
            pct = _parse_percent(cell_text)
            amt = _parse_amount(cell_text) if pct is None else None
            if pct is not None:
                col_basis = _detect_basis(headers[col_idx]) or row_basis
                target_brands = brands if brands else [None]
                if not brands:
                    unresolved.append(UnresolvedItem(
                        source_ref=source_ref,
                        raw_text=row_text[:200],
                        reason="brand_unresolved_in_ocr_row",
                        context="commercial",
                        value=pct,
                        source_row_index=row_idx,
                    ))
                    row_matched = True
                    continue
                for b in target_brands:
                    cells.append(_make_cell(
                        brand=b,
                        category=category,
                        discount_type=dtype,
                        value=pct,
                        basis=col_basis,
                        condition=None,
                        source_ref=source_ref,
                        source_quote=cell_text,
                    ))
                row_matched = True
            elif amt is not None and dtype == "joint_marketing_investment":
                cells.append(_make_cell(
                    brand=brand,
                    category=category or "all_categories",
                    discount_type=dtype,
                    value=amt,
                    basis=None,
                    condition=None,
                    source_ref=source_ref,
                    source_quote=cell_text,
                ))
                row_matched = True
            elif cell_text and (_PERCENT_RE.search(cell_text) or _AMOUNT_RE.search(cell_text)):
                unresolved.append(UnresolvedItem(
                    source_ref=source_ref,
                    raw_text=" | ".join(row),
                    reason="table_cell_unparseable_value",
                ))
                row_matched = True

        if not row_matched and any(c.strip() for c in row):
            if _has_discount_signal(row_text):
                unresolved.append(UnresolvedItem(
                    source_ref=source_ref,
                    raw_text=row_text[:200],
                    reason="table_row_no_mappable_value",
                    context="commercial",
                    source_row_index=row_idx,
                ))

    consumed_tables.add(table.table_id)
    return cells, unresolved


def _extract_from_free_text_patterns(
    block,
    brand_lookup: dict[str, str],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    text = block.text
    cells: list[PopulatedCell] = []
    unresolved: list[UnresolvedItem] = []
    source_ref = _source_ref(
        block.page_number,
        block_id=block.block_id,
        source_image_file=_get_source_image_file(block),
    )

    for pattern_name, pattern in config.FREE_TEXT_PATTERNS:
        for match in pattern.finditer(text):
            if pattern_name == "pct_on_brand_category":
                pct = float(match.group("pct").replace(",", "."))
                brand_raw = match.group("brand").strip()
                category_raw = match.group("category").strip()
                brand = _parse_brand(brand_raw, brand_lookup)
                category = _parse_category(category_raw)
                dtype = "commercial_discount"
                cells.append(_make_cell(
                    brand=brand,
                    category=category,
                    discount_type=dtype,
                    value=pct,
                    basis=_detect_basis(text),
                    condition=None,
                    source_ref=source_ref,
                    source_quote=match.group(0).strip(),
                ))

            elif pattern_name == "conditional_stepping":
                pct = float(match.group("pct").replace(",", "."))
                condition = match.group(0).strip()
                dtypes = _discount_types_in_text(text)
                if len(dtypes) != 1:
                    unresolved.append(UnresolvedItem(
                        source_ref=source_ref,
                        raw_text=condition,
                        reason="conditional_ambiguous_discount_type",
                    ))
                    continue
                cells.append(_make_cell(
                    brand=_resolve_brand_from_text(text, brand_lookup),
                    category=_resolve_category_from_text(text),
                    discount_type=dtypes[0],
                    value=pct,
                    basis=_detect_basis(text),
                    condition=condition,
                    source_ref=source_ref,
                    source_quote=condition,
                ))

            elif pattern_name == "pct_discount_type":
                pct = float(match.group("pct").replace(",", "."))
                dtype = _resolve_dtype_from_match_group(match.group("dtype"))
                if dtype is None:
                    unresolved.append(UnresolvedItem(
                        source_ref=source_ref,
                        raw_text=match.group(0).strip(),
                        reason="free_text_unmapped_discount_type",
                    ))
                    continue
                cells.append(_make_cell(
                    brand=_resolve_brand_from_text(text, brand_lookup),
                    category=_resolve_category_from_text(text),
                    discount_type=dtype,
                    value=pct,
                    basis=_detect_basis(text),
                    condition=None,
                    source_ref=source_ref,
                    source_quote=match.group(0).strip(),
                ))

            elif pattern_name == "joint_marketing_amount":
                raw_amt = match.group("amount").replace(" ", "").replace(",", "")
                amt = float(raw_amt)
                cells.append(_make_cell(
                    brand=None,
                    category="all_categories",
                    discount_type="joint_marketing_investment",
                    value=amt,
                    basis=None,
                    condition=None,
                    source_ref=source_ref,
                    source_quote=match.group(0).strip(),
                ))

    return cells, unresolved


def _extract_from_paragraph_keywords(
    block,
    brand_lookup: dict[str, str],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    """Keyword-based paragraph extraction when regex patterns did not match."""
    text = block.text
    text_lower = text.lower()
    cells: list[PopulatedCell] = []
    unresolved: list[UnresolvedItem] = []
    source_ref = _source_ref(
        block.page_number,
        block_id=block.block_id,
        source_image_file=_get_source_image_file(block),
    )

    dtypes = _discount_types_in_text(text)
    if len(dtypes) > 1:
        if _has_discount_signal(text):
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=text,
                reason="ambiguous_discount_keywords",
            ))
        return cells, unresolved

    if not dtypes:
        return cells, unresolved

    dtype = dtypes[0]

    if dtype == "joint_marketing_investment":
        if extraction_scope(block.page_number, block.page_number + 100) != "joint_marketing":
            return cells, unresolved
        strength = _joint_marketing_context_strength(text)
        if strength == "none":
            return cells, unresolved
        for sentence in re.split(r"[.\n]", text):
            sent_strength = _joint_marketing_context_strength(sentence)
            if sent_strength == "none":
                continue
            amounts = _find_all_eur_amounts(sentence)
            if not amounts:
                continue
            for value, quote in amounts:
                if sent_strength == "weak":
                    unresolved.append(UnresolvedItem(
                        source_ref=source_ref,
                        raw_text=quote[:300],
                        reason="joint_marketing_amount_weak_context",
                        context="commercial",
                        value=value,
                    ))
                else:
                    cells.append(_make_cell(
                        brand=None,
                        category="all_categories",
                        discount_type=dtype,
                        value=value,
                        basis=None,
                        condition=None,
                        source_ref=source_ref,
                        source_quote=quote[:200],
                    ))
            if cells or unresolved:
                return cells, unresolved
        if _CURRENCY_AMOUNT_RE.search(text):
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=text[:200],
                reason="joint_marketing_amount_unparseable",
                context="commercial",
            ))
        return cells, unresolved

    pct = _parse_percent(text)
    if pct is None:
        if _has_discount_signal(text):
            unresolved.append(UnresolvedItem(
                source_ref=source_ref,
                raw_text=text,
                reason="discount_keyword_without_parseable_value",
            ))
        return cells, unresolved

    condition = None
    if "stepping to" in text_lower or "above" in text_lower:
        condition = text.strip()

    cells.append(_make_cell(
        brand=_resolve_brand_from_text(text, brand_lookup),
        category=_resolve_category_from_text(text),
        discount_type=dtype,
        value=pct,
        basis=_detect_basis(text),
        condition=condition,
        source_ref=source_ref,
        source_quote=text[:200],
    ))
    return cells, unresolved


def _split_text_sections(text: str) -> list[str]:
    """Split block text into smaller sections for independent extraction."""
    parts = re.split(r"(?=\n###\s|\n##\s)", text)
    sections: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if _has_discount_signal(part):
            sections.append(part)
        else:
            for sentence in re.split(r"(?<=[.!?])\s+|\n", part):
                if _has_discount_signal(sentence):
                    sections.append(sentence.strip())
    return sections or [text]


def _extract_from_paragraph(
    block,
    brand_lookup: dict[str, str],
) -> tuple[list[PopulatedCell], list[UnresolvedItem]]:
    all_cells: list[PopulatedCell] = []
    all_unresolved: list[UnresolvedItem] = []

    for section in _split_text_sections(block.text):
        mini_block = replace(block, text=section)
        source_ref = _source_ref(
            block.page_number,
            block_id=block.block_id,
            source_image_file=_get_source_image_file(block),
        )
        ambiguous = _ambiguous_unresolved(section, source_ref)
        if ambiguous:
            all_unresolved.append(ambiguous)

        pattern_cells, pattern_unresolved = _extract_from_free_text_patterns(mini_block, brand_lookup)
        if pattern_cells:
            all_cells.extend(pattern_cells)
            all_unresolved.extend(pattern_unresolved)
            continue
        keyword_cells, keyword_unresolved = _extract_from_paragraph_keywords(mini_block, brand_lookup)
        all_cells.extend(keyword_cells)
        all_unresolved.extend(keyword_unresolved)

    if all_cells or all_unresolved:
        return all_cells, all_unresolved

    text = block.text
    if _has_discount_signal(text):
        source_ref = _source_ref(
            block.page_number,
            block_id=block.block_id,
            source_image_file=_get_source_image_file(block),
        )
        return [], [UnresolvedItem(
            source_ref=source_ref,
            raw_text=text,
            reason="numeric_without_discount_mapping",
        )]
    return [], []


def _reason_action(reason: str) -> str:
    return config.UNRESOLVED_REASON_ACTIONS.get(reason, "human decision needed")


def _pages_for_reason(items: list[UnresolvedItem], reason: str) -> str:
    pages = sorted({i.source_ref.page for i in items if i.reason == reason})
    if not pages:
        return "—"
    if len(pages) <= 5:
        return ", ".join(str(p) for p in pages)
    return f"{pages[0]}–{pages[-1]}"


def extract_deterministic(parsed: ParsedContract) -> tuple[PopulatedCellsResult, UnresolvedBundle]:
    brand_lookup = get_brand_lookup()
    all_cells: list[PopulatedCell] = []
    unresolved_items: list[UnresolvedItem] = []
    consumed_tables: set[int] = set()
    consumed_blocks: set[int] = set()
    page_count = parsed.page_count or len(parsed.pages)

    for page in parsed.pages:
        scope = extraction_scope(page.page_number, page_count)
        if scope in ("metadata", "legal"):
            continue

        if scope == "commercial_conditions":
            for table in page.tables:
                if table.table_id in consumed_tables:
                    continue
                if _get_source_image_file(table):
                    continue
                table_cells, table_unresolved = _extract_from_table(
                    table, brand_lookup, consumed_tables,
                )
                all_cells.extend(table_cells)
                unresolved_items.extend(table_unresolved)

            for block in page.blocks:
                if block.block_id in consumed_blocks or block.block_type == "table":
                    continue
                if block.block_type == "ocr_image":
                    ocr_cells, ocr_unresolved = _extract_discount_grid_from_ocr_block(
                        block, brand_lookup,
                    )
                    all_cells.extend(ocr_cells)
                    unresolved_items.extend(ocr_unresolved)
                    if ocr_cells or ocr_unresolved:
                        consumed_blocks.add(block.block_id)
                        continue
                para_cells, para_unresolved = _extract_from_paragraph(block, brand_lookup)
                if para_cells or para_unresolved:
                    all_cells.extend(para_cells)
                    unresolved_items.extend(para_unresolved)
                    consumed_blocks.add(block.block_id)

        elif scope == "joint_marketing":
            for block in page.blocks:
                if block.block_id in consumed_blocks or block.block_type == "table":
                    continue
                jm_cells, jm_unresolved = _extract_joint_marketing_from_block(block)
                if jm_cells or jm_unresolved:
                    all_cells.extend(jm_cells)
                    unresolved_items.extend(jm_unresolved)
                    consumed_blocks.add(block.block_id)

    metadata = extract_contract_metadata(parsed)
    populated = PopulatedCellsResult(
        document_id=parsed.document_id,
        contract_metadata=metadata,
        cells=all_cells,
    )
    unresolved = UnresolvedBundle(document_id=parsed.document_id, items=unresolved_items)
    logger.info(
        "Deterministic extract: %d cells, %d unresolved items",
        len(all_cells), len(unresolved_items),
    )
    return populated, unresolved


def _resolve_extract_path(path: Path, *, use_enriched: bool = True, enriched_path: Path | None = None) -> Path:
    if enriched_path is not None and enriched_path.is_file():
        logger.info("Using enriched parsed contract: %s", enriched_path)
        return enriched_path
    if not use_enriched:
        return path
    enriched = path.parent / "parsed_contract.enriched.json"
    if enriched.is_file():
        logger.info("Using enriched parsed contract: %s", enriched)
        return enriched
    return path


def extract_from_json_path(
    path: Path,
    *,
    use_enriched: bool = True,
    enriched_path: Path | None = None,
) -> tuple[PopulatedCellsResult, UnresolvedBundle]:
    resolved = _resolve_extract_path(path, use_enriched=use_enriched, enriched_path=enriched_path)
    data = json.loads(resolved.read_text(encoding="utf-8"))
    parsed = ParsedContract.from_dict(data)
    return extract_deterministic(parsed)


def build_extract_review(
    populated: PopulatedCellsResult,
    unresolved: UnresolvedBundle,
) -> str:
    by_pl_code: Counter[str] = Counter()
    by_discount_type: Counter[str] = Counter()
    brands: set[str] = set()

    for cell in populated.cells:
        by_pl_code[cell.pl_line_code] += 1
        by_discount_type[cell.discount_type] += 1
        if cell.brand:
            brands.add(cell.brand)

    reason_counts = Counter(item.reason for item in unresolved.items)
    by_context = Counter(item.context for item in unresolved.items)
    commercial_items = [i for i in unresolved.items if i.context in ("commercial", "policy")]
    policy_items = [i for i in unresolved.items if i.context == "policy"]
    central_count = sum(
        1 for i in unresolved.items
        if i.reason == "ambiguous_discount_type"
        and (i.detected_label or "").lower().startswith("central")
    )
    total_discount_count = sum(1 for i in unresolved.items if i.reason == "total_discount_not_mapped")
    jm_count = by_discount_type.get("joint_marketing_investment", 0)
    comm_count = by_discount_type.get("commercial_discount", 0)
    policy_reasons = {
        "ambiguous_discount_type", "ambiguous_discount_header", "total_discount_not_mapped",
    }
    non_policy_unresolved = sum(
        1 for i in unresolved.items if i.reason not in policy_reasons
    )

    lines = [
        "# Extraction review",
        "",
        f"Document: `{populated.document_id}`",
        f"Total cells extracted: **{len(populated.cells)}**",
        f"Commercial discount cells: **{comm_count}**",
        f"Joint marketing cells: **{jm_count}**",
        f"Distinct brands: **{len(brands)}**",
        f"Unresolved items: **{len(unresolved.items)}**",
        f"Unresolved (excluding policy): **{non_policy_unresolved}**",
        f"Commercial/policy unresolved: **{len(commercial_items)}**",
        f"Central discount (policy): **{central_count}**",
        f"Total discount (policy): **{total_discount_count}**",
        "",
        "## Unresolved by context",
        "",
    ]
    for ctx, count in by_context.most_common():
        lines.append(f"- `{ctx}`: {count}")

    lines.extend([
        "",
        "## Unresolved action table",
        "",
        "| reason | count | pages | action |",
        "| --- | ---: | --- | --- |",
    ])
    for reason, count in reason_counts.most_common():
        lines.append(
            f"| `{reason}` | {count} | {_pages_for_reason(unresolved.items, reason)} "
            f"| {_reason_action(reason)} |"
        )

    lines.extend([
        "",
        "## Cells by P&L line code",
        "",
        "| Code | discount_type | count |",
        "| --- | --- | --- |",
    ])
    for dtype, code in sorted(config.PL_LINE_CODES.items(), key=lambda x: x[1]):
        count = by_discount_type.get(dtype, 0)
        lines.append(f"| {code} | {dtype} | {count} |")

    lines.extend(["", "## Brands covered", ""])
    if brands:
        for brand in sorted(brands):
            lines.append(f"- {brand}")
    else:
        lines.append("_None identified._")

    lines.extend(["", "## Policy unresolved (central / total discount)", ""])
    if policy_items:
        for item in policy_items[:15]:
            label = item.detected_label or item.reason
            val = f"{item.value}%" if item.value is not None else "—"
            img = item.source_ref.source_image_file or "—"
            lines.append(
                f"- p{item.source_ref.page} `{img}` {item.brand or '?'} | {label} | {val}"
            )
        if len(policy_items) > 15:
            lines.append(f"_…and {len(policy_items) - 15} more policy items._")
    else:
        lines.append("_None._")

    jm_cells = [c for c in populated.cells if c.discount_type == "joint_marketing_investment"]
    if jm_cells:
        lines.extend(["", "## Joint marketing amounts", ""])
        for cell in jm_cells[:20]:
            lines.append(
                f"- p{cell.source_ref.page}: **{cell.value:,.2f}** "
                f"(`{cell.source_quote[:80] if cell.source_quote else '—'}`)"
            )
        if len(jm_cells) > 20:
            lines.append(f"_…and {len(jm_cells) - 20} more._")

    meta = populated.contract_metadata
    lines.extend([
        "",
        "## Contract metadata",
        "",
        f"- customer: {meta.customer or '_not found_'}",
        f"- el_entity: {meta.el_entity or '_not found_'}",
        f"- territory: {meta.territory or '_not found_'}",
        f"- contract_type: {meta.contract_type or '_not found_'}",
        f"- start_date: {meta.start_date or '_not found_'}",
        f"- end_date: {meta.end_date or '_not found_'}",
        f"- contract_length: {meta.contract_length or '_not found_'}",
    ])
    return "\n".join(lines) + "\n"


def write_extraction_outputs(
    out_dir: Path,
    populated: PopulatedCellsResult,
    unresolved: UnresolvedBundle,
    *,
    parsed_contract_path: Path | None = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "populated_cells.json").write_text(
        json.dumps(populated.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_dir / "unresolved.json").write_text(
        json.dumps(unresolved.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    commercial = [i for i in unresolved.items if i.context in ("commercial", "policy")]
    (out_dir / "unresolved_commercial.json").write_text(
        json.dumps({
            "document_id": unresolved.document_id,
            "items": [i.to_dict() for i in commercial],
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_dir / "EXTRACT_REVIEW.md").write_text(
        build_extract_review(populated, unresolved),
        encoding="utf-8",
    )
    if parsed_contract_path and parsed_contract_path.is_file():
        dest = out_dir / "parsed_contract.json"
        if parsed_contract_path.resolve() != dest.resolve():
            shutil.copy2(parsed_contract_path, dest)
