"""Reject copyleft packages from a pip-licenses JSON report."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

FORBIDDEN = re.compile(
    r"(?:^|\W)(?:A?GPL|LGPL)(?:\W|$)|GNU\s+(?:Affero\s+|Lesser\s+)?General\s+Public\s+License",
    re.IGNORECASE,
)
TOOLS = {"pip", "pip-licenses", "prettytable", "setuptools", "wcwidth"}


def declared(license_field: str) -> str:
    """The licence a package declares. Some put the whole licence file in the
    field, with notices for bundled libraries; pip-licenses then prints the
    classifiers first, "; "-separated, and the text last. Without classifiers
    the text is all there is, so all of it counts."""
    first_line, newline, _ = license_field.partition("\n")
    names = first_line.split("; ")
    return "; ".join(names[:-1]) if newline and len(names) > 1 else license_field


def violations(packages: list[dict[str, str]]) -> list[str]:
    return [
        f"{item['Name']} {item['Version']}: {item.get('License', 'UNKNOWN')}"
        for item in packages
        if item["Name"].lower() not in TOOLS and FORBIDDEN.search(declared(item.get("License", "")))
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    found = violations(json.loads(args.report.read_text()))
    if found:
        raise SystemExit("copyleft runtime dependencies found:\n  " + "\n  ".join(found))


if __name__ == "__main__":
    main()
