"""Spec 4: the only two ways the rest of the project reads raw data.

    from pipeline import store
    levels = store.latest("eia_storage")
    known_then = store.as_of("eia_storage", "2025-01-08 15:00")   # UTC unless a zone is given

Both read every Parquet file under data/raw/<source>/ through DuckDB and keep, for each
(series_id, period), the most recently pulled row. as_of() only considers rows pulled at
or before the timestamp, so a backtest sees what was known then.

Point-in-time history starts on the first pull date (2026-11-14 for EIA storage). For
earlier periods, as_of() returns today's revised values; backtests before that date use
revised data.
"""
from __future__ import annotations

import datetime as dt

import duckdb
import pandas as pd

from pipeline import _common

_QUERY = """
SELECT * EXCLUDE (_rank) FROM (
    SELECT *, row_number() OVER (PARTITION BY series_id, period ORDER BY pulled_at DESC) AS _rank
    FROM read_parquet(?, union_by_name = true)
    {where}
)
WHERE _rank = 1
ORDER BY series_id, period
"""


def _read(source: str, cutoff: pd.Timestamp | None) -> pd.DataFrame:
    files = _common.raw_files(source)
    if not files:
        raise _common.PullError(f"no raw files for source {source!r} under {_common.RAW / source}")
    con = duckdb.connect()
    params: list = [[str(f) for f in files]]
    where = ""
    if cutoff is not None:
        where = "WHERE pulled_at <= ?"
        params.append(cutoff.to_pydatetime())
    df = con.execute(_QUERY.format(where=where), params).df()
    con.close()
    df["period"] = pd.to_datetime(df["period"]).dt.date
    df["pulled_at"] = pd.to_datetime(df["pulled_at"], utc=True)
    return df


def latest(source: str) -> pd.DataFrame:
    """The most recent value for each (series_id, period)."""
    return _read(source, None)


def as_of(source: str, timestamp: str | dt.datetime | pd.Timestamp) -> pd.DataFrame:
    """The most recent value for each (series_id, period) pulled at or before `timestamp`."""
    ts = pd.Timestamp(timestamp)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return _read(source, ts)
