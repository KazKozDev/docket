# Contributing to docket

Thanks for helping. Bug reports, new document types, and new export formats
are all welcome.

## Setup

```bash
git clone https://github.com/KazKozDev/docket.git
cd docket && python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
docket einvoice fetch                                        # Peppol, CII, Factur-X artifacts
python scripts/update_einvoice_resources.py --fixtures-only  # Peppol's test fixtures
pytest
```

The two fetch steps need network access once; the e-invoice artifacts and
fixtures they download are git-ignored and must not be committed. Tesseract must be on PATH. No test needs a running LLM: mock `llm_client`
calls with `monkeypatch`, as the existing tests do.

The review queue tests also run on PostgreSQL when `DOCKET_TEST_POSTGRES_URL`
names a server where they may create databases; without it they are skipped. CI
always runs them.

## Did the accuracy change?

```bash
python eval/check_accuracy.py            # no model, about half a minute
python eval/check_accuracy.py --update   # accept the new state
```

CI runs the first command. It applies today's checks to saved results of real
runs, plants mistakes in right documents, and lists every document that now
passes, stops or slips through differently from `eval/accuracy/baseline.json`.
If your change is meant to do that, commit the updated baseline with it; the
diff shows a reviewer which documents changed. The script does not measure the
model: after changing a prompt or a schema, run `eval/benchmark_ocr.py` too.

## Load and long runs

`python scripts/load_test.py` runs the server for a minute with a stand-in model
that fails at times, kills worker processes, and checks every result. Use
`--minutes`, `--servers` and `--database-url` for longer runs.

## Pull requests

- One change per PR, with a test that fails without it.
- Keep the `validate` package deterministic: it must never call a model.
- If you touch the HTTP API, regenerate the spec: `python scripts/export_openapi.py`
  (CI fails when `docs/openapi.json` is stale).
- Add a line under `[Unreleased]` in `CHANGELOG.md` for anything user-visible.
- Do not add dependencies under copyleft licenses (GPL, AGPL, LGPL) to the
  runtime `dependencies`; docket must stay embeddable in closed-source apps.
  Test-only tools in the `dev` extra are fine.

## Adding a document type

Built-in schemas live in `src/docket/catalog/`: the Pydantic model in
`models.py` (reuse the shared blocks in `common.py`), the registration —
version, description, multilingual keywords, cited fields, validators,
migrations — in `builtin.py`, business rules in `rules.py` (or `validate/`
for the original types), and TF-IDF example sentences in `corpus.py`. Add a
fixture and expected extraction under `tests/fixtures/catalog/`; the catalog
tests pick it up. Types specific to one business belong in a plugin
(`register_schema` or the `docket.schemas` entry point); see
`examples/custom_document_type.py` and `examples/schema_plugin/`.

## Adding an export format

Implement `func(document) -> str | dict` in `src/docket/export/`, register it
at the bottom of `src/docket/export/__init__.py`, and add a test that parses
the output. For formats that don't belong in core (a single company's ERP,
say), publish a plugin package instead; see `examples/exporter_plugin/`.

## Releasing (maintainers)

1. Bump `__version__` in `src/docket/__init__.py` and move `[Unreleased]` in
   `CHANGELOG.md` under the new version.
2. Commit, then `git tag vX.Y.Z && git push --tags`.
3. The `Release` workflow publishes to PyPI and GHCR and creates the GitHub
   release. It also attaches a CycloneDX SBOM whose components distinguish
   runtime dependencies, optional extras, shipped e-invoice artefacts and
   the ones downloaded on request.

CI installs the built wheel in a clean environment and rejects GPL, AGPL and
LGPL runtime dependencies. Keep such tools in the development extra only.

One-time setup: on PyPI, add a Trusted Publisher for this repository with
workflow `release.yml` and environment `pypi`; in GitHub, create the `pypi`
environment under Settings → Environments.

## License

By contributing you agree that your contributions are licensed under the
Apache License 2.0.
