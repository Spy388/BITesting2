"""Build the cockpit's data model as CSV files for Power BI.

    python -m engine.build                     # as of today, using cached public data
    python -m engine.build --refresh           # download the latest public data first
    python -m engine.build --as-of 2026-12-07  # rebuild for a fixed date

Writes data/model/*.csv plus _schema.json (column types for the Power BI model).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from . import actions, config, market, publicdata, scoring, synthetic, validate

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "model"
INDICATOR_START = pd.Timestamp("2019-01-01")
DISCLAIMER = ("Demo with made-up internal data. Contractors, projects, contracts, spend, capacity and performance are "
              "invented. Market indices are real public data (Statistics Canada, US BLS, Bank of Canada).")


# ------------------------------------------------------------- dimensions
def dim_category() -> pd.DataFrame:
    family_sort = {f: i for i, f in enumerate(config.FAMILIES, start=1)}
    pool = {"RegionID": "Region", "ServiceLine": "Service line", None: "National"}
    return pd.DataFrame([{
        "CategoryID": s.id, "CategoryName": s.name, "ShortName": s.short, "Family": s.family,
        "FamilySort": family_sort[s.family], "Priority": "Priority" if s.priority else "Standard",
        "IsPriority": bool(s.priority), "SortOrder": s.sort, "Complexity": s.complexity,
        "USDSharePct": round(s.usd_share * 100, 1), "SourcingWeeks": s.sourcing_weeks,
        "MobilizationWeeks": s.mobilization_weeks, "LabourPct": round(s.mix["Labour"] * 100, 1),
        "EquipmentPct": round(s.mix["Equipment"] * 100, 1), "FuelPct": round(s.mix["Fuel"] * 100, 1),
        "MaterialsPct": round(s.mix["Materials"] * 100, 1), "CapacityPool": pool[config.capacity_segment(s.id)],
        "Notes": s.notes,
    } for s in config.SUBCATEGORIES])


def dim_region() -> pd.DataFrame:
    return pd.DataFrame([{"RegionID": r.id, "RegionName": r.name, "Country": r.country,
                          "WageIndicatorID": r.wage_indicator, "SortOrder": r.sort, "Latitude": r.lat,
                          "Longitude": r.lon} for r in config.REGIONS])


def dim_rule() -> pd.DataFrame:
    """The action rules: what raises each type of action."""
    return pd.DataFrame([{"Rule": r.code, "RuleName": r.name, "Dimension": r.dimension, "Trigger": r.trigger,
                          "SortOrder": i} for i, r in enumerate(actions.RULES, start=1)])


def dim_month(start: pd.Timestamp, end: pd.Timestamp, as_of_month: pd.Timestamp) -> pd.DataFrame:
    months = pd.date_range(start, end, freq="MS")
    diff = [synthetic.months_diff(m, as_of_month) for m in months]
    return pd.DataFrame({
        "Month": months, "Year": months.year, "MonthNumber": months.month, "MonthName": months.strftime("%b"),
        "MonthLabel": months.strftime("%b %Y"), "MonthShort": months.strftime("%b %y"),
        "YearMonth": months.year * 100 + months.month, "Quarter": [f"{m.year} Q{m.quarter}" for m in months],
        "MonthsFromAsOf": diff,
        "Period": ["Current" if d == 0 else "History" if d < 0 else "Forecast" for d in diff],
        "IsSnapshotWindow": [-config.SNAPSHOTS < d <= 0 for d in diff],
        "IsNext12Months": [0 <= d < 12 for d in diff],
    })


def dim_indicator(monthly: pd.DataFrame, stats: pd.DataFrame, lags: dict, log: dict) -> pd.DataFrame:
    st = stats.set_index("IndicatorID")
    rows = []
    for n, ind in enumerate(config.INDICATORS, start=1):
        s = st.loc[ind.id] if ind.id in st.index else None
        rows.append({
            "IndicatorID": ind.id, "IndicatorName": ind.name, "ShortName": ind.short, "Source": ind.source,
            "SourceShort": config.SOURCE_SHORT.get(ind.source, ind.source), "SeriesID": ind.series,
            "Driver": ind.driver, "Unit": ind.unit, "URL": ind.url, "Note": ind.note,
            "LatestMonth": s.LatestMonth if s is not None else pd.NaT,
            "LatestValue": s.LatestValue if s is not None else np.nan,
            "PointChangePct": round(s.PointChangePct, 2) if s is not None and pd.notna(s.PointChangePct) else np.nan,
            "AvgChangePct": round(s.AvgChangePct, 2) if s is not None and pd.notna(s.AvgChangePct) else np.nan,
            "Momentum3mPct": round(s.Momentum3mPct, 2) if s is not None and pd.notna(s.Momentum3mPct) else np.nan,
            "LagMonths": lags.get(ind.id, np.nan), "LastRefreshedUTC": log.get(ind.source, ""),
            "HasData": bool(s is not None and pd.notna(s.LatestValue)), "SortOrder": n,
        })
    return pd.DataFrame(rows)


def dim_dimension() -> pd.DataFrame:
    return pd.DataFrame([{"Dimension": d, "DimensionOrder": i, "Weight": config.WEIGHTS[d],
                          "WeightLabel": f"{config.WEIGHTS[d]:.0%}", "Description": config.DIMENSION_NOTES[d]}
                         for i, d in enumerate(config.DIMENSIONS, start=1)])


def dim_band() -> pd.DataFrame:
    rows, upper = [], 100.0
    for lower, name, colour in config.BANDS:
        rows.append({"Band": name, "BandOrder": config.BAND_ORDER[name], "LowerBound": lower, "UpperBound": upper,
                     "Color": colour, "Range": f"{lower:.0f}–{upper:.0f}"})
        upper = lower
    return pd.DataFrame(rows)


def dim_service_line() -> pd.DataFrame:
    """Tank service lines (the capacity pools for Tanks); other categories leave ServiceLine blank."""
    return pd.DataFrame([{"ServiceLine": line, "SortOrder": i}
                         for i, line in enumerate(config.TANK_SERVICE_LINES, start=1)])


# ------------------------------------------------------------------ build
@dataclass
class Pipeline:
    gen: synthetic.Generator
    scorer: scoring.Scorer
    results: dict
    tables: dict[str, pd.DataFrame]
    problems: list[str]


def run_pipeline(as_of: date, refresh: bool = False, quiet: bool = True) -> Pipeline:
    """Public data -> made-up internal data -> scores -> actions -> model tables (in memory)."""
    def say(msg):
        if not quiet:
            print(msg, flush=True)

    if refresh:
        say("Downloading public data ...")
        for source, state in publicdata.refresh(as_of).items():
            say(f"  {source}: {state}")
    monthly = publicdata.load_monthly(as_of)
    gen = synthetic.Generator(as_of, monthly)
    say("Generating made-up internal data ...")
    t = gen.run()
    say("Scoring ...")
    scorer = scoring.Scorer(gen, t, monthly)
    results = scorer.run()
    tables = dict(t)
    tables.update(scoring.to_tables(results, gen, t))
    say("Writing actions and explanations ...")
    tables["FactAction"] = actions.ActionEngine(gen, t, scorer, results).run()
    explainer = actions.Explainer(gen, t, scorer, results, tables["FactAction"])
    tables["FactExplanation"] = explainer.run()
    _finish_tables(tables, gen, scorer, monthly, explainer.data_note())
    return Pipeline(gen, scorer, results, tables, validate.check(tables, gen.as_of))


def _finish_tables(tables: dict[str, pd.DataFrame], gen: synthetic.Generator, scorer: scoring.Scorer,
                   monthly: pd.DataFrame, data_note: str) -> None:
    """Rename and tidy the generator tables, and add the dimension and reference tables."""
    scope = tables.pop("ProjectScope").drop(columns=["Scenario"], errors="ignore")
    tables["FactScope"] = scope
    tables["FactSourcing"]["IssueMonth"] = tables["FactSourcing"]["IssueDate"].dt.to_period("M").dt.start_time
    tables["FactContract"]["ExpiryMonth"] = tables["FactContract"]["ExpiryDate"].dt.to_period("M").dt.start_time
    tables["FactLongLead"]["OrderByMonth"] = tables["FactLongLead"]["OrderByDate"].dt.to_period("M").dt.start_time
    tables["FactTankOutage"]["Month"] = tables["FactTankOutage"]["WindowStart"].dt.to_period("M").dt.start_time
    tables["FactAction"]["DueMonth"] = tables["FactAction"]["DueDate"].dt.to_period("M").dt.start_time
    # Complete quarters back from the as-of date (1 = last complete quarter), for "last 4 quarters" measures.
    current_q = pd.Timestamp(gen.as_of_month).to_period("Q")
    perf = tables["FactPerformance"]
    perf["QuartersAgo"] = [current_q.ordinal - pd.Timestamp(q).to_period("Q").ordinal for q in perf["QuarterStart"]]
    perf["QuarterLabel"] = perf["Quarter"].str.replace(r"(\d{4})Q(\d)", r"Q\2 \1", regex=True)

    stats = scorer.stats(gen.as_of_month)
    log = publicdata.fetch_log()
    ind = market.rebased(monthly)
    ind = ind[ind.Month >= INDICATOR_START].copy()
    for c in ["Value", "Index100", "YoYPct"]:
        ind[c] = ind[c].round(4)
    tables["FactIndicator"] = ind
    tables["DimIndicator"] = dim_indicator(monthly, stats, scorer.lags, log)
    tables["DimCategory"] = dim_category()
    tables["DimRegion"] = dim_region()
    tables["DimMonth"] = dim_month(INDICATOR_START, gen.fc_months[-1], gen.as_of_month)
    tables["DimDimension"] = dim_dimension()
    tables["DimBand"] = dim_band()
    tables["DimServiceLine"] = dim_service_line()
    tables["DimRule"] = dim_rule()
    tables["Meta"] = pd.DataFrame([
        {"Key": "AsOfDate", "Value": gen.as_of.strftime("%Y-%m-%d")},
        {"Key": "AsOfLabel", "Value": actions.day(gen.as_of)},
        {"Key": "GeneratedAtUTC", "Value": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")},
        {"Key": "Seed", "Value": str(config.SEED)},
        {"Key": "Disclaimer", "Value": DISCLAIMER},
        {"Key": "Market data", "Value": data_note},
    ] + [{"Key": f"Refreshed: {config.SOURCE_SHORT.get(k, k)}", "Value": _readable_time(v)} for k, v in log.items()])


def _readable_time(stamp: str) -> str:
    """'2026-12-07T23:12:55Z' -> '7 Dec 2026, 23:12 UTC'; anything that is not a timestamp stays as it is."""
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return stamp
    t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
    return f"{t.day} {t:%b %Y, %H:%M} UTC"


def build(as_of: date, refresh: bool = False, out_dir: Path = OUT_DIR, quiet: bool = False) -> Pipeline:
    t0 = time.time()
    p = run_pipeline(as_of, refresh=refresh, quiet=quiet)
    if p.problems and not quiet:
        print("Validation problems:")
        for problem in p.problems:
            print(f"  - {problem}")
    write(p.tables, out_dir)
    if not quiet:
        print(f"Wrote {len(p.tables)} tables to {out_dir} in {time.time() - t0:.0f}s"
              + ("" if not p.problems else f" ({len(p.problems)} validation problems)"))
    return p


def _model_type(s: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(s):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "dateTime"
    if pd.api.types.is_integer_dtype(s):
        return "int64"
    if pd.api.types.is_float_dtype(s):
        return "double"
    return "string"


def write(tables: dict[str, pd.DataFrame], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    schema = {}
    for name, df in sorted(tables.items()):
        df = df.copy()
        for col in df.columns:
            if df[col].dtype == object:
                # Mixed object columns: booleans stay booleans, everything else becomes text.
                non_null = df[col].dropna()
                if len(non_null) and non_null.map(lambda v: isinstance(v, (bool, np.bool_))).all():
                    df[col] = df[col].astype("boolean")
                elif len(non_null) and non_null.map(lambda v: isinstance(v, pd.Timestamp)).all():
                    df[col] = pd.to_datetime(df[col])
        schema[name] = {col: _model_type(df[col]) for col in df.columns}
        df.to_csv(out_dir / f"{name}.csv", index=False, date_format="%Y-%m-%d", encoding="utf-8")
    (out_dir / "_schema.json").write_text(json.dumps(schema, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today(), help="as-of date (YYYY-MM-DD)")
    parser.add_argument("--refresh", action="store_true", help="download the latest public data first")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="output folder for the CSV files")
    args = parser.parse_args(argv)
    return 1 if build(args.as_of, refresh=args.refresh, out_dir=args.out).problems else 0


if __name__ == "__main__":
    sys.exit(main())
