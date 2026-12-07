"""Validation and normalization for right-censored survival data.

Every analysis in :mod:`med_research.pipeline.survival_analysis` consumes a
:class:`SurvivalDataset`: an immutable collection of subjects with a follow-up
time, an event indicator, a group label and numeric covariates. Flat record
mappings (one row per subject, as read from CSV/JSON) are normalized by
:func:`prepare_survival_data`.

Conventions
-----------
* ``time`` is the follow-up duration (right censoring only). Times must be
  finite and non-negative.
* ``event`` is ``1``/``True`` when the event of interest was observed and
  ``0``/``False`` when the subject was censored. Common textual spellings
  (``"event"``, ``"dead"``, ``"censored"``, ...) are accepted.
* ``group`` is an optional arm/cohort label; records without one are labelled
  ``"all"``.
* Covariates are numeric columns. When not named explicitly, every column that
  parses as a finite number for every subject is treated as a covariate.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

_EVENT_TRUE = frozenset({"1", "true", "yes", "y", "event", "dead", "death"})
_EVENT_FALSE = frozenset({"0", "false", "no", "n", "censored", "censor", "alive"})
_RESERVED_COLUMNS = frozenset({"time", "event", "group", "subject_id"})


@dataclass(frozen=True)
class SurvivalSubject:
    """One subject's follow-up record."""

    subject_id: str
    time: float
    event: bool
    group: str
    covariates: Mapping[str, float]


@dataclass(frozen=True)
class SurvivalDataset:
    """Validated right-censored survival data."""

    subjects: tuple[SurvivalSubject, ...]
    groups: tuple[str, ...]
    covariates: tuple[str, ...]

    @property
    def n(self) -> int:
        """Number of subjects."""

        return len(self.subjects)

    @property
    def n_events(self) -> int:
        """Number of observed events."""

        return sum(1 for subject in self.subjects if subject.event)

    @property
    def n_censored(self) -> int:
        """Number of censored subjects."""

        return self.n - self.n_events

    def times(self) -> np.ndarray:
        """Follow-up times as a float vector."""

        return np.array([subject.time for subject in self.subjects], dtype=float)

    def events(self) -> np.ndarray:
        """Event indicators as a boolean vector."""

        return np.array([subject.event for subject in self.subjects], dtype=bool)

    def group_labels(self) -> list[str]:
        """Per-subject group labels."""

        return [subject.group for subject in self.subjects]

    def group_mask(self, group: str) -> np.ndarray:
        """Boolean mask selecting one group."""

        return np.array([subject.group == group for subject in self.subjects], dtype=bool)

    def covariate_matrix(self, names: Sequence[str] | None = None) -> tuple[list[str], np.ndarray]:
        """Return selected covariate names and their ``(n, k)`` float matrix."""

        selected = list(self.covariates if names is None else names)
        unknown = [name for name in selected if name not in self.covariates]
        if unknown:
            raise ValueError(f"Unknown covariates: {', '.join(unknown)}")
        matrix = np.array(
            [[subject.covariates[name] for name in selected] for subject in self.subjects],
            dtype=float,
        )
        return selected, matrix.reshape(self.n, len(selected))


def _parse_time(value: Any, index: int) -> float:
    try:
        time = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {index + 1}: time {value!r} is not numeric") from exc
    if not math.isfinite(time):
        raise ValueError(f"Row {index + 1}: time must be finite")
    if time < 0:
        raise ValueError(f"Row {index + 1}: time must be non-negative")
    return time


def _parse_event(value: Any, index: int) -> bool:
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        number = float(value)
        if number == 1.0:
            return True
        if number == 0.0:
            return False
    text = str(value).strip().lower()
    if text in _EVENT_TRUE:
        return True
    if text in _EVENT_FALSE:
        return False
    raise ValueError(
        f"Row {index + 1}: event {value!r} is not recognised "
        "(use 1/0, true/false or event/censored)"
    )


def _parse_group(value: Any) -> str:
    if value is None:
        return "all"
    label = str(value).strip()
    return label or "all"


def _parse_covariate(value: Any, name: str, index: int) -> float:
    if isinstance(value, (bool, np.bool_)):
        return 1.0 if value else 0.0
    if value is None or value == "":
        raise ValueError(f"Row {index + 1}: covariate {name!r} has no numeric value")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Row {index + 1}: covariate {name!r} is not numeric ({value!r})") from exc
    if not math.isfinite(number):
        raise ValueError(f"Row {index + 1}: covariate {name!r} must be finite")
    return number


def _is_numeric(value: Any) -> bool:
    if isinstance(value, (bool, np.bool_)):
        return True
    if value is None or value == "":
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _column_order(records: Sequence[Mapping[str, Any]]) -> list[str]:
    ordered: dict[str, None] = {}
    for record in records:
        for key in record:
            ordered.setdefault(key, None)
    return list(ordered)


