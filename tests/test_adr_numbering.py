"""ADR file numbers under ``docs/adr/`` must be unique (issue #336)."""

from collections import defaultdict
from pathlib import Path

ADR_DIR = Path(__file__).resolve().parents[1] / "docs" / "adr"


def test_adr_numeric_prefixes_are_unique():
    by_number: dict[str, list[str]] = defaultdict(list)
    for path in sorted(ADR_DIR.glob("*.md")):
        number = path.name.split("-", 1)[0]
        by_number[number].append(path.name)

    duplicates = {number: names for number, names in by_number.items() if len(names) > 1}

    assert duplicates == {}
