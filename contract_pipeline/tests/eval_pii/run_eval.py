"""
PII recall evaluation on synthetic labeled contracts.
Fails if recall on PERSON, ORG, or CUSTOMER falls below 0.99.
"""

from __future__ import annotations

import json
from pathlib import Path

from contract_pipeline.gazetteer_builder import build_gazetteer
from contract_pipeline.presidio_service import _apply_anonymization, _collect_ner_spans, _create_analyzer, _register_recognizers
from contract_pipeline.schemas import SessionContext

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RECALL_THRESHOLD = 0.99
TARGET_LABELS = frozenset({"PERSON", "ORG", "CUSTOMER"})


def _load_expected() -> list[dict]:
    lines = (FIXTURES / "expected_entities.jsonl").read_text(encoding="utf-8").strip().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _span_detected(text: str, expected: str, results) -> bool:
    start = text.find(expected)
    if start == -1:
        return False
    end = start + len(expected)
    for r in results:
        if r.start <= start and r.end >= end:
            return True
        if r.start >= start and r.end <= end:
            return True
    tokenized, token_map, detections = _apply_anonymization(text, results)
    for d in detections:
        if expected.lower() in d.text.lower():
            return True
    return expected in token_map.values()


def compute_recall() -> dict[str, float]:
    text = (FIXTURES / "sample_contract.txt").read_text(encoding="utf-8")
    ctx = SessionContext(
        customer_name="Fake Retail Nordics AB",
        customer_code="CUST-FAKE-001",
        el_entity="Fake EL Entity Nordics AB",
        territory="Sweden and Norway",
    )
    harvest = _create_analyzer()
    ner_spans = _collect_ner_spans(harvest, text)
    built = build_gazetteer(ctx, ner_spans)

    analyzer = _create_analyzer()
    _register_recognizers(analyzer, built.terms)
    results = analyzer.analyze(text=text, language="en")

    expected = _load_expected()
    by_label: dict[str, list[bool]] = {lbl: [] for lbl in TARGET_LABELS}

    for item in expected:
        label = item["label"]
        if label not in TARGET_LABELS:
            continue
        hit = _span_detected(text, item["text"], results)
        by_label[label].append(hit)

    recall: dict[str, float] = {}
    for label, hits in by_label.items():
        recall[label] = sum(hits) / len(hits) if hits else 1.0
    return recall


if __name__ == "__main__":
    scores = compute_recall()
    for label, score in sorted(scores.items()):
        print(f"{label}: {score:.3f}")
        if score < RECALL_THRESHOLD:
            raise SystemExit(1)
