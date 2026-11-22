"""Spec 3 acceptance tests, offline against saved CPC files."""
import datetime as dt
import pathlib

import pandas as pd
import pytest

from pipeline import _common
from pipeline import pull_cpc_degree_days as cpc

FIX = pathlib.Path(__file__).parent / "fixtures"
T = dt.datetime(2026, 11, 22, 19, 0, tzinfo=dt.timezone.utc)


def text(name):
    return (FIX / name).read_text()


def test_observed_utility_gas_layout():
    df = cpc.parse_file(text("cpc_observed_2026_UtilityGas.Heating.txt"), T, "u")
    assert set(df.region) == {str(i) for i in range(1, 10)} | {"CONUS"}
    assert set(df.weighting) == {"utility_gas"} and set(df.kind) == {"HDD"}
    assert df.issue_date.isna().all()
    assert df.valid_date.min() == dt.date(2026, 1, 1)
    assert cpc.check_observed(df) == []


def test_observed_spot_values():
    """Hand-copied from the raw files."""
    g26 = cpc.parse_file(text("cpc_observed_2026_UtilityGas.Heating.txt"), T, "u").set_index(["region", "valid_date"]).value
    assert g26[("1", dt.date(2026, 1, 1))] == 40
    assert g26[("CONUS", dt.date(2026, 1, 2))] == 31
    g10 = cpc.parse_file(text("cpc_observed_2010_UtilityGas.Heating.txt"), T, "u").set_index(["region", "valid_date"]).value
    assert g10[("CONUS", dt.date(2010, 1, 3))] == 41


def test_observed_2010_is_a_full_year():
    df = cpc.parse_file(text("cpc_observed_2010_UtilityGas.Heating.txt"), T, "u")
    assert df.valid_date.nunique() == 365 and cpc.check_observed(df) == []


def test_states_file_has_48_states_population_weighted():
    df = cpc.parse_file(text("cpc_observed_2026_StatesCONUS.Heating.txt"), T, "u")
    assert df.region.nunique() == 48 and "CONUS" not in set(df.region)
    assert set(df.weighting) == {"population"}


def test_forecast_drops_total_and_keys_on_issue_date():
    df = cpc.parse_file(text("cpc_forecast_2026_11_20_StatesCONUS.Heating.txt"), T, "f")
    assert set(df.issue_date) == {dt.date(2026, 11, 20)}
    assert df.valid_date.nunique() == 7 and df.valid_date.min() == dt.date(2026, 11, 20)
    assert df.series_id.str.endswith(":20261120").all()
    al = df[df.region == "AL"].set_index("valid_date").value
    assert al[dt.date(2026, 11, 20)] == 3 and al.sum() == 61  # matches the file's Total column
    assert cpc.check_forecast(df) == []


def test_cooling_files_parse():
    df = cpc.parse_file(text("cpc_forecast_2026_11_20_Population.Cooling.txt"), T, "f")
    assert set(df.kind) == {"CDD"} and (df.value >= 0).all()


def test_bad_layout_raises():
    with pytest.raises(_common.PullError, match="unexpected CPC layout"):
        cpc.parse_file("hello\nworld\n\n", T, "x")


def test_short_row_raises():
    bad = text("cpc_forecast_2026_11_20_Population.Cooling.txt").replace("CONUS|1|1|1|0|0|0|0|3", "CONUS|1|1")
    with pytest.raises(_common.PullError, match="CONUS has 2 values"):
        cpc.parse_file(bad, T, "x")


def test_check_observed_flags_gaps_and_negatives():
    df = cpc.parse_file(text("cpc_observed_2010_UtilityGas.Heating.txt"), T, "u")
    holed = df[df.valid_date != dt.date(2010, 2, 1)].copy()
    holed.loc[holed.index[0], "value"] = -1
    problems = " | ".join(cpc.check_observed(holed))
    assert "missing day" in problems and "negative" in problems


class _Resp:
    def __init__(self, t):
        self.text = t