def _autodetect_covariates(records: Sequence[Mapping[str, Any]]) -> list[str]:
    return [
        key
        for key in _column_order(records)
        if key not in _RESERVED_COLUMNS and all(_is_numeric(record.get(key)) for record in records)
    ]


def prepare_survival_data(
    records: Sequence[Mapping[str, Any]],
    *,
    time: str = "time",
    event: str = "event",
    group: str = "group",
    covariates: Sequence[str] | None = None,
    subject_id: str = "subject_id",
) -> SurvivalDataset:
    """Validate flat records and build a :class:`SurvivalDataset`.

    Args:
        records: One mapping per subject.
        time: Column holding the follow-up duration.
        event: Column holding the event indicator.
        group: Column holding an optional group label.
        covariates: Explicit numeric covariate columns. ``None`` auto-detects
            every non-reserved column that is numeric for all subjects.
        subject_id: Optional column holding a stable subject identifier;
            sequential identifiers are generated when it is absent.

    Raises:
        ValueError: No records, a missing/invalid required column, or a
            non-numeric covariate.
    """

    rows = [dict(record) for record in records]
    if not rows:
        raise ValueError("at least one survival record is required")

    for column in (time, event):
        missing = [index for index, row in enumerate(rows) if column not in row]
        if missing:
            raise ValueError(f"Column {column!r} is missing from row {missing[0] + 1}")

    if covariates is None:
        covariate_names = _autodetect_covariates(rows)
    else:
        covariate_names = list(dict.fromkeys(str(name) for name in covariates))
        for name in covariate_names:
            if name in {time, event, group, subject_id}:
                raise ValueError(f"Covariate {name!r} collides with a reserved column")

    subjects: list[SurvivalSubject] = []
    for index, row in enumerate(rows):
        identifier = row.get(subject_id)
        subjects.append(
            SurvivalSubject(
                subject_id=(
                    str(identifier) if identifier not in (None, "") else f"subject_{index + 1}"
                ),
                time=_parse_time(row[time], index),
                event=_parse_event(row[event], index),
                group=_parse_group(row.get(group)),
                covariates={
                    name: _parse_covariate(row.get(name), name, index) for name in covariate_names
                },
            )
        )

    groups = tuple(dict.fromkeys(subject.group for subject in subjects))
    return SurvivalDataset(
        subjects=tuple(subjects),
        groups=groups,
        covariates=tuple(covariate_names),
    )


def validate_survival_arrays(
    times: Sequence[float], events: Sequence[bool | int]
) -> tuple[np.ndarray, np.ndarray]:
    """Validate raw time/event vectors and return float/boolean arrays.

    Raises:
        ValueError: Shapes differ, an array is empty, a time is negative or
            non-finite, or an event value is not boolean/0/1.
    """

    time_array = np.asarray(times, dtype=float)
    event_array = np.asarray(events)
    if time_array.ndim != 1 or event_array.ndim != 1 or time_array.size != event_array.size:
        raise ValueError("times and events must be one-dimensional and the same length")
    if time_array.size == 0:
        raise ValueError("at least one subject is required")
    if not np.all(np.isfinite(time_array)):
        raise ValueError("times must be finite")
    if np.any(time_array < 0):
        raise ValueError("times must be non-negative")
    if event_array.dtype != bool:
        try:
            numeric = event_array.astype(float)
        except (TypeError, ValueError) as exc:
            raise ValueError("events must be boolean or 0/1") from exc
        if not np.all(np.isin(numeric, (0.0, 1.0))):
            raise ValueError("events must be boolean or 0/1")
        event_array = numeric.astype(bool)
    return time_array, event_array


def summarize_survival_data(dataset: SurvivalDataset) -> dict[str, Any]:
    """Return a JSON-serializable overview of a dataset."""

    times = dataset.times()
    events = dataset.events()
    groups: dict[str, dict[str, Any]] = {}
    for label in dataset.groups:
        mask = dataset.group_mask(label)
        groups[label] = {
            "n": int(mask.sum()),
            "events": int(events[mask].sum()),
            "follow_up_min": float(times[mask].min()),
            "follow_up_max": float(times[mask].max()),
        }
    return {
        "n": dataset.n,
        "n_events": dataset.n_events,
        "n_censored": dataset.n_censored,
        "censoring_fraction": dataset.n_censored / dataset.n if dataset.n else 0.0,
        "follow_up_min": float(times.min()) if times.size else 0.0,
        "follow_up_max": float(times.max()) if times.size else 0.0,
        "groups": groups,
        "covariates": list(dataset.covariates),
    }
