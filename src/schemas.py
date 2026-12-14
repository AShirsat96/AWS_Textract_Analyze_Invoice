"""Pydantic schemas, mathematical reconciliation, and confidence guardrails."""

from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

ReviewSeverity = Literal["warning", "error"]
ExtractionMode = Literal["aws_textract", "offline_demo"]

_CURRENCY_SYMBOL_MAP = {
    "$": "USD",
    "US$": "USD",
    "S$": "SGD",
    "HK$": "HKD",
    "A$": "AUD",
    "C$": "CAD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "CN¥": "CNY",
    "JP¥": "JPY",
    "₹": "INR",
}

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%Y.%m.%d",
    "%d.%m.%Y",
    "%m.%d.%Y",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%Y/%m/%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %B %Y",
)

_LEADING_ISO_RE = re.compile(r"^\s*([A-Za-z]{3})\s*(?=(?:US\$|S\$|HK\$|A\$|C\$|CN¥|JP¥|[$€£¥₹])?\s*[(\-+]?\d)")
_TRAILING_ISO_RE = re.compile(r"(?<=[\d)])\s*([A-Za-z]{3})\s*$")
_CURRENCY_SYMBOLS_RE = re.compile(r"(US\$|S\$|HK\$|A\$|C\$|CN¥|JP¥|[$€£¥₹])", flags=re.IGNORECASE)


def extract_currency_code(value: Any, *, iso_only: bool = False) -> Optional[str]:
    """Detect a 3-letter ISO currency code (or currency symbol) from a monetary string."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None

    for pattern in (_LEADING_ISO_RE, _TRAILING_ISO_RE):
        match = pattern.search(raw)
        if match:
            return match.group(1).upper()

    if not iso_only:
        sym_match = _CURRENCY_SYMBOLS_RE.search(raw)
        if sym_match:
            sym = sym_match.group(1).upper()
            return _CURRENCY_SYMBOL_MAP.get(sym)
    return None


def parse_numeric_value(value: Any, *, field_name: str = "value") -> float:
    """Parse numbers or currency-formatted strings into finite floats."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric, not boolean.")
    if isinstance(value, (int, float, Decimal)):
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError(f"{field_name} must be a finite number.")
        return numeric
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"{field_name} cannot be empty.")
        # Strip leading/trailing 3-letter ISO currency codes (e.g., CNY, USD, SGD, EUR)
        cleaned = _LEADING_ISO_RE.sub("", cleaned).strip()
        cleaned = _TRAILING_ISO_RE.sub("", cleaned).strip()
        # Strip leading/trailing currency symbols ($, €, £, ¥, ₹, US$, S$, etc.)
        cleaned = re.sub(
            r"^(US\$|S\$|HK\$|A\$|C\$|CN¥|JP¥|[$€£¥₹])\s*", "", cleaned, flags=re.IGNORECASE
        )
        cleaned = re.sub(
            r"\s*(US\$|S\$|HK\$|A\$|C\$|CN¥|JP¥|[$€£¥₹])$", "", cleaned, flags=re.IGNORECASE
        )
        cleaned = cleaned.replace(",", "").replace(" ", "")
        # Handle accounting negative parentheses e.g. "(125.00)"
        if cleaned.startswith("(") and cleaned.endswith(")"):
            cleaned = "-" + cleaned[1:-1]
        try:
            numeric = float(Decimal(cleaned))
        except InvalidOperation as exc:
            raise ValueError(f"Could not parse numeric value for {field_name}: {value!r}") from exc
        if not math.isfinite(numeric):
            raise ValueError(f"{field_name} must be a finite number.")
        return numeric
    raise ValueError(f"Unsupported type for {field_name}: {type(value).__name__}")


