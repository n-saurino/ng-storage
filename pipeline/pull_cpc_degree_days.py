"""Spec 3: NOAA CPC weighted degree days, observed and archived 7-day forecasts.

Files are pipe-delimited: three header lines (Product, Regions, Weights), then a
'Region|YYYYMMDD|...' row and one row per region (nine Census divisions + CONUS, or
the 48 states). Forecast files add a 'Total' column, which is dropped.

Two raw sources:
  cpc_observed  one file per year per run; series_id = '<weighting>:<kind>:<region>'
  cpc_forecast  one file per issue date;  series_id = '<weighting>:<kind>:<region>:<issue YYYYMMDD>'

Point-in-time for forecasts comes from issue_date, not pulled_at: the archive is
backfilled today, so a backtest must filter forecasts on issue_date.

Usage:
  python -m pipeline.pull_cpc_degree_days                    # current year observed + new forecasts
  python -m pipeline.pull_cpc_degree_days --observed-from 2010
  python -m pipeline.pull_cpc_degree_days --forecasts-from 2020-01-01   # long: ~2,500 issue dates
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import time

import pandas as pd

from pipeline import _common
from pipeline._common import PullError, http_get, now_utc, write_raw

BASE = "https://ftp.cpc.ncep.noaa.gov/htdocs/degree_days/weighted"
OBSERVED, FORECAST = "cpc_observed", "cpc_forecast"
FILES = ["UtilityGas.Heating.txt", "Population.Heating.txt", "Population.Cooling.txt",
         "StatesCONUS.Heating.txt", "StatesCONUS.Cooling.txt"]
OBSERVED_START_YEAR = 2010
FORECAST_START = dt.date(2020, 1, 1)
COLUMNS = ["series_id", "period", "value", "units", "issue_date", "valid_date", "region",
           "weighting", "kind", "pulled_at", "source_url"]
_WEIGHTS = {"utility gas": "utility_gas", "population": "population"}
_ISSUED = re.compile(r"Issued\s+\d{4}UTC\s+(\d{8})")
MISSING = -9999  # CPC's missing-value code; stored as null


def observed_url(year: int, name: str) -> str:
    return f"{BASE}/daily_data/{year}/{name}"


def forecast_url(issue: dt.date, name: str) -> str:
    return f"{BASE}/daily_forecasts_7day/{issue:%Y}/{issue:%m}/{issue:%d}/{name}"


def parse_file(text: str, pulled_at: dt.datetime, source_url: str) -> pd.DataFrame:
    """One CPC file to long rows. Raises PullError if the layout is not what we expect."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    head = {ln.split(":", 1)[0]: ln.split(":", 1)[1].strip() for ln in lines[:3] if ":" in ln}
    if set(head) != {"Product", "Regions", "Weights"} or not lines[3].startswith("Region|"):
        raise PullError(f"unexpected CPC layout in {source_url}: {lines[:4]}")
    product = head["Product"]
    kind = "HDD" if "Heating" in product else "CDD" if "Cooling" in product else None
    weighting = _WEIGHTS.get(head["Weights"].lower())
    if kind is None or weighting is None:
        raise PullError(f"unknown product or weighting in {source_url}: {product!r}, {head['Weights']!r}")
    m = _ISSUED.search(product)
    issue = dt.datetime.strptime(m.group(1), "%Y%m%d").date() if m else None

    cols = lines[3].split("|")[1:]
    keep = [i for i, c in enumerate(cols) if c != "Total"]
    dates = [dt.datetime.strptime(cols[i], "%Y%m%d").date() for i in keep]
    rows = []
    for ln in lines[4:]:
        parts = ln.split("|")
        region, values = parts[0], parts[1:]
        if len(values) != len(cols):
            raise PullError(f"{source_url}: region {region} has {len(values)} values, expected {len(cols)}")
        for i, d in zip(keep, dates):
            v = values[i]
            x = float(v) if v not in ("", "-") else float("nan")
            rows.append((region, d, float("nan") if x == MISSING else x))
    df = pd.DataFrame(rows, columns=["region", "valid_date", "value"])
    df["weighting"], df["kind"], df["issue_date"] = weighting, kind, issue
    base = df.weighting + ":" + df.kind + ":" + df.region
    df["series_id"] = base if issue is None else base + ":" + issue.strftime("%Y%m%d")
    df["period"] = df.valid_date
    df["units"] = "degree days"
    df["pulled_at"] = pd.Timestamp(pulled_at)
    df["source_url"] = source_url
    return df[COLUMNS]


def fetch_text(url: str, get=http_get) -> str:
    return get(url).text


# ---------- Observed ----------

def pull_observed(years: list[int], get=http_get, write: bool = True) -> pd.DataFrame:
    frames = []
    for year in years:
        pulled_at = now_utc()
        parts = [parse_file(fetch_text(observed_url(year, f), get), pulled_at, observed_url(year, f)) for f in FILES]
        df = pd.concat(parts, ignore_index=True)
        problems = check_observed(df)
        if problems:
            raise PullError(f"CPC observed {year} failed its checks; nothing written:\n  " + "\n  ".join(problems))
        if write:
            write_raw(df, OBSERVED, f"observed_{year}", pulled_at)
        frames.append(df)
        n_missing = int(df.value.isna().sum())
        print(f"observed {year}: {len(df):,} rows, through {df.valid_date.max()}"
              + (f", {n_missing} missing values (CPC code {MISSING})" if n_missing else ""))
    return pd.concat(frames, ignore_index=True)


