"""Rules the contract models enforce beyond type: text that says something, real times, links between fields.

None of them shows in the exported JSON Schema.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, StrictStr
from pydantic_core import PydanticCustomError

from dk_results.services.snapshot_v3.models.numbers import NonEmptyStr


def broken_rule(field: str, reason: str) -> PydanticCustomError:
    """The error for a rule checked above the faulty field; `field` is its path below the checking model."""
    return PydanticCustomError("broken_rule", "{reason}", {"field": field, "reason": reason})


def forbid_on_locked_slot(slot: object, fields: tuple[str, ...]) -> None:
    """A locked slot's player is hidden, so it carries none of `fields`."""
    for field in fields:
        if getattr(slot, field) is not None:
            raise broken_rule(field, "is forbidden for locked slot")


def is_blank(value: str) -> bool:
    """True when the text is empty or only whitespace."""
    return not value.strip()


def _not_blank(value: str) -> str:
    if is_blank(value):
        raise PydanticCustomError("blank_text", "must not be blank")
    return value


def _iso_timestamp(value: str) -> str:
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise PydanticCustomError("iso_timestamp", "must be a valid ISO timestamp") from None
    return value


NonBlankStr = Annotated[StrictStr, AfterValidator(_not_blank)]
NonBlankNonEmptyStr = Annotated[NonEmptyStr, AfterValidator(_not_blank)]
"""As `NonBlankStr`, for a field whose exported schema also carries a minimum length."""

IsoTimestampStr = Annotated[StrictStr, AfterValidator(_iso_timestamp)]
