# docket — Invoice and receipt OCR library for Python

Turn PDF invoices and receipt photos into typed Python objects, with the source line for each key field.

A model you choose reads the document. Plain Python then checks totals, dates and tax numbers against the page and flags what does not add up.

<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-demo.gif" alt="Docket compares a parsed receipt total of 18.80 with the printed 18.08 and marks it needs_review, then reads 734.23 from a German invoice and shows the line it came from" width="820">

```bash
pip install docket-idp
```

```python
result = process_document("invoice.pdf")
result.document.total_amount                 # 734.23
result.field_sources["total_amount"].quote   # 'Gesamtbetrag: 734,23 EUR'
```

Your own model, local or hosted · Checks work without a model · Open source (Apache 2.0)

---

## Quick start

See the checks work before you set up a model. This needs only Python 3.10 or newer. The receipt says 18.08, and the first pass swaps the last two digits:

```bash
pip install docket-idp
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
    result = verify({**receipt, "total_amount": total}, page, document_type="receipt")
    print(f"{total:.2f}", result.status.value, *result.review_reasons)
PYTHON
```

```text
18.80 needs_review validation error: total_amount — cited line 'Total 18.08 EUR' states 18.08, but total_amount=18.80
18.08 succeeded
```

`verify()` works on the output of any parser you already have: pass its fields, the quoted lines and the page text.

## Extract data from an invoice PDF or scan

Point docket at any server with an OpenAI-compatible API, on your machine or at a provider. Replace the address and `YOUR_MODEL` with yours. Scans and photos also need [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html).

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:8000/v1",
    api_key=None,     # set it for a hosted provider
    text_model="YOUR_MODEL",
    vision_model="",  # no vision model
)
options = ProcessOptions(llm=model, ocr={"fallbacks": []})

result = process_document("invoice.pdf", options)
print(result.status.value, result.review_reasons)

invoice = result.document
if invoice is not None:
    print(invoice.seller.name, invoice.total_amount, invoice.currency)

total = result.field_sources.get("total_amount")
if total is not None:
    print(total.page, total.quote)
```

For the [German invoice scan](https://github.com/KazKozDev/docket/blob/master/eval/golden_dataset/invoice_de_scan.jpg) in this repository, the [saved result](https://github.com/KazKozDev/docket/blob/master/eval/results/golden_results/invoice_de_scan.jpg.result.json) gives:

```text
succeeded []
Nordlicht Bürobedarf GmbH 734.23 EUR
1 Gesamtbetrag: 734,23 EUR
```

Docket recognises invoices, credit notes, receipts, purchase orders, bank statements, waybills and contracts.

## Extract your own fields with a Pydantic model

Pass a model instead of using a built-in document type. This continues the example above:

```python
from pydantic import BaseModel


class OrderSummary(BaseModel):
    seller: str
    order_total: float


options = ProcessOptions(llm=model, ocr={"fallbacks": []}, schema_model=OrderSummary)
print(process_document("invoice.pdf", options).document)
```

To add citations, keywords and your own checks, [register it as a document type](https://github.com/KazKozDev/docket/blob/master/examples/custom_document_type.py).

## Process a folder of receipts

```python
from docket import BatchOptions, process_batch

options = ProcessOptions(llm=model, ocr={"fallbacks": []})
batch = process_batch("scans/", options, BatchOptions(recursive=True, checkpoint="scans.jsonl"))
print(batch.succeeded, batch.needs_review, batch.failed)
```

Run it again with the same checkpoint and finished documents are skipped. To write a CSV, see [`batch_to_csv.py`](https://github.com/KazKozDev/docket/blob/master/examples/batch_to_csv.py).

## Create and validate XRechnung, Peppol and Factur-X

Check an e-invoice you received or are about to send. No model is involved, but it needs `pip install "docket-idp[einvoice]"`:

```python
from docket import validate_einvoice

report = validate_einvoice("invoice.xml")
print(report.valid)
for issue in report.errors:
    print(issue.code, issue.message)
