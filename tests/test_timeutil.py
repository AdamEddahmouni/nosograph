"""Regression tests for the shared UTC clock (W5-G1 / issue #58)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from med_research import timeutil

FILENAME_SHAPE = re.compile(r"^\d{8}T\d{6}Z$")


@pytest.mark.unit
def test_utc_now_is_aware_utc():
    before = datetime.now(UTC)
    moment = timeutil.utc_now()
    after = datetime.now(UTC)

    assert moment.tzinfo is UTC
    assert moment.utcoffset() == timedelta(0)
    assert before <= moment <= after


@pytest.mark.unit
def test_utc_today_matches_utc_now():
    assert timeutil.utc_today() == timeutil.utc_now().date()


@pytest.mark.unit
def test_iso_utc_of_now_has_explicit_offset():
    rendered = timeutil.iso_utc()

    assert rendered.endswith("+00:00")
    assert datetime.fromisoformat(rendered).utcoffset() == timedelta(0)


@pytest.mark.unit
def test_iso_utc_treats_naive_values_as_utc_without_shifting():
    naive = datetime(2026, 12, 6, 13, 45, 0)

    rendered = timeutil.iso_utc(naive)

    assert rendered == "2026-12-06T13:45:00+00:00"


@pytest.mark.unit
def test_iso_utc_keeps_an_explicit_non_utc_offset():
    aware = datetime(2026, 12, 6, 13, 45, tzinfo=timezone(timedelta(hours=2)))

    assert timeutil.iso_utc(aware) == "2026-12-06T13:45:00+02:00"


@pytest.mark.unit
def test_filename_token_shape_and_exact_value():
    assert FILENAME_SHAPE.match(timeutil.filename_token())

    fixed = datetime(2026, 12, 6, 1, 2, 3, tzinfo=UTC)
    assert timeutil.filename_token(fixed) == "20261206T010203Z"


@pytest.mark.unit
def test_filename_token_converts_to_utc():
    plus_two = datetime(2026, 12, 6, 23, 30, tzinfo=timezone(timedelta(hours=2)))

    assert timeutil.filename_token(plus_two) == "20261206T213000Z"


@pytest.mark.unit
def test_filename_token_treats_naive_as_utc():
    assert timeutil.filename_token(datetime(2026, 12, 6, 1, 2, 3)) == "20261206T010203Z"


@pytest.mark.unit
def test_as_utc_normalizes_naive_and_other_offsets():
    naive = datetime(2026, 12, 6, 13, 45)

    assert timeutil.as_utc(naive) == naive.replace(tzinfo=UTC)
    plus_two = datetime(2026, 12, 6, 13, 45, tzinfo=timezone(timedelta(hours=2)))
    assert timeutil.as_utc(plus_two) == datetime(2026, 12, 6, 11, 45, tzinfo=UTC)


@pytest.mark.unit
def test_local_now_is_aware():
    assert timeutil.local_now().tzinfo is not None
