# Guide

What comes after the [README](../README.md): your own fields, folders, e-invoices, the server and the settings.

## Set up a model

The examples below use these `model` and `options`. Any server with an OpenAI-compatible API works. For Ollama, oMLX and DeepSeek use [their own backends](LLM.md): through the OpenAI-compatible address a reasoning model may think for minutes before it answers.

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:8000/v1",
    api_key=None,     # set it for a hosted provider
    text_model="YOUR_MODEL",
    vision_model="",  # no vision model
)
options = ProcessOptions(llm=model, ocr={"fallbacks": []})
```

With `fallbacks` empty, no vision model is needed. If you set one, leave `ocr` out and it reads again the pages OCR is unsure of.

## Read the result

`result.status` is `succeeded`, `needs_review` or `failed`, and `result.review_reasons` says why a document needs a person. `result.document` can be `None`, and a field without a citation has no entry in `result.field_sources`:

```python
result = process_document("invoice.pdf", options)
print(result.status.value, result.review_reasons)

invoice = result.document
if invoice is not None:
    print(invoice.seller.name, invoice.total_amount, invoice.currency)

total = result.field_sources.get("total_amount")
if total is not None:
    print(total.page, total.quote)
```

The model has to quote its sources. Without the quoted lines, docket sends the document to review, so try your model on your own documents first.

## Check the output of another parser

`verify()` runs only the checks, without a model. Pass the fields, the quoted lines and the text of the page. Here the receipt says 18.08 and the parser 18.80:

```python
from docket import verify

page = "Corner Cafe\n2026-01-15\nTotal 18.08 EUR"

receipt = {
    "merchant_name": "Corner Cafe",
    "transaction_date": "2026-01-15",
    "total_amount": 18.80,
    "currency": "EUR",
    "field_locations": {
        "merchant_name": {"page": 1, "quote": "Corner Cafe"},
        "transaction_date": {"page": 1, "quote": "2026-01-15"},
        "total_amount": {"page": 1, "quote": "Total 18.08 EUR"},
    },
}

result = verify(receipt, page, document_type="receipt")
print(result.status.value)
print(result.review_reasons[0])
```

```text
needs_review
validation error: total_amount — cited line 'Total 18.08 EUR' states 18.08, but total_amount=18.80
```

With `18.08` the status is `succeeded`.

## Extract your own fields with a Pydantic model

Pass a model instead of using a built-in document type. This uses the `model` from the start of this page:

```python
from pydantic import BaseModel


class OrderSummary(BaseModel):
    seller: str
    order_total: float


options = ProcessOptions(llm=model, ocr={"fallbacks": []}, schema_model=OrderSummary)
print(process_document("invoice.pdf", options).document)
```

To add citations, keywords and your own checks, [register it as a document type](../examples/custom_document_type.py).

## Process a folder of receipts

```python
from docket import BatchOptions, process_batch

options = ProcessOptions(llm=model, ocr={"fallbacks": []})
batch = process_batch("scans/", options, BatchOptions(recursive=True, checkpoint="scans.jsonl"))
print(batch.succeeded, batch.needs_review, batch.failed)
```

Run it again with the same checkpoint and finished documents are skipped. To write a CSV, see [`batch_to_csv.py`](../examples/batch_to_csv.py).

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

To create one, call `export_document(result, "xrechnung-ubl").content`. It refuses documents that need review. XRechnung and Peppol also require data that paper invoices rarely print, such as electronic addresses, so [your code has to add it](../examples/export_einvoice.py). Run `docket einvoice fetch` once before validating Peppol or Factur-X.

Facturae output is not checked against the official Spanish schema.

## Run it as a server

`docket-api` starts the HTTP API. It has a review page for flagged documents, spots a document it has read before, and can call your webhook when a job ends. See [Running docket on a server](DEPLOYMENT.md) and the [API client example](../examples/api_client.sh).

## Configuration

There is no default model or provider. Choose them in code, as above, or with environment variables, which the command line and HTTP API also read:

| Variable | Default | What it does |
|---|---|---|
| `DOCKET_LLM_PROVIDER` | none, required | `openai` for any OpenAI-compatible server, `ollama`, `omlx` or `deepseek`. [Details](LLM.md) |
| `DOCKET_LLM_BASE_URL` | `https://api.openai.com/v1` | Address of the `openai` server |
| `DOCKET_LLM_API_KEY` | none | Its key, if it needs one |
| `DOCKET_TEXT_MODEL` | none, required | Model for classification and extraction |
| `DOCKET_VISION_MODEL` | none | Model that re-reads pages OCR could not |
| `DOCKET_OCR_LANGUAGES` | `en` | Languages on the scans, such as `en,de` |
| `DOCKET_OCR_FALLBACKS` | `vlm` | Empty turns the vision model off |
| `DOCKET_OCR_SECOND_READING` | none | A second OCR engine, such as `paddle`, that checks every scanned page. Slower |

All settings, including the TOML file: [docket.example.toml](../docket.example.toml).
