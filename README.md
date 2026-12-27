# docket — Invoice and receipt OCR for Python with Ollama

Turn PDF invoices and receipt photos into JSON, then check each amount against the line it came from. Export invoices that pass the checks as XRechnung, UBL or Peppol BIS Billing XML.

![Docket Desktop showing a scanned receipt beside extracted fields](https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-desktop-promo.png)

[Review a receipt in Docket Desktop](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md) · Python 3.10+ · Open source (Apache 2.0)

---

## Quick start

Check a receipt without an LLM, OCR engine or API key. The receipt says €18.08. The first pass swaps the last two digits.

```bash
python -m pip install docket-idp
python - <<'PYTHON'
from docket import verify

page = "Corner Cafe\n2026-01-15\nTotal 18.08 EUR"
fields = ["merchant_name", "transaction_date", "total_amount"]
receipt = {
    "merchant_name": "Corner Cafe",
    "transaction_date": "2026-01-15",
    "currency": "EUR",
    "field_locations": {
        field: {"page": 1, "quote": line}
        for field, line in zip(fields, page.splitlines())
    },
}
for total in (18.80, 18.08):
    receipt["total_amount"] = total
    result = verify(receipt, page, document_type="receipt")
    print(f"{total:.2f}", result.status.value)
PYTHON
```

```text
18.80 needs_review
18.08 succeeded
```

Already have an invoice or receipt parser? Pass its fields, citations and source text to `verify()`. Read `result.review_reasons` for the failed checks.

## Extract invoice data with Ollama

Start Ollama, replace `YOUR_MODEL` with a local text model you’ve pulled and put `invoice.pdf` in the current directory. Scans need Tesseract. This example disables the vision fallback.

```bash
export DOCKET_TEXT_MODEL="YOUR_MODEL"
export DOCKET_OCR_FALLBACKS=""
docket process invoice.pdf
```

The JSON includes extracted fields, source quotes and review reasons. In [this sample invoice](https://github.com/KazKozDev/docket/blob/master/eval/results/zugferd_pdf_results/zf_zugferd_2p0_BASIC_Taxifahrt.pdf.result.json), the total matches page 2, but the seller’s VAT number fails its checksum. Docket flags the invoice for review and blocks XML export.

Hosted endpoints and Ollama `:cloud` models can receive document text and, with vision enabled, page images. See [model setup](https://github.com/KazKozDev/docket/blob/master/docs/LLM.md) and [configuration](https://github.com/KazKozDev/docket/blob/master/docket.example.toml).

## Extract invoice data in Python

```python
from docket import process_document

result = process_document("invoice.pdf")
print(result.status.value, result.review_reasons)
print(result.field_sources.get("total_amount"))
```

Check critical fields even after `succeeded`. In the [European PDF benchmark](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md), 3 of 9 documents that passed without review still had a wrong field.

## Batch processing and e-invoices

- [Convert a folder to CSV](https://github.com/KazKozDev/docket/blob/master/examples/batch_to_csv.py) with `docket batch scans/ --recursive --format csv --output results.csv`. Rerun to resume.
- [Export and validate XML](https://github.com/KazKozDev/docket/blob/master/examples/export_einvoice.py) for XRechnung, UBL, Peppol or Factur-X. Run `docket formats` for all targets.
- [Review invoices and receipts on macOS](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md) and export approved records to XLSX, CSV or JSON.

[More examples](https://github.com/KazKozDev/docket/tree/master/examples) · [HTTP API](https://github.com/KazKozDev/docket/blob/master/docs/openapi.json) · [Docker](https://github.com/KazKozDev/docket/blob/master/examples/docker-compose.yml)

---

<div align="center">

[![Tests](https://github.com/KazKozDev/docket/actions/workflows/ci.yml/badge.svg)](https://github.com/KazKozDev/docket/actions) [![Python](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square)](https://pypi.org/project/docket-idp/) [![License](https://img.shields.io/badge/License-Apache--2.0-blue?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE)

[Issues](https://github.com/KazKozDev/docket/issues) · [CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/docket/blob/master/docs/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/docket/blob/master/LICENSE) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
