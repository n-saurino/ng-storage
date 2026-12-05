"""Inputs for the Wednesday note: recent prints, this week's weather, the same week in
past years, and the three estimates.

Live note (latest data):
    python -m scripts.note_inputs --week 2026-12-04
Retroactive note (only data known by Wednesday night, UTC):
    python -m scripts.note_inputs --week 2026-11-27 --cutoff "2026-12-02 23:00"

--week is the storage week the report covers (its week-ending Friday). Its weather
window (Fri-Thu) has ended by the Wednesday before the release, so expect 7/7 days
observed; fewer means CPC is late.
"""
import argparse
import dataclasses
import sys

import pandas as pd

from model import storage_model
from pipeline import panel

RECENT_COLUMNS = ["l48_level", "l48_change", "l48_change_ly", "l48_change_5y",
                  "hdd_gw", "hdd_gw_5y", "l48_residual_5y"]


@dataclasses.dataclass(frozen=True)
class NoteInputs:
    """Everything the note needs for one report week, as known at `cutoff`."""
    week: pd.Timestamp
    cutoff: str | None
    panel: pd.DataFrame
    slope: float
    intercept: float
    n_days: int
    hdd_week: float
    comps: pd.DataFrame
    five_year: pd.Series                     # mean hdd_gw and l48_change of comps
    estimates: tuple[float, float, float]    # A regression, B five-year, C last-week


def this_week_hdd(cutoff, week) -> tuple[int, float]:
    """Observed gas-weighted HDD for the storage week ending `week`.

    Args:
        cutoff: UTC timestamp string, or None for latest data.
        week: Week-ending Friday; the window is the Fri-Thu before it.

    Returns:
        (days observed, HDD sum).
    """
    daily = panel._daily_hdd(cutoff)
    window = daily[(daily.index >= week - pd.Timedelta(days=7)) & (daily.index < week)]
    return int(window.count()), float(window.sum())


def comparables(storage_panel, week) -> pd.DataFrame:
    """The same report week 1-5 years back.

    Args:
        storage_panel: Output of panel.build_storage_panel().
        week: Week-ending Friday being estimated.

    Returns:
        DataFrame indexed by years_back with week, hdd_gw and l48_change.
    """
    index = storage_panel.index.union(pd.DatetimeIndex([week]))
    rows = []
    for k in range(1, 6):
        matched = panel._same_week(index, k)[week]
        rows.append({
            "years_back": k,
            "week": matched.date(),
            "hdd_gw": storage_panel["hdd_gw"].get(matched),
            "l48_change": storage_panel["l48_change"].get(matched),
        })
    return pd.DataFrame(rows).set_index("years_back")


def gather(week, cutoff) -> NoteInputs:
    """Computes every number the note needs; prints nothing.

    Args:
        week: Week-ending Friday of the report.
        cutoff: UTC timestamp string, or None for latest data.

    Returns:
        NoteInputs for that week as known at cutoff.
    """
    storage_panel = panel.build_storage_panel(cutoff)
    slope, intercept = storage_model.fit_sensitivity(storage_panel)
    storage_panel = storage_model.add_residual(storage_panel, slope)
    n_days, hdd_week = this_week_hdd(cutoff, week)
    comps = comparables(storage_panel, week)
    five_year = comps[["hdd_gw", "l48_change"]].mean()
    last_week = storage_panel.loc[week - pd.Timedelta(days=7)]
    estimates = storage_model.estimates(
        hdd_week, five_year["l48_change"], five_year["hdd_gw"],
        last_week["l48_change"], last_week["hdd_gw"], slope, intercept)

    return NoteInputs(week=week, cutoff=cutoff, panel=storage_panel, slope=slope,
                      intercept=intercept, n_days=n_days, hdd_week=hdd_week,
                      comps=comps, five_year=five_year, estimates=estimates)


def report(inputs: NoteInputs) -> None:
    """Prints the note sections; calculates nothing.

    Args:
        inputs: Output of gather().
    """
    print(f"REPORT WEEK ENDING {inputs.week.date()}   "
          f"(cutoff {inputs.cutoff or 'none: latest data'})")

    print("\nRECENT PRINTS")
    print(inputs.panel[RECENT_COLUMNS].tail(4).to_string())

    print("\nTHIS WEEK'S WEATHER (Fri-Thu)")
    print(f"{inputs.n_days}/7 days observed, gas-weighted HDD {inputs.hdd_week:g}")
    if inputs.n_days < 7:
        print(f"only {inputs.n_days}/7 days observed; CPC is late or the week hasn't ended")

    print("\nSAME WEEK IN PAST YEARS")
    print(inputs.comps.to_string())
    last_year = inputs.comps.loc[1]
    print(f"last year:          HDD {last_year['hdd_gw']:.0f},   change {last_year['l48_change']:+.0f}")
    print(f"five-year average:  HDD {inputs.five_year['hdd_gw']:.1f}, "
          f"change {inputs.five_year['l48_change']:+.1f}")

    a, b, c = inputs.estimates
    print("\nESTIMATES (Bcf)")
    print(f"sensitivity: {inputs.slope:.2f} Bcf/HDD, intercept {inputs.intercept:+.0f}")
    if inputs.n_days < 7:
        print(f"WARNING: only {inputs.n_days}/7 days of HDD; estimates below are biased")
    print(f"A  regression line:    {a:+.0f}")
    print(f"B  five-year analog:   {b:+.0f}")
    print(f"C  last-week analog:   {c:+.0f}")


def main():
    """Parses arguments, then gathers and reports."""
    parser = argparse.ArgumentParser(description="Inputs for a Wednesday note")
    parser.add_argument("--week", required=True, type=pd.Timestamp,
                        help="week-ending Friday of the report")
    parser.add_argument("--cutoff", default=None,
                        help="UTC timestamp; ignore data pulled after it")
    args = parser.parse_args()
    if args.week.day_of_week != 4:
        sys.exit(f"--week argument must be a Friday. {args.week.date()} is not a Friday.")

    report(gather(args.week, args.cutoff))


if __name__ == "__main__":
    main()