```

An XRechnung without its buyer reference gives:

```text
False
BR-DE-15 [BR-DE-15] Das Element "Buyer reference" (BT-10) muss übermittelt werden.
```

To create one, call `export_document(result, "xrechnung-ubl").content`. It refuses documents that need review. XRechnung and Peppol also require data that paper invoices rarely print, such as electronic addresses, so [your code has to add it](https://github.com/KazKozDev/docket/blob/master/examples/export_einvoice.py). Run `docket einvoice fetch` once before validating Peppol or Factur-X.

## How it works

```text
PDF, photo → text layer or OCR → document type → model: fields + quoted lines → checks → succeeded / needs_review
```

The checks cover arithmetic to the cent, dates, IBAN and VAT check digits, whether bank and tax numbers and the currency match the page, and whether each quoted line is on the page and states that value. If OCR is unsure of a page, a vision model can read it again.

The same engine runs from the shell with `docket process invoice.pdf`, as an [HTTP API](https://github.com/KazKozDev/docket/blob/master/examples/api_client.sh) with `docket-api` ([on a server](https://github.com/KazKozDev/docket/blob/master/docs/DEPLOYMENT.md)), and in a [macOS app](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md) you build from source.

The server has a review page for flagged documents, spots a document it has read before, and can call your webhook when a job ends.

## Configuration

There is no default model or provider. Choose them in code, as above, or with environment variables, which the command line and HTTP API also read:

| Variable | Default | What it does |
|---|---|---|
| `DOCKET_LLM_PROVIDER` | none, required | `openai` for any OpenAI-compatible server, `ollama`, `omlx` or `deepseek`. [Details](https://github.com/KazKozDev/docket/blob/master/docs/LLM.md) |
| `DOCKET_LLM_BASE_URL` | `https://api.openai.com/v1` | Address of the `openai` server |
| `DOCKET_LLM_API_KEY` | none | Its key, if it needs one |
| `DOCKET_TEXT_MODEL` | none, required | Model for classification and extraction |
| `DOCKET_VISION_MODEL` | none | Model that re-reads pages OCR could not |
| `DOCKET_OCR_LANGUAGES` | `en` | Languages on the scans, such as `en,de` |
| `DOCKET_OCR_FALLBACKS` | `vlm` | Empty turns the vision model off |
| `DOCKET_OCR_SECOND_READING` | none | A second OCR engine, such as `paddle`, that checks every scanned page. Slower |

All settings, including the TOML file: [docket.example.toml](https://github.com/KazKozDev/docket/blob/master/docket.example.toml).

**Where your documents go:** to the model you choose. With a model running on your machine, they stay there. A hosted one receives the document text and, if you use a vision model, page images.

## Limitations

- **`succeeded` is not a guarantee.** On 17 photographed Portuguese receipts docket had not seen, 2 of the 8 that passed without review had a wrong field (8 of 14 on an earlier set, before the checks were improved). All 17 totals were right. Of 28 sample European PDFs, none of the 6 that pass is wrong, but the checks were improved on them. A misread name that is copied faithfully from the page passes too. See the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md).
- **Phone photos of receipts are harder.** On 50 other receipts, 48 totals were right and 38 documents went to review, 12 of them with nothing wrong.
- **The model has to quote its sources.** Without the quoted lines, docket sends the document to review. Try your model on your own documents first.
- **A local model is slower.** On an M1 Max with 32 GB, `Qwen4-35B-A3B` took about 75 seconds for a photographed receipt. DeepSeek's API took 15.
- **Facturae output is not checked** against the official Spanish schema.
- **Windows is untested.** CI runs on Linux.

---

<div align="center">

<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-wordmark-animated.svg" alt="Docket" width="160">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) [![CI](https://img.shields.io/github/actions/workflow/status/KazKozDev/docket/ci.yml?branch=master&style=flat-square&label=CI)](https://github.com/KazKozDev/docket/actions/workflows/ci.yml) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square&logo=python&logoColor=fff)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![License](https://img.shields.io/badge/License-Apache--2.0-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square&color=333)](https://pypi.org/project/docket-idp/)

[Issues](https://github.com/KazKozDev/docket/issues) · [CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/docket/blob/master/docs/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/docket/blob/master/LICENSE) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [Examples](https://github.com/KazKozDev/docket/tree/master/examples) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
