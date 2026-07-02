"""Data models for the local contract parsing pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Literal, Optional


BlockType = Literal[
    "title", "paragraph", "table", "list", "footer", "header", "unknown", "ocr_image",
]

DiscountType = Literal[
    "commercial_discount",
    "other_discounts",
    "mediation_fee",
    "financial_discount",
    "target_discount",
    "trade_discount",
    "other_discount_1",
    "other_discount_2",
    "joint_marketing_investment",
]


@dataclass
class ParsedBlock:
    block_id: int
    page_number: int
    block_type: BlockType
    text: str
    bbox: Optional[list[float]] = None
    reading_order_index: int = 0
    source_image_file: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ParsedBlock:
        return cls(
            block_id=data["block_id"],
            page_number=data["page_number"],
            block_type=data["block_type"],
            text=data.get("text", ""),
            bbox=data.get("bbox"),
            reading_order_index=data.get("reading_order_index", 0),
            source_image_file=data.get("source_image_file"),
        )


@dataclass
class ParsedTable:
    table_id: int
    page_number: int
    rows: list[list[str]]
    caption: Optional[str] = None
    raw_markdown: Optional[str] = None
    bbox: Optional[list[float]] = None
    previous_table_id: Optional[int] = None
    next_table_id: Optional[int] = None
    source_image_file: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ParsedTable:
        return cls(
            table_id=data["table_id"],
            page_number=data["page_number"],
            rows=data.get("rows", []),
            caption=data.get("caption"),
            raw_markdown=data.get("raw_markdown"),
            bbox=data.get("bbox"),
            previous_table_id=data.get("previous_table_id"),
            next_table_id=data.get("next_table_id"),
            source_image_file=data.get("source_image_file"),
        )


@dataclass
class ParsedPage:
    page_number: int
    text: str
    markdown: str = ""
    blocks: list[ParsedBlock] = field(default_factory=list)
    tables: list[ParsedTable] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "page_number": self.page_number,
            "text": self.text,
            "markdown": self.markdown,
            "blocks": [b.to_dict() for b in self.blocks],
            "tables": [t.to_dict() for t in self.tables],
        }

    @classmethod
    def from_dict(cls, data: dict) -> ParsedPage:
        return cls(
            page_number=data["page_number"],
            text=data.get("text", ""),
            markdown=data.get("markdown", ""),
            blocks=[ParsedBlock.from_dict(b) for b in data.get("blocks", [])],
            tables=[ParsedTable.from_dict(t) for t in data.get("tables", [])],
        )


@dataclass
class ParsedContract:
    document_id: str
    source_file_name: str
    page_count: int
    pages: list[ParsedPage]
    raw_markdown_path: Optional[str] = None
    raw_json_path: Optional[str] = None
    parse_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "document_id": self.document_id,
            "source_file_name": self.source_file_name,
            "page_count": self.page_count,
            "pages": [p.to_dict() for p in self.pages],
            "raw_markdown_path": self.raw_markdown_path,
            "raw_json_path": self.raw_json_path,
            "parse_warnings": self.parse_warnings,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ParsedContract:
        return cls(
            document_id=data["document_id"],
            source_file_name=data.get("source_file_name", ""),
            page_count=data.get("page_count", 0),
            pages=[ParsedPage.from_dict(p) for p in data.get("pages", [])],
            raw_markdown_path=data.get("raw_markdown_path"),
            raw_json_path=data.get("raw_json_path"),
            parse_warnings=data.get("parse_warnings", []),
        )


@dataclass
class ContractMetadataExtract:
    customer: Optional[str] = None
    el_entity: Optional[str] = None
    territory: Optional[str] = None
    contract_type: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    contract_length: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SourceRef:
    page: int
    block_id: Optional[int] = None
    table_id: Optional[int] = None
    source_image_file: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> SourceRef:
        return cls(
            page=data["page"],
            block_id=data.get("block_id"),
            table_id=data.get("table_id"),
            source_image_file=data.get("source_image_file"),
        )


@dataclass
class OcrTableRows:
    rows: list[list[str]]
    confidence: float
    source_row_indexes: Optional[list[list[int]]] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> OcrTableRows:
        return cls(
            rows=data.get("rows", []),
            confidence=data.get("confidence", 0.0),
            source_row_indexes=data.get("source_row_indexes"),
        )


@dataclass
class OcrImageResult:
    image_file: str
    page_number: Optional[int]
    source_page: Optional[int]
    source_image_file: str
    block_type: str
    confidence: float
    ocr_engine: str
    psm_mode: Optional[int]
    raw_text: str
    ocr_table_rows: Optional[OcrTableRows] = None
    discount_signals: list[str] = field(default_factory=list)
    has_percentages: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.ocr_table_rows is not None:
            d["ocr_table_rows"] = self.ocr_table_rows.to_dict()
        else:
            d["ocr_table_rows"] = None
        return d

    @classmethod
    def from_dict(cls, data: dict) -> OcrImageResult:
        table_data = data.get("ocr_table_rows")
        table = OcrTableRows.from_dict(table_data) if table_data else None
        return cls(
            image_file=data["image_file"],
            page_number=data.get("page_number"),
            source_page=data.get("source_page"),
            source_image_file=data.get("source_image_file", data["image_file"]),
            block_type=data.get("block_type", "ocr_image"),
            confidence=data.get("confidence", 0.0),
            ocr_engine=data.get("ocr_engine", "tesseract"),
            psm_mode=data.get("psm_mode"),
            raw_text=data.get("raw_text", ""),
            ocr_table_rows=table,
            discount_signals=data.get("discount_signals", []),
            has_percentages=data.get("has_percentages", False),
        )


@dataclass
class PopulatedCell:
    brand: Optional[str]
    category: Optional[str]
    discount_type: str
    pl_line_code: str
    value: Optional[float]
    basis: Optional[str]
    condition: Optional[str]
    source_ref: SourceRef
    source_quote: Optional[str] = None

    def cell_key(self) -> tuple[str, str, str]:
        return (
            (self.brand or "").lower(),
            (self.category or "unknown").lower(),
            self.discount_type,
        )

    def to_dict(self) -> dict:
        return {
            "brand": self.brand,
            "category": self.category,
            "discount_type": self.discount_type,
            "pl_line_code": self.pl_line_code,
            "value": self.value,
            "basis": self.basis,
            "condition": self.condition,
            "source_ref": self.source_ref.to_dict(),
            "source_quote": self.source_quote,
        }


@dataclass
class PopulatedCellsResult:
    document_id: str
    contract_metadata: ContractMetadataExtract
    cells: list[PopulatedCell] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "document_id": self.document_id,
            "contract_metadata": self.contract_metadata.to_dict(),
            "cells": [c.to_dict() for c in self.cells],
        }


@dataclass
class UnresolvedItem:
    source_ref: SourceRef
    raw_text: str
    reason: str
    context: str = "commercial"
    detected_label: Optional[str] = None
    possible_mappings: Optional[list[str]] = None
    brand: Optional[str] = None
    category: Optional[str] = None
    value: Optional[float] = None
    source_row_index: Optional[int] = None

    def to_dict(self) -> dict:
        d = {
            "source_ref": self.source_ref.to_dict(),
            "raw_text": self.raw_text,
            "reason": self.reason,
            "context": self.context,
        }
        if self.detected_label is not None:
            d["detected_label"] = self.detected_label
        if self.possible_mappings is not None:
            d["possible_mappings"] = self.possible_mappings
        if self.brand is not None:
            d["brand"] = self.brand
        if self.category is not None:
            d["category"] = self.category
        if self.value is not None:
            d["value"] = self.value
        if self.source_row_index is not None:
            d["source_row_index"] = self.source_row_index
        return d

    @classmethod
    def from_dict(cls, data: dict) -> UnresolvedItem:
        return cls(
            source_ref=SourceRef.from_dict(data["source_ref"]),
            raw_text=data["raw_text"],
            reason=data["reason"],
            context=data.get("context", "commercial"),
            detected_label=data.get("detected_label"),
            possible_mappings=data.get("possible_mappings"),
            brand=data.get("brand"),
            category=data.get("category"),
            value=data.get("value"),
            source_row_index=data.get("source_row_index"),
        )


@dataclass
class UnresolvedBundle:
    document_id: str
    items: list[UnresolvedItem] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "document_id": self.document_id,
            "items": [i.to_dict() for i in self.items],
        }

    @classmethod
    def from_dict(cls, data: dict) -> UnresolvedBundle:
        items = []
        for item in data.get("items", []):
            items.append(UnresolvedItem.from_dict(item))
        return cls(document_id=data["document_id"], items=items)


@dataclass
class SessionContext:
    customer_name: str
    customer_code: str
    el_entity: str
    territory: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> SessionContext:
        return cls(**data)


@dataclass
class DetectionRecord:
    text: str
    entity_type: str
    source: str  # gazetteer | regex | ner
    start: int
    end: int
    count: int = 1

    def to_dict(self) -> dict:
        return asdict(self)
