"""
Central configuration for the local contract parsing pipeline.
"""

from __future__ import annotations

import re

# Parser — OpenDataLoader requires Java 11+
JAVA_HOME: str | None = None

# Gazetteer auto-promotion
GAZETTEER_PROMOTE_MIN_COUNT = 3

# Presidio entity → placeholder prefix
ENTITY_PLACEHOLDER_PREFIX: dict[str, str] = {
    "CUSTOMER": "CUSTOMER",
    "CUSTOMER_CODE": "CUSTOMER",
    "EL_ENTITY": "EL_ENTITY",
    "PERSON": "PERSON",
    "EMAIL": "EMAIL",
    "PHONE": "PHONE",
    "IBAN": "IBAN",
    "VAT_NUMBER": "VAT",
    "ABSOLUTE_AMOUNT": "AMOUNT",
    "ORGANIZATION": "ORG",
    "LOCATION": "LOCATION",
}

# Regex patterns for Presidio (absolute amounts, not bare %)
PRESIDIO_PATTERNS: list[tuple[str, str, float]] = [
    ("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", 0.95),
    ("IBAN", r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b", 0.95),
    ("VAT_NUMBER", (
        r"\b(?:VAT(?:\s+(?:no\.?|number|reg(?:istration)?\.?))?\s*[:#]?\s*)?"
        r"(?:AT U\d{8}|ATU\d{8}|BE0?\d{9,10}|DE\d{9}|DK\d{8}|ES[A-Z0-9]\d{7}[A-Z0-9]|"
        r"FI\d{8}|FR[A-Z0-9]{2}\d{9}|GB\d{9}(?:\d{3})?|IE\d[A-Z0-9]\d{5}[A-Z]{1,2}|"
        r"IT\d{11}|LU\d{8}|NL\d{9}B\d{2}|PT\d{9}|SE\d{12})\b"
    ), 0.95),
    ("PHONE", (
        r"(?<![\w/])(?:\+|00)\d{1,3}[ \-.]?\(?\d{1,4}\)?(?:[ \-.]?\d{2,4}){2,4}(?![\w/])"
    ), 0.85),
    ("ABSOLUTE_AMOUNT", (
        r"(?<!\d)(?:€|£|\$|EUR|GBP|SEK|USD)\s?\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{1,2})?"
        r"|\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{1,2})?\s?(?:€|£|\$|EUR|GBP|SEK|USD)(?!\s*%)"
    ), 0.90),
]

# Percent pattern — used for extraction, explicitly NOT masked
PERCENT_PATTERN = r"\b\d{1,3}(?:[.,]\d{1,2})?\s*%"

ALLOWED_CATEGORIES = frozenset({
    "lenses", "frames", "afa", "smart_eyewear", "instruments",
    "contact_lenses", "all_categories", "unknown",
})

DiscountType = str  # keys below

# LOA P&L line codes keyed by discount_type
PL_LINE_CODES: dict[str, str] = {
    "commercial_discount": "d",
    "other_discounts": "f",
    "mediation_fee": "h",
    "financial_discount": "i",
    "target_discount": "j",
    "trade_discount": "k",
    "other_discount_1": "l",
    "other_discount_2": "m",
    "joint_marketing_investment": "u",
}

# Configurable synonym map: table headers / row labels → discount_type
DISCOUNT_TYPE_SYNONYMS: dict[str, list[str]] = {
    "commercial_discount": [
        "store discount",
        "store rebate",
        "commercial discount",
        "commercial rebate",
        "on-invoice discount",
        "on invoice discount",
        "invoice discount",
        "comm. disc",
        "comm disc",
        "on-invoice",
        "on invoice",
        "discount off invoice",
        "commercial conditions",
        "remise commerciale",
        "remise sur facture",
    ],
    "other_discounts": [
        "other discount",
        "additional discount",
        "special discount",
        "exceptional discount",
        "extra rebate",
        "additional rebate",
        "deduction",
    ],
    "mediation_fee": [
        "mediation fee",
        "intermediation fee",
        "commission",
        "broker fee",
        "service fee",
        "frais de médiation",
        "commission d'intermédiation",
    ],
    "financial_discount": [
        "financial discount",
        "payment discount",
        "cash discount",
        "early payment discount",
        "settlement discount",
        "financial rebate",
        "escompte",
        "remise financière",
        "early payment",
    ],
    "target_discount": [
        "year end bonus",
        "year-end bonus",
        "target discount",
        "target bonus",
        "target rebate",
        "performance bonus",
        "growth bonus",
        "turnover bonus",
        "volume bonus",
        "volume target",
        "turnover target",
        "bonus de fin d'année",
        "remise cible",
        "bonus objectif",
    ],
    "trade_discount": [
        "trade discount",
        "trade rebate",
        "trade terms",
        "trade investment",
        "trade spend",
    ],
    "other_discount_1": [
        "other discount 1",
        "other discount one",
        "other_discount_1",
    ],
    "other_discount_2": [
        "other discount 2",
        "other discount two",
        "other_discount_2",
    ],
    "joint_marketing_investment": [
        "marketing contribution",
        "joint marketing",
        "advertising contribution",
        "advertising investment",
        "marketing investment",
        "co-marketing",
        "marketing fund",
        "visibility investment",
        "media investment",
        "adv",
        "adv non-std",
        "non-std adv",
        "non standard",
    ],
}

# Terms that may map to multiple P&L lines — never auto-assign; flag for review
AMBIGUOUS_DISCOUNT_TERMS: list[str] = [
    "central discount",
    "central rebate",
]

AMBIGUOUS_DISCOUNT_CANDIDATES: dict[str, list[str]] = {
    "central discount": [
        "commercial_discount", "trade_discount", "other_discounts", "joint_marketing_investment",
    ],
    "central rebate": [
        "commercial_discount", "trade_discount", "other_discounts", "joint_marketing_investment",
    ],
}

# Targeted OCR scopes — default mode OCRs these page ranges only
OCR_SCOPE_COMMERCIAL_CONDITIONS: tuple[int, int] = (22, 28)
OCR_SCOPE_JOINT_MARKETING: tuple[int, int] = (7, 8)

# Backward-compatible alias
OCR_COMMERCIAL_PAGE_RANGE: tuple[int, int] = OCR_SCOPE_COMMERCIAL_CONDITIONS

METADATA_PAGE_HEAD_COUNT = 5
METADATA_PAGE_TAIL_COUNT = 5

# Joint marketing context gating (strong → cell, weak → unresolved)
JOINT_MARKETING_STRONG_CONTEXT: list[str] = [
    "joint marketing investments and campaigns",
    "joint marketing investment",
    "joint marketing",
    "total marketing investment",
    "marketing investment for",
    "wearable marketing investment",
    "additional marketing investment",
]

JOINT_MARKETING_WEAK_CONTEXT: list[str] = [
    "marketing contribution",
    "advertising contribution",
    "co-marketing",
    "marketing fund",
    "campaign",
    "adv non-std",
    "non-std adv",
    "adv",
]

# Total discount column — never auto-map unless config changes
TOTAL_DISCOUNT_TERMS: list[str] = ["total discount"]
TOTAL_DISCOUNT_HANDLING: str = "unresolved"  # future: ignore | other_discounts | derived_check_only

UNRESOLVED_REASON_ACTIONS: dict[str, str] = {
    "ambiguous_discount_type": "human decision needed",
    "ambiguous_discount_header": "human decision needed",
    "ambiguous_discount_keywords": "human decision needed",
    "total_discount_not_mapped": "not mapped by policy",
    "brand_unresolved_in_ocr_row": "OCR quality issue",
    "table_row_no_mappable_value": "OCR quality / synonym issue",
    "table_no_discount_headers": "OCR quality / synonym issue",
    "table_cell_unparseable_value": "OCR quality issue",
    "discount_keyword_without_parseable_value": "OCR quality issue",
    "numeric_without_discount_mapping": "ignored noise",
    "joint_marketing_amount_unparseable": "OCR quality issue",
    "joint_marketing_amount_weak_context": "human decision needed",
    "conditional_ambiguous_discount_type": "human decision needed",
    "free_text_unmapped_discount_type": "synonym/config issue",
}

# Backward-compatible alias
DISCOUNT_TYPE_KEYWORDS = DISCOUNT_TYPE_SYNONYMS

TABLE_HEADER_ALIASES: dict[str, list[str]] = {
    "brand": ["brand", "collection brand", "marque", "supplier brand"],
    "category": ["category", "product", "catégorie", "product type"],
    "basis": ["basis", "invoice type", "type"],
}

CATEGORY_ALIASES: dict[str, str] = {
    "lenses": "lenses",
    "lens": "lenses",
    "frames": "frames",
    "frame": "frames",
    "afa": "afa",
    "smart eyewear": "smart_eyewear",
    "instruments": "instruments",
    "contact lenses": "contact_lenses",
}

BASIS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("on-invoice", re.compile(r"\bon[\s-]?invoice\b", re.IGNORECASE)),
    ("off-invoice", re.compile(r"\boff[\s-]?invoice\b", re.IGNORECASE)),
]

