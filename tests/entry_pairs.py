"""The paired entry request for DraftKings fakes that only script single entries."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class PairsFromSingles:
    """``get_entries`` answering with each key's ``get_entry`` rows, named by ``entryKey`` as DraftKings does."""

    def get_entries(self, draft_group: int, entry_keys: Sequence[str], **kwargs: Any) -> dict[str, Any]:
        return {
            "entries": [
                {**row, "entryKey": key}
                for key in entry_keys
                for row in self.get_entry(draft_group, key, **kwargs)["entries"]  # ty: ignore[missing-attribute]
            ]
        }
