"""Spec 2a acceptance tests, offline against the saved EIA price sample."""
import datetime as dt

import pytest

from pipeline import _common
from pipeline import pull_eia_prices as pp

T = dt.datetime(2026, 11, 30, 14, 0, tzinfo=dt.timezone.utc)


def test_sample_parses_and_passes(fixture_json):
    rows = fixture_json("eia_pri_fut_data_sample.json")["response"]["data"]
    df = pp.parse(rows, T, pp.API_URL)
    assert set(df.series_id) == {"RNGWHHD"}
    assert df.value.dtype == float
    assert pp.check(df) == ([], [])


def test_sample_spot_value(fixture_json):
    """Hand-copied from the fixture: Henry Hub spot on 2026-11-09 was 2.89."""
    df = pp.parse(fixture_json("eia_pri_fut_data_sample.json")["response"]["data"], T, pp.API_URL)
    assert df.set_index("period").value[dt.date(2026, 11, 9)] == 2.89


def test_futures_ids_are_not_requested():
    seen = {}

    class R:
        def json(self):
            return {"response": {"total": "0", "data": []}}

    def get(url, params=None):
        seen.update(params)
        return R()

    pp.fetch_rows(dt.date(2026, 1, 1), None, "KEY", get=get)
    assert seen["facets[series][]"] == ["RNGWHHD"]


def test_weekend_is_a_problem_and_outlier_is_a_flag(fixture_json):
    df = pp.parse(fixture_json("eia_pri_fut_data_sample.json")["response"]["data"], T, pp.API_URL)
    bad = df.copy()
    bad.loc[0, "period"] = dt.date(2026, 11, 7)  # a Saturday
    bad.loc[1, "value"] = 25.0
    problems, flags = pp.check(bad)
    assert any("weekend" in p for p in problems)
    assert any("outside" in f for f in flags)


def test_short_return_raises():
    class R:
        def __init__(self, data):
            self.data = data

        def json(self):
            return {"response": {"total": "5", "data": self.data}}

    calls = iter([R([{"x": 1}]), R([])])
    with pytest.raises(_common.PullError, match="expected 5 rows, got 1"):
        pp.fetch_rows(dt.date(2026, 1, 1), None, "KEY", get=lambda url, params=None: next(calls))
