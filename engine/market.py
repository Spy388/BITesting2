"""Market pressure: how much the public indices behind each sub-category's cost moved.

Change is measured as the average of the latest 12 months against the 12 months
before (the way most escalation clauses measure it), which is steadier than a
single month compared with the same month a year earlier.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config


def month_start(ts) -> pd.Timestamp:
    ts = pd.Timestamp(ts)
    return pd.Timestamp(ts.year, ts.month, 1)


def publication_lags(monthly: pd.DataFrame, as_of_month: pd.Timestamp) -> dict[str, int]:
    """Months between the as-of month and each indicator's latest observation.

    Used to replay what was known at earlier snapshots: a series published with a
    5-month lag today is assumed to have had the same lag in the past.
    """
    lags = {}
    for ind_id, grp in monthly.groupby("IndicatorID"):
        latest = grp["Month"].max()
        lags[ind_id] = max(0, (as_of_month.year - latest.year) * 12 + as_of_month.month - latest.month)
    return lags


def stats_as_of(monthly: pd.DataFrame, snap_month: pd.Timestamp, lags: dict[str, int]) -> pd.DataFrame:
    """Per indicator: latest value known at `snap_month` and its 12-month changes."""
    rows = []
    for ind in config.INDICATORS:
        series = monthly.loc[monthly["IndicatorID"] == ind.id].set_index("Month")["Value"].sort_index()
        cutoff = snap_month - pd.DateOffset(months=lags.get(ind.id, 0))
        series = series[series.index <= cutoff]
        if len(series) < 13:
            rows.append({"IndicatorID": ind.id, "LatestMonth": pd.NaT, "LatestValue": np.nan,
                         "PointChangePct": np.nan, "AvgChangePct": np.nan, "Momentum3mPct": np.nan})
            continue
        latest = series.index.max()
        year_ago = latest - pd.DateOffset(months=12)
        point = (series[latest] / series[year_ago] - 1) * 100 if year_ago in series.index else np.nan
        last12 = series[series.index > year_ago]
        prev12 = series[(series.index <= year_ago) & (series.index > year_ago - pd.DateOffset(months=12))]
        avg = (last12.mean() / prev12.mean() - 1) * 100 if len(last12) >= 10 and len(prev12) >= 10 else np.nan
        three_ago = latest - pd.DateOffset(months=3)
        momentum = ((series[latest] / series[three_ago]) ** 4 - 1) * 100 if three_ago in series.index else np.nan
        rows.append({"IndicatorID": ind.id, "LatestMonth": latest, "LatestValue": float(series[latest]),
                     "PointChangePct": point, "AvgChangePct": avg, "Momentum3mPct": momentum})
    return pd.DataFrame(rows)


@dataclass
class Pressure:
    pct: float
    contributions: pd.DataFrame     # IndicatorID, Driver, Weight, ChangePct, ContributionPct, AsOfMonth
    missing: list[str]


def category_pressure(stats: pd.DataFrame, sub: config.SubCategory, method: str = "AvgChangePct") -> Pressure:
    """Weighted cost pressure for one sub-category.

    Indicator weights come from the sub-category's cost mix. If an indicator has
    no data, its weight is spread over the other indicators of the same driver
    (or over all remaining indicators when the whole driver is missing).
    """
    by_id = stats.set_index("IndicatorID")
    weights = sub.driver_weights()
    missing = [i for i in weights if pd.isna(by_id.at[i, method])]
    present = {i: w for i, w in weights.items() if i not in missing}
    if missing:
        for gone in missing:
            driver = config.INDICATOR_BY_ID[gone].driver
            peers = [i for i in present if config.INDICATOR_BY_ID[i].driver == driver]
            targets = peers or list(present)
            if not targets:
                continue
            share = weights[gone] / sum(present[t] for t in targets)
            for t in targets:
                present[t] += present[t] * share
    total = sum(present.values())
    rows = []
    for ind_id, w in present.items():
        w = w / total if total else 0.0
        chg = float(by_id.at[ind_id, method])
        rows.append({"IndicatorID": ind_id, "Driver": config.INDICATOR_BY_ID[ind_id].driver,
                     "Weight": w, "ChangePct": chg, "ContributionPct": w * chg,
                     "AsOfMonth": by_id.at[ind_id, "LatestMonth"]})
    fx = by_id.at["FX-USDCAD", method] if "FX-USDCAD" in by_id.index else np.nan
    if sub.usd_share > 0 and not pd.isna(fx):
        rows.append({"IndicatorID": "FX-USDCAD", "Driver": "FX", "Weight": sub.usd_share,
                     "ChangePct": float(fx), "ContributionPct": sub.usd_share * float(fx),
                     "AsOfMonth": by_id.at["FX-USDCAD", "LatestMonth"]})
    contrib = pd.DataFrame(rows)
    return Pressure(pct=float(contrib["ContributionPct"].sum()) if len(contrib) else np.nan,
                    contributions=contrib, missing=missing)


def market_score(pressure_pct: float) -> float:
    """Map cost pressure (%) to a 0-100 market risk score."""
    if pressure_pct is None or np.isnan(pressure_pct):
        return np.nan
    score = config.MARKET_BASE_SCORE + config.MARKET_POINTS_PER_PCT * (pressure_pct - config.MARKET_NEUTRAL_PCT)
    return float(min(100.0, max(0.0, score)))


def rebased(monthly: pd.DataFrame, base_month: str = "2024-01-01") -> pd.DataFrame:
    """Add Index100 (value / value at base month * 100) and YoY change per indicator."""
    out = []
    base = pd.Timestamp(base_month)
    for ind_id, grp in monthly.groupby("IndicatorID"):
        grp = grp.sort_values("Month").copy()
        base_val = grp.loc[grp["Month"] == base, "Value"]
        if base_val.empty:
            base_val = grp.loc[grp["Month"] >= base, "Value"].head(1)
        grp["Index100"] = grp["Value"] / float(base_val.iloc[0]) * 100 if len(base_val) else np.nan
        prior = grp.set_index("Month")["Value"]
        grp["YoYPct"] = [
            (v / prior[m - pd.DateOffset(months=12)] - 1) * 100 if (m - pd.DateOffset(months=12)) in prior.index else np.nan
            for m, v in zip(grp["Month"], grp["Value"])
        ]
        out.append(grp)
    return pd.concat(out, ignore_index=True)
