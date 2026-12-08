"""Deterministic risk scoring for each construction sub-category.

Five dimensions, each scored 0-100 (higher = more risk), combined with the
framework weights. Scores are replayed at monthly snapshots using the market
data published by then and the contract, sourcing and performance records
dated before then, so the dashboard can show why a score moved. Demand and
capacity use today's plan for every snapshot. No model or AI sets a number.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import config, market
from .config import SUBCAT_BY_ID
from .synthetic import PLAN_BUFFER_WEEKS, Generator, add_months, segment_values


def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(min(hi, max(lo, x)))


@dataclass
class Result:
    category: str
    snapshot: pd.Timestamp          # month start
    as_of: pd.Timestamp             # date used for the snapshot
    scores: dict[str, float]
    total: float
    pressure: market.Pressure
    detail: dict = field(default_factory=dict)


class Scorer:
    def __init__(self, gen: Generator, tables: dict[str, pd.DataFrame], monthly: pd.DataFrame):
        self.gen = gen
        self.t = tables
        self.monthly = monthly
        self.lags = market.publication_lags(monthly, gen.as_of_month)
        self.snapshots = [add_months(gen.as_of_month, -k) for k in range(config.SNAPSHOTS - 1, -1, -1)]
        self._stats: dict[pd.Timestamp, pd.DataFrame] = {}
        cap = tables["FactCapacity"]
        load = gen.crew_load
        self.available = cap.groupby(["CategoryID", "Month"])["CrewsAvailable"].sum()
        self.need = load.groupby(["CategoryID", "Month"])["CrewDemand"].sum()
        # Capacity pools: region for programmes, service line for tanks, national for capital.
        cap_seg = cap.assign(Segment=segment_values(cap))
        load_seg = load.assign(Segment=segment_values(load))
        self.seg_available = cap_seg.groupby(["CategoryID", "Segment", "Month"])["CrewsAvailable"].sum()
        self.seg_need = load_seg.groupby(["CategoryID", "Segment", "Month"])["CrewDemand"].sum()

    # ----------------------------------------------------------- helpers
    def date_for(self, snap: pd.Timestamp) -> pd.Timestamp:
        return self.gen.as_of if snap == self.gen.as_of_month else snap

    def stats(self, snap: pd.Timestamp) -> pd.DataFrame:
        if snap not in self._stats:
            self._stats[snap] = market.stats_as_of(self.monthly, snap, self.lags)
        return self._stats[snap]

    def load_ratios(self, cat: str, snap: pd.Timestamp, months: int = 12) -> pd.Series:
        window = pd.date_range(snap, periods=months, freq="MS")
        need = pd.Series({m: self.need.get((cat, m), 0.0) for m in window})
        avail = pd.Series({m: self.available.get((cat, m), np.nan) for m in window})
        return (need / avail).fillna(0.0)

    def peak3(self, cat: str, snap: pd.Timestamp, months: int = 12) -> tuple[float, pd.Timestamp, float, float]:
        """Busiest three months in the window: (demand / available, first month, crew-months needed, available)."""
        window = pd.date_range(snap, periods=months, freq="MS")
        need = pd.Series({m: self.need.get((cat, m), 0.0) for m in window})
        avail = pd.Series({m: self.available.get((cat, m), np.nan) for m in window})
        ratio = (need.rolling(3).sum() / avail.rolling(3).sum()).dropna()
        if ratio.empty:
            return 0.0, pd.NaT, 0.0, 0.0
        end = ratio.idxmax()
        start = add_months(end, -2)
        return float(ratio.max()), start, float(need[start:end].sum()), float(avail[start:end].sum())

    def segment_load(self, cat: str, snap: pd.Timestamp, months: int = 12) -> pd.DataFrame:
        """Busiest three months per capacity pool (region or tank service line) in the window."""
        cols = ["Segment", "Month", "Need", "Available", "Ratio"]
        if config.capacity_segment(cat) is None or cat not in self.seg_need.index.get_level_values(0):
            return pd.DataFrame(columns=cols)
        window = pd.date_range(snap, periods=months, freq="MS")
        need = self.seg_need.xs(cat, level=0)
        avail = self.seg_available.xs(cat, level=0)
        df = pd.concat({"Need": need, "Available": avail}, axis=1).reset_index()
        df.columns = ["Segment", "Month", "Need", "Available"]
        df = df[df.Month.isin(window)].fillna({"Need": 0.0})
        total = df.Need.sum()
        rows = []
        for seg, part in df.groupby("Segment"):
            # Ignore pools with too little work for the ratio to mean anything.
            if not total or part.Need.sum() / total < 0.08:
                continue
            part = part.sort_values("Month").set_index("Month")
            ratio = (part.Need.rolling(3).sum() / part.Available.rolling(3).sum()).dropna()
            if ratio.empty:
                continue
            end = ratio.idxmax()
            start = add_months(end, -2)
            rows.append({"Segment": seg, "Month": start, "Need": part.Need[start:end].sum(),
                         "Available": part.Available[start:end].sum(), "Ratio": float(ratio.max())})
        return pd.DataFrame(rows, columns=cols)

    def qualified_counts(self, cat: str) -> tuple[int, int, str]:
        """(qualified contractors, count in the thinnest service line, that line)."""
        if cat != "TANK":
            n = len(self.gen.qualified(cat))
            return n, n, ""
        per_line = {ln: self.gen.qualified(cat, line=ln) for ln in config.TANK_SERVICE_LINES}
        thin = min(per_line, key=lambda ln: len(per_line[ln]))
        return len({c for v in per_line.values() for c in v}), len(per_line[thin]), thin

    # ------------------------------------------------------- dimensions
    def engineering(self, cat: str, when: pd.Timestamp) -> tuple[float, dict]:
        sub = SUBCAT_BY_ID[cat]
        detail = {"complexity": sub.complexity, "low_maturity_scopes": [], "scopes": 0}
        if sub.family == "Capital Projects":
            sc = self.gen.scopes
            sel = sc[(sc.CategoryID == cat) & (sc.NeedByDate > when) & (sc.NeedByDate <= when + pd.DateOffset(months=24))]
            if len(sel):
                mat = np.array([self.gen.maturity(s, when) for _, s in sel.iterrows()])
                maturity = float(np.average(mat, weights=sel.ValueCAD))
                low = sel.assign(M=mat)
                low = low[(low.M < 0.6) & (low.NeedByDate <= when + pd.DateOffset(months=12))]
                detail["low_maturity_scopes"] = [(s.ScopeID, round(s.M * 100)) for s in low.itertuples()]
            else:
                maturity = 0.9
            detail["scopes"] = len(sel)
        else:
            maturity = sub.program_maturity
        detail["maturity"] = maturity
        return clamp(0.5 * sub.complexity + 0.5 * (100 - maturity * 100)), detail

    def supply_chain(self, cat: str, snap: pd.Timestamp, when: pd.Timestamp) -> tuple[float, dict]:
        # Capacity: average load, the busiest three months, and the tightest region / service line.
        ratios = self.load_ratios(cat, snap)
        active = ratios[ratios > 0]
        mean = float(active.mean()) if len(active) else 0.0
        peak, peak_month, peak_need, peak_avail = self.peak3(cat, snap)
        seg = self.segment_load(cat, snap)
        worst = seg.loc[seg.Ratio.idxmax()] if len(seg) else None
        seg_peak = min(1.6, float(worst.Ratio)) if worst is not None else peak
        u = 0.4 * mean + 0.3 * peak + 0.3 * seg_peak
        s_u = clamp((u - 0.6) / 0.6 * 100)

        # Concentration: top contractor's share of the last 12 months of spend (by service line for tanks).
        sp = self.t["FactSpend"]
        trailing = sp[(sp.CategoryID == cat) & (sp.Month < snap) & (sp.Month >= add_months(snap, -12))]
        top_share, top_contractor, top_line = 0.0, "", ""
        groups = trailing.groupby("ServiceLine") if cat == "TANK" else [("", trailing)]
        for line, part in groups:
            by_c = part.groupby("ContractorID")["SpendCAD"].sum()
            if by_c.sum() > 0 and by_c.max() / by_c.sum() > top_share:
                top_share, top_contractor, top_line = float(by_c.max() / by_c.sum()), by_c.idxmax(), line
        n_qualified, thin_count, thin_line = self.qualified_counts(cat)
        s_c = min(100.0, clamp((top_share - 0.3) / 0.5 * 100) + (15 if thin_count <= 3 else 0))

        # Market interest: share of invited contractors who bid in the last 18 months.
        ev = self.t["FactSourcing"]
        ev = ev[(ev.CategoryID == cat) & (ev.IssueDate < when) & (ev.IssueDate >= when - pd.DateOffset(months=18))]
        turnout = float(ev.Responded.sum() / ev.Invited.sum()) if len(ev) and ev.Invited.sum() > 0 else 0.7
        s_b = clamp((0.8 - turnout) / 0.6 * 100)

        # Contract cover: share of the MSA wallet expiring within 9 months.
        k = self.t["FactContract"]
        live = k[(k.ContractType == "Master services agreement") & (k.CategoryID == cat)
                 & (k.StartDate <= when) & (k.ExpiryDate >= when)]
        soon = live[live.ExpiryDate <= when + pd.DateOffset(months=9)]
        wallet = live["ShareOfWallet"].sum()
        expiring_share = float(soon["ShareOfWallet"].sum() / wallet) if wallet else 0.0
        s_e = clamp(expiring_share * 150)

        score = 0.35 * s_u + 0.25 * s_c + 0.20 * s_b + 0.20 * s_e
        detail = {
            "load_mean": mean, "load_peak": peak, "load_peak_month": peak_month,
            "worst_segment": worst.Segment if worst is not None else "",
            "worst_segment_ratio": float(worst.Ratio) if worst is not None else peak,
            "worst_segment_month": worst.Month if worst is not None else peak_month,
            "worst_segment_need": float(worst.Need) if worst is not None else peak_need,
            "worst_segment_available": float(worst.Available) if worst is not None else peak_avail,
            "segment_type": {"ServiceLine": "service line", "RegionID": "region"}.get(config.capacity_segment(cat), ""),
            "top_share": top_share, "top_contractor": top_contractor, "top_line": top_line,
            "n_qualified": n_qualified, "thin_count": thin_count, "thin_line": thin_line,
            "n_active": int(trailing.ContractorID.nunique()),
            "turnout": turnout, "events": list(ev.EventID), "n_events": len(ev),
            "invited": int(ev.Invited.sum()) if len(ev) else 0, "responded": int(ev.Responded.sum()) if len(ev) else 0,
            "expiring_share": expiring_share, "expiring_contracts": list(soon.ContractID),
            "parts": {"Capacity": s_u, "Concentration": s_c, "Bid turnout": s_b, "Contract expiry": s_e},
        }
        return clamp(score), detail

    def performance(self, cat: str, when: pd.Timestamp) -> dict:
        """Spend-weighted contractor scorecard for the last four complete quarters, and the trend."""
        perf = self.t["FactPerformance"]
        perf = perf[(perf.CategoryID == cat) & (perf.QuarterStart + pd.DateOffset(months=3) <= when)]
        quarters = sorted(perf.QuarterStart.unique())
        recent = perf[perf.QuarterStart.isin(quarters[-4:])]
        prior = perf[perf.QuarterStart.isin(quarters[-8:-4])]
        if recent.empty:
            return {}

        def wavg(d, col):
            return float(np.average(d[col], weights=d.SpendCAD.clip(lower=1)))

        out = {"ontime": wavg(recent, "OnTimePct"), "ncr": wavg(recent, "NCRsPer1M"), "trif": wavg(recent, "TRIF"),
               "co": wavg(recent, "ChangeOrderPct")}
        out["ontime_trend"] = out["ontime"] - wavg(prior, "OnTimePct") if len(prior) else 0.0
        out["ncr_trend"] = out["ncr"] - wavg(prior, "NCRsPer1M") if len(prior) else 0.0
        last_q = perf[perf.QuarterStart == quarters[-1]]
        big = last_q[last_q.SpendCAD >= 0.05 * last_q.SpendCAD.sum()]
        late = big.sort_values("OnTimePct").iloc[0]
        poor = big.sort_values("NCRsPer1M", ascending=False).iloc[0]
        out.update({"quarter": str(late.Quarter), "worst_ontime_contractor": late.ContractorID,
                    "worst_ontime": float(late.OnTimePct), "worst_ncr_contractor": poor.ContractorID,
                    "worst_ncr": float(poor.NCRsPer1M)})
        return out

    def quality(self, cat: str, when: pd.Timestamp) -> tuple[float, dict]:
        """Workmanship and safety: NCRs, recordable injuries and change orders."""
        p = self.performance(cat, when)
        if not p:
            return 30.0, {}
        score = (0.55 * clamp((p["ncr"] - 0.2) / 1.6 * 100) + 0.30 * clamp((p["trif"] - 0.3) / 1.2 * 100)
                 + 0.15 * clamp((p["co"] - 3) / 12 * 100))
        if p["ncr_trend"] > 0.35:
            score += 10
        return clamp(score), p

    def on_time(self, cat: str, when: pd.Timestamp) -> tuple[float, dict]:
        p = self.performance(cat, when)
        if not p:
            return 20.0, {}
        score = clamp((96 - p["ontime"]) / 15 * 100) + (15 if p["ontime_trend"] < -4 else 0)
        return clamp(score), p

    def schedule(self, cat: str, snap: pd.Timestamp, when: pd.Timestamp) -> tuple[float, dict]:
        sub = SUBCAT_BY_ID[cat]
        peak, peak_month, _, _ = self.peak3(cat, snap)
        seg = self.segment_load(cat, snap)
        seg_peak = min(1.6, float(seg.Ratio.max())) if len(seg) else peak
        season = clamp((0.5 * peak + 0.5 * seg_peak - 0.9) / 0.6 * 100)
        ontime, _ = self.on_time(cat, when)
        detail = {"peak_3m": peak, "peak_month": peak_month, "season_score": season, "ontime_score": ontime,
                  "late_scopes": [], "late_items": [], "expiring_main_contract": ""}
        # The main MSA running out inside nine months puts the next season's work at risk.
        k = self.t["FactContract"]
        live = k[(k.ContractType == "Master services agreement") & (k.CategoryID == cat)
                 & (k.StartDate <= when) & (k.ExpiryDate >= when)]
        big = live.sort_values("ShareOfWallet", ascending=False).head(1)
        bump = 0.0
        if len(big) and big.ExpiryDate.iloc[0] <= when + pd.DateOffset(months=9):
            bump = 15.0
            detail["expiring_main_contract"] = big.ContractID.iloc[0]
        if sub.family != "Capital Projects":
            return clamp(0.55 * season + 0.45 * ontime + bump), detail

        # Capital: weeks of slack on scopes still to be awarded, and long-lead orders coming due.
        sc = self.gen.scopes
        open_scopes = sc[(sc.CategoryID == cat) & (sc.NeedByDate > when)
                         & (sc.NeedByDate <= when + pd.DateOffset(months=18))
                         & (sc.AwardDate.isna() | (sc.AwardDate > when))]
        # A scope on plan has PLAN_BUFFER_WEEKS of float; the score rises as that float is used up.
        scores, weights, late = [], [], []
        for _, s in open_scopes.iterrows():
            _, slack = self.gen.slack_weeks(s, when)
            scores.append(clamp((PLAN_BUFFER_WEEKS - slack) / 10 * 100))
            weights.append(s.ValueCAD)
            if slack < 2:
                late.append((s.ScopeID, round(slack, 1)))
        scope_score = 0.6 * max(scores) + 0.4 * float(np.average(scores, weights=weights)) if scores else 0.0
        ll = self.t["FactLongLead"]
        ll = ll[(ll.CategoryID == cat) & (ll.OrderByDate <= when + pd.Timedelta(weeks=8))
                & (ll.RequiredOnSiteDate > when) & (ll.OrderDate.isna() | (ll.OrderDate > when))]
        days = (ll.OrderByDate - when).dt.days
        urgency = np.select([days < 0, days <= 28], [1.0, 0.6], default=0.25)
        ll_score = clamp(float(urgency.sum()) * 30)
        detail["late_scopes"] = sorted(late, key=lambda x: x[1])
        detail["late_items"] = list(ll.ItemID)
        detail["scope_score"], detail["longlead_score"] = scope_score, ll_score
        return clamp(0.40 * scope_score + 0.20 * ll_score + 0.15 * season + 0.25 * ontime + bump), detail

    # ------------------------------------------------------------ public
    def score(self, cat: str, snap: pd.Timestamp) -> Result:
        when = self.date_for(snap)
        pressure = market.category_pressure(self.stats(snap), SUBCAT_BY_ID[cat])
        e, e_d = self.engineering(cat, when)
        s, s_d = self.supply_chain(cat, snap, when)
        q, q_d = self.quality(cat, when)
        h, h_d = self.schedule(cat, snap, when)
        m = market.market_score(pressure.pct)
        if np.isnan(m):  # no index data at all: fall back to a neutral market score
            m = config.MARKET_BASE_SCORE
        scores = {"Engineering": e, "Supply Chain": s, "Market": m, "Quality": q, "Schedule": h}
        total = sum(config.WEIGHTS[k] * v for k, v in scores.items())
        return Result(cat, snap, when, scores, total, pressure,
                      {"Engineering": e_d, "Supply Chain": s_d, "Quality": q_d, "Schedule": h_d})

    def run(self) -> dict[tuple[str, pd.Timestamp], Result]:
        return {(c.id, snap): self.score(c.id, snap) for snap in self.snapshots for c in config.SUBCATEGORIES}


def by_category(results: dict) -> dict[str, list[Result]]:
    out: dict[str, list[Result]] = {}
    for (cat, _), r in sorted(results.items(), key=lambda kv: kv[0][1]):
        out.setdefault(cat, []).append(r)
    return out


def to_tables(results: dict, gen: Generator, tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Flatten scoring results into model tables."""
    rows, dims, drivers, summary = [], [], [], []
    current = gen.as_of_month
    fc = tables["FactDemand"].groupby("CategoryID")[["ForecastCAD", "CommittedCAD", "UncommittedCAD"]].sum()
    for cat, series in by_category(results).items():
        for i, r in enumerate(series):
            band, colour = config.band_for(r.total)
            prev1 = series[i - 1] if i >= 1 else None
            prev3 = series[i - 3] if i >= 3 else None
            rows.append({
                "SnapshotMonth": r.snapshot, "SnapshotDate": r.as_of.normalize(), "IsCurrent": r.snapshot == current,
                "CategoryID": cat, "Engineering": round(r.scores["Engineering"], 1),
                "SupplyChain": round(r.scores["Supply Chain"], 1), "Market": round(r.scores["Market"], 1),
                "Quality": round(r.scores["Quality"], 1), "Schedule": round(r.scores["Schedule"], 1),
                "TotalScore": round(r.total, 1), "Band": band, "BandColor": colour,
                "BandOrder": config.BAND_ORDER[band], "PressurePct": round(r.pressure.pct, 2),
                "Change1m": round(r.total - prev1.total, 1) if prev1 else np.nan,
                "Change3m": round(r.total - prev3.total, 1) if prev3 else np.nan,
            })
            for order, dim in enumerate(config.DIMENSIONS, start=1):
                score = r.scores[dim]
                d_band, d_colour = config.band_for(score)
                dims.append({
                    "SnapshotMonth": r.snapshot, "IsCurrent": r.snapshot == current, "CategoryID": cat,
                    "Dimension": dim, "DimensionOrder": order, "Score": round(score, 1),
                    "Weight": config.WEIGHTS[dim], "WeightedPoints": round(score * config.WEIGHTS[dim], 2),
                    "Band": d_band, "BandColor": d_colour,
                    "PointsChange3m": round((score - prev3.scores[dim]) * config.WEIGHTS[dim], 2) if prev3 else np.nan,
                })
        cur = series[-1]
        for rec in cur.pressure.contributions.itertuples():
            drivers.append({"CategoryID": cat, "IndicatorID": rec.IndicatorID, "Driver": rec.Driver,
                            "WeightPct": round(rec.Weight * 100, 2), "ChangePct": round(rec.ChangePct, 2),
                            "ContributionPct": round(rec.ContributionPct, 3), "AsOfMonth": rec.AsOfMonth})
        f = fc.loc[cat] if cat in fc.index else pd.Series({"ForecastCAD": 0.0, "CommittedCAD": 0.0, "UncommittedCAD": 0.0})
        sc, sh = cur.detail["Supply Chain"], cur.detail["Schedule"]
        summary.append({
            "CategoryID": cat, "Forecast24mCAD": round(f.ForecastCAD, 0), "Committed24mCAD": round(f.CommittedCAD, 0),
            "Uncommitted24mCAD": round(f.UncommittedCAD, 0),
            "PctUncommitted": round(f.UncommittedCAD / f.ForecastCAD * 100, 1) if f.ForecastCAD else 0.0,
            "PressurePct": round(cur.pressure.pct, 2),
            "ValueAtRiskCAD": round(max(0.0, cur.pressure.pct) / 100 * f.UncommittedCAD, 0),
            "QualifiedContractors": sc["n_qualified"], "ActiveContractors": sc["n_active"],
            "TopContractorID": sc["top_contractor"], "TopContractorSharePct": round(sc["top_share"] * 100, 1),
            "BidTurnoutPct": round(sc["turnout"] * 100, 1), "AvgLoadPct": round(sc["load_mean"] * 100, 1),
            "PeakLoadPct": round(sc["load_peak"] * 100, 1), "TightestSegment": sc["worst_segment"],
            "TightestSegmentLoadPct": round(sc["worst_segment_ratio"] * 100, 1),
            "TightestSegmentMonth": sc["worst_segment_month"], "ScopesAtRisk": len(sh["late_scopes"]),
            "LongLeadAtRisk": len(sh["late_items"]),
        })
    risk = pd.DataFrame(rows)
    cur = risk[risk.IsCurrent].copy()
    cur["Rank"] = cur["TotalScore"].rank(ascending=False, method="first").astype(int)
    risk = risk.merge(cur[["CategoryID", "Rank"]], on="CategoryID", how="left")
    return {"FactRiskScore": risk, "FactRiskDimension": pd.DataFrame(dims),
            "FactMarketDriver": pd.DataFrame(drivers), "FactCategorySummary": pd.DataFrame(summary)}
