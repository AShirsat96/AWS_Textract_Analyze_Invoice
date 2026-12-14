"""Export helpers for validated expense documents (JSON, CSV, and DataFrames)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

from src.schemas import InvoiceDocument


def export_document_json(
    document: InvoiceDocument,
    output_path: Optional[str | Path] = None,
    *,
    indent: int = 2,
) -> str:
    """Serialize a validated `InvoiceDocument` to pretty-printed JSON."""
    payload = document.model_dump(mode="json")
    json_str = json.dumps(payload, indent=indent, ensure_ascii=False)
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json_str, encoding="utf-8")
    return json_str


def to_line_items_dataframe(document: InvoiceDocument) -> pd.DataFrame:
    """Convert extracted line items into a clean tabular DataFrame."""
    rows = [
        {
            "item_code": item.item_code or "",
            "description": item.description,
            "quantity": item.quantity,
            "unit": item.unit or "",
            "unit_price": item.unit_price,
            "amount": item.amount,
            "expected_amount": item.expected_amount,
            "confidence_pct": item.confidence,
            "status": (
                "REVIEW"
                if item.confidence < document.line_item_confidence_threshold
                or item.math_discrepancy() > document.math_tolerance
                else "OK"
            ),
        }
        for item in document.line_items
    ]
    return pd.DataFrame(rows)


def to_confidence_dataframe(document: InvoiceDocument) -> pd.DataFrame:
    """Build a per-field confidence table suitable for UI visualization and audit logs."""
    rows = []
    for field_name, score in document.field_confidences.items():
        rows.append(
            {
                "field": field_name,
                "category": "Summary Field",
                "confidence_pct": score,
                "threshold_pct": document.confidence_threshold,
                "status": "LOW CONFIDENCE" if score < document.confidence_threshold else "PASS",
            }
        )
    for idx, item in enumerate(document.line_items, start=1):
        rows.append(
            {
                "field": f"line_items[{idx - 1}] ({item.item_code or item.description[:28]})",
                "category": "Line Item",
                "confidence_pct": item.confidence,
                "threshold_pct": document.line_item_confidence_threshold,
                "status": (
                    "LOW CONFIDENCE"
                    if item.confidence < document.line_item_confidence_threshold
                    else "PASS"
                ),
            }
        )
    return pd.DataFrame(rows)


def export_line_items_csv(
    document: InvoiceDocument,
    output_path: Optional[str | Path] = None,
) -> str:
    """Export a document's line items to RFC 4180 CSV text (and optionally a file)."""
    df = to_line_items_dataframe(document)
    csv_text = df.to_csv(index=False)
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(csv_text, encoding="utf-8")
    return csv_text


def export_summary_csv(
    documents: Sequence[InvoiceDocument],
    output_path: Optional[str | Path] = None,
) -> str:
    """Export a summary ledger CSV for one or more processed documents."""
    buffer = io.StringIO()
    fieldnames = [
        "document_id",
        "source_filename",
        "document_type",
        "extraction_mode",
        "vendor_name",
        "invoice_number",
        "invoice_date",
        "currency",
        "subtotal",
        "tax_amount",
        "total_amount",
        "average_confidence",
        "is_reconciled",
        "requires_human_review",
        "review_flag_count",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for doc in documents:
        writer.writerow(
            {
                "document_id": doc.document_id,
                "source_filename": doc.source_filename,
                "document_type": doc.document_type,
                "extraction_mode": doc.extraction_mode,
                "vendor_name": doc.vendor_name,
                "invoice_number": doc.invoice_number or "",
                "invoice_date": doc.invoice_date.isoformat(),
                "currency": doc.currency,
                "subtotal": doc.subtotal if doc.subtotal is not None else "",
                "tax_amount": doc.tax_amount,
                "total_amount": doc.total_amount,
                "average_confidence": doc.average_confidence,
                "is_reconciled": doc.math_reconciliation.is_reconciled if doc.math_reconciliation else False,
                "requires_human_review": doc.requires_human_review,
                "review_flag_count": len(doc.review_flags),
            }
        )
    csv_text = buffer.getvalue()
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(csv_text, encoding="utf-8")
    return csv_text
