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

Use the model you like, on your machine or at a provider. Scans and photos also need [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html).

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:8000/v1", api_key=None, text_model="YOUR_MODEL", vision_model=""
)
result = process_document("invoice.pdf", ProcessOptions(llm=model, ocr={"fallbacks": []}))

print(result.status.value)
print(result.document.seller.name, result.document.total_amount, result.document.currency)
print(result.field_sources["total_amount"].quote)
```

For this [German invoice scan](https://github.com/KazKozDev/docket/blob/master/eval/golden_dataset/invoice_de_scan.jpg), the [saved result](https://github.com/KazKozDev/docket/blob/master/eval/results/golden_results/invoice_de_scan.jpg.result.json) gives:

```text
succeeded
Nordlicht Bürobedarf GmbH 734.23 EUR
Gesamtbetrag: 734,23 EUR
```

Docket recognises invoices, credit notes, receipts, purchase orders, bank statements, waybills and contracts.

## What else it does

- **[Your own fields](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#extract-your-own-fields-with-a-pydantic-model).** Describe them with a Pydantic model.
- **[Whole folders](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#process-a-folder-of-receipts).** Stop and continue where you left off.
- **[E-invoices](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#create-and-validate-xrechnung-peppol-and-factur-x).** Create and check XRechnung, Peppol and Factur-X.
- **[Your own server](https://github.com/KazKozDev/docket/blob/master/docs/DEPLOYMENT.md).** An HTTP API with a page where a person checks the flagged documents.
- **[A macOS app](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md).** You build it from source.

Setup and settings are in the [guide](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md).

## How it works

```text
PDF, photo → text → model: fields + quoted lines → checks → succeeded / needs_review
```

The checks compare the answer with the page: sums to the cent, dates, bank and tax numbers, currency, and whether each quoted line is really there and says that.

**Where your documents go:** to the model you choose. With a model running on your machine, they stay there. A hosted one receives the document text and, if you use a vision model, page images.

## Limitations

- **`succeeded` is not a guarantee.** On 17 photographed receipts docket had not seen, every total was right to within 2 cents, but 2 of the 8 that passed without review had another field wrong. All measurements are in the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md).
- **Phone photos often need a person.** On 50 other receipts, 48 totals were right and 38 documents went to review.
- **Windows is untested.**

---

<div align="center">
<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-wordmark-animated.svg" alt="Docket" width="160">
</div>
<br>
<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) [![CI](https://img.shields.io/github/actions/workflow/status/KazKozDev/docket/ci.yml?branch=master&style=flat-square&label=CI&color=333)](https://github.com/KazKozDev/docket/actions/workflows/ci.yml) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square&logo=python&logoColor=fff)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![License](https://img.shields.io/badge/License-Apache--2.0-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square&color=333)](https://pypi.org/project/docket-idp/)

[CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [Examples](https://github.com/KazKozDev/docket/tree/master/examples) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
