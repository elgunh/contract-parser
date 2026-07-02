"""
Markdown review report for anonymization quality checks.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .schemas import DetectionRecord

_DEFAULT_REPORTS_DIR = Path("output") / "reports"


def build_review_report(
    *,
    session_id: str,
    detections: list[DetectionRecord],
    borderline: list[tuple[str, str, int]],
    full_text: str,
    tagged_spans: list[tuple[int, int]],
    reports_dir: Path | None = None,
) -> tuple[str, str]:
    report_id = uuid.uuid4().hex[:12]
    base = reports_dir or _DEFAULT_REPORTS_DIR
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"review_{report_id}.md"

    ner_only = [d for d in detections if d.source == "ner"]
    possible_misses = _find_possible_misses(full_text, tagged_spans)

    lines = [
        "# Anonymization review report",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        f"Session: `{session_id}`",
        f"Report ID: `{report_id}`",
        "",
        "## NER-only detections (verify these)",
        "",
    ]
    if ner_only:
        for d in ner_only:
            lines.append(f"- `{d.entity_type}`: {d.text} (pos {d.start}-{d.end})")
    else:
        lines.append("_None — all detections matched gazetteer or regex._")

    lines.extend(["", "## Borderline tail (occurrence < promote threshold)", ""])
    if borderline:
        for text, label, count in borderline:
            lines.append(f"- `{label}` ({count}x): {text}")
    else:
        lines.append("_None._")

    lines.extend(["", "## POSSIBLE MISSES (capitalized phrases not tagged)", ""])
    if possible_misses:
        for phrase in possible_misses[:50]:
            lines.append(f"- {phrase}")
    else:
        lines.append("_None detected._")

    lines.extend([
        "",
        "## Action",
        "",
        "Review NER-only and borderline items visually. No manual config editing required.",
    ])

    content = "\n".join(lines) + "\n"
    path.write_text(content, encoding="utf-8")
    return report_id, content


def _find_possible_misses(text: str, tagged_spans: list[tuple[int, int]]) -> list[str]:
    misses: list[str] = []
    pattern = re.compile(config.POSSIBLE_MISS_PATTERN)
    for m in pattern.finditer(text):
        start, end = m.start(), m.end()
        if any(not (end <= ts or start >= te) for ts, te in tagged_spans):
            continue
        phrase = m.group(0)
        if len(phrase) > 8:
            misses.append(phrase)
    return sorted(set(misses))
