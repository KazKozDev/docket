# docket

[![PyPI](https://img.shields.io/pypi/v/docket-idp)](https://pypi.org/project/docket-idp/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://pypi.org/project/docket-idp/)
[![CI](https://github.com/KazKozDev/docket/actions/workflows/ci.yml/badge.svg)](https://github.com/KazKozDev/docket/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/KazKozDev/docket/blob/master/LICENSE)

**Invoice and receipt OCR library for Python.**

Docket turns PDFs, scans and photos of business documents into typed Pydantic objects. A language model you choose extracts the fields and quotes the line each one came from. Docket checks the values against those lines and flags doubtful documents for review.

With a [model configured](#choose-a-model):

```python
from docket import process_document

result = process_document("invoice.pdf")

result.status.value                            # 'succeeded' or 'needs_review'
result.document.total_amount                   # 734.23
result.field_sources["total_amount"].quote     # 'Gesamtbetrag: 734,23 EUR'
```

## Features

- **Seven document types:** invoices, credit notes, receipts, purchase orders, bank statements, waybills and contracts, or your own Pydantic model.
- **A source for each key field:** page, quoted line and, when available, its position on the page.
- **Checks in plain Python:** arithmetic to the cent, dates, IBAN and VAT check digits, and whether the quoted line states the value.
- **Any model:** run one locally, use a hosted provider, or write your own backend.
- **E-invoices:** export to XRechnung, Peppol, UBL, Factur-X and Facturae, and validate all but Facturae against the official rules.
- **Batches:** process a folder, resume after an interruption, write CSV or JSON.
- **Fully typed**, with a command line and an HTTP API included.

## Installation

```bash
pip install docket-idp
```

Docket needs Python 3.10 or newer. Scans and photos also need [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html). PDFs with a text layer do not.

Optional extras:

| Extra | Adds |
|---|---|
| `docket-idp[einvoice]` | E-invoice validation and Factur-X PDFs |
| `docket-idp[photo]` | Cropping and flattening of phone photos |
| `docket-idp[paddle]` | PaddleOCR |
| `docket-idp[docling]` | Docling layout and tables |
| `docket-idp[review]` | Review queue in SQLite; add `[postgres]` for PostgreSQL |
| `docket-idp[api]` | HTTP API |

## Usage

### Choose a model

Docket ships no model and picks none for you. Point it at any server with an OpenAI-compatible API, on your machine or at a provider:

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:8000/v1",
    api_key=None,          # set it for a hosted provider
    text_model="YOUR_MODEL",
    vision_model="",       # optional: re-reads pages OCR could not
)
options = ProcessOptions(llm=model, ocr={"fallbacks": []})

result = process_document("invoice.pdf", options)
```

Leave `ocr` out if you set a vision model. You can also set the model once through [environment variables or a TOML file](https://github.com/KazKozDev/docket/blob/master/docket.example.toml).

A local model keeps your documents on your machine. A hosted one receives their text and, with a vision model, page images.

### Read the result

```python
if result.needs_review:
    print(result.review_reasons)

invoice = result.document
if invoice is not None:
    print(invoice.seller.name, invoice.total_amount, invoice.currency)

for field, source in result.field_sources.items():
    print(field, source.page, source.quote)
```

`result.document` is `None` when extraction fails. `result.model_dump_json()` gives the whole result as JSON.

### Extract your own fields

```python
from pydantic import BaseModel


class OrderSummary(BaseModel):
    seller: str
    order_total: float


options = ProcessOptions(llm=model, ocr={"fallbacks": []}, schema_model=OrderSummary)
result = process_document("invoice.pdf", options)
```

### Check data you already have

`verify()` runs the checks on the output of any parser, without a model:

```python
from docket import verify

page = "Corner Cafe\n2026-01-15\nTotal 18.08 EUR"
receipt = {
    "merchant_name": "Corner Cafe",
    "transaction_date": "2026-01-15",
    "total_amount": 18.80,  # the receipt says 18.08
    "currency": "EUR",
    "field_locations": {
        "merchant_name": {"page": 1, "quote": "Corner Cafe"},
        "transaction_date": {"page": 1, "quote": "2026-01-15"},
        "total_amount": {"page": 1, "quote": "Total 18.08 EUR"},
    },
}
result = verify(receipt, page, document_type="receipt")
print(result.status.value, *result.review_reasons)
```

```text
needs_review validation error: total_amount — cited line 'Total 18.08 EUR' states 18.08, but total_amount=18.80
```

### Process a folder

```python
from docket import BatchOptions, process_batch

batch = process_batch("scans/", options, BatchOptions(recursive=True, checkpoint="scans.jsonl"))
print(batch.succeeded, batch.needs_review, batch.failed)
```

Run it again with the same checkpoint and finished documents are skipped.

### Validate and export e-invoices

```python
from docket import export_document, validate_einvoice

report = validate_einvoice("invoice.xml")
print(report.valid, [issue.code for issue in report.errors])

xml = export_document(result, "xrechnung-ubl").content
```

`export_document()` raises `ExportError` for a document that needs review. XRechnung and Peppol also require data that paper invoices rarely print, such as electronic addresses, so your code has to add it. Run `docket einvoice fetch` once before validating Peppol or Factur-X.

### Command line

```bash
docket process invoice.pdf
docket batch scans/ --recursive --format csv --output results.csv
docket validate-einvoice invoice.xml
```

## Accuracy

`succeeded` means the checks passed, not that every field is right. On 28 sample European PDFs, 3 of the 9 that passed without review still had a wrong field. On 50 photographed Portuguese receipts, 47 totals were right and 31 documents went to review. See the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md).

Results depend on the model. It has to quote the source line of each key field, or the document goes to review, so test yours on your own documents first.

## Documentation

- [Examples](https://github.com/KazKozDev/docket/tree/master/examples)
- [Language models](https://github.com/KazKozDev/docket/blob/master/docs/LLM.md)
- [Architecture](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md)
- [API stability](https://github.com/KazKozDev/docket/blob/master/docs/API_STABILITY.md)
- [HTTP API schema](https://github.com/KazKozDev/docket/blob/master/docs/openapi.json)
- [macOS app](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md)
- [Security](https://github.com/KazKozDev/docket/blob/master/docs/SECURITY.md)
- [Changelog](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md)

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) and the [issue tracker](https://github.com/KazKozDev/docket/issues).

## License

[MIT](https://github.com/KazKozDev/docket/blob/master/LICENSE). The bundled e-invoice validation files keep their own licenses, listed in [NOTICE](https://github.com/KazKozDev/docket/blob/master/NOTICE).
