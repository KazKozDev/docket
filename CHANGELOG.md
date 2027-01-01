# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/): the public API is everything
exported from `docket`, the `docket` / `docket-api` commands, the HTTP API in
`docs/openapi.json`, and the `DOCKET_*` environment variables.

## [Unreleased]

### Added

- `DOCKET_WEBHOOK_URL` also gets a message when a reviewer approves or rejects a
  document (`review.approved`, `review.rejected`).
- The message of a job gives the `document_id` of each document, the one the review
  queue uses.

### Fixed

- A local model that met a line of dots on a receipt printed dots until the time ran
  out. The request now asks for such a line in short, and with oMLX and Ollama a page
  ends at 8192 tokens. A page that was cut off counts as not read, with every provider.

## [0.7.0] - 2027-01-01

### Added

- HTTP jobs recognise an invoice, credit note or receipt that was read before in
  another file, such as a new scan: the same issuer and number send it to review,
  with the earlier file and job in the reason.
- Webhooks say what failed (`errors`, a count for each error code) and how many
  reviews are open (`reviews_open`), so the receiver can raise an alarm.
- `DOCKET_LLM_PROVIDER=omlx` and `OMLXBackend`: models served by oMLX on a Mac with
  Apple Silicon. `DOCKET_ENABLE_THINKING` applies to them, and the desktop app offers
  them in its settings.
- `DOCKET_LLM_PROVIDER=deepseek` and `DeepSeekBackend`: DeepSeek's own API, with the
  key in `DEEPSEEK_API_KEY`.
- `DOCKET_LLM_TIMEOUT_S`: how long a local model may take for one text request.

- A receipt whose shop name is printed only on the customer's line ("Nome:",
  "Cliente:") goes to review. With the heading torn off or covered, the customer and
  their tax number used to pass as the shop's.

- A second OCR reading (`DOCKET_OCR_SECOND_READING`) also notices digits lost from or
  added to a long document number, not only changed ones.

### Changed

- That limit is 600 seconds. It was fixed at 120, too short for a laptop to quote
  the source of every row.

### Fixed

- Citations are now required in the schema a model is asked to fill. They were
  optional there, so a local model could leave them all out, and every document it
  read went to review.

## [0.6.1] - 2027-01-01

### Fixed

- A document the model never answered for (provider down, quota used up, wrong key)
  now fails with the code `model_unavailable` and the provider's reason. It used to
  go to review with no data and "extraction failed to produce valid structured
  output", and since 0.6.0 sending the file again returned that empty result. To
  read a file again that 0.6.0 left empty, send it with a new `Idempotency-Key`.
- A second reading that gave nothing no longer replaces the data of the first.

## [0.6.0] - 2027-01-01

### Added

- `DOCKET_WEBHOOK_URL`: the HTTP server posts a message there when a job ends, with
  its status, counts and file names. It is signed with `DOCKET_WEBHOOK_SECRET`, tried
  again when it is refused, and survives a restart.
- `DOCKET_LLM_PRICES` gives the price of each model. Results then state the cost of
  their model calls in `metrics.llm_cost`, and `results.csv` has a column for it.
- Documents of an HTTP job have a `sha256`, and `duplicate_of` when the same file was
  read before.
- `compose.yaml` and `docs/DEPLOYMENT.md`: running docket on a server, backing it up
  and restoring it. CI goes through all of it.
- `DOCKET_REVIEWER_KEYS` gives every reviewer an API key of their own. The
  review history then names the owner of the key instead of the `actor` the
  client sent, and the shared `DOCKET_API_KEY` can no longer decide a review.
- `GET /review-queue` takes `limit` and `offset` and returns `X-Total-Count`.
  Without them it still returns every open task.
- `DOCKET_JOB_RETENTION_DAYS` deletes finished HTTP jobs and their results
  after that many days. The default, 0, keeps them.
- The review page works on a server with API keys: it asks for the key.
- Optional fields are compared with the page too. An order number, a payment or
  buyer reference, a BIC or a date that is printed nowhere sends the document to
  review; other text (terms, addresses, phone numbers) gives a warning. Custom
  schemas only get warnings.
- A party's name taken from the other party's column is reported: a contact
  person printed among the seller's details, away from the buyer's address, no
  longer passes as the buyer. This needs word positions, so it works on OCR and
  PDF text, not on pages read by the vision model or in `docket.verify()`.
- Rows left out of a table are reported when no total gives them away: a
  waybill without totals, or an invoice whose rows were all lost. Waybill
  quantities and weights are compared with the lines they cite.
- Swapped parties are reported: a seller printed under "Bill to" or "Käufer", a
  shipper under "Consignee", a tax number that stands with the other party. A
  page without such labels is left alone.
- `DOCKET_OCR_SECOND_READING` (`OcrOptions(second_reading=...)`) names an OCR
  engine that reads every scanned page again. An amount, date or number the two
  engines read differently sends the document to review. Off by default: with
  PaddleOCR on a CPU it adds about 5 to 20 seconds a page, and as much again when
  the vision model has to re-read the document.
- Several API processes on one machine can share a jobs folder. Each job is run
  by one of them, and another takes over the jobs of one that died.
- `DOCKET_TESSERACT_TIMEOUT_S` (300) ends a Tesseract run that hangs, in the
  library and the CLI too.
