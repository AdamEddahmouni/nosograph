"""Unit tests for the SBML model-reproduction helpers (#206)."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.biomed.model_reproduction import (
    TimeCourse,
    compare_trajectories,
    conservation_drift,
    hash_file,
    parse_sedml_time_course,
)

pytestmark = pytest.mark.unit

SEDML = """<?xml version="1.0" encoding="UTF-8"?>
<sedML xmlns="http://sed-ml.org/sed-ml/level1/version4" level="1" version="4">
  <listOfSimulations>
    <uniformTimeCourse id="sim1" initialTime="0" outputStartTime="0"
                       outputEndTime="100" numberOfPoints="1000">
      <algorithm kisaoID="KISAO:0000019"/>
    </uniformTimeCourse>
  </listOfSimulations>
</sedML>
"""


def test_parse_sedml_time_course(tmp_path: Path):
    path = tmp_path / "sim.sedml"
    path.write_text(SEDML, encoding="utf-8")
    course = parse_sedml_time_course(path)
    assert course == TimeCourse(
        initial_time=0.0, end_time=100.0, number_of_points=1000, output_start_time=0.0
    )
    assert course.points == 1000


def test_parse_sedml_rejects_document_without_time_course(tmp_path: Path):
    path = tmp_path / "empty.sedml"
    path.write_text("<sedML xmlns='http://sed-ml.org/sed-ml/level1/version4'/>", encoding="utf-8")
    with pytest.raises(ValueError, match="no uniformTimeCourse"):
        parse_sedml_time_course(path)


def test_hash_file_is_content_addressed(tmp_path: Path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("same", encoding="utf-8")
    second.write_text("same", encoding="utf-8")
    assert hash_file(first) == hash_file(second)
    second.write_text("different", encoding="utf-8")
    assert hash_file(first) != hash_file(second)


def test_compare_identical_trajectories_passes():
    trajectory = [[0.0, 1.0], [1.0, 2.0]]
    result = compare_trajectories(trajectory, trajectory)
    assert result.passed and result.finite
    assert result.max_abs_difference == 0.0


def test_compare_within_tolerance_passes_and_outside_fails():
    reference = [[1.0, 10.0]]
    within = [[1.0005, 10.005]]
    outside = [[1.5, 10.0]]
    assert compare_trajectories(reference, within, rtol=1e-3, atol=1e-6).passed
    assert not compare_trajectories(reference, outside, rtol=1e-3, atol=1e-6).passed


def test_compare_treats_non_finite_as_failure():
    result = compare_trajectories([[1.0]], [[float("nan")]])
    assert result.finite is False
    assert result.passed is False


def test_compare_rejects_shape_mismatch():
    with pytest.raises(ValueError, match="same number of rows"):
        compare_trajectories([[1.0]], [[1.0], [2.0]])
    with pytest.raises(ValueError, match="same number of columns"):
        compare_trajectories([[1.0]], [[1.0, 2.0]])


def test_conservation_drift_detects_a_broken_invariant():
    conserved = [[1.0, 2.0], [1.5, 1.5], [2.0, 1.0]]
    assert conservation_drift(conserved, [1.0, 1.0]) == pytest.approx(0.0)
    drifting = [[1.0, 2.0], [1.5, 1.6]]
    assert conservation_drift(drifting, [1.0, 1.0]) == pytest.approx(0.1)


def test_conservation_drift_rejects_weight_mismatch():
    with pytest.raises(ValueError, match="weights"):
        conservation_drift([[1.0, 2.0]], [1.0])