def check_observed(df: pd.DataFrame) -> list[str]:
    problems = []
    neg = df[df.value < 0]
    if len(neg):
        problems.append(f"{len(neg)} negative degree-day values")
    for sid, g in df.groupby("series_id"):
        d = pd.to_datetime(g.valid_date).sort_values()
        expected = pd.date_range(f"{d.iloc[0].year}-01-01", d.iloc[-1], freq="D")
        missing = expected.difference(d)
        if len(missing):
            problems.append(f"{sid}: {len(missing)} missing day(s), first {missing[0].date()}")
        if d.duplicated().any():
            problems.append(f"{sid}: duplicate days")
    return problems


# ---------- Forecasts ----------

def pull_forecast(issue: dt.date, get=http_get, write: bool = True) -> pd.DataFrame | None:
    """All five files for one issue date. Returns None if CPC has no folder for that date."""
    pulled_at = now_utc()
    parts = []
    for f in FILES:
        url = forecast_url(issue, f)
        try:
            text = fetch_text(url, get)
        except PullError as e:
            if "HTTP 404" in str(e):
                return None
            raise
        if not text.strip():
            return None  # CPC sometimes publishes an empty file instead of no file
        df = parse_file(text, pulled_at, url)
        if df.issue_date.iloc[0] != issue:
            raise PullError(f"{url} says it was issued {df.issue_date.iloc[0]}, not {issue}")
        parts.append(df)
    df = pd.concat(parts, ignore_index=True)
    if df.value.isna().all():
        return None  # CPC published the files but every value is the missing code
    problems = check_forecast(df)
    if problems:
        raise PullError(f"CPC forecast {issue} failed its checks; nothing written:\n  " + "\n  ".join(problems))
    if write:
        write_raw(df, FORECAST, f"forecast_{issue:%Y%m%d}", pulled_at)
    return df


def check_forecast(df: pd.DataFrame) -> list[str]:
    problems = []
    neg = df[df.value < 0]
    if len(neg):
        r = neg.iloc[0]
        problems.append(f"{len(neg)} negative values, e.g. {r.value:g} for {r.series_id} on {r.valid_date}"
                        f" in {r.source_url.rsplit('/', 1)[1]}")
    days = df.groupby("series_id").valid_date.nunique()
    if (days != 7).any():
        problems.append(f"{(days != 7).sum()} series without exactly 7 forecast days")
    return problems


def stored_issue_dates() -> set[dt.date]:
    out = set()
    for f in _common.raw_files(FORECAST):
        m = re.search(r"forecast_(\d{8})_", f.name)
        if m:
            out.add(dt.datetime.strptime(m.group(1), "%Y%m%d").date())
    return out


def pull_forecasts(start: dt.date, end: dt.date, get=http_get, sleep=time.sleep, write: bool = True) -> list[dt.date]:
    """Every issue date in [start, end] not already stored. Missing CPC folders are logged, not fatal."""
    have = stored_issue_dates()
    missing, done, failed, partial = [], [], [], 0
    d = start
    while d <= end:
        if d not in have:
            try:
                df = pull_forecast(d, get, write)
                if df is None:
                    missing.append(d)
                else:
                    done.append(d)
                    partial += bool(df.value.isna().any())
            except PullError as e:
                if "failed its checks" not in str(e):
                    raise  # network or layout problems stop the run
                failed.append((d, str(e).split("\n", 1)[1].strip()))
                print(f"SKIPPED {d}: {failed[-1][1]}")
            sleep(0.2)  # be polite to a public file server
        d += dt.timedelta(days=1)
    print(f"forecasts: {len(done)} issue dates written ({partial} with some days missing),"
          f" {len(missing)} missing on CPC" + (f" (e.g. {missing[:5]})" if missing else ""))
    if failed:
        raise PullError(f"{len(failed)} issue dates failed checks and were not written: "
                        + ", ".join(str(f[0]) for f in failed[:10]) + (" ..." if len(failed) > 10 else ""))
    return done


def pull(observed_from: int | None = None, forecasts_from: dt.date | None = None) -> None:
    today = now_utc().date()
    first_year = observed_from or (today.year - 1 if today.month == 1 and today.day <= 7 else today.year)
    pull_observed(list(range(first_year, today.year + 1)))
    if forecasts_from is None:
        have = stored_issue_dates()
        forecasts_from = max(have) + dt.timedelta(days=1) if have else today - dt.timedelta(days=3)
    pull_forecasts(forecasts_from, today)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--observed-from", type=int, help=f"first year of observed data (history starts {OBSERVED_START_YEAR})")
    p.add_argument("--forecasts-from", type=dt.date.fromisoformat, help=f"first issue date (archive starts {FORECAST_START})")
    a = p.parse_args()
    pull(a.observed_from, a.forecasts_from)


if __name__ == "__main__":
    main()
