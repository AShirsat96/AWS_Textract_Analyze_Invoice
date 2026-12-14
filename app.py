"""Streamlit Document Intelligence Workbench for AWS Textract AnalyzeExpense."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Optional

from PIL import Image, ImageChops
import streamlit as st

from src.config import get_settings
from src.exporter import (
    export_document_json,
    export_line_items_csv,
    to_confidence_dataframe,
    to_line_items_dataframe,
)
from src.extractor import TextractExpenseExtractor, render_pdf_to_images
from src.schemas import InvoiceDocument

SAMPLES_DIR = Path(__file__).parent / "samples"
DEMO_SAMPLES = {
    "Commercial Invoice (Nordic Precision Components)": {
        "path": SAMPLES_DIR / "commercial_invoice.pdf",
        "doc_type": "commercial_invoice",
        "caption": "Standard B2B supplier invoice with itemized unit pricing, tax, and total reconciliation.",
    },
    "Maritime Bunker Supply Receipt (Straits Marine Bunkering)": {
        "path": SAMPLES_DIR / "maritime_bunker_receipt.pdf",
        "doc_type": "maritime_bunker_receipt",
        "caption": "Bunker Delivery Note (BDN) for marine fuel supply with vessel, IMO number, and delivery line items.",
    },
}

MODE_DEMO = "Demo Samples (Offline)"
MODE_LIVE = "Upload Document (Live AWS Textract)"
MODE_OPTIONS = [MODE_DEMO, MODE_LIVE]


def _trim_whitespace_margins(image_bytes: bytes, *, padding: int = 20) -> bytes:
    """Auto-crop excess blank page margins around a rendered document preview."""
    with Image.open(io.BytesIO(image_bytes)) as raw_img:
        rgb_img = raw_img.convert("RGB")
        bg = Image.new("RGB", rgb_img.size, (255, 255, 255))
        diff = ImageChops.difference(rgb_img, bg).convert("L")
        # Threshold subtle near-white compression artifacts while keeping all document ink
        mask = diff.point(lambda px: 255 if px > 8 else 0)
        bbox = mask.getbbox()
        if not bbox:
            return image_bytes

        left = max(0, bbox[0] - padding)
        top = max(0, bbox[1] - padding)
        right = min(rgb_img.width, bbox[2] + padding)
        bottom = min(rgb_img.height, bbox[3] + padding)

        cropped = rgb_img.crop((left, top, right, bottom))
        out = io.BytesIO()
        cropped.save(out, format="PNG")
        return out.getvalue()


def _load_preview_images(file_bytes: bytes, filename: str, dpi: int) -> list[bytes]:
    if filename.lower().endswith(".pdf"):
        pages = render_pdf_to_images(file_bytes, dpi=dpi)
    else:
        pages = [file_bytes]
    return [_trim_whitespace_margins(page_bytes) for page_bytes in pages]


_ACRONYM_TOKENS = {"po", "imo", "bdn", "id", "gst", "vat", "url", "api", "erp"}
_LINE_ITEM_FIELD_RE = re.compile(r"^line_items\[(\d+)\](?:\.\w+)?$")


def _format_metadata_label(key: str) -> str:
    tokens = key.replace("-", "_").split("_")
    return " ".join(tok.upper() if tok.lower() in _ACRONYM_TOKENS else tok.title() for tok in tokens if tok)


def _format_flagged_fields(doc: InvoiceDocument) -> str:
    summary_labels: list[str] = []
    line_labels: list[str] = []

    for flag in doc.review_flags:
        match = _LINE_ITEM_FIELD_RE.match(flag.field)
        if match:
            label = f"Line {int(match.group(1)) + 1}"
            if label not in line_labels:
                line_labels.append(label)
        else:
            label = _format_metadata_label(flag.field)
            if label not in summary_labels:
                summary_labels.append(label)

    labels = summary_labels + line_labels
    if not labels:
        return "key fields"
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return f"{', '.join(labels[:-1])}, and {labels[-1]}"


def _render_status_banner(doc: InvoiceDocument) -> None:
    if doc.requires_human_review:
        fields_text = _format_flagged_fields(doc)
        st.warning(f"Needs Quick Check — Please verify {fields_text} against the document.")
    else:
        st.success("Verified — All amounts and key fields reconciled accurately.")


def _render_summary_tab(doc: InvoiceDocument) -> None:
    meta_left, meta_right = st.columns(2, gap="medium")

    left_lines = [f"**Vendor:** {doc.vendor_name}"]
    if doc.vendor_address:
        left_lines.append(f"**Address:** {doc.vendor_address}")
    left_lines.append(f"**Document Type:** `{doc.document_type}` · `{doc.extraction_mode}`")

    right_lines = [
        f"**Invoice / Receipt #:** `{doc.invoice_number or 'N/A'}`",
        f"**Invoice Date:** `{doc.invoice_date.isoformat()}`",
    ]
    if doc.due_date:
        right_lines.append(f"**Due Date:** `{doc.due_date.isoformat()}`")

    remaining_meta = dict(doc.metadata)
    po_number = remaining_meta.pop("po_number", None)
    payment_terms = remaining_meta.pop("payment_terms", None)

    if payment_terms is not None:
        left_lines.append(f"**Payment Terms:** `{payment_terms}`")

    currency_line = f"**Currency:** `{doc.currency}`"
    if po_number is not None:
        currency_line += f"  ·  **PO Number:** `{po_number}`"
    right_lines.append(currency_line)

    # Distribute any additional domain metadata keys symmetrically across the two columns
    for key, val in remaining_meta.items():
        entry = f"**{_format_metadata_label(key)}:** `{val}`"
        if len(left_lines) <= len(right_lines):
            left_lines.append(entry)
        else:
            right_lines.append(entry)

    with meta_left:
        st.markdown("  \n".join(left_lines))
    with meta_right:
        st.markdown("  \n".join(right_lines))

    st.markdown("**Extracted Line Items**")
    items_df = to_line_items_dataframe(doc)
    if items_df.empty:
        st.info("No line items detected in this document.")
    else:
        st.dataframe(
            items_df,
            width="stretch",
            hide_index=True,
            column_config={
                "item_code": st.column_config.TextColumn("Code"),
                "description": st.column_config.TextColumn("Description"),
                "quantity": st.column_config.NumberColumn("Qty", format="%.2f"),
                "unit": st.column_config.TextColumn("Unit"),
                "unit_price": st.column_config.NumberColumn("Unit Price", format="%.2f"),
                "amount": st.column_config.NumberColumn("Amount", format="%.2f"),
                "expected_amount": st.column_config.NumberColumn("Expected", format="%.2f"),
                "confidence_pct": st.column_config.ProgressColumn(
                    "Confidence", min_value=0.0, max_value=100.0, format="%.1f%%"
                ),
                "status": st.column_config.TextColumn("Check"),
            },
        )


def _render_reconciliation_tab(doc: InvoiceDocument) -> None:
    if not doc.math_reconciliation:
        st.info("Mathematical reconciliation is not available for this document.")
        return

    rec = doc.math_reconciliation
    r1, r2, r3, r4 = st.columns(4)
    r1.metric("Line Items Sum", f"{doc.currency} {rec.line_items_sum:,.2f}")
    r2.metric("Tax / Levy", f"{doc.currency} {rec.reported_tax:,.2f}")
    r3.metric("Expected Total", f"{doc.currency} {rec.expected_total:,.2f}")
    r4.metric(
        "Reconciliation",
        "PASS" if rec.is_reconciled else "MISMATCH",
        delta=f"Diff {rec.discrepancy:,.2f}",
        delta_color="normal" if rec.is_reconciled else "inverse",
    )

    subtotal_label = (
        f"`{doc.currency} {rec.reported_subtotal:,.2f}`"
        if rec.reported_subtotal is not None
        else "`N/A (derived from line items)`"
    )
    st.markdown(
        f"**Reported Subtotal:** {subtotal_label}  |  "
        f"**Reported Total:** `{doc.currency} {rec.reported_total:,.2f}`  |  "
        f"**Tolerance:** `{doc.currency} {rec.tolerance:,.2f}`"
    )
    for note in rec.notes:
        st.caption(f"• {note}")
    for mismatch in rec.line_item_mismatches:
        st.error(mismatch)


def _render_confidence_tab(doc: InvoiceDocument) -> None:
    conf_df = to_confidence_dataframe(doc)
    if conf_df.empty:
        st.info("No per-field confidence scores available for this document.")
        return

    st.caption(
        f"Summary threshold: **{doc.confidence_threshold:.1f}%** | "
        f"Line-item threshold: **{doc.line_item_confidence_threshold:.1f}%**"
    )
    st.dataframe(
        conf_df,
        width="stretch",
        hide_index=True,
        column_config={
            "field": st.column_config.TextColumn("Field"),
            "category": st.column_config.TextColumn("Category"),
            "confidence_pct": st.column_config.ProgressColumn(
                "Confidence (%)",
                min_value=0.0,
                max_value=100.0,
                format="%.1f%%",
            ),
            "threshold_pct": st.column_config.NumberColumn("Threshold (%)", format="%.1f%%"),
            "status": st.column_config.TextColumn("Status"),
        },
    )


def _render_json_tab(doc: InvoiceDocument) -> None:
    json_payload = export_document_json(doc)
    csv_payload = export_line_items_csv(doc)

    dl1, dl2 = st.columns(2)
    with dl1:
        st.download_button(
            label="Download Validated JSON",
            data=json_payload,
            file_name=f"{Path(doc.source_filename).stem}_validated.json",
            mime="application/json",
            width="stretch",
        )
    with dl2:
        st.download_button(
            label="Download Line Items CSV",
            data=csv_payload,
            file_name=f"{Path(doc.source_filename).stem}_line_items.csv",
            mime="text/csv",
            width="stretch",
        )

    st.json(doc.model_dump(mode="json"))


def main() -> None:
    st.set_page_config(
        page_title="Document Intelligence Workbench",
        page_icon="🧾",
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    st.markdown(
        """
        <style>
        header[data-testid="stHeader"], #MainMenu, .stDeployButton {
            display: none !important;
        }
        .block-container {
            padding-top: 1.0rem !important;
            padding-bottom: 0.75rem !important;
        }
        h1 a, h2 a, h3 a {
            display: none !important;
        }
        [data-testid="stImage"] img, [data-testid="stImageContainer"] img {
            max-height: 82vh !important;
            width: 100% !important;
            object-fit: contain !important;
        }
        [data-testid="stMetricValue"] {
            font-size: 1.2rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    base_settings = get_settings()
    default_offline = base_settings.force_mock_mode or not base_settings.has_aws_credentials
    st.session_state.setdefault("extraction_mode", MODE_DEMO if default_offline else MODE_LIVE)
    offline_demo_mode = st.session_state["extraction_mode"] == MODE_DEMO

    # Single compact top bar (4 columns for Demo Samples, 3 wider columns for Live Upload)
    if offline_demo_mode:
        top_title, top_mode, top_input, top_action = st.columns(
            [2.2, 2.0, 2.5, 1.1], vertical_alignment="center"
        )
    else:
        top_title, top_mode, top_input = st.columns(
            [2.0, 1.9, 3.1], vertical_alignment="center"
        )
        top_action = None

    with top_title:
        st.markdown("### Document Intelligence Workbench")
    with top_mode:
        selected_mode = st.radio(
            "Extraction Mode",
            options=MODE_OPTIONS,
            key="extraction_mode",
            horizontal=True,
            label_visibility="collapsed",
        )

    offline_demo_mode = selected_mode == MODE_DEMO

    # Clear active document state when switching between Offline Demo and Live Upload modes
    if st.session_state.get("last_mode") != selected_mode:
        st.session_state["last_mode"] = selected_mode
        st.session_state.pop("active_bytes", None)
        st.session_state.pop("active_filename", None)
        st.session_state.pop("active_doc_type", None)

    if offline_demo_mode and top_action is not None:
        with top_input:
            selected_demo_label = st.selectbox(
                "Select a Sample Document",
                options=list(DEMO_SAMPLES.keys()),
                label_visibility="collapsed",
            )
        with top_action:
            run_demo_clicked = st.button("Run Demo Sample", type="primary", width="stretch")

        if run_demo_clicked:
            sample_info = DEMO_SAMPLES[selected_demo_label]
            sample_path: Path = sample_info["path"]
            if sample_path.exists():
                st.session_state["active_bytes"] = sample_path.read_bytes()
                st.session_state["active_filename"] = sample_path.name
                st.session_state["active_doc_type"] = sample_info["doc_type"]
            else:
                st.error(f"Sample file not found: {sample_path}")
    else:
        with top_input:
            uploaded_file = st.file_uploader(
                "Upload Invoice or Supply Receipt (PDF, PNG, JPG)",
                type=["pdf", "png", "jpg", "jpeg"],
                label_visibility="collapsed",
            )
        if uploaded_file is not None:
            st.session_state["active_bytes"] = uploaded_file.getvalue()
            st.session_state["active_filename"] = uploaded_file.name
            st.session_state["active_doc_type"] = None

    runtime_settings = base_settings.model_copy(
        update={
            "force_mock_mode": offline_demo_mode,
            "use_mock_fallback": offline_demo_mode,
        }
    )
    extractor = TextractExpenseExtractor(settings=runtime_settings)

    active_bytes: Optional[bytes] = st.session_state.get("active_bytes")
    active_filename: Optional[str] = st.session_state.get("active_filename")

    if not active_bytes or not active_filename:
        if offline_demo_mode:
            st.info(
                f"{DEMO_SAMPLES[selected_demo_label]['caption']} Click **Run Demo Sample** to preview extracted ERP-ready data."
            )
        else:
            st.info("Upload a PDF, PNG, or JPG document above to extract and validate structured data.")
        return

    try:
        document = extractor.analyze_bytes(
            active_bytes,
            active_filename,
            force_mock=offline_demo_mode,
            document_type_hint=st.session_state.get("active_doc_type"),
        )
        preview_images = _load_preview_images(active_bytes, active_filename, runtime_settings.pdf_render_dpi)
    except Exception as exc:
        st.error(f"Failed to process document '{active_filename}': {exc}")
        return

    # 2-Column Split Workbench
    col_left, col_right = st.columns([0.45, 0.55], gap="medium")

    with col_left:
        page_label = "page" if len(preview_images) == 1 else "pages"
        st.caption(f"**Document Preview** · `{document.source_filename}` ({len(preview_images)} {page_label})")
        if len(preview_images) > 1:
            page_idx = st.number_input(
                "Page", min_value=1, max_value=len(preview_images), value=1, step=1
            )
            st.image(preview_images[page_idx - 1], use_container_width=True)
        elif preview_images:
            st.image(preview_images[0], use_container_width=True)

    with col_right:
        k1, k2, k3, k4 = st.columns([1.6, 0.9, 1.1, 0.9])
        k1.metric("Vendor", document.vendor_name)
        k2.metric("Date", document.invoice_date.isoformat())
        k3.metric("Total", f"{document.currency} {document.total_amount:,.2f}")
        k4.metric("Avg Confidence", f"{document.average_confidence:.1f}%")

        _render_status_banner(document)

        tab_summary, tab_recon, tab_conf, tab_json = st.tabs(
            ["Invoice Details", "Totals & Tax Check", "Field Accuracy", "JSON Export"]
        )
        with tab_summary:
            _render_summary_tab(document)
        with tab_recon:
            _render_reconciliation_tab(document)
        with tab_conf:
            _render_confidence_tab(document)
        with tab_json:
            _render_json_tab(document)


if __name__ == "__main__":
    main()
