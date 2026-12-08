"""Rule-based procurement actions and plain-language explanations.

Every action and sentence is produced by a fixed rule from the scored data and
cites the record it came from (contract, scope, long-lead item, event, index).
No AI writes or ranks anything here.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config
from .config import ROLES, SUBCAT_BY_ID
from .scoring import Result, Scorer, by_category
from .synthetic import Generator, add_months

PRIORITY_ORDER = {"High": 1, "Medium": 2, "Low": 3}

# How each sub-category reads inside a sentence ("Reserve integrity dig crews ...").
NOUN = {"MAJ": "major project", "CORE": "core construction", "HDD": "HDD", "HOT": "hot tapping",
        "ELEC": "electrical", "COMM": "commissioning", "PMS": "pipeline maintenance", "CDIG": "complex dig",
        "IDIG": "integrity dig", "GEO": "geohazard", "HYD": "hydrohazard", "TANK": "tank"}

PRICE_LOCK_MIN_EXPOSURE = 4e6   # raise a price-lock action when this much forecast value is exposed


@dataclass(frozen=True)
class Rule:
    code: str
    name: str        # short name shown in the report ("action type")
    dimension: str
    trigger: str


# Every rule the engine applies, in the order the method page lists them (written out as DimRule).
RULES = [
    Rule("CAPACITY", "Capacity", "Supply Chain",
         "Crew demand in the busiest three months reaches 100% of the crews qualified contractors can offer."),
    Rule("LATE_AWARD", "Late award", "Schedule",
         "An open scope has under 2 weeks of float left to source and mobilize before it is needed on site."),
    Rule("LONG_LEAD", "Long-lead order", "Schedule",
         "An equipment order is due within 8 weeks, or is overdue."),
    Rule("MSA_RENEWAL", "Contract renewal", "Supply Chain", "A main contract expires within 9 months."),
    Rule("ALTERNATE", "Alternate contractor", "Supply Chain",
         "One contractor holds 60% or more of the last 12 months' spend, or 3 or fewer are qualified."),
    Rule("SRM_REVIEW", "Performance review", "Quality",
         "A contractor's on-time delivery is below 85% or fell more than 6 points in a year, or it has more than "
         "1.5 NCRs per $1M of work."),
    Rule("MARKET_ENGAGE", "Market sounding", "Supply Chain",
         "Bid turnout is below 55% over 3 or more sourcing events in 18 months."),
    Rule("THIN_BID", "Thin bid", "Supply Chain",
         "A live sourcing event has 2 bids or fewer from 3 or more invited contractors."),
    Rule("PRICE_LOCK", "Price lock", "Market",
         f"Cost pressure is 5% or more and adds ${PRICE_LOCK_MIN_EXPOSURE / 1e6:.0f}M or more to uncommitted "
         f"24-month spend."),
    Rule("DESIGN_GAP", "Design gap", "Engineering",
         "A scope needed within 12 months is under 60% engineered and its sourcing starts within 6 months."),
]
RULE_CODES = {r.code for r in RULES}


# ------------------------------------------------------------------ format
def money(x: float) -> str:
    x = float(x)
    if abs(x) >= 1e9:
        return f"${x / 1e9:.1f}B"
    if abs(x) >= 1e6:
        return f"${x / 1e6:.1f}M"
    if abs(x) >= 1e3:
        return f"${x / 1e3:.0f}K"
    return f"${x:.0f}"


def mon(ts) -> str:
    return pd.Timestamp(ts).strftime("%b %Y")


def day(ts) -> str:
    return pd.Timestamp(ts).strftime("%d %b %Y").lstrip("0")


def span(start, months: int = 3) -> str:
    s, e = pd.Timestamp(start), add_months(start, months - 1)
    return f"{s:%b}–{e:%b %Y}" if s.year == e.year else f"{s:%b %Y}–{e:%b %Y}"


def signed(x: float, digits: int = 1) -> str:
    return f"{x:+.{digits}f}"


def plural(n: float, word: str, many: str | None = None) -> str:
    n_int = int(round(n))
    return f"{n_int} {word if n_int == 1 else (many or word + 's')}"


def quarter(q: str) -> str:
    """'2026Q3' -> 'Q3 2026'."""
    return f"{q[-2:]} {q[:4]}" if len(q) == 6 and q[4] == "Q" else q


# ------------------------------------------------------------------ actions
@dataclass
class Action:
    rule: str
    category: str
    dimension: str
    title: str
    detail: str
    evidence_type: str
    evidence_id: str
    owner: str
    priority: str
    due: pd.Timestamp
    value: float
    raised: pd.Timestamp
    key_id: str = ""        # identity across reviews (defaults to the evidence ID)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.category, self.rule, self.key_id or self.evidence_id


class ActionEngine:
    def __init__(self, gen: Generator, tables: dict[str, pd.DataFrame], scorer: Scorer, results: dict):
        self.gen = gen
        self.t = tables
        self.scorer = scorer
        self.results = results
        self.series = by_category(results)
        dim = tables["DimContractor"]
        self.cname = dict(zip(dim.ContractorID, dim.ContractorName))
        self.pname = dict(zip(tables["DimProject"].ProjectID, tables["DimProject"].ProjectName))
        self.phase = dict(zip(tables["DimProject"].ProjectID, tables["DimProject"].Phase))
        self.scopes = gen.scopes.set_index("ScopeID")

    # ------------------------------------------------------------ helpers
    def owner(self, cat: str) -> str:
        return ROLES.by_family[SUBCAT_BY_ID[cat].family]

    def name(self, cid: str) -> str:
        return self.cname.get(cid, cid)

    def window_value(self, cat: str, months: pd.DatetimeIndex, segment: str = "") -> float:
        """Uncommitted forecast in the window, or actual spend if the window is already past."""
        col = config.capacity_segment(cat)
        if months[0] >= self.gen.as_of_month:
            df, value = self.t["FactDemand"], "UncommittedCAD"
        else:
            df, value = self.t["FactSpend"], "SpendCAD"
        sel = (df.CategoryID == cat) & df.Month.isin(months)
        if segment and col:
            sel &= df[col] == segment
        return float(df.loc[sel, value].sum())

    def trailing_spend(self, cat: str, cid: str, when: pd.Timestamp) -> float:
        sp = self.t["FactSpend"]
        snap = pd.Timestamp(when).to_period("M").start_time
        sel = (sp.CategoryID == cat) & (sp.ContractorID == cid) & (sp.Month < snap) & (sp.Month >= add_months(snap, -12))
        return float(sp.loc[sel, "SpendCAD"].sum())

    def contractor_trend(self, cat: str, cid: str, when: pd.Timestamp) -> tuple[float, float, float, str]:
        """(latest on-time %, change vs four quarters earlier, latest NCR rate, quarter) for one contractor."""
        p = self.t["FactPerformance"]
        p = p[(p.CategoryID == cat) & (p.ContractorID == cid)
              & (p.QuarterStart + pd.DateOffset(months=3) <= when)].sort_values("QuarterStart")
        if p.empty:
            return np.nan, 0.0, np.nan, ""
        last = p.iloc[-1]
        base = p.iloc[-5] if len(p) >= 5 else p.iloc[0]
        return float(last.OnTimePct), float(last.OnTimePct - base.OnTimePct), float(last.NCRsPer1M), str(last.Quarter)

    # -------------------------------------------------------------- rules
    def rules(self, r: Result) -> list[Action]:
        cat, when = r.category, r.as_of
        sub = SUBCAT_BY_ID[cat]
        noun = NOUN[cat]
        sc, sh, qd = r.detail["Supply Chain"], r.detail["Schedule"], r.detail["Quality"]
        out: list[Action] = []

        def add(rule, dim, title, detail, etype, eid, owner, priority, due, value, key_id=""):
            due = max(pd.Timestamp(due), when + pd.Timedelta(days=7)).normalize()
            out.append(Action(rule, cat, dim, title, detail, etype, eid, owner, priority, due, float(value),
                              when, key_id))

        # 1. Capacity crunch in the busiest three months.
        ratio, start = sc["worst_segment_ratio"], sc["worst_segment_month"]
        if ratio >= 1.0 and pd.notna(start):
            seg = sc["worst_segment"]
            pool = config.capacity_segment(cat)
            label = (f"tank {seg.lower()} crews" if pool == "ServiceLine" else
                     f"{noun} crews in {seg}" if pool == "RegionID" else f"{noun} crews")
            need, avail = sc["worst_segment_need"], sc["worst_segment_available"]
            window = pd.date_range(start, periods=3, freq="MS")
            add("CAPACITY", "Supply Chain", f"Reserve {label} for {span(start)}",
                f"Planned work needs {need:.0f} crew-months in {span(start)} against {avail:.0f} available "
                f"from qualified contractors ({ratio:.0%}). Pre-book crews with the main contract holders now, or "
                f"move flexible work out of the peak.",
                "Capacity", f"{cat}|{seg or 'All'}|{start:%Y-%m}", self.owner(cat),
                "High" if ratio >= 1.2 else "Medium", start - pd.Timedelta(weeks=sub.sourcing_weeks),
                self.window_value(cat, window, seg), key_id=f"{cat}|{seg or 'All'}|{start.year}")

        # 2. Scopes running out of float before award.
        for scope_id, slack in sh["late_scopes"]:
            s = self.scopes.loc[scope_id]
            progress = self.gen.sourcing_progress(s, when)
            state = "sourcing has not started" if progress == 0 else f"sourcing is {progress:.0%} through its plan"
            add("LATE_AWARD", "Schedule", f"Speed up award: {s.ScopeName}",
                f"{money(s.ValueCAD)} scope needed on site {day(s.NeedByDate)}; {state}, leaving {slack:+.1f} weeks "
                f"of float after {sub.mobilization_weeks} weeks to mobilize. Shorten the evaluation, negotiate with "
                f"the leading bidder, or release early works.",
                "Scope", scope_id, ROLES.project, "High" if slack < 0 else "Medium",
                when + pd.Timedelta(weeks=2), s.ValueCAD)

        # 3. Long-lead equipment coming due without an order.
        ll = self.t["FactLongLead"].set_index("ItemID")
        for item_id in sh["late_items"]:
            it = ll.loc[item_id]
            days = (it.OrderByDate - when).days
            pre_fid = self.phase.get(it.ProjectID) == "Pre-FID"
            timing = f"{plural(-days, 'day')} overdue" if days < 0 else f"due in {plural(days, 'day')}"
            extra = (" The project is pre-FID: seek approval for a reservation or limited notice to proceed."
                     if pre_fid else "")
            add("LONG_LEAD", "Schedule",
                f"{'Expedite' if days < 0 else 'Place'} order: {it.Item}, {self.pname[it.ProjectID]}",
                f"Order-by date {day(it.OrderByDate)} ({timing}); {it.LeadTimeWeeks}-week lead time for the "
                f"{day(it.RequiredOnSiteDate)} on-site date.{extra}",
                "Long-lead item", item_id, ROLES.project, "High" if days <= 28 else "Medium",
                it.OrderByDate if days > 0 else when, it.ValueCAD)

        # 4. Main contracts expiring while the market moves.
        k = self.t["FactContract"].set_index("ContractID")
        drivers = r.pressure.contributions.sort_values("ContributionPct", ascending=False)
        top = drivers.iloc[0] if len(drivers) else None
        for cid in sc["expiring_contracts"]:
            c = k.loc[cid]
            months_left = max(1.0, (c.ExpiryDate - when).days / 30.44)
            if c.PricingType == "Index-linked escalation" and c.EscalationIndicatorID:
                ind = config.INDICATOR_BY_ID[c.EscalationIndicatorID]
                stats = self.scorer.stats(r.snapshot).set_index("IndicatorID")
                chg = (float(stats.loc[c.EscalationIndicatorID, "AvgChangePct"])
                       if c.EscalationIndicatorID in stats.index else np.nan)
                why = (f"Escalation follows {ind.short.lower()} with a {c.EscalationCapPct:.0f}% cap; that index is "
                       f"{signed(chg)}% on a 12-month average basis. Review the cap and index at renewal.")
            elif c.PricingType == "Fixed rate card":
                lead = config.INDICATOR_BY_ID[top.IndicatorID].short.lower() if top is not None else "the cost mix"
                why = (f"Fixed rates end on expiry while {noun} costs are up {r.pressure.pct:.1f}% (led by {lead}). "
                       f"Start renewal early and consider index-linked escalation with a cap.")
            else:
                why = "Cost-reimbursable terms: confirm rates and mark-ups before renewal."
            line = f" ({c.ServiceLine})" if c.ServiceLine else ""
            add("MSA_RENEWAL", "Supply Chain", f"Renew {cid}{line} with {self.name(c.ContractorID)}",
                f"Expires {day(c.ExpiryDate)} (in {plural(months_left, 'month')}). {why}",
                "Contract", cid, ROLES.contracts, "High" if months_left <= 6 else "Medium",
                c.ExpiryDate - pd.Timedelta(weeks=sub.sourcing_weeks), self.trailing_spend(cat, c.ContractorID, when))

        # 5. Dependence on one contractor.
        if sc["top_contractor"]:
            line = sc["top_line"]
            n_qual = len(self.gen.qualified(cat, line=line)) if line else sc["n_qualified"]
            if sc["top_share"] >= 0.6 or n_qual <= 3:
                what = f"tank {line.lower()}" if line else noun
                add("ALTERNATE", "Supply Chain", f"Qualify another {what} contractor",
                    f"{self.name(sc['top_contractor'])} holds {sc['top_share']:.0%} of the last 12 months' "
                    f"{what} spend and {plural(n_qual, 'contractor')} {'is' if n_qual == 1 else 'are'} qualified. "
                    f"Start pre-qualification so the next award is competitive.",
                    "Contractor", sc["top_contractor"], self.owner(cat),
                    "High" if sc["top_share"] >= 0.75 else "Medium", when + pd.Timedelta(days=90),
                    self.trailing_spend(cat, sc["top_contractor"], when))

        # 6. A contractor's delivery or quality slipping.
        if qd:
            seen = set()
            for cid in (qd.get("worst_ontime_contractor"), qd.get("worst_ncr_contractor")):
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                ot, drop, ncr, q = self.contractor_trend(cat, cid, when)
                if not (ot < 85 or drop < -6 or ncr > 1.5):
                    continue
                add("SRM_REVIEW", "Quality", f"Performance review: {self.name(cid)}",
                    f"On-time delivery {ot:.0f}% in {quarter(q)} ({signed(drop, 0)} points over four quarters); "
                    f"{ncr:.1f} quality non-conformances per $1M of work. Agree a corrective action plan before the "
                    f"next award or renewal.",
                    "Contractor", cid, ROLES.srm, "High" if ot < 82 or ncr > 1.8 else "Medium",
                    when + pd.Timedelta(days=30), self.trailing_spend(cat, cid, when))

        # 7. Thin bidding.
        if sc["n_events"] >= 3 and sc["turnout"] < 0.55:
            add("MARKET_ENGAGE", "Supply Chain", f"Re-engage the {noun} market before the next RFP",
                f"Only {sc['responded']} of {sc['invited']} invited contractors bid in the last 18 months "
                f"({sc['turnout']:.0%}). Hold a market sounding and check scope packaging, schedule and payment terms.",
                "Sourcing event", sc["events"][-1], self.owner(cat), "High" if sc["turnout"] < 0.45 else "Medium",
                when + pd.Timedelta(days=45),
                self.window_value(cat, pd.date_range(max(r.snapshot, self.gen.as_of_month), periods=12, freq="MS")),
                key_id="turnout")

        # 7b. A live event with too few bids to trust the price (current review only: needs live status).
        if r.snapshot == self.gen.as_of_month:
            ev = self.t["FactSourcing"]
            live = ev[(ev.CategoryID == cat) & ev.Status.isin(["Open", "Evaluating"]) & (ev.IssueDate <= when)
                      & (ev.Responded <= 2) & (ev.Invited >= 3)]
            for e in live.itertuples():
                what = (self.scopes.loc[e.ScopeID, "ScopeName"] if e.ScopeID else
                        f"{noun} contract renewal{f' ({e.ServiceLine.lower()})' if e.ServiceLine else ''}")
                add("THIN_BID", "Supply Chain", f"Check bid coverage: {what}",
                    f"Only {e.Responded} of {e.Invited} invited contractors {'has' if e.Responded == 1 else 'have'} "
                    f"bid on {e.EventID} "
                    f"({'open' if e.Status == 'Open' else 'under evaluation'}). Test the price against a should-cost "
                    f"estimate, and consider extending the deadline or inviting a qualified alternate before award.",
                    "Sourcing event", e.EventID, self.owner(cat), "High" if e.EstimateCAD >= 20e6 else "Medium",
                    when + pd.Timedelta(days=14), e.EstimateCAD)

        # 8. Lock in pricing on uncommitted work (current review only: it needs today's forecast).
        if r.snapshot == self.gen.as_of_month and r.pressure.pct >= 5.0 and top is not None:
            unc = self.window_value(cat, self.gen.fc_months)
            exposure = unc * r.pressure.pct / 100
            if exposure >= PRICE_LOCK_MIN_EXPOSURE:
                names = [f"{config.INDICATOR_BY_ID[d.IndicatorID].short.lower()} {signed(d.ChangePct, 0)}%"
                         for d in drivers.head(2).itertuples() if d.IndicatorID in config.INDICATOR_BY_ID]
                add("PRICE_LOCK", "Market", f"Lock in pricing on uncommitted {noun} work",
                    f"Cost pressure is {r.pressure.pct:.1f}% (led by {' and '.join(names)}). {money(unc)} of the "
                    f"24-month forecast is uncommitted: about {money(exposure)} of exposure at this rate. Bundle and "
                    f"award earlier, or agree index-linked pricing with caps.",
                    "Index", top.IndicatorID, self.owner(cat), "High" if exposure >= 10e6 else "Medium",
                    when + pd.Timedelta(days=60), exposure, key_id="pressure")

        # 9. Design not mature enough for a firm price.
        for scope_id, maturity in r.detail["Engineering"]["low_maturity_scopes"]:
            s = self.scopes.loc[scope_id]
            if s.SourcingStartDate > when + pd.DateOffset(months=6):
                continue
            started = s.SourcingStartDate <= when
            add("DESIGN_GAP", "Engineering", f"Close design gaps before pricing: {s.ScopeName}",
                f"Engineering is about {maturity}% complete and sourcing "
                f"{'is under way' if started else 'starts ' + day(s.SourcingStartDate)}. Bidders will price the "
                f"uncertainty: freeze the scope, or use a two-stage tender.",
                "Scope", scope_id, ROLES.project, "Medium",
                when + pd.Timedelta(days=30) if started else s.SourcingStartDate, s.ValueCAD)
        return out

    # ------------------------------------------------------------- output
    def run(self) -> pd.DataFrame:
        """Raise actions at three reviews; earlier ones are tracked to today's state."""
        snaps = [add_months(self.gen.as_of_month, -6), add_months(self.gen.as_of_month, -3), self.gen.as_of_month]
        review_dates = [self.scorer.date_for(s) for s in snaps]
        raised: dict[tuple, list[Action]] = {}
        for snap in snaps:
            for cat in self.series:
                for a in self.rules(self.results[(cat, snap)]):
                    raised.setdefault(a.key, []).append(a)
        rows = []
        now = self.gen.as_of
        for hits in raised.values():
            first, last = hits[0], hits[-1]
            if first.raised == now:
                status, closed = "Open", pd.NaT
            elif last.raised == now:
                status, closed = "In progress", pd.NaT
            else:
                status = "Done"
                closed = next((d for d in review_dates if d > last.raised), now)
            protected = np.nan
            if status == "Done" and first.rule in ("MSA_RENEWAL", "CAPACITY", "LONG_LEAD", "LATE_AWARD"):
                pressure = self.results[(first.category, first.raised.to_period("M").start_time)].pressure.pct
                protected = first.value * max(0.0, pressure) / 100
            shown = first if status == "Done" else last
            rows.append({
                "CategoryID": first.category, "Rule": first.rule, "Dimension": first.dimension,
                "Title": shown.title, "Detail": shown.detail, "EvidenceType": shown.evidence_type,
                "EvidenceID": shown.evidence_id, "OwnerRole": first.owner, "Priority": shown.priority,
                "PriorityOrder": PRIORITY_ORDER[shown.priority], "Status": status,
                "RaisedDate": first.raised.normalize(), "DueDate": first.due if status != "Open" else shown.due,
                "ClosedDate": closed, "ValueAtStakeCAD": round(shown.value, 0),
                "EstValueProtectedCAD": round(protected, 0) if pd.notna(protected) else np.nan,
                "ReviewsRaised": len(hits),
            })
        df = pd.DataFrame(rows)
        df["StatusOrder"] = df.Status.map({"Open": 1, "In progress": 2, "Done": 3})
        df["IsOverdue"] = (df.Status != "Done") & (df.DueDate < now)
        df["DaysToDue"] = np.where(df.Status != "Done", (df.DueDate - now).dt.days, np.nan)
        df = df.sort_values(["StatusOrder", "PriorityOrder", "DueDate", "CategoryID"]).reset_index(drop=True)
        df.insert(0, "ActionID", [f"ACT-{i:03d}" for i in range(1, len(df) + 1)])
        return df