def _fake_get(url, params=None):
    name = url.rsplit("/", 1)[1]
    if "/2026/11/21/" in url:
        raise _common.PullError("HTTP 404 from " + url)
    return _Resp(text(f"cpc_forecast_2026_11_20_{name}"))


def test_pull_forecasts_writes_one_file_per_issue_date_and_skips_missing(raw_dir):
    done = cpc.pull_forecasts(dt.date(2026, 11, 20), dt.date(2026, 11, 21), get=_fake_get, sleep=lambda s: None)
    assert done == [dt.date(2026, 11, 20)]
    files = list(raw_dir.glob("cpc_forecast/*/*.parquet"))
    assert len(files) == 1 and "forecast_20261120" in files[0].name
    assert cpc.stored_issue_dates() == {dt.date(2026, 11, 20)}
    # A second run does not refetch what is stored.
    assert cpc.pull_forecasts(dt.date(2026, 11, 20), dt.date(2026, 11, 20), get=_fake_get, sleep=lambda s: None) == []


def test_issue_date_mismatch_raises(raw_dir):
    with pytest.raises(_common.PullError, match="says it was issued 2026-11-20"):
        cpc.pull_forecast(dt.date(2026, 11, 19), get=lambda u, params=None: _Resp(text("cpc_forecast_2026_11_20_" + u.rsplit("/", 1)[1])))


def test_bad_date_is_skipped_and_reported_at_the_end(raw_dir):
    def get(url, params=None):
        body = text("cpc_forecast_2026_11_20_" + url.rsplit("/", 1)[1])
        if "/2026/11/20/" in url and "UtilityGas" in url:
            body = body.replace("CONUS|13|", "CONUS|-5|", 1)  # a real negative, not the missing code
        if "/2026/11/21/" in url:
            body = body.replace("0000UTC 20261120", "0000UTC 20261121")
        return _Resp(body)
    with pytest.raises(_common.PullError, match="1 issue dates failed checks"):
        cpc.pull_forecasts(dt.date(2026, 11, 20), dt.date(2026, 11, 21), get=get, sleep=lambda s: None)
    assert cpc.stored_issue_dates() == {dt.date(2026, 11, 21)}


def _all_missing(body):
    lines = body.splitlines()
    out = lines[:4]
    for ln in lines[4:]:
        parts = ln.split("|")
        out.append("|".join([parts[0]] + ["-9999"] * (len(parts) - 1)))
    return "\n".join(out)


def test_missing_code_becomes_null_and_partial_issue_is_kept(raw_dir):
    def get(url, params=None):
        body = text("cpc_forecast_2026_11_20_" + url.rsplit("/", 1)[1])
        return _Resp(body.replace("CONUS|13|13|15|19|24|25|24|", "CONUS|13|13|15|19|24|25|-9999|"))
    df = cpc.pull_forecast(dt.date(2026, 11, 20), get=get)
    conus = df[df.series_id == "utility_gas:HDD:CONUS:20261120"].set_index("valid_date").value
    assert pd.isna(conus[dt.date(2026, 11, 26)]) and conus[dt.date(2026, 11, 20)] == 13
    assert cpc.stored_issue_dates() == {dt.date(2026, 11, 20)}


def test_fully_missing_issue_counts_as_missing(raw_dir):
    get = lambda url, params=None: _Resp(_all_missing(text("cpc_forecast_2026_11_20_" + url.rsplit("/", 1)[1])))
    assert cpc.pull_forecasts(dt.date(2026, 11, 20), dt.date(2026, 11, 20), get=get, sleep=lambda s: None) == []
    assert not raw_dir.exists()


def test_empty_file_counts_as_missing(raw_dir):
    assert cpc.pull_forecasts(dt.date(2023, 8, 8), dt.date(2023, 8, 8),
                              get=lambda url, params=None: _Resp(""), sleep=lambda s: None) == []
    assert not raw_dir.exists()
