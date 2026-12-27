# docket — Invoice and receipt OCR for Python with Ollama

Turn PDF invoices and receipt photos into JSON, then check each amount against the line it came from. Export invoices that pass the checks as XRechnung, UBL or Peppol BIS Billing XML.

```bash
python -m pip install docket-idp
```

![Docket Desktop showing a scanned receipt beside extracted fields](https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-desktop-promo.png)

[Review a receipt in Docket Desktop](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md) · Python 3.10+ · Open source (Apache 2.0)

---

## Quick start

Try the checks on a receipt you already parsed. This example runs without a model, API key or OCR engine. The printed total is €18.08. The first pass swaps the last two digits. The second uses the printed amount.

```bash
python -m pip install docket-idp
python - <<'PYTHON'
from docket import verify

page = "Corner Cafe\n2026-01-15\nTotal 18.08 EUR"
for total in (18.80, 18.08):
    receipt = {
        "merchant_name": "Corner Cafe",
        "transaction_date": "2026-01-15",
        "currency": "EUR",
        "total_amount": total,
        "field_locations": {
            "merchant_name": {"page": 1, "quote": "Corner Cafe"},
            "transaction_date": {"page": 1, "quote": "2026-01-15"},
            "total_amount": {"page": 1, "quote": "Total 18.08 EUR"},
        },
    }
    result = verify(receipt, page, document_type="receipt")
    print(f"{total:.2f}", result.status.value)
PYTHON
```

```text
18.80 needs_review
18.08 succeeded
```

Read `result.review_reasons` to see which check failed. If you already have an invoice parser or receipt parser, pass its output and the original page text to `verify()` in the same way.

## Extract invoice data with Ollama

For local invoice OCR, start Ollama and replace `YOUR_MODEL` with the name of a local text model you have pulled. Put a PDF named `invoice.pdf` in the current directory. Install Tesseract for scans. This example disables the vision fallback.

The model receives document text and, when vision is enabled and used, page images. Hosted endpoints and Ollama `:cloud` models can send that content off your machine.

```bash
export DOCKET_TEXT_MODEL="YOUR_MODEL"
export DOCKET_OCR_FALLBACKS=""
docket process invoice.pdf
```

