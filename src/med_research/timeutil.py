"""One UTC clock for runtime timestamps.

Runtime code should not construct "now" with ``datetime.now(...)`` directly:
the project had two competing conventions (``datetime.now(UTC)`` and
``datetime.now(timezone.utc)``) plus naive local timestamps in serialized
payloads. This module owns the three shapes the codebase actually needs:

- :func:`utc_now` - an aware UTC ``datetime`` for arithmetic and storage.
- :func:`iso_utc` - machine ISO-8601 with an explicit offset (``+00:00``).
- :func:`filename_token` - the ``YYYYMMDDTHHMMSSZ`` token used in filenames.

:func:`local_now` exists only for human-facing report headers; it stays
aware and never feeds machine serialization.

Formats are backward compatible with the v0.2.1 timestamps: aware values
keep their offset, and naive values are interpreted as UTC rather than
silently shifted.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal

__all__ = ["as_utc", "filename_token", "iso_utc", "local_now", "utc_now", "utc_today"]

FILENAME_TOKEN_FORMAT = "%Y%m%dT%H%M%SZ"


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


def utc_today() -> date:
    """Return the current UTC date."""
    return utc_now().date()


TimeSpec = Literal["auto", "hours", "minutes", "seconds", "milliseconds", "microseconds"]


def iso_utc(value: datetime | None = None, *, timespec: TimeSpec = "auto") -> str:
    """Serialize a datetime as machine ISO-8601 with an explicit offset.

    ``None`` means now. Naive values are treated as UTC so the serialized
    string always carries an offset and a reader never has to guess.
    ``timespec`` is passed through to :meth:`datetime.isoformat`.
    """
    moment = utc_now() if value is None else value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.isoformat(timespec=timespec)


def filename_token(value: datetime | None = None) -> str:
    """Format a datetime as the filename-safe ``YYYYMMDDTHHMMSSZ`` token.

    The token is always UTC regardless of the input's offset.
    """
    moment = utc_now() if value is None else value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime(FILENAME_TOKEN_FORMAT)


def as_utc(value: datetime) -> datetime:
    """Normalize a datetime to aware UTC; naive values are assumed UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def local_now() -> datetime:
    """Return the current time as an aware datetime in the host timezone.

    Only for human-facing display; never use it for persisted or serialized
    timestamps.
    """
    return utc_now().astimezone()
