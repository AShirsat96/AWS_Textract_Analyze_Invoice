# AWS Textract Invoice Extraction Pipeline

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat&logo=python&logoColor=white)
![AWS Textract](https://img.shields.io/badge/AWS-Textract-FF9900?style=flat&logo=amazonaws&logoColor=white)
![Boto3](https://img.shields.io/badge/Boto3-SDK-232F3E?style=flat&logo=amazonaws&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-Workbench-FF4B4B?style=flat&logo=streamlit&logoColor=white)
![Pandas](https://img.shields.io/badge/Pandas-DataFrames-150458?style=flat&logo=pandas&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

A production-ready document intelligence pipeline that extracts structured data from PDF and image supplier invoices (commercial invoices and maritime bunker delivery notes) using **AWS Textract `AnalyzeExpense`**, with a built-in deterministic offline sample mode when AWS credentials are not configured. Extracted headers and line items are normalized via **Pydantic v2**, audited for exact `Decimal` arithmetic consistency and OCR confidence, and exported to ERP-ready **CSV** and **JSON** through a single-screen **Streamlit** workbench.

---

## Application Demo

### Demo 1 — Commercial Invoice Extraction & Auto-Verification

Standard B2B supplier invoice parsed with itemized unit pricing, GST reconciliation, and full-confidence verification:

![Commercial Invoice Extraction Demo](assets/Commercial_Invoice_Demo.png)

---

### Demo 2 — Maritime Bunker Delivery Note & Human-in-the-Loop Quality Check

Bunker Delivery Note (BDN) with maritime vessel metadata (`IMO`, port, barge), reconciled fuel totals, and plain-English review alerts for lower-confidence fields:

![Maritime Bunker Delivery Note Demo](assets/Maritime_Invoice_Demo.png)

---

### Demo 3 — Live AWS Textract Upload Mode

Switch to **Upload Document (Live AWS Textract)** to upload any custom `PDF`, `PNG`, or `JPG` supplier document (up to 10 MB) after configuring AWS credentials in `.env`:

![Live AWS Textract Upload Mode](assets/Live_Upload_Demo.png)

---

## Architecture

```mermaid
flowchart TD
    A["User (Streamlit UI - app.py)"] --> B["Document Loader (PDF / PNG / JPG)"]
    B --> C["Textract Client (Live AWS AnalyzeExpense or Offline Sample Mode)"]
    C --> D["Expense Parser & Normalizer"]
    D --> E["Arithmetic & Schema Validator"]
    E --> F["Structured Table & CSV/JSON Export"]
```

| Layer | Module | Responsibility |
| :--- | :--- | :--- |
| **UI / Workbench** | `app.py` | Compact 2-column Streamlit interface with mode switching (Offline Demo vs. Live AWS Textract), auto-trimmed document preview, plain-English validation banner, and 4 inspection tabs (`Invoice Details`, `Totals & Tax Check`, `Field Accuracy`, `JSON Export`). |
| **Configuration** | `src/config.py` | `AppSettings` (`pydantic-settings`) loading AWS credentials, region, S3 bucket, offline fallback flags, confidence thresholds, math tolerance, PDF render DPI, and upload size limits from `.env` / environment variables. |
| **Extraction & Rendering** | `src/extractor.py` | `TextractExpenseExtractor` wrapping `boto3` Textract `analyze_expense` (raw image bytes, multi-page PDF rendering via PyMuPDF, and S3 objects), shared Textract response parser, and parity-preserving offline mock provider. |
| **Validation & Guardrails** | `src/schemas.py` | Pydantic v2 models (`InvoiceDocument`, `LineItem`, `MathReconciliation`, `ReviewFlag`) handling flexible date parsing (`YYYY-MM-DD`, `YYYY.M.D`, `DD/MM/YYYY`), ISO currency/symbol extraction (`CNY`, `USD`, `SGD`, `EUR`, `$`, `€`, `£`, `¥`, `₹`), `Decimal` reconciliation checks, and confidence-based review flagging. |
| **Export & Formatting** | `src/exporter.py` | Serializes validated documents to pretty-printed JSON, RFC 4180 line-item CSV, multi-document summary ledger CSV, and Pandas DataFrames for UI rendering. |
| **Package Interface** | `src/__init__.py` | Re-exports public configuration, schema, extraction, and export primitives. |
| **Test Suite** | `tests/test_schemas.py` | 22 automated `pytest` tests verifying schema validation, dot/slash date parsing, ISO currency inference, arithmetic reconciliation, low-confidence review flags, offline sample extraction, live client injection, and CSV/JSON exports. |

---

## Setup

### 1. Create Virtual Environment & Install Dependencies

```bash
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows (PowerShell)
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
```

### 2. Launch the Streamlit Workbench

No AWS credentials are required to test the full pipeline with the bundled offline sample documents:

```bash
streamlit run app.py
```

Open `http://localhost:8501` in your browser, select **Demo Samples (Offline)** or **Upload Document (Live AWS Textract)**, and inspect or download the validated JSON and CSV outputs.

### 3. Run Unit Tests

```bash
python -m pytest -v
```

### 4. Optional: Run with Docker

```bash
docker build -t textract-invoice-pipeline .
docker run --rm -p 8501:8501 --env-file .env.example textract-invoice-pipeline
```

---

## Repository structure

```text
AWS_Textract_Analyze_Invoice/
├── app.py                              # Streamlit Document Intelligence Workbench
├── assets/
│   ├── Commercial_Invoice_Demo.png     # Commercial invoice extraction screenshot
│   ├── Maritime_Invoice_Demo.png       # Maritime BDN extraction & quality check screenshot
│   └── Live_Upload_Demo.png            # Live AWS Textract upload interface screenshot
├── samples/
│   ├── commercial_invoice.pdf          # Built-in commercial invoice sample
│   └── maritime_bunker_receipt.pdf     # Built-in maritime bunker delivery note sample
├── src/
│   ├── __init__.py                     # Public package exports
│   ├── config.py                       # Environment settings & guardrail thresholds
│   ├── extractor.py                    # AWS Textract AnalyzeExpense wrapper & offline fallback
│   ├── schemas.py                      # Pydantic v2 models, reconciliation & review flags
│   └── exporter.py                     # JSON, CSV, and Pandas DataFrame exporters
├── tests/
│   └── test_schemas.py                 # 22 pytest unit & pipeline integration tests
├── Dockerfile                          # Non-root production container image with healthcheck
├── pyproject.toml                      # Pytest configuration and Python path settings
├── requirements.txt                    # Pinned Python dependencies
├── .env.example                        # Environment variable template (no real secrets)
├── .gitignore                          # Excludes .env, .venv/, __pycache__/, and caches
└── README.md
```

---

## Configuration

Copy `.env.example` to `.env` and configure variables as needed (`.env` is gitignored and never committed):

| Variable | Default | Description |
| :--- | :--- | :--- |
| `AWS_ACCESS_KEY_ID` | `your_access_key_here` | IAM access key with `textract:AnalyzeExpense` permission (required for live AWS mode). |
| `AWS_SECRET_ACCESS_KEY` | `your_secret_key_here` | IAM secret key paired with `AWS_ACCESS_KEY_ID`. |
| `AWS_SESSION_TOKEN` | *(optional)* | Temporary AWS STS session token, if using federated/assumed-role credentials. |
| `AWS_DEFAULT_REGION` | `ap-southeast-1` | AWS region where Textract `AnalyzeExpense` is invoked. |
| `AWS_S3_BUCKET` | `your-invoice-documents-bucket` | Optional S3 bucket for direct `analyze_s3_object` document extraction. |
| `TEXTRACT_USE_MOCK_FALLBACK` | `true` | Automatically fall back to deterministic offline extraction when AWS credentials are absent. |
| `TEXTRACT_FORCE_MOCK_MODE` | `false` | Force offline sample extraction even when live AWS credentials exist in the environment. |
| `CONFIDENCE_THRESHOLD` | `85.0` | Minimum OCR confidence (%) for summary fields before flagging for review. |
| `LINE_ITEM_CONFIDENCE_THRESHOLD` | `80.0` | Minimum OCR confidence (%) for individual line items before flagging for review. |
| `MATH_TOLERANCE` | `0.02` | Allowed monetary rounding tolerance for line-item, subtotal, tax, and total reconciliation. |
| `PDF_RENDER_DPI` | `200` | DPI used by PyMuPDF when rendering PDF pages to PNG for OCR and preview. |
| `MAX_FILE_SIZE_MB` | `10` | Maximum accepted document upload size in megabytes. |

---

## About the Author

**Aniket Shirsat** - AI Engineer | Data Scientist | Generative AI  
🌐 [https://aniketdshirsat.com](https://aniketdshirsat.com) · 💼 [https://www.linkedin.com/in/aniketshirsatsg/](https://www.linkedin.com/in/aniketshirsatsg/)

---

## License

This project is licensed under the **MIT License**.
