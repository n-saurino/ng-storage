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

SOURCE = "eia_storage"

def build_storage_panel(cutoff=None) -> pd.DataFrame:
    result = _levels_wide(cutoff)

    return result 

def _levels_wide(cutoff) -> pd.DataFrame:
    results = store.as_of(SOURCE,cutoff) if cutoff is not None else store.latest(SOURCE)
    wide = results.pivot(index="period", columns="series_id", values="value")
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
            f"(source {SOURCE}, cutoff {cutoff})"
        )

    return wide

def _same_week(index, years_back) -> ...:
    return None

def main():
    print(build_storage_panel().tail(10))
    return None

if __name__ == "__main__":
    main()
