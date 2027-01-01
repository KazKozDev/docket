"""Has the accuracy changed? No language model, about half a minute.

    python eval/check_accuracy.py            # compare with eval/accuracy/baseline.json
    python eval/check_accuracy.py --update   # accept the current state as the baseline
    python eval/check_accuracy.py --skip-ocr # without Tesseract

The unit tests notice broken code. They do not notice that more mistakes get
through. This script takes the saved pipeline results in eval/results (real
scans and PDFs, read by real models), runs today's validation and review rules
over them and compares with the baseline, document by document:

- wrong documents that pass without review, and right ones sent to review;
- mistakes planted in right documents that no check catches;
- how well Tesseract reads the golden scans (a floor: versions differ).

Any difference fails, for the better too: an improvement that is not recorded
could be lost again unnoticed. It does not measure the model. A change of a
prompt or a schema needs a new run of benchmark_ocr.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

from metrics import field_accuracy, word_scores
from planted_errors import MISTAKES, Planted
from pt_labels import corrected

from docket import DocumentResult, catalog
from docket.ocr import AcquisitionOptions, OcrSettings, acquire
from docket.ocr.acquire import Acquisition
from docket.pipeline import validate_extraction
from docket.review_reasons import reasons_for
from docket.validate import validate

RESULTS = ROOT / "eval" / "results"
GOLDEN = ROOT / "eval" / "golden_dataset"
LABELS = ROOT / "eval" / "accuracy" / "labels.json"
BASELINE = ROOT / "eval" / "accuracy" / "baseline.json"
RUNS = ("golden", "zugferd_pdf", "zugferd_scan", "pt_receipts_after", "pt_receipts_test", "pt_receipts_new")
# Tesseract versions read a few words differently; a real loss is larger.
OCR_TOLERANCE = 0.02
OCR_LANGUAGES = ["en", "de", "fr", "es"]
OCR_THREADS = 4


@dataclass(frozen=True)
class Saved:
    """One saved result, its page text and what it should have said."""

    name: str
    result: DocumentResult
    expected: dict

    @property
    def spec(self) -> catalog.SchemaSpec | None:
        return catalog.get_schema(self.result.schema_id) if self.result.schema_id else None

    @property
    def document(self) -> dict | None:
        if self.result.extracted is None:
            return None
        cites = {k: {"page": v.page, "quote": v.quote} for k, v in self.result.field_sources.items()}
        return {**self.result.extracted, "field_locations": cites}

    @property
    def pages(self) -> list[str]:
        return self.result.layout.page_texts if self.result.layout else []

    def wrong_fields(self) -> list[str]:
        if self.result.document_type != self.expected.get("doc_type"):
            return ["document type"]
        return field_accuracy(self.result.extracted, self.expected)[2]


def labels() -> dict[str, dict]:
    golden = {p.name.removesuffix(".expected.json"): json.loads(p.read_text(encoding="utf-8"))
              for p in GOLDEN.glob("*.expected.json")}
    saved = json.loads(LABELS.read_text(encoding="utf-8"))
    return {**{name: corrected(name, label) for name, label in saved.items()}, **golden}


def saved_results(run: str, expected: dict[str, dict]) -> Iterator[Saved]:
    for path in sorted((RESULTS / f"{run}_results").glob("*.result.json")):
        name = path.name.removesuffix(".result.json")
        yield Saved(name, DocumentResult.model_validate_json(path.read_text(encoding="utf-8")), expected[Path(name).stem])


def review_reasons(saved: Saved) -> list[str]:
    """Why today's rules would send this result to a person."""
    result, spec = saved.result, saved.spec
    if spec is None or result.layout is None or result.ocr is None or saved.document is None:
        return reasons_for(result)
    acquisition = Acquisition(result.layout, result.ocr, OcrSettings().word_confidence_floor)
    issues = validate_extraction(spec.model.model_validate(saved.document), acquisition, spec)
    return reasons_for(result.model_copy(update={"validation_issues": issues}))


def _is_caught(planted: Planted, spec: catalog.SchemaSpec) -> bool:
    issues = validate(spec.model.model_validate(planted.document), pages=planted.pages,
                      second_readings=planted.second_readings, spec=spec)
    return any(issue.severity == "error" for issue in issues)


