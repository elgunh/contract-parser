"""
Presidio-based anonymization for JSON contract artifacts.

Uses presidio-analyzer for detection and presidio-anonymizer for replacement.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig, RecognizerResult as AnonymizerResult
from presidio_anonymizer.operators import Operator, OperatorType

from . import config
from .gazetteer_builder import BuiltGazetteer, build_gazetteer
from .map_store import new_session_id, save_map
from .review_report import build_review_report
from .schemas import DetectionRecord, SessionContext

logger = logging.getLogger(__name__)

_PLACEHOLDER_STATE: dict = {
    "token_map": {},
    "norm_to_token": {},
    "counters": {},
}


def _reset_placeholder_state() -> None:
    _PLACEHOLDER_STATE["token_map"] = {}
    _PLACEHOLDER_STATE["norm_to_token"] = {}
    _PLACEHOLDER_STATE["counters"] = {}


class _PlaceholderOperator(Operator):
    """Replace PII spans with reversible tokens via presidio-anonymizer."""

    def operate(self, text: str | None = None, params: Dict | None = None) -> str:
        params = params or {}
        entity_type = params.get("entity_type", "ENTITY")
        prefix = config.ENTITY_PLACEHOLDER_PREFIX.get(entity_type, entity_type)
        original = text or ""
        norm_key = (prefix, original.lower())
        norm_to_token = _PLACEHOLDER_STATE["norm_to_token"]
        if norm_key in norm_to_token:
            return norm_to_token[norm_key]
        counters = _PLACEHOLDER_STATE["counters"]
        counters[prefix] = counters.get(prefix, 0) + 1
        token = f"<{prefix}_{counters[prefix]:03d}>"
        _PLACEHOLDER_STATE["token_map"][token] = original
        norm_to_token[norm_key] = token
        return token

    def validate(self, params: Dict | None = None) -> None:
        return

    def operator_name(self) -> str:
        return "placeholder"

    def operator_type(self) -> OperatorType:
        return OperatorType.Anonymize


_ANONYMIZER = AnonymizerEngine()
_ANONYMIZER.add_anonymizer(_PlaceholderOperator)


def _create_analyzer() -> AnalyzerEngine:
    import spacy

    for model_name in ("en_core_web_sm", "en_core_web_lg"):
        try:
            spacy.load(model_name, disable=["lemmatizer"])
        except OSError:
            continue
        provider = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": model_name}],
        })
        nlp_engine = provider.create_engine()
        return AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])
    raise RuntimeError("No spaCy model available. Run: python -m spacy download en_core_web_sm")


def _gazetteer_recognizers(gazetteer: dict[str, str]) -> list[PatternRecognizer]:
    by_label: dict[str, list[Pattern]] = {}
    for term, label in sorted(gazetteer.items(), key=lambda x: len(x[0]), reverse=True):
        by_label.setdefault(label, []).append(Pattern(
            name=f"GAZ_{label}",
            regex=rf"(?<![\w]){re.escape(term)}(?![\w])",
            score=0.95,
        ))
    recognizers = []
    for label, patterns in by_label.items():
        recognizers.append(PatternRecognizer(
            supported_entity=label,
            patterns=patterns,
            name=f"GazetteerRecognizer_{label}",
        ))
    return recognizers


def _regex_recognizers() -> list[PatternRecognizer]:
    recognizers = []
    for entity, pattern, score in config.PRESIDIO_PATTERNS:
        recognizers.append(PatternRecognizer(
            supported_entity=entity,
            patterns=[Pattern(name=entity, regex=pattern, score=score)],
            name=f"{entity}Recognizer",
        ))
    return recognizers


def _register_recognizers(analyzer: AnalyzerEngine, gazetteer: dict[str, str]) -> None:
    for rec in _gazetteer_recognizers(gazetteer):
        analyzer.registry.add_recognizer(rec)
    for rec in _regex_recognizers():
        analyzer.registry.add_recognizer(rec)


def _collect_ner_spans(analyzer: AnalyzerEngine, text: str) -> list[tuple[str, str, int, int]]:
    results = analyzer.analyze(text=text, language="en", entities=["PERSON", "ORG"])
    spans: list[tuple[str, str, int, int]] = []
    for r in results:
        snippet = text[r.start:r.end]
        label = "PERSON" if r.entity_type == "PERSON" else "ORGANIZATION"
        spans.append((snippet, label, r.start, r.end))
    return spans


def _source_from_result(r: RecognizerResult) -> str:
    rec_name = (r.recognition_metadata or {}).get("recognizer_name", "")
    if rec_name.startswith("GazetteerRecognizer"):
        return "gazetteer"
    if rec_name and rec_name.endswith("Recognizer") and rec_name not in ("SpacyRecognizer",):
        return "regex"
    return "ner"


def _to_anonymizer_results(results: list[RecognizerResult]) -> list[AnonymizerResult]:
    return [
        AnonymizerResult(
            entity_type=r.entity_type,
            start=r.start,
            end=r.end,
            score=r.score,
        )
        for r in results
    ]


def _build_operators(entity_types: set[str]) -> dict[str, OperatorConfig]:
    placeholder = OperatorConfig("placeholder", {})
    operators = {entity: placeholder for entity in entity_types}
    operators["DEFAULT"] = placeholder
    return operators


def _collect_string_leaves(data: Any, path: str = "") -> list[tuple[str, str]]:
    """Return (json_path, string_value) for every string leaf."""
    leaves: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for key, value in data.items():
            child_path = f"{path}.{key}" if path else key
            leaves.extend(_collect_string_leaves(value, child_path))
    elif isinstance(data, list):
        for i, value in enumerate(data):
            child_path = f"{path}[{i}]"
            leaves.extend(_collect_string_leaves(value, child_path))
    elif isinstance(data, str):
        leaves.append((path, data))
    return leaves


def _apply_anonymization(
    text: str,
    results: list[RecognizerResult],
    *,
    reset: bool = True,
) -> tuple[str, dict[str, str], list[DetectionRecord]]:
    """Detect with presidio-analyzer; replace with presidio-anonymizer."""
    if reset:
        _reset_placeholder_state()

    detections: list[DetectionRecord] = []
    for r in results:
        detections.append(DetectionRecord(
            text=text[r.start:r.end],
            entity_type=r.entity_type,
            source=_source_from_result(r),
            start=r.start,
            end=r.end,
        ))

    entity_types = {r.entity_type for r in results} or {"DEFAULT"}
    anonymized = _ANONYMIZER.anonymize(
        text=text,
        analyzer_results=_to_anonymizer_results(results),
        operators=_build_operators(entity_types),
    )

    return anonymized.text, dict(_PLACEHOLDER_STATE["token_map"]), detections


def _anonymize_json_tree(
    data: Any,
    analyzer: AnalyzerEngine,
    all_detections: list[DetectionRecord],
) -> Any:
    if isinstance(data, dict):
        return {k: _anonymize_json_tree(v, analyzer, all_detections) for k, v in data.items()}
    if isinstance(data, list):
        return [_anonymize_json_tree(item, analyzer, all_detections) for item in data]
    if isinstance(data, str):
        if not data.strip():
            return data
        results = analyzer.analyze(text=data, language="en")
        anonymized, _token_map, detections = _apply_anonymization(data, results, reset=False)
        all_detections.extend(detections)
        return anonymized
    return data


def _build_corpus(data_list: list[dict]) -> str:
    parts: list[str] = []
    for data in data_list:
        for _path, text in _collect_string_leaves(data):
            if text.strip():
                parts.append(text)
    return "\n\n".join(parts)


def _deep_copy_json(data: Any) -> Any:
    return json.loads(json.dumps(data))


@dataclass
class AnonymizeOutput:
    session_id: str
    review_report_id: str
    token_map: dict[str, str]
    parsed_contract_anonymized: dict
    populated_cells_anonymized: dict
    detections: list[DetectionRecord] = field(default_factory=list)
    review_markdown: str = ""
    built_gazetteer: BuiltGazetteer | None = None


def anonymize_json_artifacts(
    parsed_contract: dict,
    populated_cells: dict,
    ctx: SessionContext,
    user_id: str,
    *,
    maps_dir: Path | None = None,
    reports_dir: Path | None = None,
    out_dir: Path | None = None,
) -> AnonymizeOutput:
    session_id = new_session_id()
    corpus = _build_corpus([parsed_contract, populated_cells])

    harvest_analyzer = _create_analyzer()
    ner_spans = _collect_ner_spans(harvest_analyzer, corpus)
    built = build_gazetteer(ctx, ner_spans)

    analyzer = _create_analyzer()
    _register_recognizers(analyzer, built.terms)

    _reset_placeholder_state()
    all_detections: list[DetectionRecord] = []
    parsed_copy = _deep_copy_json(parsed_contract)
    cells_copy = _deep_copy_json(populated_cells)
    parsed_anonymized = _anonymize_json_tree(parsed_copy, analyzer, all_detections)
    cells_anonymized = _anonymize_json_tree(cells_copy, analyzer, all_detections)

    token_map = dict(_PLACEHOLDER_STATE["token_map"])
    save_map(user_id, session_id, token_map, maps_dir)

    all_tagged_spans = [(d.start, d.end) for d in all_detections]

    review_id, review_md = build_review_report(
        session_id=session_id,
        detections=all_detections,
        borderline=built.borderline,
        full_text=corpus,
        tagged_spans=all_tagged_spans,
        reports_dir=reports_dir,
    )

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "parsed_contract.anonymized.json").write_text(
            json.dumps(parsed_anonymized, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (out_dir / "populated_cells.anonymized.json").write_text(
            json.dumps(cells_anonymized, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (out_dir / "ANONYMIZE_REVIEW.md").write_text(review_md, encoding="utf-8")

    return AnonymizeOutput(
        session_id=session_id,
        review_report_id=review_id,
        token_map=token_map,
        parsed_contract_anonymized=parsed_anonymized,
        populated_cells_anonymized=cells_anonymized,
        detections=all_detections,
        review_markdown=review_md,
        built_gazetteer=built,
    )
