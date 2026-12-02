"""Tests for pipeline/panel.py.

How these tests work
--------------------
* Each test function starts with `test_`; pytest finds and runs them.
* `raw_dir` (from tests/conftest.py) points data/raw/ at a temporary folder, so
  tests write fake pulls there and never touch your real data.
* `_write_pull` below creates one fake EIA pull: you give it the weeks and the
  Lower 48 levels, it writes all eight series (regions derived from L48 so the
  numbers are consistent) through the same write_raw the real puller uses.
* Then the test calls panel code and `assert`s what should be true. If an
  assert fails, pytest prints both sides.

Run just this file:  pytest tests/test_panel.py -v
"""
import datetime as dt

import pandas as pd
import pytest

from pipeline import _common, panel

T1 = dt.datetime(2026, 11, 14, 15, 0, tzinfo=dt.timezone.utc)   # first fake pull
T2 = dt.datetime(2026, 11, 21, 15, 0, tzinfo=dt.timezone.utc)   # a week later


def _write_pull(weeks, l48_levels, pulled_at):
    """Write a fake eia_storage pull. Regions are fixed shares of L48."""
    shares = {"NW2_EPG0_SWO_R31_BCF": 0.25, "NW2_EPG0_SWO_R32_BCF": 0.30,
              "NW2_EPG0_SWO_R33_BCF": 0.30, "NW2_EPG0_SSO_R33_BCF": 0.10,
              "NW2_EPG0_SNO_R33_BCF": 0.20, "NW2_EPG0_SWO_R34_BCF": 0.07,
              "NW2_EPG0_SWO_R35_BCF": 0.08}
    rows = []
    for week, level in zip(weeks, l48_levels):
        rows.append(("NW2_EPG0_SWO_R48_BCF", week, float(level)))
        rows += [(sid, week, float(level) * s) for sid, s in shares.items()]
    df = pd.DataFrame(rows, columns=["series_id", "period", "value"])
    df["units"] = "BCF"
    df["pulled_at"] = pd.Timestamp(pulled_at)
    df["source_url"] = "test"
    _common.write_raw(df, "eia_storage", "storage_api", pulled_at)


def _write_hdd(first_day, n_days, value, pulled_at=T1):
    """Write fake observed gas-weighted CONUS HDD: n_days days of `value` from first_day."""
    days = [d.date() for d in pd.date_range(first_day, periods=n_days, freq="D")]
    df = pd.DataFrame({"series_id": "utility_gas:HDD:CONUS", "period": days, "valid_date": days,
                       "value": float(value), "units": "degree days"})
    df["pulled_at"] = pd.Timestamp(pulled_at)
    df["source_url"] = "test"
    _common.write_raw(df, "cpc_observed", "observed_test", pulled_at)


def _fridays(start, n):
    """n consecutive Fridays as plain dates, starting at `start` (a Friday)."""
    return [d.date() for d in pd.date_range(start, periods=n, freq="W-FRI")]


# ---------------------------------------------------------------------------
# 1. COMPLETE EXAMPLE: the weekly change is this week's level minus last week's
# ---------------------------------------------------------------------------
def test_weekly_change_is_level_difference(raw_dir):
    # Arrange: three weeks of fake data, levels 3801, 3862, 3882.
    weeks = _fridays("2026-10-30", 3)
    _write_pull(weeks, [3801, 3862, 3882], T1)
    _write_hdd("2026-10-01", 60, 10)   # weather covering those weeks

    # Act: build the panel from that data.
    p = panel.build_storage_panel()

    # Assert: changes are +61 and +20; the first week has no prior week, so NaN.
    assert p["l48_change"].tolist()[1:] == [61.0, 20.0]
    assert pd.isna(p["l48_change"].iloc[0])
    assert p.index.name == "week_ending"


# ---------------------------------------------------------------------------
# 2. YOUR TURN: nearest-Friday matching across a 53-Friday year (2021)
# ---------------------------------------------------------------------------
def test_same_week_handles_53_friday_year():
    # No fake files needed: _same_week only looks at dates.
    index = pd.date_range("2020-01-03", "2022-12-30", freq="W-FRI")
    matched = panel._same_week(index, 1)

    # Expected (worked out by hand):
    #   2022-01-07 -> 2021-01-08   (2021-01-07 is a Thursday; nearest Friday is the 8th)
    #   2021-12-31 -> 2021-01-01   (2020-12-31 is a Thursday; Jan 1, 2021 is 1 day away)
    #   2020-06-05 -> NaT          (a year earlier is before the index starts)
    assert matched.loc[pd.Timestamp("2022-01-07")] == pd.Timestamp("2021-01-08")
    assert matched.loc[pd.Timestamp("2021-12-31")] == pd.Timestamp("2021-01-01")
    assert pd.isna(matched.loc[pd.Timestamp("2020-06-05")])


# ---------------------------------------------------------------------------
# 3. YOUR TURN: a missing week raises ValueError instead of a silent 2-week change
# ---------------------------------------------------------------------------
def test_missing_week_raises(raw_dir):
    weeks = _fridays("2026-10-30", 4)
    weeks = weeks[:2] + weeks[3:]
    _write_pull(weeks, [3801, 3862, 3882], T1)
    with pytest.raises(ValueError, match="1 missing week"):
        panel.build_storage_panel()


# ---------------------------------------------------------------------------
# 4. YOUR TURN: a cutoff only sees data pulled at or before it
# ---------------------------------------------------------------------------
def test_cutoff_excludes_later_pull(raw_dir):
    _write_hdd("2026-10-01", 60, 10)   # weather covering those weeks
    weeks = _fridays("2026-10-30", 2)
    _write_pull(weeks, [3801, 3862], T1)
    more_weeks = _fridays("2026-10-30", 3)
    _write_pull(more_weeks, [3801, 3862, 3882], T2)
    known_then = panel.build_storage_panel("2026-11-18")
    assert known_then.index.max() == pd.Timestamp("2026-11-06")
    latest = panel.build_storage_panel()
    assert latest.index.max() == pd.Timestamp("2026-11-13")