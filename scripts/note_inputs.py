"""Inputs for the Wednesday note: recent prints, this week's weather, the same week in past years.

Live note (latest data):
    python scripts/note_inputs.py --week 2026-12-04
Retroactive note (only data pulled before the release, UTC):
    python scripts/note_inputs.py --week 2026-11-27 --cutoff "2026-12-03 15:00"

--week is the storage week the report covers (its week-ending Friday). Weather is
observed only: on a live Wednesday expect 5/7 days and add the forecast for Wed-Thu.
"""
import argparse
import pandas as pd
import sys
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pipeline import panel

def main():
    parser = argparse.ArgumentParser(description="Inputs for a Wednesday note")
    parser.add_argument("--week", required=True, type=pd.Timestamp,
                        help="week-ending Friday of the report")
    parser.add_argument("--cutoff", default=None, help="UTC timestamp; ignore data pulled after it") 
    args = parser.parse_args()
    if args.week.day_of_week != 4:
        sys.exit(f"--week argument must be a Friday. {args.week.date()} is not a Friday.")

    print(f"REPORT WEEK ENDING {args.week.date()}   (cutoff {args.cutoff or 'none: latest data'})")

    storage_panel = panel.build_storage_panel(args.cutoff)

    print("\nRECENT PRINTS")
    print(storage_panel[["l48_level", "l48_change", "l48_change_ly", "l48_change_5y", "hdd_gw"]].tail(4).to_string())

    daily = panel._daily_hdd(args.cutoff)
    daily = daily[(daily.index >= args.week - pd.Timedelta(days=7)) & (daily.index < args.week)]
    n_days = daily.count()

    print("\nTHIS WEEK'S WEATHER (Fri-Thu)")
    print(f"{n_days}/7 days observed, gas-weighted HDD {daily.sum():g}")
    if n_days < 7:
        print(f"daily count is only {n_days} and is less than 7; "
              f"add the latest forecast for the missing days")

    weekly_hdd = panel._weekly_hdd(args.cutoff)
    index = weekly_hdd.index.union(pd.DatetimeIndex([args.week]))
    rows = []

    for k in range(1,6):
        matched = panel._same_week(index, k)[args.week]
        matched_hdd = weekly_hdd.get(matched)
        matched_storage = storage_panel["l48_change"].get(matched)
        rows.append({
            "years_back": k,
            "week": matched.date(),
            "hdd_gw": matched_hdd,
            "l48_change": matched_storage,
            })

    comps = pd.DataFrame(rows).set_index("years_back")
    print("\nSAME WEEK IN PAST YEARS")
    print(comps.to_string())

    last_year = comps.loc[1]
    avg = comps[["hdd_gw", "l48_change"]].mean()
    print(f"last year:          HDD {last_year['hdd_gw']:.0f},   change {last_year['l48_change']:+.0f}")
    print(f"five-year average:  HDD {avg['hdd_gw']:.1f}, change {avg['l48_change']:+.1f}")


if __name__ == "__main__":
    main()