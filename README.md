# docket — Invoice and receipt OCR for Python with Ollama

Turn PDF invoices and receipt photos into JSON, with the source line for each key field.

An LLM extracts the fields. Plain Python then checks them against the page, and flags documents that fail for a person to review.

```bash
pip install docket-idp
```

![Docket Desktop showing a photographed receipt beside its extracted fields](https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-desktop-promo.png)

Python library, CLI, HTTP API and macOS app · Works with Ollama, vLLM or a hosted API · Open source (Apache 2.0)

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

`verify()` also works on the output of a parser you already have: pass its fields, the quoted lines and the page text.

## Extract data from an invoice PDF or scan

You need [Ollama](https://ollama.com) with a text model you have pulled. Scans and photos also need [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html). Replace `YOUR_MODEL`, then point docket at your file:

```bash
export DOCKET_TEXT_MODEL="YOUR_MODEL"
export DOCKET_OCR_FALLBACKS=""   # no vision model
docket process invoice.pdf --output result.json
```

The same in Python:

```python
from docket import process_document

result = process_document("invoice.pdf")
total = result.field_sources.get("total_amount")
print(result.status.value, result.review_reasons)
print(result.extracted["total_amount"] if result.extracted else None, total and (total.page, total.quote))
```

For the [German invoice scan](https://github.com/KazKozDev/docket/blob/master/eval/golden_dataset/invoice_de_scan.jpg) in this repository, the [saved result](https://github.com/KazKozDev/docket/blob/master/eval/results/golden_results/invoice_de_scan.jpg.result.json) gives:

```text
succeeded []
734.23 (1, 'Gesamtbetrag: 734,23 EUR')
```

Docket also reads credit notes, purchase orders, bank statements, waybills and contracts, or [your own Pydantic model](https://github.com/KazKozDev/docket/blob/master/examples/custom_document_type.py).

## Convert a folder of receipts to CSV

```bash
docket batch scans/ --recursive --format csv --output results.csv
```

You get one row per document in `results.csv` and the items in `results.line_items.csv`. Run the same command after an interruption and it continues where it stopped.

## Create and validate XRechnung, Peppol and Factur-X

Check an e-invoice you received or are about to send. No model is involved:

```bash
pip install "docket-idp[einvoice]"
docket validate-einvoice invoice.xml
```

An XRechnung without its buyer reference fails with exit code 2 (output trimmed):

```text
INVALID  invoice.xml  ubl-invoice  profile=xrechnung
  xsd        ubl-2.1/xsd/maindoc/UBL-Invoice-2.1.xsd  passed
  schematron en16931/EN16931-UBL-validation.xslt  passed
  schematron xrechnung/XRechnung-UBL-validation.xsl  failed
  [fatal] BR-DE-15 [BR-DE-15] Das Element "Buyer reference" (BT-10) muss übermittelt werden.
```

To turn a PDF into XML, use `docket process invoice.pdf --export xrechnung-ubl --validate-export`. `docket formats` lists the other targets. Peppol and Factur-X rules are downloaded once with `docket einvoice fetch`.

XRechnung and Peppol require electronic addresses, and XRechnung a buyer reference. Paper invoices rarely print these, so [your code has to add them](https://github.com/KazKozDev/docket/blob/master/examples/export_einvoice.py).

## Review documents on macOS or over HTTP

- **[Docket Desktop](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md)** shows the original beside the fields and exports what you approve to Excel, CSV or JSON. Run it from source; there is no signed download.
- **HTTP API:** `pip install "docket-idp[api]"`, then `docket-api`. See the [curl examples](https://github.com/KazKozDev/docket/blob/master/examples/api_client.sh), [OpenAPI schema](https://github.com/KazKozDev/docket/blob/master/docs/openapi.json) and [Docker Compose file](https://github.com/KazKozDev/docket/blob/master/examples/docker-compose.yml). On localhost it accepts any request. To listen on another address, set `DOCKET_API_KEY`.

## How it works

```text
PDF, photo → text layer or OCR → document type → LLM: fields + quoted lines → checks → succeeded / needs_review
```

The checks cover arithmetic to the cent, dates, IBAN and VAT check digits, and whether each quoted line exists on the page and states that value. If OCR is unsure of a page, a vision model can read it again.

## Configuration

| Variable | Default | What it does |
|---|---|---|
| `DOCKET_TEXT_MODEL` | none, required | Model for classification and extraction |
| `DOCKET_VISION_MODEL` | none | Model that re-reads pages OCR could not |
| `DOCKET_LLM_PROVIDER` | `ollama` | `openai` for any OpenAI-compatible server |
| `DOCKET_LLM_BASE_URL` | `https://api.openai.com/v1` | Address of that server |
| `DOCKET_LLM_API_KEY` | none | Its key, if it needs one |
| `DOCKET_OCR_LANGUAGES` | `en` | Languages on the scans, such as `en,de` |
| `DOCKET_OCR_FALLBACKS` | `vlm` | Empty turns the vision model off |

All settings, including the TOML file: [docket.example.toml](https://github.com/KazKozDev/docket/blob/master/docket.example.toml). Recipes for vLLM, llama.cpp and LM Studio: [language models](https://github.com/KazKozDev/docket/blob/master/docs/LLM.md).

**Where your documents go:** to the model you choose. With a model running on your machine, they stay there. A hosted API or an Ollama `:cloud` model receives the document text and, with a vision model, page images.

## Limitations

- **`succeeded` is not a guarantee.** On 28 sample European PDFs, 3 of the 9 that passed without review still had a wrong field. A misread name that is copied faithfully from the page passes too. See the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md).
- **Phone photos of receipts are harder.** On 50 Portuguese receipts, 47 totals were right and 31 documents went to review.
- **The model has to quote its sources.** On a two-page test invoice, `gemma4:31b-mlx` got the amounts right but returned no quotes, so docket sent the invoice to review. Try your model on your own documents first.
- **Facturae output is not checked** against the official Spanish schema.
- **Windows is untested.** CI runs on Linux.

---

<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) [![CI](https://img.shields.io/github/actions/workflow/status/KazKozDev/docket/ci.yml?branch=master&style=flat-square&label=CI)](https://github.com/KazKozDev/docket/actions/workflows/ci.yml) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square&logo=python&logoColor=fff)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![License](https://img.shields.io/badge/License-Apache--2.0-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square&color=333)](https://pypi.org/project/docket-idp/)

[Issues](https://github.com/KazKozDev/docket/issues) · [CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [SECURITY](https://github.com/KazKozDev/docket/blob/master/docs/SECURITY.md) · [LICENSE](https://github.com/KazKozDev/docket/blob/master/LICENSE) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [Examples](https://github.com/KazKozDev/docket/tree/master/examples) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
