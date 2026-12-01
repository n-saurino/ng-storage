"""Spec 2a: Henry Hub spot (RNGWHHD, $/MMBtu, daily) from the EIA API.

EIA stopped updating its NYMEX futures series (RNGC1-RNGC4) on April 5, 2024; those
are not pulled. Futures settlements come from Databento (Spec 2b).

EIA posts spot with a lag of about three business days. Fine for the model; not a
live price feed.

Usage:
  python -m pipeline.pull_eia_prices                 # backfill from 2010 on first run, else last 30 days
  python -m pipeline.pull_eia_prices --start 2020-01-01
"""
from __future__ import annotations

import argparse
import datetime as dt
from urllib.parse import urlencode

import pandas as pd

from pipeline import _common
from pipeline._common import PullError, env, http_get, now_utc, write_raw

SOURCE = "eia_prices"
API_URL = "https://api.eia.gov/v2/natural-gas/pri/fut/data/"
SERIES = "RNGWHHD"
HISTORY_START = dt.date(2010, 1, 1)
LOOKBACK = dt.timedelta(days=30)
PAGE = 5000
PRICE_CEILING = 20.0
COLUMNS = ["series_id", "period", "value", "units", "pulled_at", "source_url"]


def fetch_rows(start: dt.date, end: dt.date | None, key: str, get=http_get) -> list[dict]:
    params = {"api_key": key, "frequency": "daily", "data[0]": "value",
              "facets[series][]": [SERIES], "sort[0][column]": "period",
              "sort[0][direction]": "asc", "start": start.isoformat(), "length": PAGE, "offset": 0}
    if end:
        params["end"] = end.isoformat()
    rows: list[dict] = []
    while True:
        response = get(API_URL, params=dict(params)).json()["response"]
        total = int(response["total"])
        batch = response["data"]
        rows.extend(batch)
        params["offset"] += len(batch)
        if not batch or params["offset"] >= total:
            break
    if len(rows) != total:
        raise PullError(f"EIA prices API: expected {total} rows, got {len(rows)}")
    return rows


def parse(rows: list[dict], pulled_at: dt.datetime, source_url: str) -> pd.DataFrame:
    df = pd.DataFrame({
        "series_id": [r["series"] for r in rows],
        "period": [dt.date.fromisoformat(r["period"]) for r in rows],
        "value": pd.to_numeric(pd.Series([r["value"] for r in rows], dtype=object), errors="raise").astype(float),
        "units": [r["units"] for r in rows],
    })
    df["pulled_at"] = pd.Timestamp(pulled_at)
    df["source_url"] = source_url
    return df[COLUMNS]


def check(df: pd.DataFrame) -> tuple[list[str], list[str]]:
    """Returns (problems, flags). Problems stop the write; flags are printed, not dropped."""
    problems, flags = [], []
    if set(df.series_id) - {SERIES}:
        problems.append(f"unexpected series: {sorted(set(df.series_id) - {SERIES})}")
    if df.duplicated(["series_id", "period"]).any():
        problems.append("duplicate (series_id, period) rows")
    weekend = [d for d in df.period if d.weekday() >= 5]
    if weekend:
        problems.append(f"{len(weekend)} weekend dates, e.g. {weekend[0]}")
    odd = df[(df.value <= 0) | (df.value >= PRICE_CEILING)]
    if len(odd):
        flags.append(f"{len(odd)} prices outside (0, {PRICE_CEILING:g}), e.g. {odd.value.iloc[0]} on {odd.period.iloc[0]}")
    return problems, flags


def pull(start: dt.date | None = None, end: dt.date | None = None, write: bool = True) -> pd.DataFrame:
    pulled_at = now_utc()
    if start is None:
        start = HISTORY_START if not _common.raw_files(SOURCE) else pulled_at.date() - LOOKBACK
    rows = fetch_rows(start, end, env("EIA_API_KEY"))
    query = {"frequency": "daily", "series": SERIES, "start": start.isoformat(), **({"end": end.isoformat()} if end else {})}
    df = parse(rows, pulled_at, f"{API_URL}?{urlencode(query)}")
    problems, flags = check(df)
    if problems:
        raise PullError("EIA prices pull failed its checks; nothing written:\n  " + "\n  ".join(problems))
    for f in flags:
        print("FLAG:", f)
    if write:
        path = write_raw(df, SOURCE, "henry_hub_spot", pulled_at)
        print(f"wrote {len(df):,} rows through {df.period.max()} to {path}")
    return df


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", type=dt.date.fromisoformat)
    p.add_argument("--end", type=dt.date.fromisoformat)
    a = p.parse_args()
    pull(a.start, a.end)


if __name__ == "__main__":
    main()
