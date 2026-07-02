"""
PDF parsing via OpenDataLoader (primary) with pdfplumber fallback.

SAFETY: parsing is 100% local. No network calls.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from . import config
from .schemas import ParsedBlock, ParsedContract, ParsedPage, ParsedTable

logger = logging.getLogger(__name__)

ODL_TYPE_MAP = {
    "heading": "title",
    "paragraph": "paragraph",
    "text block": "paragraph",
    "line": "paragraph",
    "list": "list",
    "list item": "list",
    "table": "table",
    "header": "header",
    "footer": "footer",
    "caption": "title",
}


def _java_exe_name() -> str:
    return "java.exe" if sys.platform == "win32" else "java"


def _java_home_from_exe(java_exe: Path) -> Path:
    return java_exe.resolve().parent.parent


def _windows_java_search_roots() -> list[Path]:
    roots: list[Path] = []
    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        pf = os.environ.get(env_name)
        if pf:
            roots.extend([
                Path(pf) / "Microsoft",
                Path(pf) / "Java",
                Path(pf) / "Eclipse Adoptium",
                Path(pf) / "Amazon Corretto",
            ])
    return roots


def _resolve_java_home() -> Optional[Path]:
    """Find a Java 11+ install for OpenDataLoader."""
    candidates: list[Path] = []
    if config.JAVA_HOME:
        candidates.append(Path(config.JAVA_HOME))
    for env_name in ("JAVA_HOME", "JDK_HOME"):
        env_home = os.environ.get(env_name)
        if env_home:
            candidates.append(Path(env_home))

    java_cmd = shutil.which("java")
    if java_cmd:
        candidates.append(_java_home_from_exe(Path(java_cmd)))

    if sys.platform == "win32":
        for root in _windows_java_search_roots():
            if not root.is_dir():
                continue
            for jdk_dir in sorted(root.glob("jdk*"), reverse=True):
                candidates.append(jdk_dir)

    seen: set[str] = set()
    for home in candidates:
        key = str(home)
        if key in seen:
            continue
        seen.add(key)
        exe = home / "bin" / _java_exe_name()
        if exe.is_file():
            return home
    return None


def _assign_java_env(java_home: Path) -> bool:
    """Assign JAVA_HOME and prepend bin to PATH for this process."""
    bin_dir = java_home / "bin"
    java_exe = bin_dir / _java_exe_name()
    if not java_exe.is_file():
        return False

    os.environ["JAVA_HOME"] = str(java_home)
    path = os.environ.get("PATH", "")
    bin_str = str(bin_dir)
    if bin_str.lower() not in path.lower():
        os.environ["PATH"] = bin_str + os.pathsep + path
    return shutil.which("java") is not None


def _java_available() -> bool:
    if shutil.which("java"):
        return True
    java_home = _resolve_java_home()
    if java_home is None:
        return False
    return _assign_java_env(java_home)


def _find_output(directory: Path, pattern: str) -> Optional[Path]:
    matches = sorted(directory.rglob(pattern), key=lambda p: len(str(p)))
    return matches[0] if matches else None


def _normalize_key(key: str) -> str:
    return key.replace(" ", "_").replace("-", "_")


def _get_field(node: dict, *keys: str, default=None) -> Any:
    for k in keys:
        if k in node:
            return node[k]
        nk = k.replace("_", " ")
        if nk in node:
            return node[nk]
    return default


def _extract_text_from_node(node: dict) -> str:
    content = _get_field(node, "content", "text")
    if isinstance(content, str) and content.strip():
        return content.strip()
    parts: list[str] = []
    for kid in _get_field(node, "kids", default=[]) or []:
        if isinstance(kid, dict):
            t = _extract_text_from_node(kid)
            if t:
                parts.append(t)
    return " ".join(parts).strip()


def _map_block_type(odl_type: str) -> str:
    return ODL_TYPE_MAP.get(odl_type.lower(), "unknown")


def _flatten_table_rows(table_node: dict) -> list[list[str]]:
    rows_out: list[list[str]] = []
    for row_node in _get_field(table_node, "rows", default=[]) or []:
        if not isinstance(row_node, dict):
            continue
        row_cells: list[str] = []
        for cell in _get_field(row_node, "cells", default=[]) or []:
            if isinstance(cell, dict):
                row_cells.append(_extract_text_from_node(cell))
            else:
                row_cells.append(str(cell))
        if any(c.strip() for c in row_cells):
            rows_out.append(row_cells)
    return rows_out


def _table_to_markdown(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    lines = []
    for i, row in enumerate(rows):
        lines.append("| " + " | ".join(row) + " |")
        if i == 0:
            lines.append("| " + " | ".join(["---"] * len(row)) + " |")
    return "\n".join(lines)


def _walk_odl_tree(
    nodes: list,
    page_blocks: dict[int, list[ParsedBlock]],
    page_tables: dict[int, list[ParsedTable]],
    warnings: list[str],
    order_counter: list[int],
) -> None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        odl_type = str(_get_field(node, "type", default="unknown")).lower()
        page_num = int(_get_field(node, "page_number", default=1) or 1)
        block_id = _get_field(node, "id", default=order_counter[0])
        bbox = _get_field(node, "bounding_box", "bbox")
        text = _extract_text_from_node(node)

        if odl_type == "table":
            rows = _flatten_table_rows(node)
            table = ParsedTable(
                table_id=int(block_id),
                page_number=page_num,
                rows=rows,
                raw_markdown=_table_to_markdown(rows),
                bbox=bbox if isinstance(bbox, list) else None,
                previous_table_id=_get_field(node, "previous_table_id"),
                next_table_id=_get_field(node, "next_table_id"),
            )
            page_tables.setdefault(page_num, []).append(table)
            page_blocks.setdefault(page_num, []).append(
                ParsedBlock(
                    block_id=int(block_id),
                    page_number=page_num,
                    block_type="table",
                    text=table.raw_markdown or "",
                    bbox=bbox if isinstance(bbox, list) else None,
                    reading_order_index=order_counter[0],
                )
            )
            order_counter[0] += 1
            continue

        if text or odl_type in ("heading", "header", "footer", "caption"):
            page_blocks.setdefault(page_num, []).append(
                ParsedBlock(
                    block_id=int(block_id),
                    page_number=page_num,
                    block_type=_map_block_type(odl_type),
                    text=text,
                    bbox=bbox if isinstance(bbox, list) else None,
                    reading_order_index=order_counter[0],
                )
            )
            order_counter[0] += 1

        kids = _get_field(node, "kids", default=[])
        if kids and odl_type != "table":
            _walk_odl_tree(kids, page_blocks, page_tables, warnings, order_counter)


def _split_markdown_pages(md_text: str) -> dict[int, str]:
    pages: dict[int, str] = {}
    parts = re.split(r"---\s*PAGE\s+(\d+)\s*---", md_text)
    if len(parts) == 1:
        pages[1] = md_text
        return pages
    if parts[0].strip():
        pages[1] = parts[0].strip()
    for i in range(1, len(parts), 2):
        if i + 1 < len(parts):
            pages[int(parts[i])] = parts[i + 1].strip()
    return pages


def _build_pages(
    page_count: int,
    page_blocks: dict[int, list[ParsedBlock]],
    page_tables: dict[int, list[ParsedTable]],
    page_markdown: dict[int, str],
) -> list[ParsedPage]:
    pages: list[ParsedPage] = []
    for pn in range(1, page_count + 1):
        blocks = sorted(
            page_blocks.get(pn, []), key=lambda b: b.reading_order_index
        )
        tables = page_tables.get(pn, [])
        text_parts = [b.text for b in blocks if b.text]
        md = page_markdown.get(pn, "\n\n".join(text_parts))
        pages.append(ParsedPage(
            page_number=pn,
            text="\n".join(text_parts),
            markdown=md,
            blocks=blocks,
            tables=tables,
        ))
    return pages


def _parse_odl_json(json_path: Path, warnings: list[str]) -> tuple[int, list[ParsedPage]]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    page_count = int(_get_field(data, "number_of_pages", default=0) or 0)
    if page_count == 0:
        page_count = max(
            int(_get_field(n, "page_number", default=1) or 1)
            for n in (_get_field(data, "kids", default=[]) or [])
            if isinstance(n, dict)
        ) if _get_field(data, "kids") else 1

    page_blocks: dict[int, list[ParsedBlock]] = {}
    page_tables: dict[int, list[ParsedTable]] = {}
    kids = _get_field(data, "kids", default=[]) or []
    _walk_odl_tree(kids, page_blocks, page_tables, warnings, [0])

    if not page_count:
        page_count = max(list(page_blocks.keys()) + list(page_tables.keys()) or [1])

    md_path_guess = json_path.with_suffix(".md")
    page_markdown: dict[int, str] = {}
    if md_path_guess.exists():
        page_markdown = _split_markdown_pages(
            md_path_guess.read_text(encoding="utf-8")
        )

    return page_count, _build_pages(page_count, page_blocks, page_tables, page_markdown)


def _parse_with_opendataloader(pdf_path: Path, parse_dir: Path) -> tuple[Optional[Path], Optional[Path], list[str]]:
    warnings: list[str] = []
    if not _java_available():
        warnings.append("Java not found on PATH; OpenDataLoader unavailable")
        return None, None, warnings
    try:
        import opendataloader_pdf
    except ImportError:
        warnings.append("opendataloader-pdf not installed")
        return None, None, warnings

    parse_dir.mkdir(parents=True, exist_ok=True)
    try:
        opendataloader_pdf.convert(
            input_path=[str(pdf_path)],
            output_dir=str(parse_dir),
            format="json,markdown",
            quiet=True,
            include_header_footer=True,
            keep_line_breaks=True,
            table_method="cluster",
            reading_order="xycut",
            markdown_page_separator="\n\n--- PAGE %page-number% ---\n\n",
            content_safety_off=["all"],
            sanitize=False,
            threads="4",
        )
    except Exception as exc:
        warnings.append(f"OpenDataLoader convert failed: {exc}")
        return None, None, warnings

    json_path = _find_output(parse_dir, "*.json")
    md_path = _find_output(parse_dir, "*.md")
    if not json_path:
        warnings.append("OpenDataLoader produced no JSON output")
    return json_path, md_path, warnings


def _parse_with_pdfplumber(pdf_path: Path, warnings: list[str]) -> list[ParsedPage]:
    try:
        import pdfplumber
    except ImportError:
        warnings.append("pdfplumber not installed; cannot fallback parse")
        return []

    pages: list[ParsedPage] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            blocks: list[ParsedBlock] = []
            tables: list[ParsedTable] = []
            if text.strip():
                blocks.append(ParsedBlock(
                    block_id=i * 1000,
                    page_number=i,
                    block_type="paragraph",
                    text=text,
                    reading_order_index=0,
                ))
            try:
                for ti, table in enumerate(page.extract_tables() or []):
                    rows = [[(c or "").strip() for c in row] for row in table]
                    if rows:
                        pt = ParsedTable(
                            table_id=i * 1000 + ti + 1,
                            page_number=i,
                            rows=rows,
                            raw_markdown=_table_to_markdown(rows),
                        )
                        tables.append(pt)
            except Exception as exc:
                warnings.append(f"pdfplumber table extraction page {i}: {exc}")
            pages.append(ParsedPage(
                page_number=i,
                text=text,
                markdown=text,
                blocks=blocks,
                tables=tables,
            ))
    return pages


def parse_contract_from_fixture(fixture_path: Path, document_id: str) -> ParsedContract:
    """Build ParsedContract from synthetic markdown fixture (tests)."""
    md = fixture_path.read_text(encoding="utf-8")
    page_sections = re.split(r"^--- PAGE (\d+) ---\s*$", md, flags=re.MULTILINE)
    pages: list[ParsedPage] = []
    if len(page_sections) == 1:
        pages.append(_fixture_page_from_md(1, md))
    else:
        if page_sections[0].strip():
            pages.append(_fixture_page_from_md(1, page_sections[0].strip()))
        for i in range(1, len(page_sections), 2):
            pn = int(page_sections[i])
            content = page_sections[i + 1].strip()
            pages.append(_fixture_page_from_md(pn, content))
    return ParsedContract(
        document_id=document_id,
        source_file_name=fixture_path.name,
        page_count=len(pages),
        pages=pages,
        parse_warnings=["parsed from fixture"],
    )


def _fixture_page_from_md(page_number: int, content: str) -> ParsedPage:
    blocks: list[ParsedBlock] = []
    tables: list[ParsedTable] = []
    lines = content.split("\n")
    block_idx = page_number * 100
    current_para: list[str] = []
    table_lines: list[str] = []

    def flush_para():
        nonlocal block_idx
        if current_para:
            text = "\n".join(current_para).strip()
            if text:
                bt: str = "title" if text.startswith("#") else "paragraph"
                blocks.append(ParsedBlock(
                    block_id=block_idx,
                    page_number=page_number,
                    block_type=bt,
                    text=text.lstrip("#").strip(),
                    reading_order_index=block_idx,
                ))
                block_idx += 1
            current_para.clear()

    for line in lines:
        if line.strip().startswith("|") and "|" in line:
            flush_para()
            table_lines.append(line)
        else:
            if table_lines:
                rows = []
                for tl in table_lines:
                    cells = [c.strip() for c in tl.strip("|").split("|")]
                    if cells and not all(c.replace("-", "").strip() == "" for c in cells):
                        rows.append(cells)
                if rows:
                    tid = block_idx
                    tables.append(ParsedTable(
                        table_id=tid,
                        page_number=page_number,
                        rows=rows,
                        raw_markdown="\n".join(table_lines),
                    ))
                    blocks.append(ParsedBlock(
                        block_id=tid,
                        page_number=page_number,
                        block_type="table",
                        text="\n".join(table_lines),
                        reading_order_index=tid,
                    ))
                    block_idx += 1
                table_lines = []
            current_para.append(line)
    flush_para()
    if table_lines:
        rows = []
        for tl in table_lines:
            cells = [c.strip() for c in tl.strip("|").split("|")]
            if cells and not all(c.replace("-", "").strip() == "" for c in cells):
                rows.append(cells)
        if rows:
            tid = block_idx
            tables.append(ParsedTable(
                table_id=tid,
                page_number=page_number,
                rows=rows,
                raw_markdown="\n".join(table_lines),
            ))
            blocks.append(ParsedBlock(
                block_id=tid,
                page_number=page_number,
                block_type="table",
                text="\n".join(table_lines),
                reading_order_index=tid,
            ))

    return ParsedPage(
        page_number=page_number,
        text=content,
        markdown=content,
        blocks=blocks,
        tables=tables,
    )


def parse_contract_with_opendataloader(pdf_path: str, work_dir: Path) -> ParsedContract:
    """Parse a contract PDF into structured pages, blocks, and tables."""
    pdf = Path(pdf_path)
    document_id = pdf.stem
    parse_dir = work_dir / "parse_raw"
    warnings: list[str] = []

    json_path, md_path, odl_warnings = _parse_with_opendataloader(pdf, parse_dir)
    warnings.extend(odl_warnings)

    pages: list[ParsedPage] = []
    if json_path:
        try:
            page_count, pages = _parse_odl_json(json_path, warnings)
        except Exception as exc:
            warnings.append(f"Failed to parse ODL JSON: {exc}")
            pages = []

    if not pages:
        warnings.append("Falling back to pdfplumber parser")
        pages = _parse_with_pdfplumber(pdf, warnings)
        if pages and md_path and Path(md_path).exists():
            page_md = _split_markdown_pages(Path(md_path).read_text(encoding="utf-8"))
            for p in pages:
                if p.page_number in page_md:
                    p.markdown = page_md[p.page_number]

    if not pages:
        raise RuntimeError(
            f"Could not parse {pdf.name}. Install Java 11+ and opendataloader-pdf, "
            "or pdfplumber as fallback. Warnings: " + "; ".join(warnings)
        )

    return ParsedContract(
        document_id=document_id,
        source_file_name=pdf.name,
        page_count=len(pages),
        pages=pages,
        raw_markdown_path=str(md_path) if md_path else None,
        raw_json_path=str(json_path) if json_path else None,
        parse_warnings=warnings,
    )