- A Portuguese tax number is checked by its check digit when the model gave no
  country but the receipt, or that party of an invoice, has a Portuguese address,
  the receipt cites the CIVA (the VAT code) and is in euros, or the number is
  labelled NIPC. A label copied along with the number ("NIPC 502
  790 024") no longer makes a right number fail.
- On a receipt with two Portuguese tax numbers, one of them in the heading, taking
  the other for the merchant's is reported: it is usually the customer's. So is
  a number left out though the heading prints it, and a customer's number when the
  merchant's stands under the shop's name in the footer.
- More receipt errors are reported: a tax that differs from the sum of the
  receipt's table of rates, a name cut off inside a word the page prints whole
  elsewhere, a Portuguese document number with more than one slash, a number without a document
  type though the slip prints an invoice number, and a name one letter away from the
  shop's web address.
- A waybill without goods goes to review, and so does a name with zeros in its legal
  form ("Sp. z 0.0."). A second OCR reading that misreads the type of a document
  number ("F3" for "FS") still checks the number itself.
- An invoice without a due date goes to review when the page prints the day on
  which its payment terms end.
- Lost rows are also seen when each row takes two lines, when a receipt lists only
  names and prices or prints the tax rate after the price, and when a bank statement has no transactions though its
  balance changed.

### Changed

- **Breaking:** the HTTP server reads documents in worker processes
  (`DOCKET_WORKER_PROCESSES`, 4 by default). A document that crashes its OCR
  engine or PDF library, or takes longer than `DOCKET_DOCUMENT_TIMEOUT_S` (one
  hour by default), fails with `worker_crashed` or `timeout`, and the server and
  the other documents go on. A worker takes about 135 MB plus the OCR models it
  loads. An application that registers schemas, validators, vendor templates or
  OCR backends in code must set `DOCKET_WORKER_PROCESSES=0`; the server refuses to
  start otherwise.
- **Breaking:** `POST /jobs` with the same files and options as an earlier job returns
  that job, where it used to read the files again. A job with a failure does not
  count. Send a new `Idempotency-Key` to read the files again.
- HTTP jobs store each result as soon as it is ready. One slow document no longer
  holds back the results after it.
- **Breaking:** there is no default model provider any more; it was Ollama. Set
  `DOCKET_LLM_PROVIDER` to `openai` (any OpenAI-compatible server, local or
  hosted) or `ollama`, or pass `ProcessOptions(llm=...)`. To keep the old
  behaviour, set `DOCKET_LLM_PROVIDER=ollama`.

### Fixed

- A worker process that is killed, for example over a document that hangs, no
  longer leaves images of the page in the temporary folder.
- The review queue is tested on PostgreSQL, and what failed there works: a plain
  `postgresql://` URL uses the driver docket installs (psycopg 3), and a task is
  no longer lost because its text holds a NUL character, a number is not finite
  or a reviewer's name is over 200 characters.
- Several processes that start on an empty review database, or queue the same
  document at the same moment, no longer fail. On SQLite such writes could also
  leave a task with a wrong version number. A writer now waits up to 30 seconds
  for the SQLite file instead of 5.
- A rate limit or an overloaded provider no longer uses up every attempt in
  seconds. `DOCKET_LLM_RETRIES` is now 5 (was 2) and the waits double from 2 s,
  which outlasts a one-minute limit. Extraction does not repeat a request the
  provider refused or that ran out of retries, and it pauses before repeating
  one that failed for another reason. Once the provider has given up on a
  document, its other requests are tried once each.
- A part of a long document that failed is asked for again on its own.
- A document that brings the server down on every restart is given up after three
  times, with the error `server_crashed`.
- Stopping the server no longer waits for the documents of running jobs. The jobs
  resume on the next start.
- An IBAN, account number or tax number that is not printed in the document
  now sends it to review. A valid check digit was enough before, so another
  company's IBAN could reach an e-invoice export.
- The currency is checked: it must be an ISO 4217 code and must not contradict
  the page. When the model leaves it out, the default `USD` passes only if the
  page shows dollars.
- `match_invoice_to_po` and `match_three_way` add up an item's quantity over
  all its lines, so an item billed twice is reported and a delivery split over
  several rows is not. `match_three_way` also checks the order number, the
  currency and the ordered quantity, and finds items without a SKU by
  description.
- Company names and quotes in Chinese, Japanese, Arabic and other scripts are
  compared; they were treated as empty, so a wrong name passed.
- A due date that is not printed and does not follow from the payment terms
  sends the invoice to review; one worked out from the terms gets a warning.
- NaN and infinity in any number are reported; a receipt with a NaN tax passed.
- Long documents are split between lines, not in the middle of an amount, and
  the merge request no longer repeats the whole text.
- Long documents keep their table rows. The parts are joined in code instead of
  by the model, a part that continues a table is given its header line, and no
  part has to fill in a seller or a date it does not print.
- Review queue: processing a document again no longer erases its approval or
  corrections, and no longer takes the task from the person working on it.
- `result.document` is filled for a Pydantic model defined inside a function.
  A result loaded from JSON still needs a model it can import.
- Validation issues come in the same order on every run.
- A long run of letters no longer stalls the date check (40,000 letters took
  over 15 seconds).
- PDFs read from several threads no longer fail at random ("Data format
  error"): PDFium is not thread-safe, so its calls are now serialized. This
  affected batches with more than one worker and the HTTP API.
- Review queue: a document with page text could never be approved, because
  approval demanded citations the stored record does not carry. Documents
  queued under an older schema version can be reviewed after an upgrade.
- HTTP jobs: stopping the server deleted the uploads of an unfinished job,
  so it could not resume after the restart.
- Batch checkpoints and job results: a document whose text holds U+2028,
  U+2029 or U+0085 was dropped on reading, and the first result written after
  a crash mid-line was lost.
- E-invoice exports keep the decimals of a unit price (0.125 was written as
  0.13, which contradicts the line total).
- Facturae export no longer invents a postcode, town, tax number or 21 % VAT
  rate; what the invoice does not state is left out. A party outside Spain,
  which was written as a Spanish resident, is refused, and so is an invoice
  without line items, which got a made-up one. Totals before tax include the
  discount and shipping; unit prices and quantities keep their decimals.
- Amounts such as `0.125` and `1234.567` are read as fractions, not as 125
  and 1234567.
- VAT numbers: UK branch numbers and Dutch sole-trader numbers pass; UK
  `GD`/`HA`, French letter-key and old Irish numbers are reported as
  unverified instead of wrong; letters in a German or UK number no longer
  crash validation.
- An LLM classification confidence that is missing, not a number or outside
  0-1 counts as 0 instead of crashing the document.
- Every document failed validation on 29 February.
- Greek and Cyrillic quotes and company names are compared; they were
  treated as empty, so citations were never found and two different companies
  counted as one.
- `GET /review-queue/{id}/pages/{page}` answers 404 when the original is gone.

### Security

- The API key is compared in constant time.

## [0.5.0] - 2026-09-28

### Desktop

- Added a separate native macOS invoice and receipt app package in
  `apps/desktop` (`docket-desktop` command) with PDF/image import, OCR/LLM processing, source preview,
  human correction and approval, approved-only CSV export, duplicate detection,
  revision history, local backup/restore, and a PyInstaller build script.

### Added

- Pluggable language models: `ProcessOptions(llm=...)` takes
  `OllamaBackend`, `OpenAICompatibleBackend` or any object implementing
  `LLMBackend`, so one process can run documents through different models.
  See `docs/LLM.md` for local recipes (Ollama, vLLM, llama.cpp, LM Studio).
- The OpenAI-compatible provider sends the extraction schema as
  `response_format: json_schema` (constrained decoding on vLLM, llama.cpp and
  LM Studio), falling back to `json_object` where the server refuses it.
  `DOCKET_LLM_STRUCTURED_OUTPUT=json_object` turns it off.

- Phone photos: with the new `[photo]` extra (OpenCV), a photographed
  receipt or invoice is cropped to the paper and flattened before OCR
  (`DOCKET_OCR_CROP_PHOTOS`, on by default). Crops that would cut text — a
  table frame on a scan, a page that already fills the frame — are refused.
  `PageLayout.crop_quad` records where the page was in the original photo.
- Small text: when Tesseract's typical word is shorter than
  `DOCKET_OCR_MIN_TEXT_HEIGHT` (20 px), the page is re-read enlarged (up to
  3×) and the enlarged reading is kept only if Tesseract is at least as sure
  of it. On an 11 px synthetic invoice this turns 16/03/2028 and 316.00 back
  into the printed 15/03/2026 and 315.00.
- `OcrOptions(preprocess=fn)`: your own `(image, page_number) -> image` step
  on every page image, after cropping and before OCR (Docling reads the
  file itself and skips it).
- Real LLM usage per document: `ProcessingMetrics.llm_input_tokens` /
  `llm_output_tokens` from what the provider reports (Ollama
  `prompt_eval_count`/`eval_count`, OpenAI `usage`), `llm_unreported_calls`
  for calls that reported nothing, and `llm_models` for the models used.
  `BatchMetrics` sums them. The chars/4 `llm_estimated_tokens` stays.
- CI type-checks `src/docket` with mypy (pinned, like ruff, in the `dev`
  extra); the codebase was brought to zero errors.
- `corroborate(result, purchase_order=..., transactions=...)`: a purchase
  order total, or a bank payment of the total in the same currency, confirms
  that field; a payment whose text carries the invoice number confirms the
  number too. Only low-OCR-confidence doubt about confirmed fields is
  cleared, never a failed check. `DocumentResult.corroborated` records what
  confirmed each field.
- `verify(document, text, document_type=...)`: docket's deterministic checks
  on an extraction made elsewhere (another LLM, a cloud OCR service), returning
  a `DocumentResult` that `export_document` accepts or refuses like its own.
- A document number (`invoice_number`, `po_number`, …) must be printed on the
  line it cites; a model that cited one line and wrote another number was
  previously accepted.
- `DOCKET_MIN_SOURCE_CONFIDENCE` (default 0.80): a key field whose cited words OCR
  recognised below it sends the document to review instead of succeeding.

### Changed

- No default model: `DOCKET_TEXT_MODEL` and `DOCKET_VISION_MODEL` used to
  default to the hosted `deepseek-v4.1-flash:cloud`. Without a text model,
  processing is a configuration error (exit code 3); without a vision model,
  the `vlm` fallback is unavailable (set `DOCKET_OCR_FALLBACKS=` to run
  without it).
- The `vlm` backend on an OpenAI-compatible server no longer requires
  `DOCKET_LLM_API_KEY`: a local vLLM or llama.cpp server runs without one.
- `llm_client.chat_json` and `vision_transcribe` lost their `model` argument;
  the backend names its models.
- Receipt schema 1.3: optional `merchant_country`, so a tax number printed
  without its country prefix can be checked.

- LLM retries honour `Retry-After` (seconds or an HTTP date, capped at
  60 s) and otherwise back off exponentially with jitter, instead of a fixed
  linear delay.
- ruff moved to 0.16.8 and its wider default rule set; the codebase is clean
  under it.
- The low-OCR-confidence review rule looks only at the words holding the
  value's own digits, not the label beside it or another value on the same
  line; names are no longer gated; subtotal and total that reconcile across
  separately cited lines (with tax, shipping, discount, or the line items)
  are exempt.
- `export_document` on a schema instance (not a `DocumentResult`) now runs
  the schema's checks first and refuses on errors when `require_valid` is set.

- Classification of till receipts: a TAX INVOICE header now counts as weak
  receipt evidence and decides nothing on its own. On the 178 labelled
  corpus scans (Tesseract text, full rules → TF-IDF → LLM cascade) correct
  types went from 91 to 120, receipts from 43 to 73 of 122, other documents
  unchanged within one.

- Importing docket no longer reads `.env` or `./docket.toml` from the working
  directory: the library takes its settings from the environment,
  `DOCKET_CONFIG` and explicit arguments only. The `docket` CLI, `docket-api`
  and the demo still read both, via `config.configure_app()`.
- SQLAlchemy moved from the base install to the new `[review]` extra (pulled
  in by `[api]` and `[postgres]`). `ReviewOptions(enqueue=True)` without it
  is a `ConfigurationError` naming the extra.
- The `docket` logger has a `NullHandler`, so library warnings no longer
  reach the host's stderr unless the host configures logging.
- CI tests Python 3.10, 3.11 and 3.12, the versions the classifiers promise;
  the OS classifiers now say macOS and Linux instead of OS Independent.
- Requests to hosted models (Ollama cloud, a remote OpenAI-compatible API)
  time out after `DOCKET_LLM_HOSTED_TIMEOUT_S` (60 s) and are retried up to
  `DOCKET_LLM_RETRIES` (2) times. Every model is retried on 429/5xx and
  connection errors. Local models keep their long timeouts and are not
  retried after one. A stalled Ollama cloud request used to hold a document
  for five minutes and then fail it.

### Removed

- The `boarding_pass` and `acceptance_act` schemas (`BoardingPass`,
  `AcceptanceAct`, `AcceptanceActItem`, their validators, examples, fixtures
  and golden scans): docket covers accounts-payable documents.
- The experimental `delivery_note` schema (`DeliveryNote`, `DeliveryNoteItem`,
  its validator, examples, fixtures and golden scan). It was never measured
  and overlapped the stable `waybill`. `delivery_note` stays a document
  reference kind, so an invoice can still cite a delivery note number.

- ERP and accounting exports: `sap-idoc`, `sap-csv`, `xero-csv`,
  `xero-json`, `quickbooks-iif`, `quickbooks-json`, `1c-bank` and
  `1c-enterprise`, with their `export_to_*` functions. None was checked
  against the system it targets, and each depends on account and tax codes
  only the importing application knows; register such formats with
  `register_exporter()`. The e-invoice formats and Facturae remain.
- Document forensics: `docket forensics`, `analyze_document_forensics()`,
  `DocumentForensicReport` and its stamp, signature and annotation models,
  `DocumentResult.forensic_report` and the forensic validation rules. It was
  an uncalibrated pixel heuristic that the pipeline never ran.

- The experimental `tax_invoice`, `utility_bill`, `certificate_of_origin`
  and `id_document` schemas, with their models (`TaxInvoice`, `UtilityBill`,
  `CertificateOfOrigin`, `IdDocument` and their item types), validators and
  classifier examples. None was measured on real documents. `tax_invoice`
  did harm: a GST/VAT tax invoice is an invoice, and the separate type drew
  Malaysian till receipts (their TAX INVOICE header) from the rules tier and
  VAT invoices from the LLM tier.

### Fixed

- A party name (seller, buyer, merchant, supplier, shipper, bank, account
  holder, contract parties) must be printed on the line it cites; a
  different company name passed every check. OCR misspellings of the same
  name and legal forms are tolerated.
- Cited dates written with a month name ("June 2, 2026", "11 April 2026",
  "9 de septiembre de 2026") are checked against the value, and an ambiguous
  numeric date is read in the order the page's own unambiguous dates use.
  The day/month convention check no longer flags a date printed with a
  month name or year-first.
- `contract_value`, purchase-order subtotal, tax and total, and bank
  statement balances are checked against the line they cite, like invoice
  and receipt amounts.
- `verify()` with the text as one string skipped the document-number and
  cited-date checks; they now run on a string as on a page list.
- Vendor templates cite the line a value was read from, not its label line.
- The Distribuciones Albufera template read "°:" as the invoice number when
  OCR printed the ordinal as a degree sign; a document number with no letter
  or digit is now a validation error.
- EN 16931 export: a seller or buyer identifier written in the EU VAT
  format (`DE136695976`) is sent as the VAT identifier even when the model
  labelled it `tax_id`; it was sent as a tax registration and BR-CO-26 failed.
- EN 16931 export no longer invents a credit transfer: with no IBAN or
  account number the payment means code is 1 (not defined) instead of 30,
  which failed BR-61 on every document without an account. An account
  number without an IBAN is exported as the payment account.
- UBL export writes no empty `PostalAddress` for a party without an address
  (PEPPOL-EN16931-R008).
- An invoice title alone ("Fatura", "Invoice", "Rechnung") no longer makes
  the rules tier call a document an invoice; it also needs something only an
  invoice has (an IBAN, payment terms, a billed address, a date of supply).
  Till slips headed "Fatura" were filed as invoices.
- A bare tax number with a known country is checked against that country's
  check digit where the tax number is the VAT number (PT, BE, DK, ES, IT,
  PL); VAT checksums added for PT, BE, DK and LU.
- A party name holding OCR debris ("»", "¦", a colon inside a word) goes to
  review.
- A line's VAT rate is checked against the percentage printed on its row;
  "19 %" was never read as 19, so every rated line failed its citation.
- Row arithmetic accepts a line discount printed on the row, a gross line
  total over a net price, negative credit lines, and a unit price rounded
  to the cent; a quantity glued to its unit ("5Unit(s)", "-5 Stk") is read.
- Dotted dates (06.12.2018) make a page day-first even when a stray "$" (a
  rendered "§") would have marked it month-first.
- German invoice titles written as compounds ("Handelsrechnung",
  "Warenrechnung") score for invoice, as do the supply date and payment
  terms; a self-billed "Gutschrift (selbst ausgestellte Rechnung)" is an
  invoice, not a credit note.
- Contact persons are not checked as party names.
- CII export writes no region without a country (a schema error).
- A line-item row none of whose values cites a source line sends the
  document to review. Rows go into the XRechnung / Peppol export, and an
  uncited row had nothing on the page behind it; it used to pass as a mere
  coverage gap.
- `docket-api` refuses to start on a non-loopback address without
  `DOCKET_API_KEY`, unless `--no-auth` says something in front authenticates.
- Langfuse traces no longer carry prompts and answers (the document text)
  unless `DOCKET_LANGFUSE_CONTENT=true`.
- The release workflow runs the full CI (now including `ruff check`) on the
  tagged commit and publishes only if it passes.
- Amounts with thousands grouped by a space ("12 261,98", as printed in
  France, Poland, the Nordics and Czechia) and in accounting parentheses
  ("(5,020.24)") are read whole when checked against their cited line. They
  were split into two numbers, so correct totals failed validation.

- Receipts get the day/month order check invoices already had. A
  day-first currency on the page (EUR, GBP, INR, MYR/RM, SGD, and the €, £,
  ₹ signs) now counts as a weak cue, so a date the page shows written the
  other way round is flagged.
- The eval metric treats punctuation and spacing in text fields as print
  noise ("SDN.BHD" = "SDN BHD", "BEN'S" = "BENS"), for every tool alike;
  word breaks and letters still count.
- Tax-inclusive receipts no longer go to review for arithmetic that is
  right. Item prices that already include GST/VAT may sum to the taxed total,
  a pre-tax unit price may sit beside a tax-inclusive line total, and a
  "Total incl. GST / GST 6%" subtotal is not taxed again.
- The payment block is no longer cross-checked against the Tesseract witness.
  "CASH 150.00" on thermal paper reads as noise often enough to send correct
  receipts to review; tender minus change is still checked against the total.
- Receipts carry the printed payment block (`amount_tendered`,
  `change_given`; receipt schema 1.2, 1.1 results read unchanged), and
  tendered minus change must equal the total within cash rounding (0.05).
  It catches a total the OCR misread while the payment lines are right,
  e.g. "170" for 1.70 beside "Cash 100.00 / Change 98.30".
- A date must be read from the line it cites. The model sometimes invented
  a date it could not read (2020-01-01, 2024-01-01 on thermal receipts) and
  cited the merchant name or a TAX INVOICE header; the quote existed, so
  validation passed and the document came back as a silent success. A cited
  line with no digit, or whose numeric dates all mean another day, is now an
  error, which also triggers the vision-model re-read.

## [0.4.0] - 2026-09-23

### Changed

- Removed leftover compatibility shims: `docket.extract.extract()` (use
  `extract_pages()`), the unused `forensics._detect_colored_clusters()`, and
  the `DOCKET_REVIEW_QUEUE` / `review.queue` setting with
  `ReviewOptions.queue_path`. The review store is configured only by
  `DOCKET_REVIEW_DATABASE_URL` / `ReviewOptions(database_url=...)`.
- Repository root trimmed to the library: removed the `api.py` shim (use
  `docket-api` or `uvicorn docket.api:app`) and `requirements.txt` (use
  `pip install -e ".[dev]"`); the macOS launcher moved to
  `examples/start_demo.command`.

- **Breaking for Peppol, CII and Factur-X validation:** the OpenPeppol BIS
  Billing rules, the Factur-X schemas and Schematron and the UN/CEFACT CII
  D16B schemas are no longer in the repository, wheel or sdist, because
  their redistribution terms could not be verified. Run
  `docket einvoice fetch` (or `fetch_einvoice_resources()`) once to download
  them from their pinned upstream releases; every file is checked against
  the manifest. Until then those profiles raise `EInvoiceResourcesMissing`,
  an `EInvoiceUnavailable`. UBL EN 16931 and XRechnung validation work as
  installed. New setting `DOCKET_EINVOICE_DOWNLOADS`.

- Review-queue persistence is now opt-in for the Python API. Set
  `ReviewOptions(enqueue=True)` or `DOCKET_REVIEW_QUEUE_ENABLED=true` when the
  transactional review workflow is wanted. Logs no longer include the OCR
  quality model's evidence text.

Line-item provenance: every row of every repeated list now carries source
citations that are grounded, located on the page and validated like any
top-level amount.

### Fixed

- Documents flagged during processing went to the SQLite file named by
  `DOCKET_REVIEW_QUEUE` even when `DOCKET_REVIEW_DATABASE_URL` pointed
  elsewhere (e.g. PostgreSQL), so the HTTP review API did not see them. The
  pipeline now uses the configured database URL.

### Added

- A documented SemVer, deprecation, and serialized-result compatibility policy,
  enforced by a snapshot of the public Python API.
- Audited notices and bundled license texts for vendored e-invoice validation
  artefacts, with unresolved Peppol, Factur-X and UN/CEFACT redistribution
  terms called out explicitly.
- CycloneDX release SBOMs covering runtime dependencies, optional extras and
  bundled e-invoice artefacts, plus a CI gate against copyleft runtime packages.
- Machine-readable PII categories on built-in schema fields and a public
  `pii_fields()` helper that also traverses custom Pydantic schemas.
- Security regression coverage for hostile prompt content, malformed and
  oversized documents, and entity-expanding XML; library inputs now enforce
  byte and decoded-pixel limits and return controlled acquisition errors.
- README positioning now treats the Python package as the product, the CLI as
  its supported interface, and service, web, desktop and Docker surfaces as
  reference applications.

- Optional Docling/TableFormer layout backend with `fast` / `accurate` modes,
  cell matching control, wrapped cell text and merged row/column spans.
- Fine-angle raster deskew with correction metadata, plus conservative
  borderless two-column table detection and wrapped-row reconstruction.

- Production review workflow backed by SQLite or PostgreSQL: transactional
  task leases, optimistic versions, append-only correction history and
  mandatory schema/business revalidation before approval.
- Live `/verify` workbench using the review API, with rendered document pages,
  field editing, revision history and source bbox highlights.

- Factur-X PDF/A-3 generation through the official `factur-x` engine, including
  embedded `factur-x.xml`, AF relationship and Factur-X XMP metadata.
- Structured veraPDF PDF/A-3 validation and strict generate -> extract ->
  validate round trips in Python and `docket factur-x create|extract|validate`.

- **Stage 4 vendor templates**: deterministic extraction for known vendor
  layouts through `VendorTemplate`, `FieldRule` and `ItemsRule`. Successful
  templates produce normal nested Pydantic documents and per-field/line-item
  citations, skip structured LLM extraction, and are accepted only after the
  existing business validation passes; an incomplete or invalid reading falls
  back to the model.
- Public template registry in Python, `docket templates list|show`, and
  `GET /vendor-templates[/{id}]`. Two fictional golden-corpus invoice vendors
  exercise German and noisy Spanish OCR layouts end to end.
- Template metrics in the OCR benchmark: selected `template_id`, hit rate,
  per-template counts, template-document latency and the minimum number of
  structured-extraction LLM calls avoided.

- Line-item and nested citations: the extraction prompt requires a citation
  for every row of every repeated list, per field (`line_items[0].quantity`,
  `items[0].price`, ...), the quote being that row's own text.
- `SourceLocation.status` (`verified` / `fuzzy` / `conflicting` / `unlocated`)
  and `SourceLocation.regions`: every place a quote was found is kept
  (several exact matches mark the value `conflicting`), with `match` saying
  how it was found.
- `DocumentResult.highlights(page=None)`: `(field, source, region)` triples
  for drawing provenance boxes over the original pages.
- Citation coverage metrics in `eval/metrics.py` and `eval/benchmark_ocr.py`
  (spec-aware paths, so `line_items[0].total` counts against the item rows).
- Grounding of line-item numeric fields: a fabricated row that balances the
  totals now fails validation like any invented top-level amount.
- **Stage 2**: the false-success metric in `eval/benchmark_ocr.py` — documents
  that come back "succeeded, no review needed" with wrong graded fields,
  the wrong number nobody was told to check (rate taken over the silent
  successes only; review and failed docs made no clean claim).
- **Stage 2**: `eval/benchmark_competitors.py` — docket against docpick,
  invoice2data and ocrcontext on the same corpus, graded with the same
  field metric on each tool's own schema intersection.

### Fixed (stage 3 — false-success drivers)

- US-format dates read day-first on dollar documents: an ambiguous date
  (`06/02/2015`) on a document that prints a bare dollar sign is now read
  month-first even when the amounts use decimal commas (`$ 889,20` — the
  donut corpus). The dollar sign outranks the decimal comma; `AU$`/`US$`/
  `HK$`-style prefixed signs abstain (those countries write day-first).
- A `TAX INVOICE` header no longer scores for the plain `invoice` schema
  (`\binvoice\b` matched inside "tax invoice", adding 3.0 points — with
  "Bill To" it won the rules tier outright on 19/120 Malaysian till
  receipts). The multilingual invoice names are likewise guarded against
  "factura fiscal" / "fattura fiscale" / "faktura VAT".
- Till-receipt classification signals: a cashier + approval-code
  combination (3.0), "please come again" (2.0), "terima kasih" (2.0) and
  receipt corpus examples for tax-invoice till slips, so the rules and
  TF-IDF tiers answer `receipt` on point-of-sale slips printed with a
  legal TAX INVOICE header; the receipt and tax_invoice descriptions now
  tell the LLM tier the same thing.

### Fixed (stage 1 — false citation-check flags that queued correct extractions for review)
- a derived value (unit price 4.98 / 2 = 2.49, line total 2 × 58.50 = 117.00)
  is grounded by its own row when both operands are printed on it;
- `quantity == 1` is the implicit single item, not a fabricated amount;
- an item value contradicted by a garbled witness is a warning, not a
  blocker, when the rows close their own arithmetic (items sum to the
  stated subtotal under either coupon layout);
- a list cited element-wise (`parties_a[0]`) satisfies the citation
  requirement on the whole list (`parties_a`).

## [0.3.0] - 2026-09-21

Layout-first redesign: a layout model shared by every OCR backend,
pluggable engines with per-page fallback, a versioned schema catalog of 14
built-in types, batch processing, official EN 16931 e-invoice validation,
TOML configuration, and a golden-set benchmark.

### Breaking changes
- `process()` is replaced by `process_document()`, which returns a
  `DocumentResult` instead of `PipelineResult`. `PipelineResult` is removed.
  `DocumentResult` carries `status` (`succeeded` / `needs_review` / `failed`),
  `document_type`, `schema_id`, `ocr` (per-page acquisition report),
  `layout`, `metrics` (timings, LLM calls, `escalated_to_vlm`,
  `extract_attempts`) and a structured `error`. The old `ocr_method`,
  `page_methods`, `raw_text_chars`, `pages_total`, `pages_processed`,
  `llm_calls`, `llm_estimated_tokens`, `extract_attempts` and
  `escalated_to_vlm` fields are gone; their data lives in `ocr` and `metrics`.
- A document that cannot be read now comes back as a `DocumentResult` with
  `status="failed"` and an `error` instead of raising. Configuration errors
  (unknown or unavailable OCR backend, unknown language code) raise before
  any page is read.
- `SourceLocation` now describes a resolved location (`page`, `quote`,
  `bbox`, `word_ids`, `confidence`) and lives in `docket.result`. The
  `{page, quote}` model the extraction LLM fills is `Citation`
  (`CitedDocument.field_locations: dict[str, Citation]`).
- The `docket.ocr` module is now a package; `extract_text()` and `OcrResult`
  are removed in favour of `docket.ocr.acquire()` and OCR backends.
- `DOCKET_OCR_LANG` (`eng+deu`) is replaced by `DOCKET_OCR_LANGUAGES`
  (ISO 639-1, `en,de`); `DOCKET_OCR_PSM` is renamed `DOCKET_TESSERACT_PSM`.
- `llm_client.vision_transcribe()` takes encoded image bytes, not a path.
- On-stage callback: the `"ocr"` stage is now `"acquire"` and receives an
  `Acquisition`; `"classify"` receives `None` when the schema was fixed.
- `process_document(source, options)` takes a `ProcessOptions` object; the
  `enqueue_review=` keyword is gone (`ReviewOptions(enqueue=...)`).
- `export_document(source, format, options)` takes a `DocumentResult` (or a
  schema instance) and returns an `ExportResult` (`format`, `media_type`,
  `content`) instead of a string. It refuses a result that failed, has
  validation errors or needs review unless `ExportOptions(require_valid=False)`.
- Document types are schemas in a versioned catalog (`docket.catalog`).
  `register_document_type`, `get_document_type`, `list_document_types`,
  `unregister_document_type`, `DocumentType`, `DocumentTypeError` and the
  `docket.doctypes` module are replaced by `register_schema(SchemaSpec(...))`,
  `get_schema`, `list_schemas`, `unregister_schema`, `SchemaSpec` and
  `SchemaError`; the `docket.document_types` entry point is now
  `docket.schemas` (target: a SchemaSpec, a list, or a callable).
- Validators take `(document, ValidationContext)` instead of
  `(document, raw_text)`.
- `DocType` is removed; `ClassificationResult.doc_type` is a plain schema id
  string and `type_name` is gone.
- Invoice 2.0 and PurchaseOrder 2.0: `vendor_*` / `customer_*` fields become
  `seller` / `buyer` (`supplier` / `buyer` on POs) `Party` objects with
  `address` and `tax_ids`; `vendor_iban` / `vendor_bic` become
  `payment_account`; `purchase_order_number` becomes a `references` entry
  (still readable as the `purchase_order_number` property). Citation keys
  and validation issue fields use paths: `seller.name`,
  `seller.tax_ids[0]`, `payment_account.iban`.
- The other original schemas drop the `doc_type` field (version 1.1).
  Document models moved from `docket.schemas` to `docket.catalog`;
  `docket.schemas` keeps the non-document models.
- Matching discrepancies name `seller.name` / `buyer.name` instead of
  `vendor_name` / `customer_name`.
- CLI is subcommand-based: `docket process FILE`, `docket schemas
  list|show|json-schema`, `docket formats`, `docket ocr-backends`,
  `docket forensics FILE`. `--list-formats`, `--list-types`,
  `--list-ocr-backends` and `--forensics` are gone.
- HTTP: `GET /document-types` is replaced by `GET /schemas`,
  `GET /schemas/{id}` and `GET /schemas/{id}/json-schema`;
  `/export-formats` entries gain `media_type` and `schemas`.
- Eval golden files grade nested fields by path (`seller.name`).
- HTTP jobs are batches: `POST /jobs` takes `files` (one or more) plus form
  options and returns a `Job` (`job_id`, `status`, `documents`, `counts`);
  results are served by `/jobs/{id}/results/{index}`, `results.jsonl`,
  `results.csv` and `line-items.csv` instead of inside the job. `POST
  /process` accepts the same form options. Errors are `{"error": {"code",
  "message"}}`; unsupported files are 415, invalid options 422, unfinished
  results 409.
- Jobs live in a directory per job under `DOCKET_JOBS_DIR`
  (`DOCKET_JOB_STORE` and `DOCKET_JOB_UPLOADS` are gone); uploads are
  deleted when a job finishes.
- CLI exit codes: 0 all succeeded, 1 partial (some failed or need review),
  2 all failed, 3 configuration error. `process` without `--include-layout`
  leaves page layouts out of its JSON (`--no-layout` is gone).
- Configuration errors share the base `docket.ConfigurationError`
  (`UnknownLanguage`, `OcrBackendError`, `BackendUnavailable`,
  `DocumentTypeError`).
- `review_queue.reasons_for`, `enqueue`, `list_pending`, `get`, `update` and
  `clear` take the threshold / queue location as keyword arguments.
- CLI: a configuration error exits with code 3.
- E-invoice export formats are renamed and rewritten on one EN 16931 model:
  `ubl` (EN 16931 core), `peppol`, `xrechnung-ubl`, `xrechnung-cii`,
  `factur-x-en16931`, `factur-x-basic`. `zugferd` and `xrechnung` are gone
  (use `factur-x-en16931` / `xrechnung-cii`), as are `export_to_ubl_xml` and
  `export_to_zugferd_xml`; use `export_document(doc, format)`.
  `docket.export.einvoice` is now `docket.export.facturae` (Facturae only).
- The EN 16931 exporters raise `ExportError` for an invoice they can't
  represent faithfully (no line items, no determinable VAT rate, tax or line
  sums that disagree with the stated amounts, a discount over several VAT
  rates) instead of writing XML that fails the standard. They also accept
  `CreditNote` (UBL `CreditNote` / CII type 381).
- Amount checks use an absolute tolerance of 0.01 instead of 1 % of the
  amount: a 10.00 gap on a 1,100 total is now a validation error.
- Settings are validated as a whole: an invalid `DOCKET_*` value no longer
  raises `ValueError` at import; it is reported, with every other problem,
  by `config.check()`, which the CLI, `docket-api` and `process_document()`
  run before reading anything. `DOCKET_TESSERACT_PSM` is an integer 0-13;
  `config.OCR_LANGUAGES` is a list.
- Page layouts are kept in CLI and HTTP results by default, following
  `DOCKET_INCLUDE_LAYOUT` (default true) like the Python API; `--no-include-layout`
  or `include_layout=false` leaves them out. `ProcessOptions.include_layout`
  defaults to `None` (use the setting).
- `Invoice` (2.0) gains `buyer_reference` (BT-10, the XRechnung Leitweg-ID)
  and `Party` gains `contact_name`; both are optional.

### Added
- Golden dataset for every one of the 14 built-in schemas: 16 rendered
  scans (JPEG, seeded noise, low-res/rotated/multipage variants) with
  ground-truth text, tables, line items and fields (`eval/golden_dataset/`,
  `eval/build_golden.py`), plus `eval/metrics.py` grading: word
  precision/recall/F1, table-cell accuracy, greedy one-to-one line-item
  matching, identifier normalization for grouped values.
- Reproducible OCR and pipeline benchmark (`eval/benchmark_ocr.py`):
  Tesseract vs. PaddleOCR mobile/medium, OCR-only runs (word F1, table
  cells, latency) and full-pipeline runs (document success, field accuracy,
  line-item precision/recall, table cells, mean/median seconds, VLM fallback
  share, LLM calls, review counts) over the golden and real-sample scans,
  with environment and versions recorded. `--no-layout-markers` runs the
  pipeline with plain text serialization.
- Extraction-stability benchmark (`eval/benchmark_variance.py`): the same
  document N times at temperature 0, per-field agreement.
- `eval/benchmark_methods.py` now records classification confidence
  (mean, split by correctness, confidently-wrong count) beside accuracy and
  latency.
- Layout model (`docket.layout`): `BoundingBox`, `WordToken`, `TextLine`,
  `TextBlock`, `Column`, `TableCell`, `Table`, `PageLayout`,
  `DocumentLayout`, with normalized 0..1 coordinates and each page's
  original size for conversion back to pixels or points.
- Layout analysis shared by every backend: rows, blocks, text columns with
  column-major reading order, tables from PDF rulings or word alignment, and
  a text serialization with `[TABLE n]` / `[COLUMN n]` markers for the LLM.
- Extracted fields' citations resolve to page regions (`bbox`, `word_ids`,
  match confidence) by matching the quote against the page's words; the
  model is never asked for coordinates.
- OCR backend interface (`OcrBackend`, `Capabilities`, `availability()`),
  built-in `pdf_text`, `tesseract` and `vlm` backends, a registry
  (`register_ocr_backend`, `get_ocr_backend`, `list_ocr_backends`), plugins
  through the `docket.ocr_backends` entry point, and backend objects passed
  straight to `process_document(ocr_backend=...)`.
- Per-page fallback chain: `DOCKET_OCR_BACKEND`, `DOCKET_OCR_FALLBACKS`,
  `DOCKET_OCR_MIN_CONFIDENCE`; `auto` picks the first installed engine.
  Mixed PDFs use the text layer where it is usable and OCR elsewhere.
- Rotation: Tesseract OSD for scans (`DOCKET_OCR_DETECT_ROTATION`), glyph
  matrices for rotated PDF pages. Multi-frame TIFFs are read as multipage.
- A PDF text layer made of unmapped `(cid:N)` glyphs is treated as unusable.
- PaddleOCR backend (`paddle`), optional via `pip install "docket-idp[paddle]"`:
  word boxes, line confidence, orientation correction, and PaddleOCR's table
  structure pipeline (`DOCKET_PADDLE_TABLES`). `DOCKET_PADDLE_DEVICE`,
  `DOCKET_PADDLE_MODEL` (`mobile` / `medium`). The base install and
  `import docket` never need PaddleOCR; selecting it without the extra is a
  configuration error naming the install command.
- `ProcessOptions`, `OcrOptions`, `ReviewOptions`: one options object with
  explicit-argument > environment > default precedence, validated before
  processing starts.
- Fixed schema selection: `document_type=` or `schema_model=` (any Pydantic
  model, registered or not) skips classification; `classify=False` makes
  forgetting both an error. `docket --document-type`, `--schema MODULE:CLASS`,
  `--no-layout`; `doctypes.load_schema("pkg.mod:Class")`.
- `include_layout=False` drops page layouts and OCR witnesses from results;
  field locations are kept.
- Pipeline stages usable on their own: `select_schema`, `extract`,
  `validate_extraction`, `review`.
- Versioned schema catalog with metadata (display name, description,
  status, keywords, cited fields, validators, exporters, migrations),
  automatic migration of stored results from older schema versions,
  JSON Schema per schema, and `docket schemas` / `GET /schemas` to browse it.
- Shared schema blocks: `Party`, `Address`, `TaxIdentifier`, `Money`,
  `DocumentReference`, `BankAccount`.
- New experimental schemas: credit note, tax invoice, utility bill, delivery
  note, certificate of origin, ID document (printed text only; ICAO 9303 MRZ
  check digits for TD1/TD3). Each has multilingual keywords, TF-IDF example
  sentences, business rules, cited fields, and a fixture with expected
  extraction in `tests/fixtures/catalog/`.
- Classification is catalog-driven: keyword rules, TF-IDF training
  sentences and LLM descriptions come from each schema, so a registered
  schema with `examples` is learned by the TF-IDF tier too.
- `--schema-version` / `ProcessOptions.schema_version`;
  `DocumentResult.schema_version` is filled.
- `examples/schema_plugin/`: a schema shipped as a pip package.
- `process_batch(sources, options, BatchOptions)` → `BatchResult`: a
  directory (recursive, glob), a glob pattern or any iterable; input-order
  results, partial failure, `fail_fast`, bounded look-ahead, streaming via
  `on_result`, checkpoint resume, aggregate metrics.
- `docket batch INPUT` with `--recursive`, `--glob`, `--workers`,
  `--fail-fast`, `--checkpoint`, `--output`, `--format json|jsonl|csv`,
  `--line-items`, `--include-layout`; `process` gains `--output` and
  `--format`.
- Summary and line-item CSV with fixed columns for every schema
  (`docket.export.tabular`, `SchemaSpec.summary` / `line_items`).
- Process-wide limits on simultaneous LLM requests and OCR engines
  (`DOCKET_LLM_CONCURRENCY`, `DOCKET_OCR_CONCURRENCY`); `DOCKET_BATCH_WORKERS`,
  `DOCKET_MAX_BATCH_FILES`, `DOCKET_MAX_BATCH_BYTES`.
- `checksums.vat_format_ok`: per-country VAT formats (VIES, plus GB/XI, CH, NO).
- Official e-invoice validation (`pip install "docket-idp[einvoice]"`):
  `validate_einvoice()` / `docket validate-einvoice FILE [--profile]
  [--format json]` (exit 0 valid, 2 invalid, 3 extra missing) /
  `POST /validate/einvoice`. Profiles EN 16931, Peppol BIS Billing 3.0,
  XRechnung 3.0 (UBL and CII) and Factur-X / ZUGFeRD MINIMUM, BASIC WL,
  BASIC, EN16931, EXTENDED, XRECHNUNG. XML Schema (lxml) plus the official
  Schematron (SaxonC-HE): CEN 1.3.16, KoSIT XRechnung 2.6.0, Peppol 3.0.20,
  Factur-X 1.09, vendored with versions, licenses and SHA-256 checksums in
  `einvoice/resources/manifest.json`; offline, no Java. Factur-X / ZUGFeRD
  PDFs are validated from their embedded XML. `EInvoiceValidationResult`
  reports detected format, declared and applied profile, validator and rule
  versions, per-layer results and each issue's rule id, severity, location,
  rule source and layer; a declared profile that differs from the requested
  one is `DOCKET-PROFILE-MISMATCH`.
- `ExportOptions(validate_einvoice=True)` and `docket process --export FORMAT
  --validate-export` validate an e-invoice right after export
  (`ExportResult.einvoice_validation`).
- `scripts/update_einvoice_resources.py` rebuilds the vendored artifacts from
  their pinned official downloads; `--check` verifies them.
  `DOCKET_EINVOICE_RESOURCES` points to a separately maintained copy.
- Examples `validate_xrechnung.py` and `validate_peppol.py`.
- TOML config file (`docket --config`, `docket-api --config`, `DOCKET_CONFIG`,
  `./docket.toml`) below the environment in priority; `docket.example.toml`
  lists every setting. `docket config show|check`.
- `DOCKET_INCLUDE_LAYOUT`, `DOCKET_LAYOUT_MARKERS` (table/column markers in
  the LLM's text).
- `docket --ocr-backend`, `--ocr-fallback`, `--no-ocr-fallback`,
  `--ocr-languages`, `--list-ocr-backends`; `GET /ocr-backends`.

### Changed
- The rules tier's confidence is a share of all matched weight, so it is lower
  when a text matches several schemas.

### Fixed
- Receipt validation demanded mutually exclusive coupon layouts: a coupon
  printed above the SUBTOTAL (the stated subtotal already has the discount
  applied, `receipt_taxed`) failed both the items-sum rule and the
  total-balancing rule no matter what the extraction said. Both rules now
  accept either printed layout and flag only when neither closes; a wrong
  total still fails under both.
- `docket forensics` crashed with `NameError` whenever it found an empty
  template or an alteration; it now exits 2.
- `.env.example` said thinking made extraction 18x slower; the recorded
  measurement is 11.9 s vs 5.1 s on one invoice.
- The UBL and ZUGFeRD/XRechnung exporters produced XML that failed the
  official EN 16931 rules (the README called it Peppol BIS compatible). The
  new exporters pass the official XSD and Schematron of every profile they
  declare, checked in the test suite.
- A tax number the extraction filed as VAT (e.g. "Tax ID: GB-771-4402",
  filed as VAT for its GB prefix) failed the VAT checksum it never claimed;
  only a value with its country's VAT format is now held to that checksum.
- An empty text page was reported as "text accepted"; it is now a rejected,
  degraded page.
- The HTTP `/process` and `/jobs` runner called the endpoint function instead
  of the pipeline (a name collision introduced with `process_document`).
- Scanned pages sent to the vision model were written as temporary PNGs next
  to the input file; pages are now encoded in memory.
- A blank page (e.g. an empty back side) no longer fails the whole document
  when the vision model is unavailable; it is reported as degraded.

## [0.2.0] - 2026-09-21

### Added
- Custom document types: `register_document_type()` adds a type with its own
  Pydantic schema, LLM description, keyword rules and validators; it is
  classified, extracted, citation-checked, validated and exported like the
  built-in ones. `CitedDocument` base class for schemas with source citations.
- `add_validator()` attaches extra rules to any type, built-in included.
- `docket.document_types` entry point for shipping types as packages.
- `docket --list-types`; `GET /document-types` and `GET /export-formats` API endpoints.
- `ClassificationResult.type_name`, and `SourceLocation` / `ValidationIssue`
  exported from the package root.
- Keyword rules recognise each document's own name in German, French,
  Italian, Dutch, Portuguese and Polish.
- `VOID_STAMP_PRESENT` forensic flag; status stamps (paid / approved / void)
  in the main EU languages.

### Changed
- TF-IDF tier: corpus rebuilt per type in seven languages (EN, ES, DE, FR,
  IT, NL, PT) with boarding passes added, and word + character n-gram
  features. Before, its confidence never exceeded ~0.45, so it never cleared
  the 0.65 floor and every ambiguous document went to the LLM; it now answers
  about two thirds of held-out documents, with no confident mistakes there.
- Forensics: handwriting in black ink is detected (outside printed words and
  ruled lines, in the signing zone); confidence is computed from geometry
  instead of fixed constants; a red stamp counts as a payment stamp only when
  a payment word is read inside it; black stamps are never claimed.
- The Streamlit demo moved to `examples/streamlit_demo.py` and now renders
  PDF pages; the `ui` and `tui` extras, `tui.py` and `gui.py` were removed.
- `ClassificationResult.doc_type` is `DocType | str`: built-in types stay
  `DocType` members, custom types are plain strings. Code comparing against
  strings (`doc_type == "invoice"`) works unchanged; use `type_name` instead
  of `doc_type.value` to handle both.
- With any custom type registered, classification skips the TF-IDF tier
  (trained on built-in types only) and falls through to the LLM.

## [0.1.0] - 2026-09-21

First packaged release.

### Added
- Published to PyPI as `docket-idp` (import name and command stay `docket`); `docket` and `docket-api` console commands.
- Optional extras: `api`, `ui`, `tui`, `tracing`, `all`.
- Docker image on `ghcr.io/kazkozdev/docket` (amd64 + arm64) with EU Tesseract language packs.
- OpenAI-compatible LLM backend (`DOCKET_LLM_PROVIDER=openai`) for Mistral, OpenAI, Azure OpenAI, vLLM, LM Studio.
- Export format registry: `export_document()`, `register_exporter()`, `list_exporters()`, plus third-party formats via the `docket.exporters` entry point; `docket --list-formats`.
- `PipelineResult.document` returns the extracted data as its typed schema.
- `process(..., enqueue_review=False)` and `DOCKET_REVIEW_QUEUE_ENABLED` for apps with their own review flow.
- `DOCKET_OCR_LANG` to choose Tesseract languages.
- `docs/openapi.json` for generating API clients; examples for Python, TypeScript, curl and docker-compose.

### Changed
- License changed to Apache-2.0.
- PDF rendering moved from PyMuPDF (AGPL) to pypdfium2, so no copyleft code is installed at runtime.
- The HTTP service moved to `docket.api` (`uvicorn docket.api:app`); the root `api.py` remains as a shim.

### Fixed
- The UBL and ZUGFeRD/XRechnung exporters produced XML that failed the
  official EN 16931 rules (the README called it Peppol BIS compatible). The
  new exporters pass the official XSD and Schematron of every profile they
  declare, checked in the test suite.
- A tax number the extraction filed as VAT (e.g. "Tax ID: GB-771-4402",
  filed as VAT for its GB prefix) failed the VAT checksum it never claimed;
  only a value with its country's VAT format is now held to that checksum.
- An empty text page was reported as "text accepted"; it is now a rejected,
  degraded page.
- The HTTP `/process` and `/jobs` runner called the endpoint function instead
  of the pipeline (a name collision introduced with `process_document`).
- `docket <file> --export <format>` crashed because `PipelineResult` had no `document` attribute.

[Unreleased]: https://github.com/KazKozDev/docket/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/KazKozDev/docket/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/KazKozDev/docket/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/KazKozDev/docket/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/KazKozDev/docket/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/KazKozDev/docket/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/KazKozDev/docket/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/KazKozDev/docket/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/KazKozDev/docket/releases/tag/v0.1.0
