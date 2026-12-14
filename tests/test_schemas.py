"""Unit tests for Pydantic invoice schemas, math reconciliation, confidence guardrails, and pipeline I/O."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config import AppSettings
from src.exporter import (
    export_document_json,
    export_line_items_csv,
    export_summary_csv,
    to_confidence_dataframe,
)
from src.extractor import TextractExpenseExtractor, parse_textract_response
from src.schemas import InvoiceDocument, LineItem

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


# ---------------------------------------------------------------------------
# 1. Valid Parsing & Normalization
# ---------------------------------------------------------------------------


def test_valid_commercial_invoice_parsing_and_currency_normalization() -> None:
    doc = InvoiceDocument(
        source_filename="commercial_invoice.pdf",
        vendor_name="  Nordic Precision Components Pte. Ltd.  ",
        invoice_number="INV-2026-08412",
        invoice_date="2026-11-18",
        due_date="18/12/2026",
        currency="$",
        line_items=[
            LineItem(
                item_code="NPC-4012",
                description="CNC Machined Titanium Valve Assembly",
                quantity="12",
                unit="PCS",
                unit_price="$650.00",
                amount="$7,800.00",
                confidence=99.1,
            ),
            LineItem(
                item_code="NPC-2280",
                description="High-Pressure Hydraulic Seal Kit",
                quantity=25,
                unit="SET",
                unit_price=145.00,
                amount="3,625.00",
                confidence=98.4,
            ),
        ],
        subtotal="$11,425.00",
        tax_amount="1,028.25",
        total_amount="$12,453.25",
        field_confidences={
            "vendor_name": 99.4,
            "invoice_date": 98.5,
            "subtotal": 99.0,
            "tax_amount": 97.9,
            "total_amount": 99.6,
        },
    )

    assert doc.vendor_name == "Nordic Precision Components Pte. Ltd."
    assert doc.currency == "USD"
    assert doc.invoice_date == date(2026, 11, 18)
    assert doc.due_date == date(2026, 12, 18)
    assert doc.subtotal == pytest.approx(11425.00)
    assert doc.tax_amount == pytest.approx(1028.25)
    assert doc.total_amount == pytest.approx(12453.25)
    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True
    assert doc.math_reconciliation.discrepancy == 0.0
    assert doc.review_flags == []
    assert doc.requires_human_review is False


@pytest.mark.parametrize(
    ("raw_date", "expected"),
    [
        ("2026-12-03", date(2026, 12, 3)),
        ("03/12/2026", date(2026, 12, 3)),
        ("03-Dec-2026", date(2026, 12, 3)),
        ("Dec 03, 2026", date(2026, 12, 3)),
        ("2026-12-03T14:40:00Z", date(2026, 12, 3)),
        ("2025.9.18", date(2025, 9, 18)),
        ("2025.09.18", date(2025, 9, 18)),
        ("18.9.2025", date(2025, 9, 18)),
        ("18.09.2025", date(2025, 9, 18)),
    ],
)
def test_date_format_parsing(raw_date: str, expected: date) -> None:
    doc = InvoiceDocument(
        vendor_name="Straits Marine Bunkering",
        invoice_date=raw_date,
        due_date="2025.10.5",
        total_amount=500.00,
    )
    assert doc.invoice_date == expected
    assert doc.due_date == date(2025, 10, 5)


def test_currency_prefixed_and_suffixed_numeric_parsing_and_currency_inference() -> None:
    doc = InvoiceDocument(
        vendor_name="Shanghai Marine Logistics Co.",
        invoice_date="2025.9.18",
        line_items=[
            LineItem(
                description="Port Agency & Customs Clearance",
                quantity="2",
                unit_price="CNY 2,000.00",
                amount="CNY 4,000.00",
                confidence=96.5,
            )
        ],
        subtotal="CNY 4,000.00",
        tax_amount="CNY 358.00",
        total_amount="CNY 4,358.00",
    )

    assert doc.invoice_date == date(2025, 9, 18)
    assert doc.currency == "CNY"
    assert doc.subtotal == pytest.approx(4000.0)
    assert doc.tax_amount == pytest.approx(358.0)
    assert doc.total_amount == pytest.approx(4358.0)
    assert doc.line_items[0].unit_price == pytest.approx(2000.0)
    assert doc.line_items[0].amount == pytest.approx(4000.0)
    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True

    # Trailing ISO currency code & INR rupee symbol parsing
    doc_trailing = InvoiceDocument(
        vendor_name="Mumbai Port Services",
        invoice_date="2025.9.18",
        currency="",
        subtotal="800.00 EUR",
        tax_amount="₹ 90.00",
        total_amount="890.00 EUR",
    )
    assert doc_trailing.currency == "EUR"
    assert doc_trailing.subtotal == pytest.approx(800.0)
    assert doc_trailing.tax_amount == pytest.approx(90.0)
    assert doc_trailing.total_amount == pytest.approx(890.0)

    # Explicit currency is preserved over amount prefix
    doc_explicit = InvoiceDocument(
        vendor_name="Explicit Currency Vendor",
        invoice_date="2025.9.18",
        currency="SGD",
        total_amount="USD 1,250.50",
    )
    assert doc_explicit.currency == "SGD"
    assert doc_explicit.total_amount == pytest.approx(1250.50)


def test_invalid_schema_values_raise_validation_error() -> None:
    with pytest.raises(ValidationError):
        InvoiceDocument(
            vendor_name="   ",
            invoice_date="2026-11-18",
            total_amount=100.0,
        )

    with pytest.raises(ValidationError):
        InvoiceDocument(
            vendor_name="Valid Supplier",
            invoice_date="not-a-date",
            total_amount=100.0,
        )

    with pytest.raises(ValidationError):
        InvoiceDocument(
            vendor_name="Valid Supplier",
            invoice_date="2026-11-18",
            total_amount=-50.0,
        )

    with pytest.raises(ValidationError):
        InvoiceDocument(
            vendor_name="Valid Supplier",
            invoice_date="2026-11-18",
            total_amount=100.0,
            field_confidences={"total_amount": 105.0},
        )


# ---------------------------------------------------------------------------
# 2. Mathematical Reconciliation Guardrails
# ---------------------------------------------------------------------------


def test_math_reconciliation_passes_within_rounding_tolerance() -> None:
    doc = InvoiceDocument(
        vendor_name="Precision Parts Co.",
        invoice_date="2026-11-20",
        line_items=[
            LineItem(description="Widget A", quantity=3, unit_price=33.33, amount=100.00, confidence=96.0)
        ],
        subtotal=100.00,
        tax_amount=9.00,
        total_amount=109.01,
        math_tolerance=0.02,
        field_confidences={"vendor_name": 98.0, "total_amount": 97.5},
    )

    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True
    assert doc.math_reconciliation.discrepancy == pytest.approx(0.01)
    assert doc.requires_human_review is False


def test_math_reconciliation_flags_total_mismatch() -> None:
    doc = InvoiceDocument(
        vendor_name="Straits Marine Bunkering Pte. Ltd.",
        invoice_date="2026-12-03",
        line_items=[
            LineItem(description="VLSFO 0.5%S", quantity=100, unit_price=600.00, amount=60000.00, confidence=97.0)
        ],
        subtotal=60000.00,
        tax_amount=600.00,
        total_amount=61500.00,  # Should be 60600.00
        field_confidences={"vendor_name": 99.0, "total_amount": 98.0},
    )

    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is False
    assert doc.math_reconciliation.expected_total == pytest.approx(60600.00)
    assert doc.math_reconciliation.discrepancy == pytest.approx(900.00)
    assert doc.requires_human_review is True
    assert any(flag.reason == "total_math_mismatch" and flag.severity == "error" for flag in doc.review_flags)


def test_math_reconciliation_flags_line_item_and_subtotal_mismatch() -> None:
    doc = InvoiceDocument(
        vendor_name="Harbor Supply Co.",
        invoice_date="2026-12-01",
        line_items=[
            # 10 * 50.00 = 500.00, but OCR read 550.00
            LineItem(description="Lubricant Drum", quantity=10, unit_price=50.00, amount=550.00, confidence=95.0),
        ],
        subtotal=500.00,
        tax_amount=45.00,
        total_amount=545.00,
        field_confidences={"vendor_name": 98.0, "subtotal": 97.0, "total_amount": 99.0},
    )

    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is False
    assert len(doc.math_reconciliation.line_item_mismatches) == 1
    reasons = {flag.reason for flag in doc.review_flags}
    assert "line_item_math_mismatch" in reasons
    assert "subtotal_line_items_mismatch" in reasons
    assert doc.requires_human_review is True


# ---------------------------------------------------------------------------
# 3. Low-Confidence Human-in-the-Loop Review Flags
# ---------------------------------------------------------------------------


def test_low_confidence_summary_and_line_item_trigger_review_flags() -> None:
    doc = InvoiceDocument(
        vendor_name="Straits Marine Bunkering Pte. Ltd.",
        invoice_date="2026-12-03",
        line_items=[
            LineItem(description="VLSFO 0.5%S", quantity=420, unit_price=615.00, amount=258300.00, confidence=97.5),
            LineItem(description="Barge Surcharge", quantity=1, unit_price=2850.00, amount=2850.00, confidence=74.0),
        ],
        subtotal=261150.00,
        tax_amount=0.00,
        total_amount=261150.00,
        confidence_threshold=85.0,
        line_item_confidence_threshold=80.0,
        field_confidences={
            "vendor_name": 98.1,
            "invoice_date": 78.4,
            "tax_amount": 81.5,
            "total_amount": 98.6,
        },
    )

    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True
    assert doc.requires_human_review is True

    flagged_fields = {flag.field: flag.reason for flag in doc.review_flags}
    assert flagged_fields["invoice_date"] == "low_confidence"
    assert flagged_fields["tax_amount"] == "low_confidence"
    assert flagged_fields["line_items[1]"] == "low_line_item_confidence"
    assert "vendor_name" not in flagged_fields


def test_validation_context_overrides_default_thresholds() -> None:
    raw_payload = {
        "vendor_name": "Threshold Test Vendor",
        "invoice_date": "2026-11-01",
        "total_amount": 250.00,
        "field_confidences": {"vendor_name": 90.0, "total_amount": 91.0},
    }

    strict_doc = InvoiceDocument.model_validate(raw_payload, context={"confidence_threshold": 95.0})
    relaxed_doc = InvoiceDocument.model_validate(raw_payload, context={"confidence_threshold": 85.0})

    assert strict_doc.requires_human_review is True
    assert len(strict_doc.review_flags) == 2
    assert relaxed_doc.requires_human_review is False
    assert relaxed_doc.review_flags == []


# ---------------------------------------------------------------------------
# 4. End-to-End Offline Sample Extraction & Export Tests
# ---------------------------------------------------------------------------


def test_offline_extraction_of_synthetic_commercial_invoice() -> None:
    sample_path = SAMPLES_DIR / "commercial_invoice.pdf"
    assert sample_path.exists(), f"Missing synthetic sample: {sample_path}"

    extractor = TextractExpenseExtractor(settings=AppSettings(force_mock_mode=True))
    doc = extractor.analyze_file(sample_path)

    assert doc.extraction_mode == "offline_demo"
    assert doc.document_type == "commercial_invoice"
    assert doc.vendor_name == "Nordic Precision Components Pte. Ltd."
    assert doc.invoice_number == "INV-2026-08412"
    assert len(doc.line_items) == 4
    assert doc.total_amount == pytest.approx(16186.50)
    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True
    assert doc.requires_human_review is False


def test_offline_extraction_of_synthetic_maritime_bunker_receipt() -> None:
    sample_path = SAMPLES_DIR / "maritime_bunker_receipt.pdf"
    assert sample_path.exists(), f"Missing synthetic sample: {sample_path}"

    extractor = TextractExpenseExtractor(settings=AppSettings(force_mock_mode=True))
    doc = extractor.analyze_file(sample_path)

    assert doc.extraction_mode == "offline_demo"
    assert doc.document_type == "maritime_bunker_receipt"
    assert doc.vendor_name == "Straits Marine Bunkering Pte. Ltd."
    assert doc.metadata.get("vessel_name") == "M/V Pacific Horizon"
    assert doc.metadata.get("imo_number") == "9842156"
    assert doc.total_amount == pytest.approx(299212.50)
    assert doc.math_reconciliation is not None
    assert doc.math_reconciliation.is_reconciled is True
    # Simulated faded deck stamp / handwritten surcharge triggers HITL review
    assert doc.requires_human_review is True
    assert any(flag.reason == "low_confidence" for flag in doc.review_flags)


def test_exporters_produce_valid_json_and_csv(tmp_path: Path) -> None:
    extractor = TextractExpenseExtractor(settings=AppSettings(force_mock_mode=True))
    doc = extractor.analyze_file(SAMPLES_DIR / "commercial_invoice.pdf")

    json_file = tmp_path / "invoice.json"
    csv_file = tmp_path / "items.csv"
    summary_file = tmp_path / "summary.csv"

    json_str = export_document_json(doc, json_file)
    parsed = json.loads(json_str)
    assert parsed["invoice_number"] == "INV-2026-08412"
    assert json_file.exists()

    csv_str = export_line_items_csv(doc, csv_file)
    assert "NPC-4012" in csv_str
    assert csv_file.exists()

    summary_str = export_summary_csv([doc], summary_file)
    assert "Nordic Precision Components Pte. Ltd." in summary_str
    assert summary_file.exists()

    conf_df = to_confidence_dataframe(doc)
    assert not conf_df.empty
    assert set(conf_df["status"]).issubset({"PASS", "LOW CONFIDENCE"})


def test_injected_textract_client_live_path() -> None:
    class _FakeTextractClient:
        def analyze_expense(self, Document: dict) -> dict:
            assert "Bytes" in Document
            return {
                "DocumentMetadata": {"Pages": 1},
                "ExpenseDocuments": [
                    {
                        "SummaryFields": [
                            {"Type": {"Text": "VENDOR_NAME"}, "ValueDetection": {"Text": "Live Test Vendor", "Confidence": 99.0}},
                            {"Type": {"Text": "INVOICE_RECEIPT_DATE"}, "ValueDetection": {"Text": "2026-12-10", "Confidence": 98.0}},
                            {"Type": {"Text": "TOTAL"}, "ValueDetection": {"Text": "$100.00", "Confidence": 99.5}},
                        ],
                        "LineItemGroups": [],
                    }
                ],
            }

    extractor = TextractExpenseExtractor(
        settings=AppSettings(force_mock_mode=False),
        textract_client=_FakeTextractClient(),
    )
    doc = extractor.analyze_bytes(b"\x89PNG\r\n\x1a\nfake", "receipt.png")
    assert doc.extraction_mode == "aws_textract"
    assert doc.vendor_name == "Live Test Vendor"
    assert doc.total_amount == pytest.approx(100.0)


def test_parse_empty_textract_response_raises() -> None:
    with pytest.raises(ValueError, match="no ExpenseDocuments"):
        parse_textract_response({"ExpenseDocuments": []}, source_filename="empty.pdf")
