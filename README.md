# docket — Invoice and receipt OCR library for Python

Turn invoices and receipt photos into Python objects, and know which ones to check by hand.

A language model can read almost any invoice. Now and then it gets a digit wrong, and the wrong number looks as good as the right one. Docket asks the model to quote the line behind each key field, then compares the answer with the page in plain Python.

<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-demo.gif" alt="Docket compares a parsed receipt total of 18.80 with the printed 18.08 and marks it needs_review, then reads 734.23 from a German invoice and shows the line it came from" width="820">

```bash
pip install docket-idp
```

Works with local and hosted models · The checks need no model · Open source (Apache 2.0)

---

## Quick start

Catch a wrong total in a minute. You need Python 3.10 or newer, and no model or key. The receipt says 18.08, the parser says 18.80:

```bash
pip install docket-idp
python - <<'PYTHON'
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
PYTHON
```

```text
needs_review
validation error: total_amount — cited line 'Total 18.08 EUR' states 18.08, but total_amount=18.80
```

Change `18.80` to `18.08` and the status becomes `succeeded`. `verify()` takes the output of any parser, so you can add it to one you already have.

## Read an invoice with your own model

Take this [German invoice scan](https://github.com/KazKozDev/docket/blob/master/eval/golden_dataset/invoice_de_scan.jpg) or a file of yours. You need a model behind an OpenAI-compatible address and, for scans and photos, [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html).

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:8000/v1",  # your server or provider
    api_key=None,
    text_model="YOUR_MODEL",
    vision_model="",
)
result = process_document("invoice_de_scan.jpg", ProcessOptions(llm=model, ocr={"fallbacks": []}))

print(result.status.value)
print(result.document.seller.name)
print(result.document.total_amount, result.document.currency)
print(result.field_sources["total_amount"].quote)
```

```text
succeeded
Nordlicht Bürobedarf GmbH
734.23 EUR
Gesamtbetrag: 734,23 EUR
```

The last line is the proof: the words on the page that the total came from. Credit notes, purchase orders, bank statements, waybills and contracts work the same way.

## What it catches

- A total that differs from the line it was read from, or sums that do not add up
- Day and month swapped
- A company name that is not on the page
- An IBAN or VAT number with a wrong check digit
- A quoted line that the model made up

When docket finds one, the document becomes `needs_review`, with the reason in words.

## Limitations

- **Some errors get through.** Of 17 receipts docket had never seen, 8 passed without review, and 2 of those had a wrong receipt or tax number. Every total was right to within 2 cents.
- **Photos often need a person.** Of another 50 receipt photos, 38 went to review, 12 of them with nothing wrong.
- **Windows is untested.**

How this was measured is in the [benchmarks](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md).

## Where your documents go

To the model you choose. With a model on your computer they stay there. A hosted model gets the text of the document, and the page images if you turn on a vision model.

## Beyond one invoice

- **[Your own fields](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#extract-your-own-fields-with-a-pydantic-model)**: describe them with a Pydantic model.
- **[A folder of receipts](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#process-a-folder-of-receipts)**: stop any time and continue where you left off.
- **[E-invoices](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#create-and-validate-xrechnung-peppol-and-factur-x)**: create and check XRechnung, Peppol and Factur-X.
- **[A server for your team](https://github.com/KazKozDev/docket/blob/master/docs/DEPLOYMENT.md)**: an HTTP API with a page for checking flagged documents.
- **[A macOS app](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md)**: built from source.

Settings and details are in the [guide](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md).

---

<div align="center">
<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-wordmark-animated.svg" alt="Docket" width="160">
</div>
<br>
<div align="center">

![macOS](https://img.shields.io/badge/macOS-333?style=flat-square&logo=apple&logoColor=fff) ![Linux](https://img.shields.io/badge/Linux-333?style=flat-square&logo=linux&logoColor=fff) [![CI](https://img.shields.io/github/actions/workflow/status/KazKozDev/docket/ci.yml?branch=master&style=flat-square&label=CI&color=333)](https://github.com/KazKozDev/docket/actions/workflows/ci.yml) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-333?style=flat-square&logo=python&logoColor=fff)](https://github.com/KazKozDev/docket/blob/master/pyproject.toml) [![License](https://img.shields.io/badge/License-Apache--2.0-333?style=flat-square)](https://github.com/KazKozDev/docket/blob/master/LICENSE) [![PyPI](https://img.shields.io/pypi/v/docket-idp?style=flat-square&color=333)](https://pypi.org/project/docket-idp/)

[CONTRIBUTING](https://github.com/KazKozDev/docket/blob/master/CONTRIBUTING.md) · [ARCHITECTURE](https://github.com/KazKozDev/docket/blob/master/docs/ARCHITECTURE.md) · [CHANGELOG](https://github.com/KazKozDev/docket/blob/master/CHANGELOG.md) · [Examples](https://github.com/KazKozDev/docket/tree/master/examples) · [LinkedIn](https://www.linkedin.com/in/kazkozdev/)

</div>