def parse_invoice_date(value: Any) -> date:
    """Normalize ISO, dot-separated, slash-separated, and common invoice date strings into `datetime.date`."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError("Invoice date cannot be empty.")
        # Strip trailing timestamps from ISO or space-separated datetimes
        base = raw.split("T")[0].strip()
        base_no_time = re.sub(r"\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap][Mm])?$", "", base).strip()
        # Normalize dot and slash separators (including optional whitespace around them) to hyphens
        normalized_sep = re.sub(r"\s*[./]\s*", "-", base_no_time)

        candidates = []
        for cand in (raw, base, base_no_time, normalized_sep):
            if cand and cand not in candidates:
                candidates.append(cand)

        for candidate in candidates:
            for fmt in _DATE_FORMATS:
                try:
                    return datetime.strptime(candidate, fmt).date()
                except ValueError:
                    continue
        raise ValueError(f"Unrecognized date format: {value!r}")
    raise ValueError(f"Unsupported date type: {type(value).__name__}")


def _to_decimal(value: float, places: str = "0.01") -> Decimal:
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


class ReviewFlag(BaseModel):
    """Structured human-in-the-loop review flag triggered by pipeline guardrails."""

    field: str = Field(..., description="Field path that triggered the review flag.")
    reason: str = Field(..., description="Machine-readable reason code.")
    severity: ReviewSeverity = Field(default="warning", description="Flag severity.")
    confidence: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    threshold: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    message: str = Field(..., description="Human-readable explanation for reviewers.")


class LineItem(BaseModel):
    """Validated line item extracted from an invoice or supply receipt."""

    description: str = Field(..., min_length=1, description="Item or service description.")
    item_code: Optional[str] = Field(default=None, description="Optional SKU, grade, or product code.")
    quantity: float = Field(..., gt=0, description="Billed quantity (must be positive).")
    unit: Optional[str] = Field(default=None, description="Unit of measure (e.g., PCS, MT, HRS).")
    unit_price: float = Field(..., ge=0, description="Unit price before tax.")
    amount: float = Field(..., ge=0, description="Line total amount.")
    confidence: float = Field(default=100.0, ge=0.0, le=100.0, description="OCR confidence score (0-100).")

    @field_validator("description")
    @classmethod
    def _strip_description(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Line item description cannot be blank.")
        return cleaned

    @field_validator("quantity", "unit_price", "amount", mode="before")
    @classmethod
    def _coerce_numbers(cls, value: Any, info: ValidationInfo) -> float:
        return parse_numeric_value(value, field_name=info.field_name or "number")

    @property
    def expected_amount(self) -> float:
        """Return `quantity * unit_price` rounded to 2 decimal places using Decimal math."""
        calc = (Decimal(str(self.quantity)) * Decimal(str(self.unit_price))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return float(calc)

    def math_discrepancy(self) -> float:
        """Absolute difference between reported line amount and `quantity * unit_price`."""
        expected = Decimal(str(self.expected_amount))
        reported = _to_decimal(self.amount)
        return float(abs(reported - expected))


class MathReconciliation(BaseModel):
    """Audit result verifying line items, subtotal, tax, and invoice total."""

    line_items_sum: float = Field(..., description="Sum of all line item amounts.")
    reported_subtotal: Optional[float] = Field(default=None, description="Extracted subtotal if present.")
    reported_tax: float = Field(..., description="Extracted tax amount.")
    reported_total: float = Field(..., description="Extracted invoice total.")
    expected_total: float = Field(..., description="Calculated total (base subtotal + tax).")
    discrepancy: float = Field(..., ge=0.0, description="Absolute discrepancy between expected and reported total.")
    tolerance: float = Field(..., ge=0.0, description="Configured tolerance threshold.")
    line_item_mismatches: list[str] = Field(default_factory=list)
    is_reconciled: bool = Field(..., description="True when all mathematical checks pass within tolerance.")
    notes: list[str] = Field(default_factory=list)


class InvoiceDocument(BaseModel):
    """Validated expense document with confidence scoring, math reconciliation, and HITL flags."""

    document_id: str = Field(
        default_factory=lambda: f"doc-{uuid.uuid4().hex[:10]}",
        description="Unique pipeline identifier for the processed document.",
    )
    source_filename: str = Field(default="unknown", description="Original uploaded or sample filename.")
    document_type: str = Field(default="commercial_invoice", description="Classified document category.")
    extraction_mode: ExtractionMode = Field(default="offline_demo", description="Extraction engine used.")
    page_count: int = Field(default=1, ge=1)

    # Core Invoice / Receipt Fields
    vendor_name: str = Field(..., min_length=1, description="Supplier or vendor legal name.")
    vendor_address: Optional[str] = Field(default=None)
    invoice_number: Optional[str] = Field(default=None)
    invoice_date: date = Field(..., description="Document issue date.")
    due_date: Optional[date] = Field(default=None)
    currency: str = Field(default="USD", min_length=3, max_length=3)

    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Optional[float] = Field(default=None, ge=0)
    tax_amount: float = Field(default=0.0, ge=0)
    total_amount: float = Field(..., ge=0)

    # Confidence & Metadata
    field_confidences: dict[str, float] = Field(
        default_factory=dict,
        description="Per-field OCR confidence scores on a 0-100 scale.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional domain metadata (e.g., vessel_name, imo_number, port, bdn_number).",
    )

    # Guardrail Configuration (can also be passed via ValidationInfo context)
    confidence_threshold: float = Field(default=85.0, ge=0.0, le=100.0)
    line_item_confidence_threshold: float = Field(default=80.0, ge=0.0, le=100.0)
    math_tolerance: float = Field(default=0.02, ge=0.0)

    # Computed Audit Outputs
    average_confidence: float = Field(default=100.0, ge=0.0, le=100.0)
    math_reconciliation: Optional[MathReconciliation] = Field(default=None)
    review_flags: list[ReviewFlag] = Field(default_factory=list)
    requires_human_review: bool = Field(default=False)

    @model_validator(mode="before")
    @classmethod
    def _infer_currency_from_amounts(cls, data: Any) -> Any:
        """Populate currency from ISO-prefixed/suffixed amounts when currency is missing or empty."""
        if not isinstance(data, dict):
            return data
        raw_currency = data.get("currency")
        if raw_currency is not None and (not isinstance(raw_currency, str) or raw_currency.strip()):
            return data

        candidates: list[Any] = [
            data.get("total_amount"),
            data.get("subtotal"),
            data.get("tax_amount"),
        ]
        raw_items = data.get("line_items")
        if isinstance(raw_items, list):
            for item in raw_items:
                if isinstance(item, dict):
                    candidates.append(item.get("amount"))
                    candidates.append(item.get("unit_price"))

        detected: Optional[str] = None
        for candidate in candidates:
            detected = extract_currency_code(candidate, iso_only=True)
            if detected:
                break

        if detected:
            updated = dict(data)
            updated["currency"] = detected
            return updated
        return data

    @field_validator("vendor_name")
    @classmethod
    def _clean_vendor_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("vendor_name cannot be blank.")
        return cleaned

    @field_validator("invoice_date", mode="before")
    @classmethod
    def _parse_invoice_date(cls, value: Any) -> date:
        return parse_invoice_date(value)

    @field_validator("due_date", mode="before")
    @classmethod
    def _parse_due_date(cls, value: Any) -> Optional[date]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return parse_invoice_date(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str:
        if not value:
            return "USD"
        raw = str(value).strip().upper()
        if raw in _CURRENCY_SYMBOL_MAP:
            return _CURRENCY_SYMBOL_MAP[raw]
        return raw

    @field_validator("subtotal", mode="before")
    @classmethod
    def _coerce_subtotal(cls, value: Any) -> Optional[float]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return round(parse_numeric_value(value, field_name="subtotal"), 2)

    @field_validator("tax_amount", "total_amount", mode="before")
    @classmethod
    def _coerce_totals(cls, value: Any, info: ValidationInfo) -> float:
        return round(parse_numeric_value(value, field_name=info.field_name or "amount"), 2)

    @field_validator("field_confidences")
    @classmethod
    def _validate_confidences(cls, confidences: dict[str, float]) -> dict[str, float]:
        normalized: dict[str, float] = {}
        for key, score in confidences.items():
            numeric = float(score)
            if numeric < 0.0 or numeric > 100.0:
                raise ValueError(f"Confidence for '{key}' must be between 0 and 100, got {numeric}.")
            normalized[key] = round(numeric, 2)
        return normalized

    @model_validator(mode="after")
    def _run_guardrails(self, info: ValidationInfo) -> "InvoiceDocument":
        """Execute mathematical reconciliation and low-confidence review flagging."""
        ctx = info.context or {}
        if "confidence_threshold" in ctx:
            self.confidence_threshold = float(ctx["confidence_threshold"])
        if "line_item_confidence_threshold" in ctx:
            self.line_item_confidence_threshold = float(ctx["line_item_confidence_threshold"])
        if "math_tolerance" in ctx:
            self.math_tolerance = float(ctx["math_tolerance"])

        tol = Decimal(str(self.math_tolerance))
        flags: list[ReviewFlag] = []
        notes: list[str] = []
        line_item_mismatches: list[str] = []

        # 1. Per-line-item math validation
        line_items_sum_dec = Decimal("0.00")
        for idx, item in enumerate(self.line_items):
            item_amount_dec = _to_decimal(item.amount)
            expected_item_dec = _to_decimal(item.expected_amount)
            line_items_sum_dec += item_amount_dec
            item_diff = abs(item_amount_dec - expected_item_dec)
            if item_diff > tol:
                msg = (
                    f"Line item {idx + 1} ('{item.description}') amount {item_amount_dec:.2f} "
                    f"does not match qty ({item.quantity}) x unit_price ({item.unit_price:.2f}) "
                    f"= {expected_item_dec:.2f} (diff {item_diff:.2f})."
                )
                line_item_mismatches.append(msg)
                flags.append(
                    ReviewFlag(
                        field=f"line_items[{idx}].amount",
                        reason="line_item_math_mismatch",
                        severity="error",
                        confidence=item.confidence,
                        threshold=self.line_item_confidence_threshold,
                        message=msg,
                    )
                )

            # Line-item confidence check
            if item.confidence < self.line_item_confidence_threshold:
                flags.append(
                    ReviewFlag(
                        field=f"line_items[{idx}]",
                        reason="low_line_item_confidence",
                        severity="warning",
                        confidence=item.confidence,
                        threshold=self.line_item_confidence_threshold,
                        message=(
                            f"Line item {idx + 1} ('{item.description}') confidence "
                            f"{item.confidence:.1f}% is below threshold {self.line_item_confidence_threshold:.1f}%."
                        ),
                    )
                )

        # 2. Subtotal vs line items sum & Total = Subtotal + Tax reconciliation
        tax_dec = _to_decimal(self.tax_amount)
        total_dec = _to_decimal(self.total_amount)
        subtotal_reconciled = True

        if self.subtotal is not None:
            subtotal_dec = _to_decimal(self.subtotal)
            if self.line_items:
                sub_diff = abs(line_items_sum_dec - subtotal_dec)
                if sub_diff > tol:
                    subtotal_reconciled = False
                    msg = (
                        f"Sum of line items ({line_items_sum_dec:.2f}) does not match "
                        f"reported subtotal ({subtotal_dec:.2f}); diff {sub_diff:.2f}."
                    )
                    notes.append(msg)
                    flags.append(
                        ReviewFlag(
                            field="subtotal",
                            reason="subtotal_line_items_mismatch",
                            severity="error",
                            confidence=self.field_confidences.get("subtotal"),
                            threshold=self.confidence_threshold,
                            message=msg,
                        )
                    )
            expected_total_dec = (subtotal_dec + tax_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif self.line_items:
            expected_total_dec = (line_items_sum_dec + tax_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            expected_total_dec = total_dec
            notes.append("No line items or subtotal provided; total reconciliation skipped.")

        total_diff = abs(total_dec - expected_total_dec)
        total_reconciled = total_diff <= tol
        if not total_reconciled:
            msg = (
                f"Reported total ({total_dec:.2f}) does not reconcile with expected total "
                f"({expected_total_dec:.2f}); discrepancy {total_diff:.2f} exceeds tolerance {tol:.2f}."
            )
            notes.append(msg)
            flags.append(
                ReviewFlag(
                    field="total_amount",
                    reason="total_math_mismatch",
                    severity="error",
                    confidence=self.field_confidences.get("total_amount"),
                    threshold=self.confidence_threshold,
                    message=msg,
                )
            )

        is_reconciled = total_reconciled and subtotal_reconciled and len(line_item_mismatches) == 0
        if is_reconciled and not notes:
            notes.append("All line items, subtotal, tax, and invoice total reconcile within tolerance.")

        self.math_reconciliation = MathReconciliation(
            line_items_sum=float(line_items_sum_dec),
            reported_subtotal=self.subtotal,
            reported_tax=float(tax_dec),
            reported_total=float(total_dec),
            expected_total=float(expected_total_dec),
            discrepancy=float(total_diff),
            tolerance=self.math_tolerance,
            line_item_mismatches=line_item_mismatches,
            is_reconciled=is_reconciled,
            notes=notes,
        )

        # 3. Summary field confidence checks
        for field_name, score in self.field_confidences.items():
            if score < self.confidence_threshold:
                flags.append(
                    ReviewFlag(
                        field=field_name,
                        reason="low_confidence",
                        severity="warning",
                        confidence=score,
                        threshold=self.confidence_threshold,
                        message=(
                            f"Field '{field_name}' confidence {score:.1f}% is below "
                            f"threshold {self.confidence_threshold:.1f}%."
                        ),
                    )
                )

        # 4. Aggregate confidence score
        all_scores = list(self.field_confidences.values()) + [item.confidence for item in self.line_items]
        self.average_confidence = round(sum(all_scores) / len(all_scores), 2) if all_scores else 100.0

        self.review_flags = flags
        self.requires_human_review = len(flags) > 0
        return self
