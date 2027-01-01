# docket — Invoice and receipt OCR library for Python

Give it an invoice or a photo of a receipt. Get back the seller, the date, the tax and the total, ready for your program.

An AI model reads the document, and models sometimes misread a number. Docket compares the answer with the page and marks the documents a person should look at.

<img src="https://raw.githubusercontent.com/KazKozDev/docket/master/docs/assets/docket-demo.gif" alt="Docket compares a parsed receipt total of 18.80 with the printed 18.08 and marks it needs_review, then reads 734.23 from a German invoice and shows the line it came from" width="820">

```bash
pip install docket-idp
```

Works with the AI model you choose · Can run fully on your computer · Open source (Apache 2.0)

---

## Quick start

You need Python 3.10 or newer, [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) to read scans and photos, and an AI model. This example uses a model in [Ollama](https://ollama.com) on your computer.

```bash
pip install docket-idp
curl -O https://raw.githubusercontent.com/KazKozDev/docket/master/eval/golden_dataset/invoice_de_scan.jpg
```

```python
from docket import OpenAICompatibleBackend, ProcessOptions, process_document

model = OpenAICompatibleBackend(
    base_url="http://localhost:11434/v1",  # Ollama; or the address of your provider
    api_key=None,                          # your provider's key
    text_model="YOUR_MODEL",
    vision_model="",
)
result = process_document("invoice_de_scan.jpg", ProcessOptions(llm=model, ocr={"fallbacks": []}))

print(result.status.value)
print(result.document.seller.name)
print(result.document.total_amount, result.document.currency)
```

```text
succeeded
Nordlicht Bürobedarf GmbH
734.23 EUR
```

Docket read the rest of the invoice too:

| Field | Value |
|---|---|
| Invoice number | RE-2026-1187 |
| Date | 2026-07-14 |
| Buyer | Hansa Logistik AG |
| Net | 617.00 EUR |
| Tax | 117.23 EUR |
| Items | 3, with quantities and prices |
| Total was read from | "Gesamtbetrag: 734,23 EUR" |

`succeeded` means the checks found no problem. `needs_review` means a person should look, and docket says why.

## Turn a folder of invoices and receipts into a spreadsheet

Point docket at the folder and get one CSV file, one line per document:

```bash
export DOCKET_LLM_PROVIDER=openai
export DOCKET_LLM_BASE_URL=http://localhost:11434/v1
export DOCKET_TEXT_MODEL=YOUR_MODEL
docket batch invoices/ --no-ocr-fallback --format csv --output invoices.csv
```

Each line has the seller, date, number, net, tax, total, currency and status. If you stop it halfway, the same command carries on from there.

## Check an e-invoice before you send it

Docket checks XRechnung files against the official rules. No AI model is needed:

```bash
pip install "docket-idp[einvoice]"
docket validate-einvoice invoice.xml
```

It can also [create them, and handle Peppol and Factur-X](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#create-and-validate-xrechnung-peppol-and-factur-x).

## How it works

```text
PDF or photo → text → AI model: fields + the line each was read from → checks → succeeded / needs_review
```

The checks are ordinary code, not a second opinion from the model. They look for each quoted line on the page, compare the value with it, add up the amounts, and test dates, bank accounts and tax numbers. Already have a parser? [Run only the checks](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#check-the-output-of-another-parser) on its output.

Docket reads invoices, receipts, credit notes, purchase orders, bank statements, waybills and contracts. You can [add your own fields](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#extract-your-own-fields-with-a-pydantic-model), run it as [a server with a review page](https://github.com/KazKozDev/docket/blob/master/docs/DEPLOYMENT.md), or build [the macOS app](https://github.com/KazKozDev/docket/blob/master/docs/DESKTOP.md). [All settings](https://github.com/KazKozDev/docket/blob/master/docs/GUIDE.md#configuration)

**Your documents go to the model you choose.** If it runs on your computer, they stay there.

## Limitations

- **It does not catch everything.** Of 17 new receipt photos, 8 passed the checks, and 2 of those had a wrong receipt or tax number. All 17 totals were right to within 2 cents. [How we measured](https://github.com/KazKozDev/docket/blob/master/docs/BENCHMARKS.md)
- **Receipt photos often need a look.** Of another 50, 38 were marked for review, and 12 of those had nothing wrong.
- **Results depend on the model.** Try yours on your own documents first.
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
