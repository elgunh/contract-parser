"""
Local OCR stage for embedded contract images (no external API).
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from . import config
from .page_scope import ocr_scope_for_page, should_ocr_page
from .schemas import (
    OcrImageResult,
    OcrTableRows,
    ParsedBlock,
    ParsedContract,
    ParsedTable,
)

logger = logging.getLogger(__name__)

IMAGE_REF_RE = re.compile(
    r"!\[image\s*\d+\]\(<contract_images/(imageFile\d+\.png)>\)",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"\b\d{1,3}(?:[.,]\d{1,2})?\s*%")

OCR_BLOCK_ID_BASE = 900_000
OCR_TABLE_ID_BASE = 910_000

TESSERACT_PSMS = (6, 11)
TESSERACT_CONF_THRESHOLD = 40.0
TESSERACT_MIN_TOKENS = 8

_TESSERACT_CANDIDATE_PATHS = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
]


def _configure_tesseract() -> bool:
    import pytesseract

    if getattr(_configure_tesseract, "_done", False):
        return True
    try:
        pytesseract.get_tesseract_version()
        _configure_tesseract._done = True  # type: ignore[attr-defined]
        return True
    except Exception:
        pass
    for candidate in _TESSERACT_CANDIDATE_PATHS:
        if candidate.is_file():
            pytesseract.pytesseract.tesseract_cmd = str(candidate)
            try:
                pytesseract.get_tesseract_version()
                _configure_tesseract._done = True  # type: ignore[attr-defined]
                logger.info("Using Tesseract at %s", candidate)
                return True
            except Exception:
                continue
    return False


class TesseractNotFoundError(RuntimeError):
    """Raised when the Tesseract binary is not available locally."""


def tesseract_available() -> bool:
    return _configure_tesseract()


def build_image_page_map(parsed: ParsedContract) -> dict[str, int]:
    """Map image filename → first page number where it is referenced."""
    mapping: dict[str, int] = {}
    for page in parsed.pages:
        content = f"{page.markdown}\n{page.text}"
        for match in IMAGE_REF_RE.finditer(content):
            image_file = match.group(1)
            if image_file not in mapping:
                mapping[image_file] = page.page_number
    return mapping


def _synonym_in_text(keyword: str, text_lower: str) -> bool:
    kw = keyword.lower().strip()
    if not kw:
        return False
    if len(kw) <= 4 or " " not in kw:
        return bool(re.search(rf"(?<![\w]){re.escape(kw)}(?![\w])", text_lower))
    return kw in text_lower


def _discount_signals_in_text(text: str) -> list[str]:
    text_lower = text.lower()
    found: list[str] = []
    for keywords in config.DISCOUNT_TYPE_SYNONYMS.values():
        for kw in keywords:
            if _synonym_in_text(kw, text_lower) and kw not in found:
                found.append(kw)
    for term in config.AMBIGUOUS_DISCOUNT_TERMS:
        if _synonym_in_text(term, text_lower) and term not in found:
            found.append(term)
    return found


def preprocess_image(image: Image.Image) -> Image.Image:
    """Grayscale, upscale, binarize, optional deskew."""
    gray = image.convert("L")
    w, h = gray.size
    max_dim = max(w, h)
    if max_dim < 400:
        scale = 3
    elif max_dim < 800:
        scale = 2
    else:
        scale = 1
    if scale > 1:
        gray = gray.resize((w * scale, h * scale), Image.Resampling.LANCZOS)

    arr = np.array(gray, dtype=np.uint8)
    threshold = _otsu_threshold(arr)
    binary = (arr > threshold).astype(np.uint8) * 255
    result = Image.fromarray(binary, mode="L")

    try:
        import cv2

        angle = _deskew_angle(binary)
        if abs(angle) > 0.5:
            rotated = cv2.warpAffine(
                binary,
                cv2.getRotationMatrix2D(
                    (binary.shape[1] / 2, binary.shape[0] / 2),
                    angle,
                    1.0,
                ),
                (binary.shape[1], binary.shape[0]),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REPLICATE,
            )
            result = Image.fromarray(rotated, mode="L")
    except ImportError:
        pass

    return result


def _otsu_threshold(arr: np.ndarray) -> int:
    hist, _ = np.histogram(arr.flatten(), bins=256, range=(0, 256))
    total = arr.size
    sum_total = np.dot(np.arange(256), hist)
    sum_b = 0.0
    w_b = 0.0
    max_var = 0.0
    threshold = 128
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b = sum_b / w_b
        m_f = (sum_total - sum_b) / w_f
        var_between = w_b * w_f * (m_b - m_f) ** 2
        if var_between > max_var:
            max_var = var_between
            threshold = t
    return int(threshold)


def _deskew_angle(binary: np.ndarray) -> float:
    import cv2

    coords = np.column_stack(np.where(binary < 128))
    if len(coords) < 10:
        return 0.0
    rect = cv2.minAreaRect(coords.astype(np.float32))
    angle = rect[-1]
    if angle < -45:
        angle = 90 + angle
    return float(angle)


def _parse_tsv_words(tsv_text: str) -> list[dict]:
    lines = tsv_text.strip().splitlines()
    if len(lines) < 2:
        return []
    headers = lines[0].split("\t")
    words: list[dict] = []
    for line in lines[1:]:
        cols = line.split("\t")
        if len(cols) < len(headers):
            continue
        row = dict(zip(headers, cols))
        try:
            conf = int(float(row.get("conf", "-1")))
        except ValueError:
            conf = -1
        text = row.get("text", "").strip()
        if conf <= 0 or not text:
            continue
        words.append({
            "text": text,
            "left": int(row.get("left", 0)),
            "top": int(row.get("top", 0)),
            "width": int(row.get("width", 0)),
            "height": int(row.get("height", 0)),
            "conf": conf,
        })
    return words


def reconstruct_table_rows(words: list[dict]) -> list[list[str]]:
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (w["top"], w["left"]))
    heights = [w["height"] for w in sorted_words if w["height"] > 0]
    median_height = float(np.median(heights)) if heights else 12.0
    y_tolerance = max(4.0, median_height * 0.6)

    rows: list[list[dict]] = []
    current_row: list[dict] = []
    current_y: Optional[float] = None
    for word in sorted_words:
        y_center = word["top"] + word["height"] / 2
        if current_y is None or abs(y_center - current_y) <= y_tolerance:
            current_row.append(word)
            if current_y is None:
                current_y = y_center
            else:
                current_y = (current_y + y_center) / 2
        else:
            if current_row:
                rows.append(current_row)
            current_row = [word]
            current_y = y_center
    if current_row:
        rows.append(current_row)

    widths = [w["width"] for w in sorted_words if w["width"] > 0]
    median_char_width = float(np.median(widths)) if widths else 8.0
    x_gap_threshold = median_char_width * 2.5

    table_rows: list[list[str]] = []
    for row_words in rows:
        row_words.sort(key=lambda w: w["left"])
        cells: list[str] = []
        current_cell: list[str] = []
        prev_right: Optional[int] = None
        for word in row_words:
            left = word["left"]
            if prev_right is not None and (left - prev_right) > x_gap_threshold and current_cell:
                cells.append(" ".join(current_cell))
                current_cell = [word["text"]]
            else:
                current_cell.append(word["text"])
            prev_right = left + word["width"]
        if current_cell:
            cells.append(" ".join(current_cell))
        if cells:
            table_rows.append(cells)
    return table_rows


def _row_has_percentages(row: list[str]) -> bool:
    return any(_PERCENT_RE.search(cell or "") for cell in row)


def stitch_ocr_table_rows(rows: list[list[str]]) -> tuple[list[list[str]], list[list[int]]]:
    """Merge brand-only OCR rows with following percentage rows."""
    if not rows:
        return [], []

    out_rows: list[list[str]] = []
    out_indexes: list[list[int]] = []
    fragment_rows: list[list[str]] = []
    fragment_indexes: list[int] = []

    def flush_fragments() -> None:
        nonlocal fragment_rows, fragment_indexes
        if fragment_rows:
            merged = " ".join(
                " ".join(c.strip() for c in r if c.strip())
                for r in fragment_rows
            ).strip()
            if merged:
                out_rows.append([merged])
                out_indexes.append(fragment_indexes.copy())
        fragment_rows = []
        fragment_indexes = []

    header_markers = ("discount", "bonus", "brand", "invoice", "marketing", "vista", "sun")

    for i, row in enumerate(rows):
        row_text = " ".join(row).strip()
        if not row_text:
            continue
        lower = row_text.lower()
        if lower.startswith("calculated on"):
            flush_fragments()
            out_rows.append(row)
            out_indexes.append([i])
            continue
        if _row_has_percentages(row):
            if fragment_rows:
                brand_text = " ".join(
                    " ".join(c.strip() for c in r if c.strip())
                    for r in fragment_rows
                ).strip()
                non_pct = [c for c in row if c.strip() and not _PERCENT_RE.search(c)]
                pct_cells = [c for c in row if _PERCENT_RE.search(c)]
                merged_brand = " ".join(filter(None, [brand_text, " ".join(non_pct)])).strip()
                if merged_brand and pct_cells:
                    out_rows.append([merged_brand] + pct_cells)
                else:
                    out_rows.append(row)
                out_indexes.append(fragment_indexes + [i])
                fragment_rows = []
                fragment_indexes = []
            else:
                out_rows.append(row)
                out_indexes.append([i])
        elif any(m in lower for m in header_markers) and len(row) >= 2:
            flush_fragments()
            out_rows.append(row)
            out_indexes.append([i])
        else:
            fragment_rows.append(row)
            fragment_indexes.append(i)

    flush_fragments()
    return out_rows, out_indexes


def _score_ocr_run(words: list[dict], raw_text: str) -> float:
    if not words:
        return 0.0
    confidences = [w["conf"] for w in words if w["conf"] > 0]
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    token_count = len(words)
    return mean_conf * math.log1p(token_count)


def _run_tesseract(image: Image.Image, psm: int) -> tuple[str, str, list[dict], float]:
    import pytesseract
    from pytesseract import Output

    config_str = f"--oem 1 --psm {psm}"
    raw_text = pytesseract.image_to_string(image, config=config_str).strip()
    tsv_text = pytesseract.image_to_data(image, config=config_str, output_type=Output.STRING)
    words = _parse_tsv_words(tsv_text)
    confidences = [w["conf"] for w in words if w["conf"] > 0]
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return raw_text, tsv_text, words, mean_conf


def _run_easyocr(image: Image.Image) -> tuple[str, list[dict], float]:
    import easyocr

    reader = easyocr.Reader(["en", "fr"], gpu=False, verbose=False)
    arr = np.array(image.convert("L"))
    results = reader.readtext(arr)
    words: list[dict] = []
    parts: list[str] = []
    confidences: list[float] = []
    for bbox, text, conf in results:
        text = text.strip()
        if not text:
            continue
        xs = [p[0] for p in bbox]
        ys = [p[1] for p in bbox]
        left = int(min(xs))
        top = int(min(ys))
        width = int(max(xs) - min(xs))
        height = int(max(ys) - min(ys))
        conf_pct = float(conf) * 100.0
        words.append({
            "text": text,
            "left": left,
            "top": top,
            "width": width,
            "height": height,
            "conf": int(conf_pct),
        })
        parts.append(text)
        confidences.append(conf_pct)
    raw_text = "\n".join(parts)
    mean_conf = sum(confidences) / len(confidences) if confidences else 0.0
    return raw_text, words, mean_conf


def ocr_image(
    image_path: Path,
    *,
    preprocessed_dir: Path | None = None,
) -> OcrImageResult:
    image_file = image_path.name
    original = Image.open(image_path)
    preprocessed = preprocess_image(original)

    if preprocessed_dir is not None:
        preprocessed_dir.mkdir(parents=True, exist_ok=True)
        preprocessed.save(preprocessed_dir / image_file)

    if not _configure_tesseract():
        raise TesseractNotFoundError(
            "Tesseract OCR binary not found. Install Tesseract and ensure it is on PATH."
        )

    best_text = ""
    best_words: list[dict] = []
    best_conf = 0.0
    best_psm: Optional[int] = None
    best_score = -1.0

    for psm in TESSERACT_PSMS:
        raw_text, _tsv, words, mean_conf = _run_tesseract(preprocessed, psm)
        score = _score_ocr_run(words, raw_text)
        if score > best_score:
            best_score = score
            best_text = raw_text
            best_words = words
            best_conf = mean_conf
            best_psm = psm

    engine = "tesseract"
    token_count = len(best_words)

    if best_conf < TESSERACT_CONF_THRESHOLD or token_count < TESSERACT_MIN_TOKENS:
        try:
            easy_text, easy_words, easy_conf = _run_easyocr(preprocessed)
            easy_score = _score_ocr_run(easy_words, easy_text)
            if easy_score > best_score:
                best_text = easy_text
                best_words = easy_words
                best_conf = easy_conf
                best_psm = None
                engine = "easyocr"
        except ImportError:
            logger.debug("EasyOCR not installed; skipping fallback for %s", image_file)

    table_rows = reconstruct_table_rows(best_words)
    stitched_rows, stitched_indexes = stitch_ocr_table_rows(table_rows)
    ocr_table = None
    if len(stitched_rows) >= 2:
        ocr_table = OcrTableRows(
            rows=stitched_rows,
            confidence=best_conf,
            source_row_indexes=stitched_indexes,
        )

    signals = _discount_signals_in_text(best_text)
    has_pct = bool(_PERCENT_RE.search(best_text))

    return OcrImageResult(
        image_file=image_file,
        page_number=None,
        source_page=None,
        source_image_file=image_file,
        block_type="ocr_image",
        confidence=round(best_conf, 1),
        ocr_engine=engine,
        psm_mode=best_psm,
        raw_text=best_text,
        ocr_table_rows=ocr_table,
        discount_signals=signals,
        has_percentages=has_pct,
    )


def _rows_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    lines = ["| " + " | ".join(cells) + " |" for cells in rows]
    if len(rows) > 0:
        sep = "| " + " | ".join("---" for _ in rows[0]) + " |"
        lines.insert(1, sep)
    return "\n".join(lines)


def merge_ocr_into_contract(
    parsed: ParsedContract,
    ocr_results: list[OcrImageResult],
) -> ParsedContract:
    page_by_num = {p.page_number: p for p in parsed.pages}
    enriched = replace(parsed)

    for idx, result in enumerate(ocr_results):
        page_num = result.page_number or result.source_page
        if page_num is None:
            logger.warning("OCR result for %s has no page number; skipping merge", result.image_file)
            continue
        page = page_by_num.get(page_num)
        if page is None:
            logger.warning("Page %d not found for OCR image %s", page_num, result.image_file)
            continue

        block_id = OCR_BLOCK_ID_BASE + idx
        block = ParsedBlock(
            block_id=block_id,
            page_number=page_num,
            block_type="ocr_image",
            text=result.raw_text,
            source_image_file=result.source_image_file,
            reading_order_index=len(page.blocks),
        )
        page.blocks.append(block)

        if result.ocr_table_rows and len(result.ocr_table_rows.rows) >= 2:
            table_id = OCR_TABLE_ID_BASE + idx
            rows = result.ocr_table_rows.rows
            table = ParsedTable(
                table_id=table_id,
                page_number=page_num,
                rows=rows,
                caption=f"OCR: {result.image_file}",
                raw_markdown=_rows_to_markdown(rows),
                source_image_file=result.source_image_file,
            )
            page.tables.append(table)

        ocr_append = f"\n\n[OCR {result.image_file}]\n{result.raw_text}"
        page.text = (page.text or "") + ocr_append
        page.markdown = (page.markdown or "") + ocr_append

    enriched.pages = sorted(page_by_num.values(), key=lambda p: p.page_number)
    return enriched


def build_ocr_review(
    document_id: str,
    results: list[OcrImageResult],
    *,
    images_discovered: int = 0,
    skipped_unreferenced: list[str] | None = None,
    skipped_out_of_scope: list[tuple[str, int, str]] | None = None,
    ocr_mode: str = "targeted",
    ocr_scopes: list[str] | None = None,
) -> str:
    engine_counts = Counter(r.ocr_engine for r in results)
    pages_ocrd = sorted({r.page_number or r.source_page for r in results if r.page_number or r.source_page})
    skipped_out_of_scope = skipped_out_of_scope or []
    skipped_unreferenced = skipped_unreferenced or []
    scope_summary = ocr_scopes or ["commercial_conditions", "joint_marketing"]

    lines = [
        "# OCR review",
        "",
        f"Document: `{document_id}`",
        f"OCR mode: **{ocr_mode}**",
        f"OCR scopes: {', '.join(scope_summary)}",
        f"Images discovered (referenced): **{images_discovered}**",
        f"Images OCR'd: **{len(results)}**",
        f"Images skipped: **{len(skipped_unreferenced) + len(skipped_out_of_scope)}**",
        f"Pages OCR'd: {', '.join(str(p) for p in pages_ocrd) or '_none_'}",
        "",
        "## Engine summary",
        "",
    ]
    for engine, count in engine_counts.items():
        lines.append(f"- {engine}: {count}")

    if skipped_unreferenced or skipped_out_of_scope:
        lines.extend(["", "## Skipped images", "", "| image | page | reason |", "| --- | --- | --- |"])
        for name in skipped_unreferenced:
            lines.append(f"| {name} | — | unreferenced |")
        for name, page, reason in skipped_out_of_scope:
            lines.append(f"| {name} | {page} | {reason} |")

    lines.extend(["", "## Per-image results", ""])
    for r in results:
        page = r.page_number or r.source_page or "?"
        row_count = len(r.ocr_table_rows.rows) if r.ocr_table_rows else 0
        signals = ", ".join(r.discount_signals[:5]) or "_none_"
        lines.append(
            f"- **{r.image_file}** (page {page}): conf={r.confidence}, "
            f"engine={r.ocr_engine}, rows={row_count}, signals={signals}"
        )
        if r.raw_text:
            preview = r.raw_text[:120].replace("\n", " ")
            lines.append(f"  - preview: `{preview}...`" if len(r.raw_text) > 120 else f"  - text: `{preview}`")

    return "\n".join(lines) + "\n"


def run_ocr_stage(
    in_dir: Path,
    output_dir: Path,
    *,
    contract_id: str | None = None,
    ocr_all_images: bool = False,
) -> tuple[Path, ParsedContract]:
    parsed_path = in_dir / "parsed_contract.json"
    if not parsed_path.is_file():
        raise FileNotFoundError(f"parsed_contract.json not found in {in_dir}")

    parsed = ParsedContract.from_dict(json.loads(parsed_path.read_text(encoding="utf-8")))
    if contract_id is None:
        contract_id = parsed.document_id
        if contract_id in ("contract", "unknown") and in_dir.name not in ("", "."):
            contract_id = in_dir.name

    images_dir = in_dir / "parse_raw" / "contract_images"
    if not images_dir.is_dir():
        raise FileNotFoundError(f"contract_images not found: {images_dir}")

    page_map = build_image_page_map(parsed)
    out_dir = output_dir / contract_id
    ocr_dir = out_dir / "ocr"
    preprocessed_dir = ocr_dir / "preprocessed"
    ocr_dir.mkdir(parents=True, exist_ok=True)

    results: list[OcrImageResult] = []
    skipped_unreferenced: list[str] = []
    skipped_out_of_scope: list[tuple[str, int, str]] = []
    images_discovered = len(page_map)
    ocr_mode = "all" if ocr_all_images else "targeted"
    ocr_scopes = ["all"] if ocr_all_images else ["commercial_conditions", "joint_marketing"]

    for png in sorted(images_dir.glob("*.png")):
        if png.name not in page_map:
            skipped_unreferenced.append(png.name)
            continue
        page_num = page_map[png.name]
        if not ocr_all_images:
            if not should_ocr_page(page_num):
                skipped_out_of_scope.append((png.name, page_num, "out_of_scope"))
                continue
        result = ocr_image(png, preprocessed_dir=preprocessed_dir)
        result = replace(
            result,
            page_number=page_num,
            source_page=page_num,
        )
        results.append(result)
        logger.info(
            "OCR %s (page %d): conf=%.1f engine=%s tokens=%d",
            png.name,
            page_num,
            result.confidence,
            result.ocr_engine,
            len(result.raw_text.split()),
        )

    if skipped_unreferenced:
        logger.info("Skipped %d unreferenced images", len(skipped_unreferenced))
    if skipped_out_of_scope:
        logger.info("Skipped %d out-of-scope images", len(skipped_out_of_scope))

    pages_by_scope: dict[str, list[int]] = {}
    for r in results:
        page = r.page_number or r.source_page
        if page is None:
            continue
        scope = ocr_scope_for_page(page) or "all"
        pages_by_scope.setdefault(scope, []).append(page)

    engine_summary = dict(Counter(r.ocr_engine for r in results))
    blocks_payload = {
        "document_id": contract_id,
        "ocr_mode": ocr_mode,
        "ocr_scopes": ocr_scopes,
        "pages_by_scope": {k: sorted(set(v)) for k, v in pages_by_scope.items()},
        "images_discovered": images_discovered,
        "images_processed": len(results),
        "images_skipped": len(skipped_unreferenced) + len(skipped_out_of_scope),
        "engine_summary": engine_summary,
        "blocks": [r.to_dict() for r in results],
    }
    (ocr_dir / "ocr_blocks.json").write_text(
        json.dumps(blocks_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    text_by_image = {
        r.image_file: {
            "text": r.raw_text,
            "confidence": r.confidence,
            "page_number": r.page_number,
            "ocr_engine": r.ocr_engine,
        }
        for r in results
    }
    (ocr_dir / "ocr_text_by_image.json").write_text(
        json.dumps(text_by_image, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    (ocr_dir / "ocr_review.md").write_text(
        build_ocr_review(
            contract_id,
            results,
            images_discovered=images_discovered,
            skipped_unreferenced=skipped_unreferenced,
            skipped_out_of_scope=skipped_out_of_scope,
            ocr_mode=ocr_mode,
            ocr_scopes=ocr_scopes,
        ),
        encoding="utf-8",
    )

    enriched = merge_ocr_into_contract(parsed, results)
    enriched_path = out_dir / "parsed_contract.enriched.json"
    enriched_path.write_text(
        json.dumps(enriched.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("OCR complete → %s (%d images)", ocr_dir, len(results))
    return enriched_path, enriched
