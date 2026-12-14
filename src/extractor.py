"""AWS Textract AnalyzeExpense wrapper with PDF rendering and offline demo fallback."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional, Sequence

from src.config import AppSettings, get_settings
from src.schemas import ExtractionMode, InvoiceDocument, extract_currency_code

logger = logging.getLogger(__name__)

SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
SUPPORTED_PDF_EXTENSIONS = {".pdf"}
SUPPORTED_EXTENSIONS = SUPPORTED_IMAGE_EXTENSIONS | SUPPORTED_PDF_EXTENSIONS


def _import_pymupdf() -> Any:
    try:
        import pymupdf  # type: ignore

        return pymupdf
    except ImportError:
        import fitz  # type: ignore

        return fitz


def render_pdf_to_images(
    pdf_source: str | Path | bytes,
    *,
    dpi: int = 200,
    output_dir: Optional[str | Path] = None,
) -> list[bytes]:
    """Render each page of a PDF file or byte stream to PNG bytes.

    Optionally writes `page_1.png`, `page_2.png`, ... to `output_dir`.
    """
    pymupdf = _import_pymupdf()
    if isinstance(pdf_source, (str, Path)):
        doc = pymupdf.open(str(pdf_source))
    else:
        doc = pymupdf.open(stream=pdf_source, filetype="pdf")

    images: list[bytes] = []
    out_path = Path(output_dir) if output_dir else None
    if out_path:
        out_path.mkdir(parents=True, exist_ok=True)

    try:
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)
        for idx in range(len(doc)):
            page = doc.load_page(idx)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            png_bytes = pix.tobytes("png")
            images.append(png_bytes)
            if out_path:
                (out_path / f"page_{idx + 1}.png").write_bytes(png_bytes)
    finally:
        doc.close()

    return images


def extract_pdf_text(pdf_source: str | Path | bytes) -> str:
    """Extract raw text from a PDF (used for lightweight document detection in offline mode)."""
    pymupdf = _import_pymupdf()
    if isinstance(pdf_source, (str, Path)):
        doc = pymupdf.open(str(pdf_source))
    else:
        doc = pymupdf.open(stream=pdf_source, filetype="pdf")
    try:
        return "\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def _detect_currency_from_text(text: str) -> Optional[str]:
    return extract_currency_code(text, iso_only=False)


def _build_mock_commercial_invoice_response() -> dict[str, Any]:
    """Return a realistic AWS Textract AnalyzeExpense response for the synthetic commercial invoice."""
    return {
        "DocumentMetadata": {"Pages": 1},
        "ExpenseDocuments": [
            {
                "ExpenseIndex": 1,
                "SummaryFields": [
                    {
                        "Type": {"Text": "VENDOR_NAME", "Confidence": 99.6},
                        "ValueDetection": {
                            "Text": "Nordic Precision Components Pte. Ltd.",
                            "Confidence": 99.4,
                        },
                    },
                    {
                        "Type": {"Text": "VENDOR_ADDRESS", "Confidence": 97.2},
                        "ValueDetection": {
                            "Text": "18 Tuas South Link 1, #04-12, Singapore 636902",
                            "Confidence": 96.8,
                        },
                    },
                    {
                        "Type": {"Text": "INVOICE_RECEIPT_ID", "Confidence": 99.3},
                        "ValueDetection": {"Text": "INV-2026-08412", "Confidence": 99.1},
                    },
                    {
                        "Type": {"Text": "INVOICE_RECEIPT_DATE", "Confidence": 98.8},
                        "ValueDetection": {"Text": "2026-11-18", "Confidence": 98.5},
                    },
                    {
                        "Type": {"Text": "DUE_DATE", "Confidence": 97.9},
                        "ValueDetection": {"Text": "2026-12-18", "Confidence": 97.4},
                    },
                    {
                        "Type": {"Text": "CURRENCY", "Confidence": 99.5},
                        "ValueDetection": {"Text": "USD", "Confidence": 99.5},
                    },
                    {
                        "Type": {"Text": "SUBTOTAL", "Confidence": 99.2},
                        "ValueDetection": {"Text": "$14,850.00", "Confidence": 99.0},
                    },
                    {
                        "Type": {"Text": "TAX", "Confidence": 98.4},
                        "ValueDetection": {"Text": "$1,336.50", "Confidence": 97.9},
                    },
                    {
                        "Type": {"Text": "TOTAL", "Confidence": 99.7},
                        "ValueDetection": {"Text": "$16,186.50", "Confidence": 99.6},
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 96.0},
                        "LabelDetection": {"Text": "PAYMENT_TERMS", "Confidence": 96.0},
                        "ValueDetection": {"Text": "Net 30 Days", "Confidence": 96.2},
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 95.5},
                        "LabelDetection": {"Text": "PO_NUMBER", "Confidence": 95.5},
                        "ValueDetection": {"Text": "PO-APAC-77210", "Confidence": 96.5},
                    },
                ],
                "LineItemGroups": [
                    {
                        "LineItemGroupIndex": 1,
                        "LineItems": [
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "NPC-4012", "Confidence": 98.9}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "CNC Machined Titanium Valve Assembly", "Confidence": 98.7}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "12", "Confidence": 99.2}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "PCS", "Confidence": 98.5}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "650.00", "Confidence": 99.1}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "7,800.00", "Confidence": 99.4}},
                                ]
                            },
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "NPC-2280", "Confidence": 98.4}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "High-Pressure Hydraulic Seal Kit (FKM)", "Confidence": 97.9}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "25", "Confidence": 99.0}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "SET", "Confidence": 98.2}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "145.00", "Confidence": 98.8}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "3,625.00", "Confidence": 99.1}},
                                ]
                            },
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "NPC-7715", "Confidence": 98.6}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "Ultrasonic Flow Sensor Module (IP68)", "Confidence": 98.3}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "5", "Confidence": 99.3}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "PCS", "Confidence": 98.6}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "540.00", "Confidence": 98.9}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "2,700.00", "Confidence": 99.2}},
                                ]
                            },
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "SVC-CAL01", "Confidence": 97.8}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "ISO 17025 Calibration & QA Certification", "Confidence": 97.4}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "1", "Confidence": 99.1}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "LOT", "Confidence": 98.0}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "725.00", "Confidence": 98.5}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "725.00", "Confidence": 98.9}},
                                ]
                            },
                        ],
                    }
                ],
            }
        ],
    }


def _build_mock_bunker_receipt_response() -> dict[str, Any]:
    """Return a realistic AWS Textract AnalyzeExpense response for the synthetic maritime bunker receipt.

    Includes realistic lower-confidence fields (smudged deck date stamp & handwritten surcharge row)
    to demonstrate the low-confidence human-in-the-loop guardrail.
    """
    return {
        "DocumentMetadata": {"Pages": 1},
        "ExpenseDocuments": [
            {
                "ExpenseIndex": 1,
                "SummaryFields": [
                    {
                        "Type": {"Text": "VENDOR_NAME", "Confidence": 98.4},
                        "ValueDetection": {
                            "Text": "Straits Marine Bunkering Pte. Ltd.",
                            "Confidence": 98.1,
                        },
                    },
                    {
                        "Type": {"Text": "VENDOR_ADDRESS", "Confidence": 95.3},
                        "ValueDetection": {
                            "Text": "78 Shenton Way, #19-02, Singapore 079120",
                            "Confidence": 94.6,
                        },
                    },
                    {
                        "Type": {"Text": "INVOICE_RECEIPT_ID", "Confidence": 97.8},
                        "ValueDetection": {"Text": "BDN-SG-2026-4419", "Confidence": 97.2},
                    },
                    {
                        "Type": {"Text": "INVOICE_RECEIPT_DATE", "Confidence": 82.0},
                        "ValueDetection": {"Text": "2026-12-03", "Confidence": 78.4},
                    },
                    {
                        "Type": {"Text": "DUE_DATE", "Confidence": 94.1},
                        "ValueDetection": {"Text": "2027-01-02", "Confidence": 93.8},
                    },
                    {
                        "Type": {"Text": "CURRENCY", "Confidence": 99.1},
                        "ValueDetection": {"Text": "USD", "Confidence": 99.1},
                    },
                    {
                        "Type": {"Text": "SUBTOTAL", "Confidence": 97.5},
                        "ValueDetection": {"Text": "$296,250.00", "Confidence": 97.2},
                    },
                    {
                        "Type": {"Text": "TAX", "Confidence": 84.0},
                        "ValueDetection": {"Text": "$2,962.50", "Confidence": 81.5},
                    },
                    {
                        "Type": {"Text": "TOTAL", "Confidence": 98.9},
                        "ValueDetection": {"Text": "$299,212.50", "Confidence": 98.6},
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 96.5},
                        "LabelDetection": {"Text": "VESSEL_NAME", "Confidence": 96.5},
                        "ValueDetection": {"Text": "M/V Pacific Horizon", "Confidence": 96.8},
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 97.2},
                        "LabelDetection": {"Text": "IMO_NUMBER", "Confidence": 97.2},
                        "ValueDetection": {"Text": "9842156", "Confidence": 97.5},
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 94.8},
                        "LabelDetection": {"Text": "PORT_OF_DELIVERY", "Confidence": 94.8},
                        "ValueDetection": {
                            "Text": "Port of Singapore (Eastern Bunkering Anchorage A)",
                            "Confidence": 94.1,
                        },
                    },
                    {
                        "Type": {"Text": "OTHER", "Confidence": 95.1},
                        "LabelDetection": {"Text": "BARGE_NAME", "Confidence": 95.1},
                        "ValueDetection": {"Text": "MT Sentosa Trader", "Confidence": 95.0},
                    },
                ],
                "LineItemGroups": [
                    {
                        "LineItemGroupIndex": 1,
                        "LineItems": [
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "VLSFO-05", "Confidence": 97.4}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "Very Low Sulphur Fuel Oil (ISO 8217 RMG 380, 0.5%S)", "Confidence": 96.8}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "420.0", "Confidence": 98.1}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "MT", "Confidence": 98.5}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "615.00", "Confidence": 97.9}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "258,300.00", "Confidence": 98.4}},
                                ]
                            },
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "MGO-DMA", "Confidence": 96.9}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "Marine Gas Oil (ISO 8217 DMA, 0.1%S)", "Confidence": 96.2}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "45.0", "Confidence": 97.8}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "MT", "Confidence": 98.2}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "780.00", "Confidence": 97.5}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "35,100.00", "Confidence": 98.0}},
                                ]
                            },
                            {
                                "LineItemExpenseFields": [
                                    {"Type": {"Text": "PRODUCT_CODE"}, "ValueDetection": {"Text": "SRV-MFM", "Confidence": 79.0}},
                                    {"Type": {"Text": "ITEM"}, "ValueDetection": {"Text": "Bunker Barge Delivery & Mass Flowmeter Verification", "Confidence": 76.2}},
                                    {"Type": {"Text": "QUANTITY"}, "ValueDetection": {"Text": "1.0", "Confidence": 82.0}},
                                    {"Type": {"Text": "UNIT"}, "ValueDetection": {"Text": "LS", "Confidence": 78.5}},
                                    {"Type": {"Text": "UNIT_PRICE"}, "ValueDetection": {"Text": "2,850.00", "Confidence": 75.8}},
                                    {"Type": {"Text": "PRICE"}, "ValueDetection": {"Text": "2,850.00", "Confidence": 76.5}},
                                ]
                            },
                        ],
                    }
                ],
            }
        ],
    }


def _classify_demo_profile(filename: str, raw_text: str = "") -> str:
    """Detect whether an input file corresponds to a maritime bunker receipt or commercial invoice."""
    haystack = f"{filename} {raw_text}".lower()
    maritime_markers = ("bunker", "bdn", "vlsfo", "mgo", "vessel", "imo ", "maritime", "straits marine")
    if any(marker in haystack for marker in maritime_markers):
        return "maritime_bunker_receipt"
    return "commercial_invoice"


def _parse_single_expense_doc(expense_doc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, float], list[dict[str, Any]], dict[str, Any]]:
    """Extract normalized summary values, confidences, line items, and custom metadata from one Textract ExpenseDocument."""
    summary: dict[str, Any] = {}
    confidences: dict[str, float] = {}
    metadata: dict[str, Any] = {}

    type_to_field = {
        "VENDOR_NAME": "vendor_name",
        "NAME": "vendor_name",
        "VENDOR_ADDRESS": "vendor_address",
        "ADDRESS": "vendor_address",
        "INVOICE_RECEIPT_ID": "invoice_number",
        "INVOICE_RECEIPT_DATE": "invoice_date",
        "DUE_DATE": "due_date",
        "CURRENCY": "currency",
        "SUBTOTAL": "subtotal",
        "TAX": "tax_amount",
        "TOTAL": "total_amount",
        "AMOUNT_DUE": "total_amount",
    }

    for field in expense_doc.get("SummaryFields", []):
        field_type = (field.get("Type") or {}).get("Text", "").upper()
        val_obj = field.get("ValueDetection") or {}
        val_text = (val_obj.get("Text") or "").strip()
        val_conf = float(val_obj.get("Confidence", 100.0))

        if not val_text:
            continue

        target = type_to_field.get(field_type)
        if target:
            # Keep the higher-confidence occurrence if Textract returns duplicate summary fields
            if target not in summary or val_conf > confidences.get(target, -1.0):
                summary[target] = val_text
                confidences[target] = round(val_conf, 2)
            if "currency" not in summary and target in ("total_amount", "subtotal"):
                inferred = _detect_currency_from_text(val_text)
                if inferred:
                    summary["currency"] = inferred
        elif field_type == "OTHER":
            label_text = ((field.get("LabelDetection") or {}).get("Text") or "").strip()
            if label_text:
                key = re.sub(r"[^a-z0-9]+", "_", label_text.lower()).strip("_")
                if key:
                    metadata[key] = val_text

    line_items: list[dict[str, Any]] = []
    for group in expense_doc.get("LineItemGroups", []):
        for row in group.get("LineItems", []):
            fields = row.get("LineItemExpenseFields", [])
            parsed_row: dict[str, Any] = {}
            row_confs: list[float] = []
            for cell in fields:
                cell_type = (cell.get("Type") or {}).get("Text", "").upper()
                val_obj = cell.get("ValueDetection") or {}
                cell_text = (val_obj.get("Text") or "").strip()
                cell_conf = float(val_obj.get("Confidence", 100.0))
                if not cell_text:
                    continue
                if cell_type == "ITEM":
                    parsed_row["description"] = cell_text
                    row_confs.append(cell_conf)
                elif cell_type == "PRODUCT_CODE":
                    parsed_row["item_code"] = cell_text
                    row_confs.append(cell_conf)
                elif cell_type == "QUANTITY":
                    parsed_row["quantity"] = cell_text
                    row_confs.append(cell_conf)
                elif cell_type == "UNIT":
                    parsed_row["unit"] = cell_text
                    row_confs.append(cell_conf)
                elif cell_type == "UNIT_PRICE":
                    parsed_row["unit_price"] = cell_text
                    row_confs.append(cell_conf)
                elif cell_type == "PRICE":
                    parsed_row["amount"] = cell_text
                    row_confs.append(cell_conf)

            if "description" in parsed_row and "amount" in parsed_row:
                parsed_row.setdefault("quantity", 1.0)
                parsed_row.setdefault("unit_price", parsed_row["amount"])
                parsed_row["confidence"] = round(sum(row_confs) / len(row_confs), 2) if row_confs else 100.0
                line_items.append(parsed_row)

    return summary, confidences, line_items, metadata


def parse_textract_response(
    response: dict[str, Any],
    *,
    source_filename: str,
    document_type: str = "commercial_invoice",
    extraction_mode: ExtractionMode = "aws_textract",
    settings: Optional[AppSettings] = None,
) -> InvoiceDocument:
    """Transform a raw AWS Textract `analyze_expense` response into a validated `InvoiceDocument`."""
    cfg = settings or get_settings()
    expense_docs = response.get("ExpenseDocuments", [])
    if not expense_docs:
        raise ValueError("Textract response contained no ExpenseDocuments.")

    merged_summary: dict[str, Any] = {}
    merged_confidences: dict[str, float] = {}
    merged_line_items: list[dict[str, Any]] = []
    merged_metadata: dict[str, Any] = {}

    for doc in expense_docs:
        summary, confs, items, meta = _parse_single_expense_doc(doc)
        for key, value in summary.items():
            if key not in merged_summary or confs.get(key, 0.0) > merged_confidences.get(key, -1.0):
                merged_summary[key] = value
                if key in confs:
                    merged_confidences[key] = confs[key]
        merged_line_items.extend(items)
        merged_metadata.update(meta)

    page_count = int((response.get("DocumentMetadata") or {}).get("Pages", len(expense_docs)))

    payload: dict[str, Any] = {
        "source_filename": source_filename,
        "document_type": document_type,
        "extraction_mode": extraction_mode,
        "page_count": max(1, page_count),
        "vendor_name": merged_summary.get("vendor_name", "Unknown Vendor"),
        "vendor_address": merged_summary.get("vendor_address"),
        "invoice_number": merged_summary.get("invoice_number"),
        "invoice_date": merged_summary.get("invoice_date", "2026-01-01"),
        "due_date": merged_summary.get("due_date"),
        "currency": merged_summary.get("currency"),
        "line_items": merged_line_items,
        "subtotal": merged_summary.get("subtotal"),
        "tax_amount": merged_summary.get("tax_amount", 0.0),
        "total_amount": merged_summary.get("total_amount", 0.0),
        "field_confidences": merged_confidences,
        "metadata": merged_metadata,
        "confidence_threshold": cfg.confidence_threshold,
        "line_item_confidence_threshold": cfg.line_item_confidence_threshold,
        "math_tolerance": cfg.math_tolerance,
    }

    return InvoiceDocument.model_validate(
        payload,
        context={
            "confidence_threshold": cfg.confidence_threshold,
            "line_item_confidence_threshold": cfg.line_item_confidence_threshold,
            "math_tolerance": cfg.math_tolerance,
        },
    )


class TextractExpenseExtractor:
    """Production wrapper around AWS Textract `analyze_expense` with offline fallback."""

    def __init__(
        self,
        settings: Optional[AppSettings] = None,
        *,
        textract_client: Any = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._injected_client = textract_client
        self._boto_client: Any = None

    @property
    def is_live_aws_available(self) -> bool:
        """Return True if live AWS Textract can be invoked under current settings."""
        if self.settings.force_mock_mode:
            return False
        if self._injected_client is not None:
            return True
        if not self.settings.has_aws_credentials:
            return False
        try:
            import boto3  # noqa: F401

            return True
        except ImportError:
            return False

    def _get_client(self) -> Any:
        if self._injected_client is not None:
            return self._injected_client
        if self._boto_client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self.settings.aws_region}
            if self.settings.aws_access_key_id and self.settings.aws_secret_access_key:
                kwargs["aws_access_key_id"] = self.settings.aws_access_key_id
                kwargs["aws_secret_access_key"] = self.settings.aws_secret_access_key
            if self.settings.aws_session_token:
                kwargs["aws_session_token"] = self.settings.aws_session_token
            self._boto_client = boto3.client("textract", **kwargs)
        return self._boto_client

    def _validate_size(self, file_bytes: bytes) -> None:
        max_bytes = self.settings.max_file_size_mb * 1024 * 1024
        if len(file_bytes) > max_bytes:
            raise ValueError(
                f"Document size ({len(file_bytes) / (1024 * 1024):.2f} MB) exceeds "
                f"configured limit ({self.settings.max_file_size_mb} MB)."
            )

    def _run_offline_mock(
        self,
        file_bytes: bytes,
        filename: str,
        *,
        document_type_hint: Optional[str] = None,
    ) -> tuple[dict[str, Any], str]:
        raw_text = ""
        ext = Path(filename).suffix.lower()
        if ext == ".pdf" and file_bytes:
            try:
                raw_text = extract_pdf_text(file_bytes)
            except Exception:
                raw_text = ""

        profile = document_type_hint or _classify_demo_profile(filename, raw_text)
        if profile == "maritime_bunker_receipt":
            return _build_mock_bunker_receipt_response(), "maritime_bunker_receipt"
        return _build_mock_commercial_invoice_response(), "commercial_invoice"

    def _call_live_textract(self, file_bytes: bytes, filename: str) -> dict[str, Any]:
        client = self._get_client()
        ext = Path(filename).suffix.lower()

        if ext in SUPPORTED_PDF_EXTENSIONS:
            page_images = render_pdf_to_images(file_bytes, dpi=self.settings.pdf_render_dpi)
            if not page_images:
                raise ValueError(f"PDF '{filename}' contains zero renderable pages.")
            all_expense_docs: list[dict[str, Any]] = []
            for page_png in page_images:
                resp = client.analyze_expense(Document={"Bytes": page_png})
                all_expense_docs.extend(resp.get("ExpenseDocuments", []))
            return {
                "DocumentMetadata": {"Pages": len(page_images)},
                "ExpenseDocuments": all_expense_docs,
            }

        return client.analyze_expense(Document={"Bytes": file_bytes})

    def analyze_bytes(
        self,
        file_bytes: bytes,
        filename: str,
        *,
        force_mock: bool = False,
        document_type_hint: Optional[str] = None,
    ) -> InvoiceDocument:
        """Analyze raw PDF or image bytes and return a validated `InvoiceDocument`."""
        ext = Path(filename).suffix.lower()
        if ext and ext not in SUPPORTED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file extension '{ext}'. Supported types: {sorted(SUPPORTED_EXTENSIONS)}"
            )

        self._validate_size(file_bytes)

        # Strictly honor explicit mock mode before checking boto3 or AWS credentials
        forced_mock = force_mock or self.settings.force_mock_mode
        if forced_mock or not self.is_live_aws_available:
            if not forced_mock and not self.settings.use_mock_fallback:
                raise RuntimeError(
                    "Live AWS Textract credentials/SDK are unavailable and TEXTRACT_USE_MOCK_FALLBACK is disabled."
                )
            logger.info("Running offline deterministic Textract mock for '%s'.", filename)
            raw_response, doc_type = self._run_offline_mock(
                file_bytes, filename, document_type_hint=document_type_hint
            )
            return parse_textract_response(
                raw_response,
                source_filename=filename,
                document_type=doc_type,
                extraction_mode="offline_demo",
                settings=self.settings,
            )

        logger.info("Invoking AWS Textract AnalyzeExpense (%s) for '%s'.", self.settings.aws_region, filename)
        raw_response = self._call_live_textract(file_bytes, filename)
        doc_type = document_type_hint or _classify_demo_profile(filename)
        return parse_textract_response(
            raw_response,
            source_filename=filename,
            document_type=doc_type,
            extraction_mode="aws_textract",
            settings=self.settings,
        )

    def analyze_file(
        self,
        file_path: str | Path,
        *,
        force_mock: bool = False,
        document_type_hint: Optional[str] = None,
    ) -> InvoiceDocument:
        """Read a local PDF or image file and extract structured expense data."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Document not found: {path}")
        return self.analyze_bytes(
            path.read_bytes(),
            path.name,
            force_mock=force_mock,
            document_type_hint=document_type_hint,
        )

    def analyze_s3_object(
        self,
        s3_key: str,
        *,
        s3_bucket: Optional[str] = None,
        document_type_hint: Optional[str] = None,
    ) -> InvoiceDocument:
        """Invoke AWS Textract AnalyzeExpense directly on an S3-hosted document."""
        bucket = s3_bucket or self.settings.aws_s3_bucket
        if not bucket:
            raise ValueError("An S3 bucket must be provided or configured via AWS_S3_BUCKET.")
        if not self.is_live_aws_available:
            raise RuntimeError("S3 AnalyzeExpense requires live AWS Textract credentials and boto3.")

        client = self._get_client()
        raw_response = client.analyze_expense(
            Document={"S3Object": {"Bucket": bucket, "Name": s3_key}}
        )
        filename = Path(s3_key).name
        doc_type = document_type_hint or _classify_demo_profile(filename)
        return parse_textract_response(
            raw_response,
            source_filename=filename,
            document_type=doc_type,
            extraction_mode="aws_textract",
            settings=self.settings,
        )

    def analyze_batch(
        self,
        file_paths: Sequence[str | Path],
        *,
        force_mock: bool = False,
    ) -> list[InvoiceDocument]:
        """Process a batch of local documents sequentially."""
        return [self.analyze_file(path, force_mock=force_mock) for path in file_paths]