# ------------------------------------------------------------- explanations
class Explainer:
    """Short, rule-based paragraphs per sub-category, citing record IDs."""

    def __init__(self, gen: Generator, tables: dict[str, pd.DataFrame], scorer: Scorer, results: dict,
                 actions: pd.DataFrame):
        self.gen = gen
        self.t = tables
        self.scorer = scorer
        self.series = by_category(results)
        self.actions = actions
        dim = tables["DimContractor"]
        self.cname = dict(zip(dim.ContractorID, dim.ContractorName))
        self.scopes = gen.scopes.set_index("ScopeID")

    def data_note(self) -> str:
        stats = self.scorer.stats(self.gen.as_of_month).set_index("IndicatorID")
        parts = []
        groups = [("Wage indexes (Statistics Canada)", [i.id for i in config.INDICATORS if i.id.startswith("LAB-")]),
                  ("US producer prices (BLS)", [i.id for i in config.INDICATORS if i.driver in ("Equipment", "Materials")]),
                  ("Diesel (Statistics Canada)", ["FUEL-DIESEL"]), ("USD/CAD (Bank of Canada)", ["FX-USDCAD"])]
        for label, ids in groups:
            ids = [i for i in ids if i in stats.index and pd.notna(stats.loc[i, "LatestMonth"])]
            if not ids:
                parts.append(f"{label}: no data")
                continue
            latest = stats.loc[ids, "LatestMonth"].min()
            lag = max(self.scorer.lags.get(i, 0) for i in ids)
            parts.append(f"{label} to {mon(latest)}" + (f" ({lag}-month lag)" if lag else ""))
        return "; ".join(parts) + "."

    def for_category(self, cat: str) -> list[dict]:
        series = self.series[cat]
        r = series[-1]
        prev3 = series[-4] if len(series) >= 4 else series[0]
        sub = SUBCAT_BY_ID[cat]
        band, _ = config.band_for(r.total)
        sc, sh, qd, ed = (r.detail["Supply Chain"], r.detail["Schedule"], r.detail["Quality"], r.detail["Engineering"])
        rows: list[dict] = []

        def add(section, text, evidence=()):
            rows.append({"CategoryID": cat, "Section": section, "SortOrder": len(rows) + 1, "Text": text,
                         "Evidence": ", ".join(e for e in evidence if e)})

        # Summary: score, movement and what drove it.
        weighted = {d: r.scores[d] * config.WEIGHTS[d] for d in config.DIMENSIONS}
        moves = {d: (r.scores[d] - prev3.scores[d]) * config.WEIGHTS[d] for d in config.DIMENSIONS}
        change = r.total - prev3.total
        top_now = max(weighted, key=weighted.get)
        movers = [d for d in sorted(moves, key=lambda d: abs(moves[d]), reverse=True)[:2] if abs(moves[d]) >= 0.5]
        if abs(change) < 0.05:
            text = f"{sub.name} scores {r.total:.0f} ({band}), unchanged since {mon(prev3.snapshot)}."
        else:
            text = (f"{sub.name} scores {r.total:.0f} ({band}), {'up' if change > 0 else 'down'} {abs(change):.1f} "
                    f"points since {mon(prev3.snapshot)}")
            text += (", mainly from " + " and ".join(f"{d} ({signed(moves[d])})" for d in movers) + ".") if movers else "."
        add("Summary", text + f" The largest share comes from {top_now} ({weighted[top_now]:.1f} of "
            f"{r.total:.0f} points).")

        # Market.
        contrib = r.pressure.contributions.sort_values("ContributionPct", ascending=False)
        top_rows = [d for d in contrib.itertuples() if d.IndicatorID in config.INDICATOR_BY_ID][:3]
        bits = [f"{config.INDICATOR_BY_ID[d.IndicatorID].short} {signed(d.ChangePct)}% (weight {d.Weight:.0%}, "
                f"adds {d.ContributionPct:.1f} pts, data to {mon(d.AsOfMonth)})" for d in top_rows]
        fx = contrib[contrib.IndicatorID == "FX-USDCAD"]
        fx_text = (f" USD/CAD moved {signed(fx.ChangePct.iloc[0])}% on the {sub.usd_share:.0%} of costs priced in US dollars."
                   if len(fx) and sub.usd_share >= 0.1 else "")
        add("Market", f"Cost pressure is {r.pressure.pct:.1f}% (latest 12-month average against the prior 12), a "
            f"market score of {r.scores['Market']:.0f}. Biggest drivers: {'; '.join(bits)}.{fx_text}",
            [d.IndicatorID for d in top_rows])

        # Supply chain.
        top_name = self.cname.get(sc["top_contractor"], sc["top_contractor"])
        line = f" {sc['top_line'].lower()}" if sc["top_line"] else ""
        seg = sc["worst_segment"]
        seg_text = (f"Crew demand peaks at {sc['worst_segment_ratio']:.0%} of available capacity "
                    f"({(seg + ', ') if seg else ''}{span(sc['worst_segment_month'])})"
                    if pd.notna(sc["worst_segment_month"]) else "No capacity data for the next 12 months")
        exp = sc["expiring_contracts"]
        exp_text = (f" {plural(len(exp), 'main contract')} covering {sc['expiring_share']:.0%} of the contract wallet "
                    f"{'expires' if len(exp) == 1 else 'expire'} within 9 months ({', '.join(exp)})." if exp else "")
        bids = (f"bid turnout was {sc['turnout']:.0%} ({sc['responded']} of {sc['invited']} invited) over "
                f"{plural(sc['n_events'], 'event')} in 18 months" if sc["n_events"] else "no sourcing events in 18 months")
        add("Supply Chain", f"{seg_text}. {top_name} holds {sc['top_share']:.0%} of last-12-month{line} spend; "
            f"{plural(sc['n_qualified'], 'contractor')} qualified; {bids}.{exp_text}",
            [sc["top_contractor"]] + exp + sc["events"][-2:])

        # Schedule.
        parts, ev = [], []
        if sh["late_scopes"]:
            scope_bits = []
            for sid, slack in sh["late_scopes"][:3]:
                scope_bits.append(f"{self.scopes.loc[sid, 'ScopeName']} ({signed(slack)} weeks)")
                ev.append(sid)
            parts.append("Scopes short of float before award: " + "; ".join(scope_bits) + ".")
        if sh["late_items"]:
            ll = self.t["FactLongLead"].set_index("ItemID")
            overdue = [i for i in sh["late_items"] if ll.loc[i, "OrderByDate"] < r.as_of]
            parts.append(f"{plural(len(sh['late_items']), 'long-lead order')} due within 8 weeks without a purchase "
                         f"order" + (f", {len(overdue)} already overdue." if overdue else "."))
            ev += sh["late_items"][:4]
        if pd.notna(sh["peak_month"]):
            parts.append(f"Busiest three months: {span(sh['peak_month'])} at {sh['peak_3m']:.0%} of available crews.")
        if qd:
            parts.append(f"Contractor on-time delivery averages {qd['ontime']:.0f}% "
                         f"({signed(qd['ontime_trend'])} points on the prior year).")
        if sh["expiring_main_contract"]:
            parts.append(f"The largest contract ({sh['expiring_main_contract']}) expires within 9 months.")
            ev.append(sh["expiring_main_contract"])
        add("Schedule", " ".join(parts) or "No schedule pressure found.", ev)

        # Quality.
        if qd:
            worst = self.cname.get(qd["worst_ncr_contractor"], qd["worst_ncr_contractor"])
            trend = (f", up {qd['ncr_trend']:.2f} on the prior year" if qd["ncr_trend"] > 0.05 else
                     f", down {abs(qd['ncr_trend']):.2f} on the prior year" if qd["ncr_trend"] < -0.05 else "")
            add("Quality", f"Spend-weighted NCRs are {qd['ncr']:.2f} per $1M of work{trend}; TRIF {qd['trif']:.2f}; "
                f"change orders {qd['co']:.1f}% of value. Highest NCR rate in {quarter(qd['quarter'])}: {worst} at "
                f"{qd['worst_ncr']:.2f}.", [qd["worst_ncr_contractor"]])

        # Engineering.
        if sub.family == "Capital Projects":
            low = ed["low_maturity_scopes"]
            low_text = (" Scopes below 60% engineering within 12 months: "
                        + "; ".join(f"{self.scopes.loc[s, 'ScopeName']} ({m}%)" for s, m in low[:3]) + "."
                        if low else "")
            add("Engineering", f"Complexity rating {sub.complexity}/100; upcoming scopes are on average "
                f"{ed['maturity']:.0%} engineered (value-weighted, next 24 months).{low_text}", [s for s, _ in low[:3]])
        else:
            add("Engineering", f"Complexity rating {sub.complexity}/100; programme scope assumed "
                f"{ed['maturity']:.0%} defined (planned programme of work).")

        # Actions.
        acts = self.actions[(self.actions.CategoryID == cat) & (self.actions.Status != "Done")]
        if len(acts):
            first = acts.sort_values(["PriorityOrder", "DueDate"]).iloc[0]
            due = (f"overdue since {day(first.DueDate)}" if first.DueDate < self.gen.as_of else f"due {day(first.DueDate)}")
            add("Next step", f"{plural(len(acts), 'open action')}. First: {first.Title} ({first.ActionID}, "
                f"{first.OwnerRole}, {due}).", [first.ActionID])
        else:
            add("Next step", "No action needed now; keep monitoring.")

        add("Data notes", f"Market data: {self.data_note()} Contractor capacity, demand, contracts and performance "
            f"are made-up demo data as at {day(self.gen.as_of)}.")
        return rows

    def run(self) -> pd.DataFrame:
        rows = []
        for cat in self.series:
            rows += self.for_category(cat)
        return pd.DataFrame(rows)
