"""Spec 4 storage layer: latest() and as_of() over append-only raw files."""
import datetime as dt

import pandas as pd
import pytest

from pipeline import _common, store

S = "NW2_EPG0_SWO_R48_BCF"
T1 = dt.datetime(2026, 11, 14, 15, 0, tzinfo=dt.timezone.utc)
T2 = dt.datetime(2026, 11, 21, 15, 0, tzinfo=dt.timezone.utc)


def _pull(rows, pulled_at):
    df = pd.DataFrame(rows, columns=["series_id", "period", "value"])
    df["units"] = "BCF"
    df["pulled_at"] = pd.Timestamp(pulled_at)
    df["source_url"] = "test"
    _common.write_raw(df, "eia_storage", "storage_api", pulled_at)


@pytest.fixture
def revised(raw_dir):
    # First pull: two weeks. Second pull a week later revises Nov 6 and adds Nov 13.
    _pull([(S, dt.date(2026, 10, 30), 3801.0), (S, dt.date(2026, 11, 6), 3862.0)], T1)
    _pull([(S, dt.date(2026, 11, 6), 3860.0), (S, dt.date(2026, 11, 13), 3900.0)], T2)


def test_latest_takes_the_newest_value(revised):
    df = store.latest("eia_storage").set_index("period").value
    assert df.to_dict() == {dt.date(2026, 10, 30): 3801.0, dt.date(2026, 11, 6): 3860.0,
                            dt.date(2026, 11, 13): 3900.0}


def test_as_of_returns_the_value_known_then(revised):
    df = store.as_of("eia_storage", "2026-11-20 00:00").set_index("period").value
    assert df.to_dict() == {dt.date(2026, 10, 30): 3801.0, dt.date(2026, 11, 6): 3862.0}


def test_as_of_accepts_other_time_zones(revised):
    # 10:00 New York on Nov 21 is 15:00 UTC: the second pull counts.
    df = store.as_of("eia_storage", pd.Timestamp("2026-11-21 10:00", tz="America/New_York"))
    assert dt.date(2026, 11, 13) in set(df.period)


def test_period_is_a_plain_date(revised):
    p = store.latest("eia_storage").period.iloc[0]
    assert isinstance(p, dt.date) and not isinstance(p, dt.datetime)


def test_missing_source_raises(raw_dir):
    with pytest.raises(_common.PullError, match="no raw files"):
        store.latest("nothing_here")