# Free-text extraction patterns (name, regex string)
FREE_TEXT_PATTERN_SPECS: list[tuple[str, str]] = [
    (
        "pct_on_brand_category",
        r"(?P<pct>\d{1,3}(?:[.,]\d{1,2})?)\s*%\s+(?:on|for)\s+(?P<brand>[\w\s\-]+?)\s+(?P<category>lenses|frames|afa|instruments|contact lenses|smart eyewear)",
    ),
    (
        "conditional_stepping",
        r"(?P<pct>\d{1,3}(?:[.,]\d{1,2})?)\s*%.*?stepping\s+to\s+(?P<pct2>\d{1,3}(?:[.,]\d{1,2})?)\s*%.*?above\s+(?P<threshold>[\d,.]+\s*(?:EUR|GBP|USD|€|£|\$)?)",
    ),
    (
        "pct_discount_type",
        r"(?P<pct>\d{1,3}(?:[.,]\d{1,2})?)\s*%\s+(?P<dtype>commercial discount|target rebate|year end bonus|year-end bonus|financial discount|trade discount|mediation fee|other discount|store discount)",
    ),
    (
        "joint_marketing_amount",
        r"(?P<amount>\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{1,2})?)\s*(?:EUR|GBP|USD|€|£|\$)\s+(?:joint marketing|marketing investment|co-marketing)",
    ),
]

FREE_TEXT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in FREE_TEXT_PATTERN_SPECS
]

LEGAL_SUFFIXES = (
    "b.v.", "bv", "n.v.", "nv", "ab", "sas", "s.a.", "sa", "limited",
    "ltd", "gmbh", "inc", "corp", "plc",
)

# Possible-miss heuristic
POSSIBLE_MISS_PATTERN = r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b"