def measure_run(run: str, expected: dict[str, dict]) -> dict:
    passed_wrong: dict[str, list[str]] = {}
    right_reviewed: list[str] = []
    planted: dict[str, dict] = {}
    documents = 0
    for saved in saved_results(run, expected):
        documents += 1
        wrong, reviewed = saved.wrong_fields(), bool(review_reasons(saved))
        if wrong and not reviewed:
            passed_wrong[saved.name] = sorted(wrong)
        if reviewed and not wrong:
            right_reviewed.append(saved.name)
        spec, document = saved.spec, saved.document
        if spec is None or document is None or _is_caught(Planted(document, saved.pages), spec):
            continue  # already in error: a planted mistake would prove nothing
        for kind, mistake in MISTAKES.items():
            change = mistake(document, saved.pages, spec)
            if change is None:
                continue
            tally = planted.setdefault(kind, {"planted": 0, "missed": []})
            tally["planted"] += 1
            if not _is_caught(change, spec):
                tally["missed"].append(saved.name)
    return {"documents": documents, "wrong_but_passed": passed_wrong, "right_but_reviewed": right_reviewed,
            "planted_mistakes": {kind: planted[kind] for kind in MISTAKES if kind in planted}}


def measure_ocr() -> dict[str, float]:
    """Mean word F1 of Tesseract over the golden scans with a transcript."""
    options = AcquisitionOptions(backend="tesseract", fallbacks=[], settings=OcrSettings(languages=OCR_LANGUAGES))

    def score(path: Path) -> float | None:
        truth = json.loads(path.read_text(encoding="utf-8")).get("_text")
        scan = next((p for p in GOLDEN.glob(f"{path.name.removesuffix('.expected.json')}.*") if p.suffix in (".jpg", ".png")), None)
        if truth is None or scan is None:
            return None
        lines = truth.splitlines() if isinstance(truth, str) else [str(line) for line in truth]
        return float(word_scores(acquire(scan, options).text.replace("|", " ").split(), lines)["f1"])

    with ThreadPoolExecutor(OCR_THREADS) as threads:
        scores = [s for s in threads.map(score, sorted(GOLDEN.glob("*.expected.json"))) if s is not None]
    return {"scans": len(scores), "word_f1": round(fmean(scores), 3)}


def _changed(path: str, before: object, now: object) -> Iterator[str]:
    if isinstance(before, dict) and isinstance(now, dict):
        for key in [*before, *(k for k in now if k not in before)]:
            yield from _changed(f"{path} / {key}" if path else str(key), before.get(key), now.get(key))
    elif isinstance(before, list) and isinstance(now, list):
        yield from (f"+ {path}: {item}" for item in now if item not in before)
        yield from (f"- {path}: {item}" for item in before if item not in now)
    elif before != now:
        yield f"{'+' if before is None else '-' if now is None else '~'} {path}: {before} -> {now}"


def differences(baseline: dict, current: dict) -> list[str]:
    """What changed: "+" lines are new mistakes, "-" lines are gone."""
    found = list(_changed("", baseline["checks"], current["checks"]))
    if "ocr" in current:
        before, now = baseline["ocr"], current["ocr"]
        if before["scans"] != now["scans"] or now["word_f1"] < before["word_f1"] - OCR_TOLERANCE:
            found.append(f"~ OCR of the golden scans: {before} -> {now}")
    return found


def summary(checks: dict) -> Iterator[str]:
    for run, found in checks.items():
        planted = found["planted_mistakes"].values()
        total, missed = sum(p["planted"] for p in planted), sum(len(p["missed"]) for p in planted)
        yield (f"{run:18} {found['documents']:3} documents, wrong but passed {len(found['wrong_but_passed']):2}, "
               f"right but reviewed {len(found['right_but_reviewed']):2}, planted mistakes caught {total - missed}/{total}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="write the baseline")
    parser.add_argument("--skip-ocr", action="store_true", help="leave Tesseract out")
    args = parser.parse_args()

    expected = labels()
    current: dict = {"checks": {run: measure_run(run, expected) for run in RUNS}}
    if not args.skip_ocr:
        current["ocr"] = measure_ocr()
    print(*summary(current["checks"]), sep="\n")
    print("Tesseract on the golden scans:", current.get("ocr", "skipped"))

    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    if args.update:
        BASELINE.write_text(json.dumps({**baseline, **current}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE.relative_to(ROOT)}")
        return 0
    found = differences(baseline, current)
    if not found:
        print("same as the baseline")
        return 0
    print("\nThe accuracy differs from the baseline (+ new, - gone, ~ changed):", *found, sep="\n  ")
    print("\nIf this is intended, run `python eval/check_accuracy.py --update` and commit the baseline with the change.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
