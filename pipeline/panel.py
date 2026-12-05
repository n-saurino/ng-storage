"""Weekly storage panel: one row per EIA report week (week-ending Friday).

    from pipeline import panel
    p = panel.build_storage_panel()                      # latest data
    p = panel.build_storage_panel("2025-01-08 15:00")    # as known then (UTC)

Columns, for l48 and each region (east, midwest, south_central, sc_salt,
sc_nonsalt, mountain, pacific):
    <name>_level      working gas in storage, Bcf
    <name>_change     this week's level minus last week's (the model target)
    <name>_change_ly  the change in the comparable week one year earlier
    <name>_change_5y  mean change in the comparable weeks of the prior five years
plus hdd_gw (gas-weighted HDD, storage week Fri-Thu) and hdd_gw_5y (mean hdd_gw
in the same comparable weeks used for _change_5y)
plus reclass_flag (True in EIA reclassification weeks; all False until the
list in data/manual/reclassifications.csv exists).

Conventions:
  * The change is computed from levels, so it includes reclassifications;
    those weeks are flagged and excluded from model fits. Calls are graded
    against EIA's headline net change.
  * The comparable week k years back is the report week whose Friday is
    nearest the same calendar date; no match within 3 days gives NaN.
    Benchmarks are blank until enough history exists (five years for _5y).
  * Point-in-time reads go through store.as_of(); before the first pull
    date (2026-11-14) history is EIA's revised data.
  * Missing report weeks raise ValueError instead of being skipped, so a
    change never silently spans two weeks.
"""

import pandas as pd

from pipeline import store

SERIES_MAPPING = {
    "NW2_EPG0_SWO_R48_BCF": "l48",
    "NW2_EPG0_SWO_R31_BCF": "east",
    "NW2_EPG0_SWO_R32_BCF": "midwest",
    "NW2_EPG0_SWO_R33_BCF": "south_central",
    "NW2_EPG0_SSO_R33_BCF": "sc_salt",
    "NW2_EPG0_SNO_R33_BCF": "sc_nonsalt",
    "NW2_EPG0_SWO_R34_BCF": "mountain",
    "NW2_EPG0_SWO_R35_BCF": "pacific",
}

EIA_SOURCE = "eia_storage"
CPC_SOURCE = "cpc_observed"
GAS_HDD_SERIES = "utility_gas:HDD:CONUS"


def build_storage_panel(cutoff=None) -> pd.DataFrame:
    """Builds the weekly panel described in the module docstring.

    Args:
        cutoff: UTC timestamp string; only data pulled before it. None for latest.

    Returns:
        DataFrame indexed by week_ending (Fridays).
    """
    levels = _levels_wide(cutoff)
    changes = levels.diff()
    hdd = _weekly_hdd(cutoff).reindex(levels.index)
    hdd_pasts = []
    pasts = []
    for i in range(1, 6):
        matched = _same_week(changes.index, i)
        past = changes.reindex(matched.values)
        past.index = changes.index
        pasts.append(past)

        hdd_past = hdd.reindex(matched.values)
        hdd_past.index = hdd.index
        hdd_pasts.append(hdd_past)

    five_year = sum(pasts) / 5
    five_year = five_year.add_suffix("_change_5y")
    hdd_5y = (sum(hdd_pasts) / 5).rename("hdd_gw_5y")

    panel = pd.concat([
        levels.add_suffix("_level"),
        changes.add_suffix("_change"),
        pasts[0].add_suffix("_change_ly"),
        five_year,
        hdd,
        hdd_5y,
    ], axis=1)
    panel["reclass_flag"] = False

    return panel


def _levels_wide(cutoff) -> pd.DataFrame:
    """Storage levels, one column per region, one row per week-ending Friday.

    Raises:
        ValueError: If any report week between the first and last is missing.
    """
    raw_levels = store.as_of(EIA_SOURCE, cutoff) if cutoff is not None else store.latest(EIA_SOURCE)
    wide = raw_levels.pivot(index="period", columns="series_id", values="value")
    wide = wide.rename(columns=SERIES_MAPPING)
    wide.index = pd.to_datetime(wide.index)
    wide = wide.sort_index()

    full_range = pd.date_range(start=wide.index[0], end=wide.index[-1], freq="W-FRI")

    wide = wide.reindex(full_range)
    wide = wide[list(SERIES_MAPPING.values())]
    wide.index.name = "week_ending"
    wide.columns.name = None
    missing = wide.index[wide.isna().any(axis=1)]

    if len(missing):
        shown = ", ".join(d.strftime("%Y-%m-%d") for d in missing[:5])
        more = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
        raise ValueError(
            f"storage panel has {len(missing)} missing week(s): {shown}{more} "
            f"(source {EIA_SOURCE}, cutoff {cutoff})"
        )

    return wide


def _same_week(index, years_back) -> pd.Series:
    """Maps each week to the week nearest the same date `years_back` years earlier.

    Returns:
        Series of matched dates indexed like `index`; NaT if none within 3 days.
    """
    targets = index - pd.DateOffset(years=years_back)
    positions = index.get_indexer(targets, method="nearest")
    dates = index[positions]
    gap = abs(dates - targets)
    matched = dates.where(gap <= pd.Timedelta(days=3))

    return pd.Series(matched, index=index)


def _weekly_hdd(cutoff) -> pd.Series:
    """Gas-weighted HDD per storage week (Fri-Thu), labelled by week-ending Friday.

    Weeks with fewer than 7 observed days are NaN.
    """
    daily_hdd = _daily_hdd(cutoff)
    by_week = daily_hdd.resample("W-FRI", closed="left", label="right")
    weekly_hdd = by_week.sum()
    days_per_week = by_week.count()
    hdd_gw = weekly_hdd.where(days_per_week == 7)
    hdd_gw = hdd_gw.rename("hdd_gw")
    hdd_gw.index.name = "week_ending"

    return hdd_gw


def _daily_hdd(cutoff) -> pd.Series:
    """Daily observed gas-weighted HDD, restricted to days before the cutoff date."""
    observed = store.latest(CPC_SOURCE)
    gas_hdd_rows = observed[observed["series_id"] == GAS_HDD_SERIES].copy()
    gas_hdd_rows["valid_date"] = pd.to_datetime(gas_hdd_rows["valid_date"])
    daily_hdd = gas_hdd_rows.set_index("valid_date")["value"]
    # incorporate cutoff date so we don't see future weather when running a backtest
    if cutoff is not None:
        daily_hdd = daily_hdd[daily_hdd.index.date < pd.Timestamp(cutoff).date()]

    return daily_hdd


def main():
    """Prints the last ten weeks of the Lower 48 columns."""
    print(build_storage_panel().tail(10)[["l48_level", "l48_change", "l48_change_ly", "l48_change_5y"]])


if __name__ == "__main__":
    main()
