"""A lawyer's sign-off, recorded in the data file it covers (docs/39 D4, docs/42).

The taxonomy, the source registry seed, the playbooks and the drafting cases
each carry two fields: `reviewed_by` (the reviewing lawyer's name) and
`reviewed_on` (an ISO date). Both empty means not reviewed; both set means
signed off. Recording the sign-off in the file means the review leaves a diff
that says who approved what and when. A yes/no flag could not say either.

The fields are read strictly: a name without a date, a date without a name,
or the old `reviewed_by_lawyer` flag fails at load, so a half-recorded review
never reads as a signed one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any


class InvalidSignOff(ValueError):
    pass


@dataclass(frozen=True)
class SignOff:
    reviewed_by: str | None = None
    reviewed_on: date | None = None

    @property
    def signed(self) -> bool:
        return self.reviewed_by is not None

    def describe(self) -> str:
        if self.reviewed_by is None or self.reviewed_on is None:
            return "Not yet reviewed by a lawyer."
        return f"Reviewed by {self.reviewed_by} on {self.reviewed_on.isoformat()}."


def _as_date(value: Any, where: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise InvalidSignOff(f"{where}: reviewed_on must be a date like 2026-12-08") from None


def read_signoff(raw: Mapping[str, Any], where: str) -> SignOff:
    """The sign-off in `raw`, or an error naming `where` when it is half set."""
    if "reviewed_by_lawyer" in raw:
        raise InvalidSignOff(
            f"{where}: reviewed_by_lawyer was replaced by reviewed_by and reviewed_on (docs/42)"
        )
    name = raw.get("reviewed_by")
    if name is not None and not isinstance(name, str):
        raise InvalidSignOff(f"{where}: reviewed_by must be the reviewing lawyer's name")
    name = (name or "").strip() or None
    on = _as_date(raw.get("reviewed_on"), where)
    if (name is None) != (on is None):
        raise InvalidSignOff(f"{where}: set both reviewed_by and reviewed_on, or neither")
    if on is not None and on > date.today():
        raise InvalidSignOff(f"{where}: reviewed_on {on.isoformat()} is in the future")
    return SignOff(reviewed_by=name, reviewed_on=on)
