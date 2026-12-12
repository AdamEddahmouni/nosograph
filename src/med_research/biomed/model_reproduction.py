"""Reproducibility helpers for published SBML model runs (NosoVolution lighthouse 2).

The charter asks for a verified reference trajectory, declared tolerances, an
invariant check and a diagnosed mismatch - not "the solver ran". These helpers
are deliberately engine-free so they can be tested without RoadRunner:

- :func:`parse_sedml_time_course` reads the simulation instructions (reconstructed
  and labeled when the archive publishes none);
- :func:`compare_trajectories` applies a two-sided ``atol + rtol * |reference|``
  tolerance and treats non-finite output as a failure, not a small difference;
- :func:`conservation_drift` measures whether a conserved quantity survives.

The RoadRunner integration lives in ``scripts/run_model_reproduction.py``.
"""

from __future__ import annotations

import hashlib
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

__all__ = [
    "TimeCourse",
    "TrajectoryComparison",
    "compare_trajectories",
    "conservation_drift",
    "hash_file",
    "parse_sedml_time_course",
]


@dataclass(frozen=True)
class TimeCourse:
    """Simulation instructions read from SED-ML (or a labeled default)."""

    initial_time: float
    end_time: float
    number_of_points: int
    output_start_time: float | None = None

    @property
    def points(self) -> int:
        return self.number_of_points


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sedml_time_course(path: Path) -> TimeCourse:
    """Read the first ``uniformTimeCourse`` from a SED-ML document."""
    root = ET.parse(Path(path)).getroot()
    for element in root.iter():
        if _local_name(element.tag) != "uniformTimeCourse":
            continue
        attributes = element.attrib
        return TimeCourse(
            initial_time=float(attributes["initialTime"]),
            end_time=float(attributes["outputEndTime"]),
            number_of_points=int(attributes["numberOfPoints"]),
            output_start_time=(
                float(attributes["outputStartTime"]) if "outputStartTime" in attributes else None
            ),
        )
    raise ValueError(f"no uniformTimeCourse element in {path}")


def hash_file(path: Path) -> str:
    """SHA-256 of a file, for the reproduction bundle."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@dataclass(frozen=True)
class TrajectoryComparison:
    """Element-wise agreement of two time-course matrices."""

    rows: int
    columns: int
    finite: bool
    max_abs_difference: float
    max_rel_difference: float
    passed: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "rows": self.rows,
            "columns": self.columns,
            "finite": self.finite,
            "max_abs_difference": self.max_abs_difference,
            "max_rel_difference": self.max_rel_difference,
            "passed": self.passed,
        }


def compare_trajectories(
    reference: Sequence[Sequence[float]],
    candidate: Sequence[Sequence[float]],
    *,
    rtol: float = 1e-3,
    atol: float = 1e-6,
) -> TrajectoryComparison:
    """Compare two matrices within ``atol + rtol * |reference|``.

    A non-finite candidate value fails the comparison: a NaN is missing output,
    never a negligible difference.
    """
    if len(reference) != len(candidate):
        raise ValueError("trajectories must have the same number of rows")
    if not reference:
        raise ValueError("trajectories must not be empty")
    if len(reference[0]) != len(candidate[0]):
        raise ValueError("trajectories must have the same number of columns")
    max_abs = 0.0
    max_rel = 0.0
    finite = True
    passed = True
    for ref_row, cand_row in zip(reference, candidate, strict=True):
        for expected, actual in zip(ref_row, cand_row, strict=True):
            if not (math.isfinite(expected) and math.isfinite(actual)):
                finite = False
                passed = False
                continue
            difference = abs(float(actual) - float(expected))
            max_abs = max(max_abs, difference)
            scale = abs(float(expected))
            if scale > 0:
                max_rel = max(max_rel, difference / scale)
            if difference > atol + rtol * scale:
                passed = False
    return TrajectoryComparison(
        rows=len(reference),
        columns=len(reference[0]),
        finite=finite,
        max_abs_difference=max_abs,
        max_rel_difference=max_rel,
        passed=passed,
    )


def conservation_drift(
    trajectory: Sequence[Sequence[float]],
    weights: Sequence[float],
) -> float:
    """Largest deviation of ``sum(weights * state)`` from its initial value."""
    if not trajectory:
        return 0.0
    if len(weights) != len(trajectory[0]):
        raise ValueError("weights must match the trajectory width")
    initial = sum(weight * value for weight, value in zip(weights, trajectory[0], strict=True))
    return max(
        abs(sum(weight * value for weight, value in zip(weights, row, strict=True)) - initial)
        for row in trajectory
    )
