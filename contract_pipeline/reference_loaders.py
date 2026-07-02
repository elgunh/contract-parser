"""
Load CMFA brands and EL entities from env-configured paths.
Fail fast when paths are unset or files missing (except in test mode).
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

_ENV_CMFA = "CMFA_BRANDS_PATH"
_ENV_EL = "EL_ENTITIES_PATH"
_TEST_MODE = False


@dataclass
class BrandRecord:
    brand_code: str
    brand_name: str
    aliases: list[str] = field(default_factory=list)


@dataclass
class ELEntityRecord:
    legal_name: str
    aliases: list[str] = field(default_factory=list)
    country: str = ""


_brands: list[BrandRecord] | None = None
_el_entities: list[ELEntityRecord] | None = None
_brand_lookup: dict[str, str] | None = None
_category_aliases: dict[str, str] | None = None


class ReferenceLoadError(RuntimeError):
    pass


def enable_test_mode() -> None:
    global _TEST_MODE
    _TEST_MODE = True
    reset_cache()


def reset_cache() -> None:
    global _brands, _el_entities, _brand_lookup, _category_aliases
    _brands = None
    _el_entities = None
    _brand_lookup = None
    _category_aliases = None


def _require_path(env_var: str) -> Path:
    value = os.environ.get(env_var, "").strip()
    if not value:
        raise ReferenceLoadError(f"{env_var} is not set")
    path = Path(value)
    if not path.is_file():
        raise ReferenceLoadError(f"{env_var} points to missing file: {path}")
    return path


def validate_reference_paths() -> None:
    """Called at API startup — fail fast if reference files unavailable."""
    if _TEST_MODE:
        return
    _require_path(_ENV_CMFA)
    _require_path(_ENV_EL)


def load_brands() -> list[BrandRecord]:
    global _brands
    if _brands is not None:
        return _brands

    if _TEST_MODE and not os.environ.get(_ENV_CMFA):
        _brands = [
            BrandRecord("FB001", "FakeBrand Alpha", ["FakeBrand Alpha", "fakebrand alpha"]),
            BrandRecord("FB002", "FakeBrand Beta", ["FakeBrand Beta"]),
        ]
        return _brands

    path = _require_path(_ENV_CMFA)
    records: list[BrandRecord] = []
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            aliases_raw = row.get("aliases", "") or ""
            aliases = [a.strip() for a in aliases_raw.split("|") if a.strip()]
            records.append(BrandRecord(
                brand_code=row["brand_code"].strip(),
                brand_name=row["brand_name"].strip(),
                aliases=aliases,
            ))
    _brands = records
    return records


def load_el_entities() -> list[ELEntityRecord]:
    global _el_entities
    if _el_entities is not None:
        return _el_entities

    if _TEST_MODE and not os.environ.get(_ENV_EL):
        _el_entities = [
            ELEntityRecord(
                "Fake EL Entity Nordics AB",
                ["Fake EL Entity Nordics", "Fake EL Entity Nordics AB"],
                "SE",
            ),
        ]
        return _el_entities

    path = _require_path(_ENV_EL)
    raw = json.loads(path.read_text(encoding="utf-8"))
    records = [
        ELEntityRecord(
            legal_name=item["legal_name"],
            aliases=item.get("aliases", []),
            country=item.get("country", ""),
        )
        for item in raw
    ]
    _el_entities = records
    return records


def get_brand_lookup() -> dict[str, str]:
    global _brand_lookup
    if _brand_lookup is not None:
        return _brand_lookup

    lookup: dict[str, str] = {}
    for rec in load_brands():
        lookup[rec.brand_name.lower()] = rec.brand_name
        lookup[rec.brand_code.lower()] = rec.brand_name
        for alias in rec.aliases:
            lookup[alias.lower()] = rec.brand_name
    _brand_lookup = lookup
    return lookup


def get_category_aliases() -> dict[str, str]:
    global _category_aliases
    if _category_aliases is not None:
        return _category_aliases
    _category_aliases = {}
    return _category_aliases


def reference_gazetteer_terms() -> dict[str, str]:
    """Terms from reference files -> EL_ENTITY or BRAND (not masked in stage 1)."""
    terms: dict[str, str] = {}
    for rec in load_el_entities():
        terms[rec.legal_name] = "EL_ENTITY"
        for alias in rec.aliases:
            terms[alias] = "EL_ENTITY"
    for rec in load_brands():
        terms[rec.brand_name] = "BRAND"
        for alias in rec.aliases:
            terms[alias] = "BRAND"
    return terms