The CLI prints JSON. In this [sample invoice result](https://github.com/KazKozDev/docket/blob/master/eval/results/zugferd_pdf_results/zf_zugferd_2p0_BASIC_Taxifahrt.pdf.result.json), the total matches the line on page 2. The seller's VAT number fails its checksum, so the invoice still needs review.

```json
{
  "status": "needs_review",
  "document_type": "invoice",
  "extracted": {
    "invoice_number": "TX-471102",
    "issue_date": "2018-10-30",
    "total_amount": 18.08,
    "currency": "EUR"
  },
  "field_sources": {
    "total_amount": {"page": 2, "quote": "Zahlbetrag | 18,08", "status": "verified", "match": "exact"}
  },
  "review_reasons": [
    "validation error: seller.tax_ids[0] — 'DE123456789' fails its country's VAT checksum"
  ]
}
```

For `docket process`, exit codes are `0` for success, `1` for review, `2` for failure and `3` for a configuration error.

### Extract invoice data in Python

With the same model settings, check the status before passing a typed document to your accounting code.

```python
from docket import DocumentStatus, ProcessOptions, process_document

result = process_document("invoice.pdf", ProcessOptions(document_type="invoice"))
if result.status == DocumentStatus.SUCCEEDED:
    print(result.document)
    print(result.field_sources.get("total_amount"))
else:
    print(result.status.value, result.review_reasons)
```

Run `docket schemas list` to see the seven built-in schemas for invoices, receipts, contracts, credit notes, purchase orders, bank statements and waybills. The [examples](https://github.com/KazKozDev/docket/tree/master/examples) show how to add a schema or OCR backend.

## Convert a folder of invoices and receipts to CSV

```bash
docket batch scans/ --recursive --workers 4 --format csv --output results.csv
```

Open `results.csv` for document summaries and `results.line_items.csv` for individual purchases. Rerun the command after an interruption to reuse completed results from `results.checkpoint.jsonl`. A failed document does not stop the batch. Use `--format jsonl` for full results.

## Export and validate XRechnung, UBL and Peppol invoices

To turn a supplier PDF into XRechnung XML for your records, install the validator and download the official rules.

```bash
pip install "docket-idp[einvoice]"
docket einvoice fetch
docket process invoice.pdf --document-type invoice --export xrechnung-ubl --validate-export -o invoice.xml
```

Run `docket formats` for all targets, including XRechnung CII, Factur-X XML and Facturae. Docket refuses export when a result needs review or the target format cannot represent the invoice faithfully. Conversion does not issue a legal e-invoice on the supplier's behalf.

## How it works

1. **Read the page.** Docket uses the PDF text layer when available. For scans, it defaults to Tesseract. PaddleOCR and Docling are optional.
2. **Identify the document.** Keyword rules and a TF-IDF classifier run first. A text model handles uncertain cases.
3. **Extract fields.** The LLM fills the document schema and cites the source lines for extracted values. A matching vendor template can handle invoice extraction without a model call.
4. **Check the result.** Docket compares values with quoted lines and checks arithmetic, dates, IBANs and VAT numbers. With vision enabled, it can retry poor OCR or failed checks using the page image.

For human-in-the-loop review, [Docket Desktop](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md) shows invoices and receipts beside their extracted fields. Correct and approve each document before exporting to XLSX, CSV or JSON.

## Configuration

Run `docket config show` to inspect settings. The CLI reads `./docket.toml` by default. Environment variables override the file, and CLI flags take precedence. See the [example configuration](https://github.com/KazKozDev/docket/blob/master/docket.example.toml) and [model setup guide](https://github.com/KazKozDev/docket/blob/master/docs/LLM.md) for Ollama, vLLM, llama.cpp and LM Studio.

| Environment variable | Default | Purpose |
|---|---|---|
| `DOCKET_LLM_PROVIDER` | `ollama` | `ollama` or `openai` for an OpenAI-compatible endpoint |
| `DOCKET_TEXT_MODEL` / `DOCKET_VISION_MODEL` | unset | Extraction model (required) / page-image model |
| `DOCKET_LLM_STRUCTURED_OUTPUT` | `json_schema` | Send the schema to OpenAI-compatible servers for constrained decoding, or `json_object` |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server URL |
| `DOCKET_LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible API URL |
| `DOCKET_LLM_API_KEY` | unset | Key for the OpenAI-compatible API |
| `DOCKET_OCR_BACKEND` / `DOCKET_OCR_FALLBACKS` | `auto` / `vlm` | Primary OCR / fallback chain |
| `DOCKET_OCR_LANGUAGES` | `en` | Comma-separated language codes, e.g. `en,de` |
| `DOCKET_MIN_SOURCE_CONFIDENCE` | `0.8` | Minimum OCR confidence for cited key fields |
| `DOCKET_CONFIG` | unset | Path to a TOML file |

## Requirements

- Python 3.10+ on macOS or Linux. CI runs Python 3.10–3.12 on Ubuntu.
- For extraction, configure a text model. Set `DOCKET_VISION_MODEL` for the default vision fallback or disable it as shown above.
- For scans and photos, put Tesseract on `PATH` or install an optional OCR backend. For example, install `docket-idp[paddle]` and pass `--ocr-backend paddle`.

## Limitations

- Check critical fields even when the status is `succeeded`. In the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md), the checks caught all 97 planted mistakes after tuning. On 28 European sample PDFs, 3 of the 9 invoices that passed without review still had a wrong field.
- A vision model can change digits to make totals agree.
- Windows is untested. The macOS desktop build is unsigned and unnotarized. Use the CLI or Python library for contracts and e-invoice tools.

<details>
<summary>Desktop app, extras, HTTP API and development</summary>

### Desktop app

From a checkout, install the separate package with `python -m pip install -e . -e apps/desktop` and run `docket-desktop`. It imports PDF/images, supports correction and approval, and exports approved data as XLSX, CSV or JSON. See the [desktop guide](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md).

### Extras

`docket-idp[api]` adds the HTTP service. Use `[photo]` for photo cropping and `[paddle]` or `[docling]` for additional OCR backends. The `[review]` extra adds the persistent review queue. See [`pyproject.toml`](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) for the full list.

### HTTP API and Docker

From a checkout, use the Ollama settings above. On Linux, add `--add-host=host.docker.internal:host-gateway` after `docker run`.

```bash
export DOCKET_API_KEY="$(openssl rand -hex 32)"
docker build -t docket .
docker run -d -p 127.0.0.1:8000:8000 -e DOCKET_API_KEY -e DOCKET_TEXT_MODEL -e DOCKET_OCR_FALLBACKS= docket

# Once the API is ready, submit a PDF.
curl -H "Authorization: Bearer $DOCKET_API_KEY" -F file=@invoice.pdf localhost:8000/process
```

The image looks for Ollama at `host.docker.internal:11434`. See the [OpenAPI specification](https://github.com/KazKozDev/docket/blob/master/docs/openapi.json) for endpoints and responses.

### Development

```bash
git clone https://github.com/KazKozDev/docket.git && cd docket
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]" && pytest
```

</details>

---

<div align="center">

[![Tests](https://github.com/KazKozDev/docket/actions/workflows/ci.yml/badge.svg)](https://github.com/KazKozDev/docket/actions) [![Python](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square)](https://pypi.org/project/docket-idp/) [![License](https://img.shields.io/badge/License-Apache--2.0-blue?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE)

[Issues](https://github.com/KazKozDev/docket/issues) · [CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/docket/blob/master/docs/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/docket/blob/master/LICENSE) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
