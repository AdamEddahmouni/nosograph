"""Study-level effect data model for meta-analysis.

Meta-analysis starts from one effect estimate and standard error per study.
This module validates flat records into :class:`StudyEffect` objects and
summarizes the resulting dataset. Raw outcome data (2x2 tables, group means,
correlations, proportions) is converted first with
:mod:`med_research.pipeline.meta_analysis.effects`.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class StudyEffect:
    """One study's effect estimate on its analysis scale."""

    study: str
    effect: float
    se: float
    group: str = "all"
    moderators: Mapping[str, float] = field(default_factory=dict)

    @property
    def variance(self) -> float:
        """Sampling variance of ``effect`` (``se ** 2``)."""

        return self.se**2


def _coerce_float(value: Any, label: str) -> float:
    """Parse one numeric cell, rejecting blanks, booleans and non-finite values."""

    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{label} is missing")
    if isinstance(value, bool):
        raise ValueError(f"{label} must be numeric, not a boolean")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is not numeric: {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite")
    return number


def _present(record: Mapping[str, Any], key: str) -> bool:
    value = record.get(key)
    return value is not None and (not isinstance(value, str) or value.strip() != "")


def prepare_studies(
    records: Sequence[Mapping[str, Any]],
    *,
    effect: str = "effect",
    se: str = "se",
    variance: str = "variance",
    study: str = "study",
    group: str = "group",
    moderators: Sequence[str] | None = None,
) -> list[StudyEffect]:
    """Validate flat records into a list of :class:`StudyEffect`.

    Each record must provide an ``effect`` column and either a ``se`` or a
    ``variance`` column. ``study``/``group`` columns are optional; studies are
    numbered when unnamed and grouped under ``"all"`` when ungrouped. Explicit
    ``moderators`` columns are parsed as finite numbers.

    Raises:
        ValueError: A record is missing a required value, a number is not
            finite, or a standard error is not positive.
    """

    if not records:
        raise ValueError("at least one study is required")

    moderator_names = list(moderators or [])
    studies: list[StudyEffect] = []
    for index, record in enumerate(records):
        row = index + 1
        if not isinstance(record, Mapping):
            raise ValueError(f"Row {row}: study records must be mappings")

        effect_value = _coerce_float(record.get(effect), f"Row {row}: effect column {effect!r}")
        if _present(record, se):
            se_value = _coerce_float(record[se], f"Row {row}: standard error column {se!r}")
        elif _present(record, variance):
            var_value = _coerce_float(record[variance], f"Row {row}: variance column {variance!r}")
            if var_value <= 0:
                raise ValueError(f"Row {row}: variances must be positive")
            se_value = math.sqrt(var_value)
        else:
            raise ValueError(f"Row {row}: missing standard error {se!r} (or variance {variance!r})")
        if se_value <= 0:
            raise ValueError(f"Row {row}: standard errors must be positive")

        name_value = record.get(study)
        name = (
            str(name_value).strip()
            if name_value is not None and str(name_value).strip()
            else f"study_{row}"
        )
        group_value = record.get(group)
        group_name = (
            str(group_value).strip()
            if group_value is not None and str(group_value).strip()
            else "all"
        )
        moderator_values: dict[str, float] = {}
        for moderator in moderator_names:
            moderator_values[moderator] = _coerce_float(
                record.get(moderator), f"Row {row}: moderator column {moderator!r}"
            )

        studies.append(
            StudyEffect(
                study=name,
                effect=effect_value,
                se=se_value,
                group=group_name,
                moderators=moderator_values,
            )
        )
    return studies


def summarize_studies(studies: Sequence[StudyEffect]) -> dict[str, Any]:
    """Summarize a prepared study set for a report.

    Returns the number of studies, group counts (sorted), moderator names
    (sorted), and descriptive ranges of the effects, standard errors and
    variances.
    """

    if not studies:
        raise ValueError("at least one study is required")

    effects = [study.effect for study in studies]
    ses = [study.se for study in studies]
    variances = [study.variance for study in studies]
    groups: dict[str, int] = {}
    for study in studies:
        groups[study.group] = groups.get(study.group, 0) + 1
    moderator_names = sorted({name for study in studies for name in study.moderators})

    return {
        "k": len(studies),
        "groups": dict(sorted(groups.items())),
        "moderators": moderator_names,
        "effect": {
            "min": min(effects),
            "max": max(effects),
            "mean": sum(effects) / len(effects),
            "median": statistics.median(effects),
        },
        "se": {
            "min": min(ses),
            "max": max(ses),
            "median": statistics.median(ses),
        },
        "variance": {
            "min": min(variances),
            "max": max(variances),
        },
    }


def to_records(studies: Sequence[StudyEffect]) -> list[dict[str, Any]]:
    """Serialize studies back to flat records (round-trips ``prepare_studies``)."""

    records: list[dict[str, Any]] = []
    for study in studies:
        record: dict[str, Any] = {
            "study": study.study,
            "effect": study.effect,
            "se": study.se,
            "group": study.group,
        }
        record.update(study.moderators)
        records.append(record)
    return records
