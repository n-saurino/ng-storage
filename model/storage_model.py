"""Storage model v0: weekly change in Lower 48 storage against gas-weighted HDD.

    python -m model.storage_model --cutoff "2026-12-02 23:00"
"""

import argparse

import numpy as np
import pandas as pd

from pipeline import panel


def fit_sensitivity(storage_panel, months=(11, 12), since=2021) -> tuple[float, float]:
    """Fits l48_change on hdd_gw by least squares for the chosen months.

    Args:
        storage_panel: Output of panel.build_storage_panel().
        months: Calendar months to fit on.
        since: First year to include.

    Returns:
        (slope, intercept): slope in Bcf per HDD, intercept in Bcf.
    """
    term = storage_panel[(storage_panel.index.month.isin(months)) & (storage_panel.index.year >= since)]
    term = term.dropna(subset=["hdd_gw", "l48_change"])
    slope, intercept = np.polyfit(x=term["hdd_gw"], y=term["l48_change"], deg=1)

    return slope, intercept


def estimates(hdd_week, change_5y, hdd_5y, change_last, hdd_last, slope,
              intercept) -> tuple[float, float, float]:
    """Three estimates of the week's storage change, in Bcf.

    Args:
        hdd_week: Gas-weighted HDD of the week being estimated.
        change_5y: Mean change in the same week over the prior five years.
        hdd_5y: Mean HDD of those five weeks.
        change_last: Change in the most recent reported week.
        hdd_last: HDD of that week.
        slope: Bcf per HDD, from fit_sensitivity().
        intercept: Bcf, from fit_sensitivity().

    Returns:
        (A, B, C): regression line, five-year analog, last-week analog.
    """
    regression_estimate = intercept + slope * hdd_week
    five_year_analog_estimate = change_5y + slope * (hdd_week - hdd_5y)
    last_week_analog_estimate = change_last + slope * (hdd_week - hdd_last)

    return regression_estimate, five_year_analog_estimate, last_week_analog_estimate


def add_residual(storage_panel, slope) -> pd.DataFrame:
    """Adds l48_residual_5y: actual change minus the weather-adjusted five-year.

    Positive means looser than the weather implies (bearish), negative tighter.

    Args:
        storage_panel: Panel with l48_change, l48_change_5y, hdd_gw, hdd_gw_5y.
        slope: Bcf per HDD.

    Returns:
        A copy of storage_panel with the new column.
    """
    result = storage_panel.copy()
    expected = result["l48_change_5y"] + slope * (result["hdd_gw"] - result["hdd_gw_5y"])
    result["l48_residual_5y"] = result["l48_change"] - expected

    return result


def main():
    """Prints the fitted slope and intercept."""
    parser = argparse.ArgumentParser(description="Inputs for a Wednesday note")
    parser.add_argument("--cutoff", default=None, help="UTC timestamp; ignore data pulled after it")
    args = parser.parse_args()
    storage_panel = panel.build_storage_panel(cutoff=args.cutoff)
    slope, intercept = fit_sensitivity(storage_panel)
    print(f"slope: {slope}, intercept: {intercept}")


if __name__ == "__main__":
    main()
