"""
Build runtime gazetteer from session context, reference files, and NER harvest.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import config
from .reference_loaders import load_el_entities, reference_gazetteer_terms
from .schemas import SessionContext

_GAZETTEER_ENTRY = tuple[str, str]  # term, label


@dataclass
class BuiltGazetteer:
    terms: dict[str, str] = field(default_factory=dict)
    harvest_counts: Counter[str] = field(default_factory=Counter)
    borderline: list[tuple[str, str, int]] = field(default_factory=list)


def _add_term(gazetteer: dict[str, str], term: str, label: str) -> None:
    t = term.strip()
    if t and t not in gazetteer:
        gazetteer[t] = label


def build_from_session(ctx: SessionContext, gazetteer: dict[str, str]) -> None:
    _add_term(gazetteer, ctx.customer_name, "CUSTOMER")
    _add_term(gazetteer, ctx.customer_code, "CUSTOMER_CODE")
    _add_term(gazetteer, ctx.el_entity, "EL_ENTITY")
    _add_term(gazetteer, ctx.territory, "LOCATION")
    for part in re.split(r"[,;/]", ctx.customer_name):
        _add_term(gazetteer, part.strip(), "CUSTOMER")
    for rec in load_el_entities():
        _add_term(gazetteer, rec.legal_name, "EL_ENTITY")
        for alias in rec.aliases:
            _add_term(gazetteer, alias, "EL_ENTITY")


def build_from_references(gazetteer: dict[str, str]) -> None:
    for term, label in reference_gazetteer_terms().items():
        if label == "EL_ENTITY":
            _add_term(gazetteer, term, label)


def harvest_from_ner_spans(
    spans: list[tuple[str, str, int, int]],
    gazetteer: dict[str, str],
    min_count: int = config.GAZETTEER_PROMOTE_MIN_COUNT,
) -> BuiltGazetteer:
    """Promote ORG/PERSON spans occurring >= min_count into gazetteer."""
    counts: Counter[str] = Counter()
    label_by_text: dict[str, str] = {}
    for text, label, _start, _end in spans:
        key = text.strip()
        if not key or len(key) < 2:
            continue
        counts[key] += 1
        label_by_text[key] = label

    borderline: list[tuple[str, str, int]] = []
    for text, count in counts.items():
        ent_label = label_by_text[text]
        mapped = "CUSTOMER" if ent_label == "ORGANIZATION" else ent_label
        if count >= min_count:
            _add_term(gazetteer, text, mapped)
        else:
            borderline.append((text, ent_label, count))

    return BuiltGazetteer(terms=dict(gazetteer), harvest_counts=counts, borderline=borderline)


def build_gazetteer(
    ctx: SessionContext,
    ner_spans: list[tuple[str, str, int, int]] | None = None,
) -> BuiltGazetteer:
    gazetteer: dict[str, str] = {}
    build_from_session(ctx, gazetteer)
    build_from_references(gazetteer)
    if ner_spans:
        return harvest_from_ner_spans(ner_spans, gazetteer)
    return BuiltGazetteer(terms=gazetteer)
