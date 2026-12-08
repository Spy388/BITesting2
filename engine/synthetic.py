"""Made-up internal data for a fictional construction portfolio.

Every project, contractor, contract, dig, tank outage, spend line, capacity
figure and performance score generated here is invented. Historical costs are
scaled by the real public indices, so the made-up actuals react to the real
market, but no number describes any real company.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from . import config, names
from .config import SUBCAT_BY_ID
from .market import month_start

SIZE_WEIGHT = {"Large": 3.0, "Mid": 2.0, "Small": 1.0}

# Monthly cost of one crew (or spread / rig / team) at Jan-2024 prices, CAD.
CREW_MONTH_COST = {
    "MAJ": 4_200_000, "CORE": 420_000, "HDD": 850_000, "HOT": 240_000, "ELEC": 330_000,
    "COMM": 170_000, "PMS": 210_000, "GEO": 290_000, "HYD": 290_000,
}
DIGS_PER_CREW_MONTH = {"IDIG": 3.0, "CDIG": 0.8}
TANK_CREWS = {"Cleaning": 1.0, "Maintenance": 1.0, "Mechanical Repair": 2.0, "Coatings": 2.0}

# Capital work: average forecast demand / available crews each sub-category is calibrated to.
TARGET_LOAD = {"MAJ": 0.72, "CORE": 0.62, "HDD": 0.55, "HOT": 0.80, "ELEC": 0.88, "COMM": 0.50}
# Programme work: share of available crews used in last year's busiest three months, per region
# (or tank service line). Next year's load then follows forecast volumes and competing work,
# limited to PROGRAM_PEAK_CAP (contractors grow when the gap would be extreme).
PROGRAM_PEAK_TARGET = {"PMS": 0.82, "CDIG": 0.92, "IDIG": 0.90, "GEO": 0.80, "HYD": 0.80, "TANK": 0.90}
PROGRAM_PEAK_CAP = {"PMS": 1.10, "CDIG": 1.30, "IDIG": 1.35, "GEO": 1.10, "HYD": 1.10, "TANK": 1.40}
# Weeks of float planned between contract award plus mobilization and the need-by date.
PLAN_BUFFER_WEEKS = 6

REGION_WEIGHT = {"AB": 0.30, "SK": 0.14, "MB": 0.08, "ON": 0.14, "BC": 0.10, "GL": 0.14, "GC": 0.10}
DIG_REGION_SHARE = {"AB": 0.32, "SK": 0.18, "MB": 0.10, "ON": 0.16, "BC": 0.06, "GL": 0.12, "GC": 0.06}
FIELD_SEASON = np.array([0.03, 0.03, 0.05, 0.07, 0.10, 0.12, 0.13, 0.13, 0.12, 0.10, 0.07, 0.05])
TANK_SEASON = np.array([0.02, 0.03, 0.08, 0.12, 0.14, 0.14, 0.13, 0.12, 0.10, 0.07, 0.03, 0.02])
IDIG_PER_YEAR = {2024: 300, 2025: 330, 2026: 360, 2027: 400, 2028: 420, 2029: 430}
CDIG_PER_YEAR = {2024: 45, 2025: 50, 2026: 55, 2027: 60, 2028: 63, 2029: 65}
OUTAGES_PER_YEAR = {2024: 16, 2025: 18, 2026: 20, 2027: 22, 2028: 22, 2029: 22}
RUNRATE_2024 = {"PMS": 38e6, "GEO": 14e6, "HYD": 11e6}

ARCHETYPES = [
    # key, count, {sub-category: probability the contractor is qualified}
    ("mainline", 6, {"MAJ": 1.0, "CORE": 0.6}),
    ("facility", 5, {"CORE": 1.0, "COMM": 0.5, "ELEC": 0.2}),
    ("hdd", 5, {"HDD": 1.0}),
    ("hottap", 3, {"HOT": 1.0}),
    ("electrical", 6, {"ELEC": 1.0, "COMM": 0.5}),
    ("commissioning", 2, {"COMM": 1.0}),
    ("integrity", 8, {"IDIG": 1.0, "CDIG": 0.6, "PMS": 0.5}),
    ("civil", 5, {"GEO": 1.0, "HYD": 0.8, "PMS": 0.4}),
    ("tank", 8, {"TANK": 1.0}),
    ("general", 4, {"CORE": 0.7, "PMS": 1.0, "GEO": 0.4, "HYD": 0.3}),
]
TANK_LINES_BY_SLOT = [
    ["Cleaning", "Maintenance"], ["Coatings"], ["Mechanical Repair", "Maintenance"], ["Coatings", "Cleaning"],
    ["Mechanical Repair"], ["Cleaning"], ["Coatings"], ["Maintenance", "Mechanical Repair"],
]
TANK_DESCRIPTOR = {"Coatings": "Industrial Coatings", "Cleaning": "Industrial Cleaning",
                   "Mechanical Repair": "Tank & Vessel", "Maintenance": "Tank Services"}

# Crew units by sub-category for capacity tables.
CAPACITY_BY_SIZE = {
    "MAJ": {"Large": (2.0, 3.0), "Mid": (1.0, 2.0), "Small": (1.0, 1.0)},
    "HDD": {"Large": (4, 6), "Mid": (2, 4), "Small": (1, 2)},
    "default": {"Large": (10, 16), "Mid": (5, 9), "Small": (2, 4)},
}


def mrange(start, end) -> pd.DatetimeIndex:
    return pd.date_range(month_start(start), month_start(end), freq="MS")


def add_months(ts, n: int) -> pd.Timestamp:
    return pd.Timestamp(ts) + pd.DateOffset(months=int(n))


def months_diff(a, b) -> int:
    """Whole months from b to a (a - b)."""
    a, b = pd.Timestamp(a), pd.Timestamp(b)
    return (a.year - b.year) * 12 + a.month - b.month


def segment_values(df: pd.DataFrame) -> pd.Series:
    """Capacity pool of each row: service line for tanks, region for programmes, '' for capital."""
    cols = df["CategoryID"].map(config.capacity_segment)
    out = pd.Series("", index=df.index, dtype=object)
    out[cols == "ServiceLine"] = df.loc[cols == "ServiceLine", "ServiceLine"]
    out[cols == "RegionID"] = df.loc[cols == "RegionID", "RegionID"]
    return out


class Generator:
    def __init__(self, as_of, monthly: pd.DataFrame, seed: int = config.SEED):
        self.as_of = pd.Timestamp(as_of).normalize()
        self.as_of_month = month_start(self.as_of)
        self.last_actual = add_months(self.as_of_month, -1)
        self.hist_months = mrange(config.HISTORY_START, self.last_actual)
        self.fc_months = pd.date_range(self.as_of_month, periods=config.FORECAST_MONTHS, freq="MS")
        self.cap_months = mrange(add_months(self.as_of_month, -config.SNAPSHOTS), self.fc_months[-1])
        self.horizon_end = self.fc_months[-1] + pd.offsets.MonthEnd(0)
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self._build_index_table(monthly)
        self.t: dict[str, pd.DataFrame] = {}
        self.scenario: dict[str, str] = {}

    # ------------------------------------------------------------------ costs
    def _build_index_table(self, monthly: pd.DataFrame) -> None:
        months = mrange("2023-01-01", self.fc_months[-1])
        wide = monthly.pivot_table(index="Month", columns="IndicatorID", values="Value")
        wide = wide.reindex(wide.index.union(months)).sort_index().ffill().bfill().reindex(months)
        self.idx = wide / wide.loc[pd.Timestamp("2024-01-01")]

    def cost_factor(self, cat_id: str, month) -> float:
        """Cost level of a sub-category at `month` relative to Jan 2024 (real indices)."""
        sub = SUBCAT_BY_ID[cat_id]
        m = min(month_start(month), self.as_of_month)
        row = self.idx.loc[m]
        f = sum(w * row[i] for i, w in sub.driver_weights().items() if i in row.index)
        fx = row["FX-USDCAD"] if "FX-USDCAD" in row.index else 1.0
        return float(f * (1 - sub.usd_share + sub.usd_share * fx))

    def estimate_factor(self, cat_id: str, month) -> float:
        """Cost factor for budgeting future work: today's level plus 3% a year."""
        years = max(0.0, months_diff(month, self.as_of_month) / 12)
        return self.cost_factor(cat_id, self.as_of_month) * 1.03 ** years

    # ------------------------------------------------------------ contractors
    def contractors(self) -> None:
        rng = self.rng
        stems = list(names.CONTRACTOR_STEMS)
        rng.shuffle(stems)
        rows, caps = [], []
        n = 0
        for key, count, cats in ARCHETYPES:
            for slot in range(count):
                n += 1
                cid = f"C-{n:03d}"
                if key == "hottap":
                    size = ["Large", "Mid", "Small"][slot]
                elif key == "mainline":
                    size = "Large" if slot < 4 else "Mid"
                else:
                    size = rng.choice(["Large", "Mid", "Small"], p=[0.3, 0.45, 0.25])
                if key == "tank":
                    lines = TANK_LINES_BY_SLOT[slot]
                    descriptor = TANK_DESCRIPTOR[lines[0]]
                else:
                    lines = []
                    descriptor = rng.choice(names.DESCRIPTORS[key])
                if key == "hottap" and slot == 0:
                    stem = "Kelvarra"
                    if stem in stems:
                        stems.remove(stem)
                else:
                    stem = stems.pop()
                name = f"{stem} {descriptor} {rng.choice(names.SUFFIXES)}"
                us_based = rng.random() < 0.22 and key not in ("hottap",)
                if us_based:
                    hq = rng.choice(["GL", "GC"])
                    pool = ["GL", "GC", "ON", "MB"]
                else:
                    hq = rng.choice(["AB", "SK", "MB", "ON", "BC"], p=[0.42, 0.18, 0.1, 0.18, 0.12])
                    pool = ["AB", "SK", "MB", "ON", "BC", "GL"]
                extra = [r for r in pool if r != hq]
                k = int(rng.integers(1, 4)) if size != "Small" else int(rng.integers(0, 2))
                regions = [hq] + list(rng.choice(extra, size=min(k, len(extra)), replace=False))
                if key == "hottap":
                    regions = config.REGION_IDS[:]  # specialists travel everywhere
                held = [c for c, p in cats.items() if rng.random() < p]
                if not held:
                    held = [next(iter(cats))]
                union = rng.choice(["Union", "Non-union", "Mixed"], p=[0.5, 0.3, 0.2])
                health = rng.choice(["A", "B", "C"], p=[0.55, 0.35, 0.10])
                rows.append({
                    "ContractorID": cid, "ContractorName": name, "ShortName": stem, "Archetype": key, "SizeTier": size,
                    "HQRegionID": hq, "Country": "United States" if hq in ("GL", "GC") else "Canada",
                    "UnionStatus": union, "FinancialHealth": health,
                    "ServiceRegions": ", ".join(sorted(regions, key=config.REGION_IDS.index)),
                    "PrimaryCategoryID": held[0],
                })
                for cat in held:
                    for line in (lines if cat == "TANK" else [""]):
                        ranges = CAPACITY_BY_SIZE.get(cat, CAPACITY_BY_SIZE["default"])[size]
                        total = float(rng.uniform(*ranges))
                        for r in regions:
                            share = 0.5 if r == hq and len(regions) > 1 else (1.0 if len(regions) == 1 else 0.5 / (len(regions) - 1))
                            caps.append({"ContractorID": cid, "CategoryID": cat, "ServiceLine": line,
                                         "RegionID": r, "BaseCrews": total * share})
        dim = pd.DataFrame(rows)
        cap = pd.DataFrame(caps)
        # Make sure every sub-category (and tank service line) has at least two contractors per region.
        for cat in config.SUBCAT_BY_ID:
            lines = config.TANK_SERVICE_LINES if cat == "TANK" else [""]
            for line in lines:
                qual = cap[(cap.CategoryID == cat) & (cap.ServiceLine == line)]
                if qual.empty:
                    continue
                biggest = qual.groupby("ContractorID")["BaseCrews"].sum().sort_values(ascending=False).index.tolist()
                for r in config.REGION_IDS:
                    present = set(qual.loc[qual.RegionID == r, "ContractorID"])
                    for cid in biggest:
                        if len(present) >= 2:
                            break
                        if cid in present:
                            continue
                        crews = float(qual.loc[qual.ContractorID == cid, "BaseCrews"].mean()) * 0.6
                        cap.loc[len(cap)] = {"ContractorID": cid, "CategoryID": cat, "ServiceLine": line,
                                             "RegionID": r, "BaseCrews": crews}
                        present.add(cid)
        regions_now = cap.groupby("ContractorID")["RegionID"].apply(
            lambda s: ", ".join(sorted(set(s), key=config.REGION_IDS.index)))
        dim["ServiceRegions"] = dim["ContractorID"].map(regions_now)
        cats_now = cap.groupby("ContractorID")["CategoryID"].apply(
            lambda s: ", ".join(sorted(set(s), key=list(config.SUBCAT_BY_ID).index)))
        dim["CategoryIDs"] = dim["ContractorID"].map(cats_now)
        self.t["DimContractor"] = dim
        self.base_capacity = cap
        self.kelvarra = dim.loc[dim.ContractorName.str.startswith("Kelvarra"), "ContractorID"].iloc[0]
        tank_coaters = cap[(cap.CategoryID == "TANK") & (cap.ServiceLine == "Coatings")]
        self.top_coater = tank_coaters.groupby("ContractorID")["BaseCrews"].sum().idxmax()

    def qualified(self, cat: str, region: str | None = None, line: str = "") -> list[str]:
        cap = self.base_capacity
        sel = (cap.CategoryID == cat) & (cap.ServiceLine == line)
        if region:
            sel &= cap.RegionID == region
        return sorted(set(cap.loc[sel, "ContractorID"]))

    def size_of(self, cid: str) -> str:
        dim = self.t["DimContractor"]
        return dim.loc[dim.ContractorID == cid, "SizeTier"].iloc[0]

    # ------------------------------------------------------------------- MSAs
    def msas(self) -> None:
        rng = self.rng
        rows = []
        n = 0
        groups = [(c, "") for c in ["CORE", "HOT", "ELEC", "COMM", "PMS", "CDIG", "IDIG", "GEO", "HYD"]]
        groups += [("TANK", line) for line in config.TANK_SERVICE_LINES]
        self.msa_share: dict[tuple[str, str], dict[str, float]] = {}
        for cat, line in groups:
            holders = self.qualified(cat, line=line)
            weights = {c: SIZE_WEIGHT[self.size_of(c)] * rng.uniform(0.7, 1.3) for c in holders}
            if cat == "HOT":
                weights = {c: (6.5 if c == self.kelvarra else 1.8 if self.size_of(c) == "Mid" else 1.0) for c in holders}
            keep = sorted(weights, key=weights.get, reverse=True)[:5]
            total = sum(weights[c] for c in keep)
            self.msa_share[(cat, line)] = {c: weights[c] / total for c in keep}
            for cid in keep:
                start = pd.Timestamp("2022-03-01") + pd.DateOffset(days=int(rng.integers(0, 3 * 365)))
                term = int(rng.choice([3, 5], p=[0.7, 0.3]))
                pricing = rng.choice(["Fixed rate card", "Index-linked escalation", "Cost-reimbursable"], p=[0.45, 0.35, 0.20])
                sub = SUBCAT_BY_ID[cat]
                esc_ind = max(sub.trades, key=sub.trades.get) if pricing == "Index-linked escalation" else ""
                terms = [(start, start + pd.DateOffset(years=term) - pd.Timedelta(days=1))]
                while terms[-1][1] < self.as_of:
                    s = terms[-1][1] + pd.Timedelta(days=1)
                    terms.append((s, s + pd.DateOffset(years=3) - pd.Timedelta(days=1)))
                for i, (s, e) in enumerate(terms):
                    n += 1
                    rows.append({
                        "ContractID": f"MSA-{n:03d}", "ContractType": "Master services agreement",
                        "ContractorID": cid, "CategoryID": cat, "ServiceLine": line,
                        "StartDate": s.normalize(), "ExpiryDate": e.normalize(),
                        "PricingType": pricing, "EscalationIndicatorID": esc_ind,
                        "EscalationCapPct": float(rng.choice([3.0, 4.0, 5.0])) if esc_ind else np.nan,
                        "FuelSurcharge": "Yes" if rng.random() < 0.5 else "No",
                        "FXClause": "Yes" if rng.random() < 0.3 else "No",
                        "ShareOfWallet": self.msa_share[(cat, line)][cid],
                        "Term": i + 1,
                    })
        msa = pd.DataFrame(rows)

        def set_current(cid, cat, line, expiry_months, pricing, esc=""):
            current = msa[(msa.ContractorID == cid) & (msa.CategoryID == cat) & (msa.ServiceLine == line)].index.max()
            expiry = (add_months(self.as_of_month, expiry_months) + pd.offsets.MonthEnd(0)).normalize()
            msa.loc[current, "ExpiryDate"] = expiry
            msa.loc[current, "StartDate"] = (expiry - pd.DateOffset(years=3) + pd.Timedelta(days=1)).normalize()
            msa.loc[current, "PricingType"] = pricing
            msa.loc[current, "EscalationIndicatorID"] = esc
            msa.loc[current, "EscalationCapPct"] = 4.0 if esc else np.nan
            prev = msa[(msa.ContractorID == cid) & (msa.CategoryID == cat) & (msa.ServiceLine == line) & (msa.index < current)]
            if len(prev):
                msa.loc[prev.index.max(), "ExpiryDate"] = msa.loc[current, "StartDate"] - pd.Timedelta(days=1)
            return msa.loc[current, "ContractID"]

        top = lambda cat, line="": max(self.msa_share[(cat, line)], key=self.msa_share[(cat, line)].get)  # noqa: E731
        self.scenario["idig_msa"] = set_current(top("IDIG"), "IDIG", "", 4, "Fixed rate card")
        self.scenario["coatings_msa"] = set_current(self.top_coater, "TANK", "Coatings", 3, "Fixed rate card")
        self.scenario["hot_msa"] = set_current(self.kelvarra, "HOT", "", 7, "Index-linked escalation", "LAB-PLUMBER")
        self.scenario["elec_msa"] = set_current(top("ELEC"), "ELEC", "", 14, "Index-linked escalation", "LAB-ELECTRICIAN")
        self.scenario["pms_msa"] = set_current(top("PMS"), "PMS", "", 10, "Fixed rate card")
        msa["StartDate"] = pd.to_datetime(msa["StartDate"])
        msa["ExpiryDate"] = pd.to_datetime(msa["ExpiryDate"])
        self.msa = msa

    def msa_holder(self, cat: str, region: str, month, line: str = "") -> tuple[str | None, str | None]:
        """Pick the MSA holder for work in `month`, weighted by share of wallet.

        Returns (contractor, contract). Contract is None when no MSA covers the month.
        """
        rng = self.rng
        shares = self.msa_share.get((cat, line), {})
        cands = [c for c in shares if c in self.qualified(cat, region, line)] or list(shares)
        if not cands:
            cands = self.qualified(cat, region, line) or self.qualified(cat, line=line)
            return str(rng.choice(cands)), None
        w = np.array([shares.get(c, 0.1) for c in cands])
        cid = str(rng.choice(cands, p=w / w.sum()))
        m = pd.Timestamp(month)
        live = self.msa[(self.msa.ContractorID == cid) & (self.msa.CategoryID == cat) & (self.msa.ServiceLine == line)
                        & (self.msa.StartDate <= m) & (self.msa.ExpiryDate >= m)]
        return cid, (live["ContractID"].iloc[0] if len(live) else None)

    # --------------------------------------------------------------- projects
    def projects(self) -> None:
        rng = self.rng
        codenames = [c for c in names.PROJECT_CODENAMES if c not in ("Aurora", "Ember", "Basalt")]
        rng.shuffle(codenames)
        specs = [
            {"name": "Aurora", "type": "Pipeline", "region": "AB", "start": add_months(self.as_of_month, 11),
             "months": 14, "value": 520e6, "scenario": "aurora"},
            {"name": "Ember", "type": "Facility", "region": "AB", "start": add_months(self.as_of_month, 4),
             "months": 10, "value": 128e6, "scenario": "ember"},
            {"name": "Basalt", "type": "Pipeline", "region": "BC", "start": add_months(self.as_of_month, 3),
             "months": 12, "value": 340e6, "scenario": "basalt"},
        ]
        types = ["Pipeline", "Facility", "Electrical", "Tie-in"]
        type_p = [0.28, 0.36, 0.22, 0.14]
        value_range = {"Pipeline": (150e6, 480e6), "Facility": (40e6, 170e6), "Electrical": (15e6, 70e6), "Tie-in": (8e6, 25e6)}
        months_range = {"Pipeline": (10, 18), "Facility": (8, 16), "Electrical": (6, 12), "Tie-in": (3, 7)}
        region_ids = list(REGION_WEIGHT)
        region_p = np.array(list(REGION_WEIGHT.values()))
        span_past = months_diff(add_months(self.as_of_month, -2), pd.Timestamp("2023-04-01"))
        for i in range(16):
            typ = str(rng.choice(types, p=type_p))
            specs.append({"name": codenames.pop(), "type": typ, "region": str(rng.choice(region_ids, p=region_p)),
                          "start": add_months("2023-04-01", int(round(span_past * (i + rng.uniform(0.1, 0.9)) / 16))),
                          "months": int(rng.integers(*months_range[typ])),
                          "value": float(np.exp(rng.uniform(*np.log(value_range[typ]))))})
        for i in range(13):
            typ = str(rng.choice(types, p=type_p))
            specs.append({"name": codenames.pop(), "type": typ, "region": str(rng.choice(region_ids, p=region_p)),
                          "start": add_months(self.as_of_month, int(rng.integers(1, 22))),
                          "months": int(rng.integers(*months_range[typ])),
                          "value": float(np.exp(rng.uniform(*np.log(value_range[typ]))))})
        templates = {
            "Pipeline": [("MAJ", 0.64, 0, -2), ("HDD", 0.07, -1, 6), ("HOT", 0.03, -4, -1),
                         ("ELEC", 0.12, 4, -1), ("CORE", 0.10, 1, -1), ("COMM", 0.04, -3, 0)],
            "Facility": [("CORE", 0.62, 1, -1), ("ELEC", 0.26, 1, -1), ("HOT", 0.06, -3, -1), ("COMM", 0.06, -3, 0)],
            "Electrical": [("ELEC", 0.84, 0, -1), ("COMM", 0.16, -3, 0)],
            "Tie-in": [("HOT", 0.42, 0, 0), ("CORE", 0.58, 0, 0)],
        }
        scope_names = {"MAJ": "Mainline construction", "HDD": "Trenchless crossings", "HOT": "Hot taps and tie-ins",
                       "ELEC": "Station electrical", "CORE": "Facility construction", "COMM": "Commissioning support"}
        proj_rows, scope_rows = [], []
        s_n = 0
        for p_n, sp in enumerate(specs, start=1):
            pid = f"PRJ-{p_n:03d}"
            start = month_start(sp["start"])
            isd = add_months(start, sp["months"])
            fid = add_months(start, -int(rng.integers(6, 11)))
            if isd + pd.offsets.MonthEnd(0) < self.as_of:
                phase = "Complete"
            elif start <= self.as_of:
                phase = "Execution"
            elif sp.get("scenario") == "aurora" or months_diff(start, self.as_of_month) > 9:
                phase = "Pre-FID"
            else:
                phase = "FID approved"
            proj_rows.append({"ProjectID": pid, "ProjectName": f"Project {sp['name']}", "ProjectType": sp["type"],
                              "RegionID": sp["region"], "Phase": phase, "FIDDate": fid.normalize(),
                              "StartDate": start, "ISDDate": isd, "EstimatedValueCAD": round(sp["value"], -3)})
            shares = templates[sp["type"]]
            jitter = rng.uniform(0.85, 1.15, size=len(shares))
            weights = np.array([s[1] for s in shares]) * jitter
            weights /= weights.sum()
            for (cat, _, need_off, end_off), w in zip(shares, weights):
                s_n += 1
                sub = SUBCAT_BY_ID[cat]
                need_by = add_months(start, need_off) if need_off >= 0 else add_months(isd, need_off)
                if cat == "HDD":
                    need_by = add_months(start, need_off)
                end = add_months(isd, end_off) if cat != "HDD" else add_months(start, end_off)
                if end <= need_by:
                    end = add_months(need_by, 2)
                need_by = need_by + pd.Timedelta(days=int(rng.integers(0, 20)))
                planned_award = need_by - pd.Timedelta(weeks=sub.mobilization_weeks + PLAN_BUFFER_WEEKS)
                sourcing_start = (planned_award - pd.Timedelta(weeks=sub.sourcing_weeks)
                                  + pd.Timedelta(days=int(rng.integers(-14, 22))))
                award = (sourcing_start + pd.Timedelta(weeks=sub.sourcing_weeks)
                         + pd.Timedelta(days=int(rng.integers(-21, 15))))
                scope_rows.append({
                    "ScopeID": f"PS-{s_n:04d}", "ProjectID": pid, "CategoryID": cat, "RegionID": sp["region"],
                    "ScopeName": f"{sp['name']}: {scope_names[cat]}", "ValueCAD": round(sp["value"] * w, -3),
                    "NeedByDate": need_by.normalize(), "EndDate": (end + pd.offsets.MonthEnd(0)).normalize(),
                    "PlannedAwardDate": planned_award.normalize(), "SourcingStartDate": sourcing_start.normalize(),
                    "AwardDate": award.normalize(), "MaturityLag": float(rng.uniform(-0.12, 0.05)),
                    "Scenario": sp.get("scenario", ""),
                })
        proj = pd.DataFrame(proj_rows)
        scopes = pd.DataFrame(scope_rows)
        # Scenario tweaks (dates relative to the as-of date).
        a = self.as_of
        ember_elec = (scopes.Scenario == "ember") & (scopes.CategoryID == "ELEC")
        scopes.loc[ember_elec, "ValueCAD"] = 46_000_000
        scopes.loc[ember_elec, "NeedByDate"] = (a + pd.Timedelta(weeks=20)).normalize()
        scopes.loc[ember_elec, "SourcingStartDate"] = (a - pd.Timedelta(weeks=5)).normalize()
        scopes.loc[ember_elec, "PlannedAwardDate"] = (a + pd.Timedelta(weeks=8)).normalize()
        scopes.loc[ember_elec, "AwardDate"] = pd.NaT
        scopes.loc[ember_elec, "MaturityLag"] = -0.10
        aurora_maj = (scopes.Scenario == "aurora") & (scopes.CategoryID == "MAJ")
        scopes.loc[aurora_maj, "SourcingStartDate"] = (a - pd.Timedelta(weeks=3)).normalize()
        scopes.loc[aurora_maj, "MaturityLag"] = -0.15
        basalt_hdd = (scopes.Scenario == "basalt") & (scopes.CategoryID == "HDD")
        scopes.loc[basalt_hdd, "SourcingStartDate"] = (a - pd.Timedelta(weeks=12)).normalize()
        scopes.loc[basalt_hdd, "AwardDate"] = (a + pd.Timedelta(weeks=3)).normalize()

        # Status as of today, awarded contractor and contract.
        statuses, awarded, contracts, pc_rows = [], [], [], []
        pc_n = 0
        for rec in scopes.itertuples():
            award_date = rec.AwardDate
            if pd.notna(award_date) and award_date <= a:
                status = "Complete" if rec.EndDate < a else ("In progress" if rec.NeedByDate <= a else "Awarded")
            elif rec.SourcingStartDate <= a:
                status = "Evaluating" if (a - rec.SourcingStartDate).days > 42 else "RFP issued"
            else:
                status = "Not started"
            cid, contract = None, None
            if status in ("Awarded", "In progress", "Complete"):
                cands = self.qualified(rec.CategoryID, rec.RegionID) or self.qualified(rec.CategoryID)
                w = np.array([SIZE_WEIGHT[self.size_of(c)] * (15.0 if c == self.kelvarra else 1.0) for c in cands])
                cid = str(rng.choice(cands, p=w / w.sum()))
                live = self.msa[(self.msa.ContractorID == cid) & (self.msa.CategoryID == rec.CategoryID)
                                & (self.msa.StartDate <= award_date) & (self.msa.ExpiryDate >= award_date)]
                if len(live) and rec.ValueCAD < 20e6:
                    contract = live["ContractID"].iloc[0]
                else:
                    pc_n += 1
                    contract = f"PC-{pc_n:04d}"
                    pc_rows.append({
                        "ContractID": contract, "ContractType": "Project contract", "ContractorID": cid,
                        "CategoryID": rec.CategoryID, "ServiceLine": "", "StartDate": award_date,
                        "ExpiryDate": rec.EndDate, "PricingType": str(rng.choice(
                            ["Lump sum", "Unit rate", "Cost-reimbursable"], p=[0.35, 0.45, 0.20])),
                        "EscalationIndicatorID": "", "EscalationCapPct": np.nan,
                        "FuelSurcharge": "Yes" if rec.CategoryID in ("MAJ", "HDD") else "No",
                        "FXClause": "No", "ShareOfWallet": np.nan, "Term": 1, "ProjectID": rec.ProjectID,
                        "ValueCAD": rec.ValueCAD,
                    })
            statuses.append(status)
            awarded.append(cid)
            contracts.append(contract)
        scopes["Status"] = statuses
        scopes["AwardedContractorID"] = awarded
        scopes["ContractID"] = contracts
        scopes.loc[scopes.Status.isin(["Not started", "RFP issued", "Evaluating"]), "AwardDate"] = pd.NaT
        self.t["DimProject"] = proj
        self.scopes = scopes
        self.msa = pd.concat([self.msa, pd.DataFrame(pc_rows)], ignore_index=True)

    def maturity(self, scope, when) -> float:
        """Engineering maturity of a scope at a date: 25% two years out, 100% three months before need-by."""
        months_out = months_diff(scope["NeedByDate"], when)
        base = 1.0 - (months_out - 3) / 21 * 0.75
        return float(min(1.0, max(0.15, base + scope["MaturityLag"])))

    @staticmethod
    def sourcing_progress(scope, when) -> float:
        """Share of the planned sourcing time already used at `when` (capped at 90% until award)."""
        start = scope["SourcingStartDate"]
        if pd.isna(start) or start > when:
            return 0.0
        return min(0.9, (when - start).days / 7 / SUBCAT_BY_ID[scope["CategoryID"]].sourcing_weeks)

    def slack_weeks(self, scope, when) -> tuple[float, float]:
        """(weeks still needed to award and mobilize, slack in weeks) for an unawarded scope at `when`."""
        sub = SUBCAT_BY_ID[scope["CategoryID"]]
        remaining = sub.sourcing_weeks * (1 - self.sourcing_progress(scope, when)) + sub.mobilization_weeks
        weeks_left = (scope["NeedByDate"] - when).days / 7
        return remaining, weeks_left - remaining

    # ------------------------------------------------------------ long-lead
    def long_lead(self) -> None:
        rng = np.random.default_rng([self.seed, 7])  # own stream: changes here don't reshuffle other tables
        templates = {
            "MAJ": [("Line pipe", 40, 52), ("Mainline valves", 30, 44)],
            "CORE": [("Station valves", 24, 36), ("Pump packages", 40, 58)],
            "HOT": [("Hot tap & stopple fittings", 16, 28)],
            "ELEC": [("Switchgear", 44, 60), ("Power transformer", 60, 86), ("Motor control centres", 30, 42)],
            "HDD": [("Product pipe", 34, 46)],
        }
        value_share = {"Line pipe": 0.30, "Mainline valves": 0.04, "Station valves": 0.06, "Pump packages": 0.12,
                       "Hot tap & stopple fittings": 0.18, "Switchgear": 0.14, "Power transformer": 0.16,
                       "Motor control centres": 0.06, "Product pipe": 0.15}
        rows = []
        n = 0
        # Include scopes needed in the last year too, so past snapshots see the orders they were waiting on.
        window_start = self.as_of - pd.DateOffset(months=config.SNAPSHOTS)
        recent = self.scopes[self.scopes.NeedByDate > window_start]
        for rec in recent.itertuples():
            past_need = rec.NeedByDate <= self.as_of
            for item, lo, hi in templates.get(rec.CategoryID, []):
                n += 1
                lead = int(rng.integers(lo, hi + 1))
                ros = rec.NeedByDate - pd.Timedelta(weeks=2)
                order_by = ros - pd.Timedelta(weeks=lead)
                if rec.Scenario == "ember" and item == "Switchgear":
                    order_by = self.as_of + pd.Timedelta(weeks=4)
                    lead = int((ros - order_by).days // 7)
                if rec.Scenario == "ember" and item == "Power transformer":
                    order_by = self.as_of - pd.Timedelta(weeks=2)
                    lead = int((ros - order_by).days // 7)
                if rec.Scenario == "aurora" and item == "Line pipe":
                    order_by = self.as_of + pd.Timedelta(weeks=5)
                    lead = int((ros - order_by).days // 7)
                scenario_open = rec.Scenario in ("ember", "aurora") and item in ("Switchgear", "Power transformer", "Line pipe")
                if scenario_open:
                    ordered = False
                elif past_need:
                    ordered = True
                elif order_by < self.as_of - pd.Timedelta(weeks=4):
                    ordered = rng.random() < 0.92
                elif order_by < self.as_of:
                    ordered = rng.random() < 0.6
                elif order_by <= self.as_of + pd.Timedelta(weeks=8):
                    ordered = rng.random() < 0.5
                else:
                    ordered = rng.random() < 0.15
                order_date = (min(order_by, self.as_of) - pd.Timedelta(days=int(rng.integers(0, 40)))) if ordered else pd.NaT
                rows.append({
                    "ItemID": f"LL-{n:04d}", "ProjectID": rec.ProjectID, "ScopeID": rec.ScopeID,
                    "CategoryID": rec.CategoryID, "RegionID": rec.RegionID, "Item": item,
                    "Supplier": str(rng.choice(names.OEMS[item])) if ordered else "Not yet ordered",
                    "LeadTimeWeeks": lead, "RequiredOnSiteDate": ros.normalize(), "OrderByDate": order_by.normalize(),
                    "OrderDate": order_date.normalize() if ordered else pd.NaT,
                    "Status": "Ordered" if ordered else "Not ordered",
                    "ValueCAD": round(rec.ValueCAD * value_share[item] * rng.uniform(0.8, 1.2), -3),
                })
        ll = pd.DataFrame(rows)
        ll["DaysToOrderBy"] = (ll["OrderByDate"] - self.as_of).dt.days
        # Same 8-week window the schedule score and the LONG_LEAD action use.
        ll["OrderFlag"] = np.select(
            [ll.Status == "Ordered", ll.DaysToOrderBy < 0, ll.DaysToOrderBy <= 56],
            ["Ordered", "Overdue", "Order within 8 weeks"], default="On track")
        self.t["FactLongLead"] = ll

    # ------------------------------------------------------------------ digs
    def digs(self) -> None:
        rng = self.rng
        rows = []
        n = 0
        months = mrange(config.HISTORY_START, self.fc_months[-1])
        base_cost = {"IDIG": 92_000, "CDIG": 430_000}
        region_cost = {"AB": 1.0, "SK": 0.97, "MB": 0.98, "ON": 1.06, "BC": 1.12, "GL": 1.14, "GC": 1.08}
        for cat, per_year in (("IDIG", IDIG_PER_YEAR), ("CDIG", CDIG_PER_YEAR)):
            for m in months:
                planned = per_year[m.year] * FIELD_SEASON[m.month - 1]
                for region, share in DIG_REGION_SHARE.items():
                    lam = planned * share
                    if region == "AB" and m.year == self.as_of_month.year + 1 and 5 <= m.month <= 9:
                        lam *= 1.25  # ILI results pull more AB digs into next summer
                    count = int(rng.poisson(lam))
                    for _ in range(count):
                        n += 1
                        is_hist = m <= self.last_actual
                        cid, contract = self.msa_holder(cat, region, m)
                        if is_hist:
                            status = "Deferred" if rng.random() < 0.03 else "Completed"
                            factor = self.cost_factor(cat, m)
                            cost = base_cost[cat] * factor * region_cost[region] * float(rng.lognormal(0, 0.18))
                        else:
                            status = "Planned"
                            factor = self.estimate_factor(cat, m)
                            cost = base_cost[cat] * factor * region_cost[region] * float(rng.uniform(0.9, 1.1))
                            if contract is None:
                                cid = None
                        rows.append({
                            "DigID": f"DG-{n:05d}", "CategoryID": cat, "RegionID": region, "Month": m,
                            "Status": status, "ContractorID": cid, "ContractID": contract,
                            "CostCAD": round(cost, -2), "Committed": "Yes" if contract else "No",
                        })
        digs = pd.DataFrame(rows)
        digs.loc[digs.Status == "Deferred", "CostCAD"] = 0.0
        self.t["FactDig"] = digs

    # ----------------------------------------------------------------- tanks
    def tanks(self) -> None:
        rng = self.rng
        terminals = pd.DataFrame(names.TERMINALS, columns=["TerminalID", "TerminalName", "RegionID", "Tanks",
                                                           "Latitude", "Longitude"])
        self.t["DimTerminal"] = terminals
        line_cost = {"Cleaning": (180e3, 420e3), "Maintenance": (120e3, 300e3),
                     "Mechanical Repair": (350e3, 1.8e6), "Coatings": (300e3, 1.3e6)}
        line_p = {"Cleaning": 1.0, "Maintenance": 0.5, "Mechanical Repair": 0.6, "Coatings": 0.55}
        rows = []
        o_n = 0
        weights = terminals["Tanks"] / terminals["Tanks"].sum()
        for year, count in OUTAGES_PER_YEAR.items():
            if year > self.fc_months[-1].year:
                continue
            for _ in range(count):
                month = int(rng.choice(np.arange(1, 13), p=TANK_SEASON / TANK_SEASON.sum()))
                start = pd.Timestamp(year, month, 1) + pd.Timedelta(days=int(rng.integers(0, 27)))
                if start < pd.Timestamp(config.HISTORY_START) or start > self.horizon_end:
                    continue
                if (year == self.as_of_month.year + 1) and month in (4, 5, 6, 7) and rng.random() < 0.35:
                    start = start - pd.Timedelta(days=10)  # spring cluster next year
                o_n += 1
                term = terminals.iloc[int(rng.choice(len(terminals), p=weights))]
                tank_no = int(rng.integers(1, term.Tanks + 1))
                weeks = int(rng.integers(8, 21))
                end = start + pd.Timedelta(weeks=weeks)
                for line in config.TANK_SERVICE_LINES:
                    if rng.random() > line_p[line]:
                        continue
                    is_hist = end < self.as_of
                    in_flight = start <= self.as_of <= end
                    lo, hi = line_cost[line]
                    raw = float(np.exp(rng.uniform(np.log(lo), np.log(hi))))
                    cid, contract = self.msa_holder("TANK", term.RegionID, start, line)
                    if is_hist or in_flight:
                        cost = raw * self.cost_factor("TANK", start)
                        status = "Completed" if is_hist else "In progress"
                    else:
                        cost = raw * self.estimate_factor("TANK", start)
                        status = "Scheduled" if contract else "Unassigned"
                        if contract is None:
                            cid = None
                    rows.append({
                        "OutageID": f"TO-{o_n:04d}", "ScopeLineID": f"TO-{o_n:04d}-{line[:3].upper()}",
                        "TerminalID": term.TerminalID, "RegionID": term.RegionID,
                        "TankID": f"{term.TerminalID}-T{tank_no:02d}", "ServiceLine": line,
                        "WindowStart": start.normalize(), "WindowEnd": end.normalize(), "Weeks": weeks,
                        "CostCAD": round(cost, -3), "ContractorID": cid, "ContractID": contract, "Status": status,
                    })
        self.t["FactTankOutage"] = pd.DataFrame(rows)

    # ------------------------------------------------------------- run-rate
    def runrate(self) -> None:
        rng = self.rng
        rows = []
        months = mrange(config.HISTORY_START, self.fc_months[-1])
        n = 0
        for cat, annual in RUNRATE_2024.items():
            season = FIELD_SEASON if cat in ("GEO", "HYD") else np.full(12, 1 / 12)
            for m in months:
                years = months_diff(m, pd.Timestamp("2024-01-01")) / 12
                value = annual * (1.05 ** years) * season[m.month - 1]
                for region, share in DIG_REGION_SHARE.items():
                    v = value * share * float(rng.uniform(0.85, 1.15))
                    is_hist = m <= self.last_actual
                    v *= self.cost_factor(cat, m) if is_hist else self.estimate_factor(cat, m)
                    cid, contract = self.msa_holder(cat, region, m)
                    n += 1
                    rows.append({"RunID": f"RR-{n:05d}", "CategoryID": cat, "RegionID": region, "Month": m,
                                 "ValueCAD": round(v, -2), "ContractorID": cid if (is_hist or contract) else None,
                                 "ContractID": contract, "IsHistory": is_hist})
        self.runrate_rows = pd.DataFrame(rows)

    # ---------------------------------------------------------- spend/demand
    def _split(self, cat: str, amount: float) -> dict[str, float]:
        mix = SUBCAT_BY_ID[cat].mix
        noise = self.rng.uniform(0.9, 1.1, size=4)
        parts = np.array(list(mix.values())) * noise
        parts = parts / parts.sum() * amount
        return dict(zip(["LabourCAD", "EquipmentCAD", "FuelCAD", "MaterialsCAD"], parts))

    def spend_and_demand(self) -> None:
        spend, demand, load = [], [], []
        first = pd.Timestamp(config.HISTORY_START)
        # Capital scopes.
        for rec in self.scopes.itertuples():
            months = mrange(rec.NeedByDate, rec.EndDate)
            per_month = rec.ValueCAD / len(months)
            crew_cost = CREW_MONTH_COST[rec.CategoryID]
            for m in months:
                crews = per_month / (crew_cost * (self.cost_factor(rec.CategoryID, m) if m <= self.last_actual
                                                  else self.estimate_factor(rec.CategoryID, m)))
                if m in self.cap_months:
                    load.append({"Month": m, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                                 "ServiceLine": "", "CrewDemand": crews})
                if m <= self.last_actual:
                    if pd.notna(rec.AwardedContractorID) and m >= first:
                        spend.append({"Month": m, "ContractorID": rec.AwardedContractorID, "CategoryID": rec.CategoryID,
                                      "RegionID": rec.RegionID, "ProjectID": rec.ProjectID, "ContractID": rec.ContractID,
                                      "ServiceLine": "", "Source": "Project scope", "SpendCAD": per_month})
                elif m in self.fc_months:
                    committed = rec.Status in ("Awarded", "In progress")
                    demand.append({"Month": m, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                                   "ProjectID": rec.ProjectID, "RecordID": rec.ScopeID, "ServiceLine": "",
                                   "Source": "Project scope", "ForecastCAD": per_month,
                                   "CommittedCAD": per_month if committed else 0.0,
                                   "ContractorID": rec.AwardedContractorID if committed else None, "CrewDemand": crews})
        # Digs.
        for rec in self.t["FactDig"].itertuples():
            if rec.Status == "Deferred":
                continue
            crews = 1.0 / DIGS_PER_CREW_MONTH[rec.CategoryID]
            if rec.Month in self.cap_months:
                load.append({"Month": rec.Month, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                             "ServiceLine": "", "CrewDemand": crews})
            if rec.Status == "Completed":
                spend.append({"Month": rec.Month, "ContractorID": rec.ContractorID, "CategoryID": rec.CategoryID,
                              "RegionID": rec.RegionID, "ProjectID": None, "ContractID": rec.ContractID,
                              "ServiceLine": "", "Source": "Dig", "SpendCAD": rec.CostCAD})
            elif rec.Month in self.fc_months:
                committed = rec.Committed == "Yes"
                demand.append({"Month": rec.Month, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                               "ProjectID": None, "RecordID": rec.DigID, "ServiceLine": "", "Source": "Dig",
                               "ForecastCAD": rec.CostCAD, "CommittedCAD": rec.CostCAD if committed else 0.0,
                               "ContractorID": rec.ContractorID if committed else None, "CrewDemand": crews})
        # Tank outages (cost and crews spread over the window).
        for rec in self.t["FactTankOutage"].itertuples():
            months = mrange(rec.WindowStart, rec.WindowEnd)
            per_month = rec.CostCAD / len(months)
            for m in months:
                crews = TANK_CREWS[rec.ServiceLine] * (0.7 if len(months) > 3 else 1.0)
                if m in self.cap_months:
                    load.append({"Month": m, "CategoryID": "TANK", "RegionID": rec.RegionID,
                                 "ServiceLine": rec.ServiceLine, "CrewDemand": crews})
                if m <= self.last_actual and rec.Status in ("Completed", "In progress"):
                    spend.append({"Month": m, "ContractorID": rec.ContractorID, "CategoryID": "TANK",
                                  "RegionID": rec.RegionID, "ProjectID": None, "ContractID": rec.ContractID,
                                  "ServiceLine": rec.ServiceLine, "Source": "Tank outage", "SpendCAD": per_month})
                elif m in self.fc_months:
                    committed = pd.notna(rec.ContractID) and rec.Status != "Unassigned"
                    demand.append({"Month": m, "CategoryID": "TANK", "RegionID": rec.RegionID, "ProjectID": None,
                                   "RecordID": rec.ScopeLineID, "ServiceLine": rec.ServiceLine, "Source": "Tank outage",
                                   "ForecastCAD": per_month, "CommittedCAD": per_month if committed else 0.0,
                                   "ContractorID": rec.ContractorID if committed else None, "CrewDemand": crews})
        # Run-rate programmes.
        for rec in self.runrate_rows.itertuples():
            crews = rec.ValueCAD / (CREW_MONTH_COST[rec.CategoryID] * (self.cost_factor(rec.CategoryID, rec.Month)
                                    if rec.IsHistory else self.estimate_factor(rec.CategoryID, rec.Month)))
            if rec.Month in self.cap_months:
                load.append({"Month": rec.Month, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                             "ServiceLine": "", "CrewDemand": crews})
            if rec.IsHistory:
                spend.append({"Month": rec.Month, "ContractorID": rec.ContractorID, "CategoryID": rec.CategoryID,
                              "RegionID": rec.RegionID, "ProjectID": None, "ContractID": rec.ContractID,
                              "ServiceLine": "", "Source": "Programme", "SpendCAD": rec.ValueCAD})
            elif rec.Month in self.fc_months:
                committed = pd.notna(rec.ContractID)
                demand.append({"Month": rec.Month, "CategoryID": rec.CategoryID, "RegionID": rec.RegionID,
                               "ProjectID": None, "RecordID": rec.RunID, "ServiceLine": "", "Source": "Programme",
                               "ForecastCAD": rec.ValueCAD, "CommittedCAD": rec.ValueCAD if committed else 0.0,
                               "ContractorID": rec.ContractorID if committed else None, "CrewDemand": crews})

        sp = pd.DataFrame(spend)
        sp["ProjectID"] = sp["ProjectID"].fillna("")
        sp["ContractID"] = sp["ContractID"].fillna("Spot award")
        keys = ["Month", "ContractorID", "CategoryID", "RegionID", "ProjectID", "ContractID", "ServiceLine", "Source"]
        sp = sp.groupby(keys, as_index=False)["SpendCAD"].sum()
        parts = [self._split(c, v) for c, v in zip(sp["CategoryID"], sp["SpendCAD"])]
        sp = pd.concat([sp, pd.DataFrame(parts)], axis=1)
        for col in ["SpendCAD", "LabourCAD", "EquipmentCAD", "FuelCAD", "MaterialsCAD"]:
            sp[col] = sp[col].round(2)
        self.t["FactSpend"] = sp

        dm = pd.DataFrame(demand)
        dm["UncommittedCAD"] = dm["ForecastCAD"] - dm["CommittedCAD"]
        dm["ProjectID"] = dm["ProjectID"].fillna("")
        for col in ["ForecastCAD", "CommittedCAD", "UncommittedCAD", "CrewDemand"]:
            dm[col] = dm[col].round(3)
        self.t["FactDemand"] = dm
        self.crew_load = (pd.DataFrame(load).groupby(["Month", "CategoryID", "RegionID", "ServiceLine"], as_index=False)
                          ["CrewDemand"].sum())

    # ------------------------------------------------------------- capacity
    def external_utilization(self, region: str, month, cat: str, line: str) -> float:
        """Share of contractor crews booked by other clients (contractor-reported, made up)."""
        m = pd.Timestamp(month)
        t = months_diff(m, self.as_of_month)       # months from now
        base = 0.42
        trend = {"AB": 0.13, "BC": 0.10}.get(region, 0.03)
        ramp = min(1.0, max(0.0, (t + 12) / 18))   # competing work ramps up over the next 6 months
        u = base + trend * ramp
        if m.month in (5, 6, 7, 8, 9) and cat in ("IDIG", "CDIG", "PMS", "GEO", "HYD", "TANK", "MAJ"):
            u += 0.07
        if cat == "TANK" and line == "Coatings" and m.year == self.as_of_month.year + 1 and 3 <= m.month <= 9:
            u += 0.18  # refinery turnaround season competes for coating crews
        if cat == "ELEC":
            u += 0.08 * ramp  # utility and data-centre electrical work
        return float(min(0.88, max(0.2, u)))

    def capacity(self) -> None:
        cap = self.base_capacity
        rows = []
        for rec in cap.itertuples():
            for m in self.cap_months:
                ext = self.external_utilization(rec.RegionID, m, rec.CategoryID, rec.ServiceLine)
                rows.append({"Month": m, "ContractorID": rec.ContractorID, "CategoryID": rec.CategoryID,
                             "ServiceLine": rec.ServiceLine, "RegionID": rec.RegionID,
                             "CrewCapacity": rec.BaseCrews, "ExternalUtilization": ext})
        fc = pd.DataFrame(rows)
        fc["Available"] = fc["CrewCapacity"] * (1 - fc["ExternalUtilization"])
        fc["Segment"] = segment_values(fc)
        load = self.crew_load.assign(Segment=segment_values(self.crew_load))
        scale: dict[tuple[str, str], float] = {}
        # Capital: one national pool per sub-category, average forecast load = TARGET_LOAD.
        window = fc["Month"].isin(self.fc_months)
        avail = fc[window].groupby("CategoryID")["Available"].sum()
        need = load[load["Month"].isin(self.fc_months)].groupby("CategoryID")["CrewDemand"].sum()
        for c in config.CAPITAL_IDS:
            if avail.get(c, 0) and need.get(c, 0):
                scale[(c, "")] = need[c] / TARGET_LOAD[c] / avail[c]
        # Programmes: each pool's busiest three months last year = PROGRAM_PEAK_TARGET, and next
        # year's busiest three months no more than PROGRAM_PEAK_CAP.
        next_year = pd.date_range(self.as_of_month, periods=12, freq="MS")

        def peak_ratio(c, seg, months):
            part = fc[(fc.CategoryID == c) & (fc.Segment == seg) & fc.Month.isin(months)]
            avail_m = part.groupby("Month")["Available"].sum()
            need_m = (load[(load.CategoryID == c) & (load.Segment == seg)].groupby("Month")["CrewDemand"].sum()
                      .reindex(avail_m.index, fill_value=0.0))
            return float((need_m.rolling(3).sum() / avail_m.rolling(3).sum()).max())

        last_year = pd.date_range(add_months(self.as_of_month, -12), periods=12, freq="MS")
        for c, seg in fc.loc[fc.CategoryID.isin(config.PROGRAM_IDS), ["CategoryID", "Segment"]].drop_duplicates().itertuples(index=False):
            past, upcoming = peak_ratio(c, seg, last_year), peak_ratio(c, seg, next_year)
            candidates = [v for v in (past / PROGRAM_PEAK_TARGET[c], upcoming / PROGRAM_PEAK_CAP[c]) if np.isfinite(v)]
            if candidates and max(candidates) > 0:
                scale[(c, seg)] = max(candidates)
        keys = list(zip(fc["CategoryID"], fc["Segment"]))
        fc["CrewCapacity"] = fc["CrewCapacity"] * pd.Series([scale.get(k, 1.0) for k in keys], index=fc.index)
        fc = fc.drop(columns=["Segment"])
        fc["CrewsBookedElsewhere"] = fc["CrewCapacity"] * fc["ExternalUtilization"]
        fc["CrewsAvailable"] = fc["CrewCapacity"] - fc["CrewsBookedElsewhere"]
        for col in ["CrewCapacity", "CrewsBookedElsewhere", "CrewsAvailable"]:
            fc[col] = fc[col].round(3)
        fc["ExternalUtilization"] = fc["ExternalUtilization"].round(3)
        self.t["FactCapacity"] = fc.drop(columns=["Available"])
        bridge = (fc[fc.Month == self.as_of_month]
                  .groupby(["ContractorID", "CategoryID", "ServiceLine", "RegionID"], as_index=False)["CrewCapacity"].sum())
        self.t["BridgeContractorCategory"] = bridge

    # -------------------------------------------------------------- sourcing
    def sourcing(self) -> None:
        rng = self.rng
        rows = []
        n_by_year: dict[int, int] = defaultdict(int)
        decline = {"ELEC": 0.42, "TANK": 0.30, "HOT": 0.25, "MAJ": 0.20, "CDIG": 0.15, "IDIG": 0.12}

        def response_rate(cat, when):
            progress = min(1.0, max(0.0, months_diff(when, pd.Timestamp("2024-01-01")) / 35))
            return 0.86 - decline.get(cat, 0.06) * progress

        def bid_premium(cat, when):
            m = month_start(when)
            prev = add_months(m, -12)
            change = (self.cost_factor(cat, m) / self.cost_factor(cat, max(prev, pd.Timestamp("2023-01-01"))) - 1) * 100
            extra = {"ELEC": 4.0, "HOT": 2.5, "TANK": 2.0, "MAJ": 2.0}.get(cat, 0.5)
            progress = min(1.0, max(0.0, months_diff(m, pd.Timestamp("2024-01-01")) / 35))
            return 1.1 * change + extra * progress + float(rng.normal(0, 2.0))

        def add_event(cat, line, region, issue, status, awarded, estimate, project, scope, invited=None, responded=None):
            n_by_year[issue.year] += 1
            eid = f"SE-{issue.year}-{n_by_year[issue.year]:03d}"
            if invited is None:
                pool = len(self.qualified(cat, line=line))
                invited = int(min(pool, rng.integers(4, 8))) if cat != "HOT" else pool
            if responded is None:
                responded = int(max(1, min(invited, rng.binomial(invited, response_rate(cat, issue)))))
            premium = bid_premium(cat, issue)
            low = estimate * (1 + premium / 100) if status != "Open" else np.nan
            rows.append({"EventID": eid, "CategoryID": cat, "ServiceLine": line, "RegionID": region,
                         "ProjectID": project or "", "ScopeID": scope or "", "IssueDate": issue.normalize(),
                         "CloseDate": (issue + pd.Timedelta(weeks=5)).normalize(), "Invited": invited,
                         "Responded": responded, "Status": status, "AwardedContractorID": awarded,
                         "EstimateCAD": round(estimate, -3),
                         "LowBidCAD": round(low, -3) if pd.notna(low) else np.nan,
                         "LowBidVsEstimatePct": round(premium, 1) if status != "Open" else np.nan})
            return eid

        event_of_scope = {}
        for rec in self.scopes.sort_values("SourcingStartDate").itertuples():
            if rec.SourcingStartDate < pd.Timestamp("2024-01-01") or rec.SourcingStartDate > self.as_of:
                continue
            if rec.Status in ("Awarded", "In progress", "Complete"):
                status = "Awarded"
            elif (self.as_of - rec.SourcingStartDate).days > 35:
                status = "Evaluating"
            else:
                status = "Open"
            kwargs = {}
            if rec.Scenario == "ember" and rec.CategoryID == "ELEC":
                kwargs = {"invited": 6, "responded": 2}
                status = "Evaluating"
            event_of_scope[rec.ScopeID] = add_event(rec.CategoryID, "", rec.RegionID, rec.SourcingStartDate, status,
                                                    rec.AwardedContractorID, rec.ValueCAD, rec.ProjectID, rec.ScopeID,
                                                    **kwargs)
        self.scopes["SourcingEventID"] = self.scopes["ScopeID"].map(event_of_scope).fillna("")
        msa = self.msa[(self.msa.ContractType == "Master services agreement")]
        for rec in msa.itertuples():
            issue = rec.StartDate - pd.Timedelta(weeks=SUBCAT_BY_ID[rec.CategoryID].sourcing_weeks)
            if issue < pd.Timestamp("2024-01-01") or issue > self.as_of:
                continue
            est = 2.5e6 * SIZE_WEIGHT[self.size_of(rec.ContractorID)]
            add_event(rec.CategoryID, rec.ServiceLine, "", issue, "Awarded", rec.ContractorID, est, None, None)
        # Renewal events already open for the scenario contracts.
        for key in ("coatings_msa", "hot_msa"):
            c = self.msa[self.msa.ContractID == self.scenario[key]].iloc[0]
            add_event(c.CategoryID, c.ServiceLine, "", self.as_of - pd.Timedelta(weeks=2), "Open", None, 6e6, None, None,
                      invited=3 if c.CategoryID == "HOT" else 5, responded=1 if c.CategoryID == "HOT" else 2)
        self.t["FactSourcing"] = pd.DataFrame(rows)

    # ----------------------------------------------------------- performance
    def performance(self) -> None:
        rng = self.rng
        sp = self.t["FactSpend"].copy()
        sp["Quarter"] = sp["Month"].dt.to_period("Q")
        last_full_q = (self.as_of_month.to_period("Q") - 1)
        quarters = pd.period_range("2024Q1", last_full_q, freq="Q")
        by_q = sp.groupby(["ContractorID", "CategoryID", "Quarter"], as_index=False)["SpendCAD"].sum()
        base = {}
        for cid in self.t["DimContractor"].ContractorID:
            base[cid] = {"ontime": rng.uniform(88, 96.5), "ncr": rng.uniform(0.2, 1.0), "trif": rng.uniform(0.25, 0.9),
                         "co": rng.uniform(3, 9), "inv": rng.uniform(95, 99.3)}
        decliners = {self.kelvarra: ("HOT", 4), self.top_coater: ("TANK", 4)}
        integrity = self.t["DimContractor"]
        improver = integrity.loc[integrity.Archetype == "integrity", "ContractorID"].iloc[-1]
        rows = []
        for rec in by_q.itertuples():
            if rec.Quarter not in quarters:
                continue
            b = base[rec.ContractorID]
            q_index = list(quarters).index(rec.Quarter)
            q_from_end = len(quarters) - 1 - q_index
            ontime, ncr, trif = b["ontime"], b["ncr"], b["trif"]
            if rec.ContractorID in decliners and decliners[rec.ContractorID][0] == rec.CategoryID:
                if q_from_end < 4:
                    step = 4 - q_from_end
                    ontime = 95.0 - 4.3 * step
                    ncr = 0.4 + 0.38 * step
                else:
                    ontime, ncr = 95.0 + rng.normal(0, 0.8), 0.4
            if rec.ContractorID == improver and q_from_end < 4:
                ontime = min(98.5, b["ontime"] + 1.5 * (4 - q_from_end))
            ontime = float(np.clip(ontime + rng.normal(0, 1.2), 60, 100))
            rows.append({
                "Quarter": str(rec.Quarter), "QuarterStart": rec.Quarter.start_time.normalize(),
                "ContractorID": rec.ContractorID, "CategoryID": rec.CategoryID, "SpendCAD": round(rec.SpendCAD, 2),
                "OnTimePct": round(ontime, 1),
                "NCRsPer1M": round(float(max(0.0, ncr + rng.normal(0, 0.12))), 2),
                "TRIF": round(float(max(0.0, trif + rng.normal(0, 0.12))), 2),
                "ChangeOrderPct": round(float(max(0.0, b["co"] + rng.normal(0, 1.2))), 1),
                "InvoiceAccuracyPct": round(float(min(100.0, b["inv"] + rng.normal(0, 0.6))), 1),
            })
        perf = pd.DataFrame(rows)
        perf["PerformanceScore"] = (
            0.45 * np.clip((perf.OnTimePct - 75) / 25, 0, 1) * 100
            + 0.25 * np.clip(1 - perf.NCRsPer1M / 3, 0, 1) * 100
            + 0.20 * np.clip(1 - (perf.TRIF - 0.2) / 1.3, 0, 1) * 100
            + 0.10 * np.clip(1 - perf.ChangeOrderPct / 20, 0, 1) * 100
        ).round(1)
        self.t["FactPerformance"] = perf

    # ----------------------------------------------------------------- final
    def finalize(self) -> None:
        msa = self.msa.copy()
        is_msa = msa.ContractType == "Master services agreement"
        msa["Status"] = np.select(
            [msa.ExpiryDate < self.as_of, msa.StartDate > self.as_of,
             is_msa & (msa.ExpiryDate <= self.as_of + pd.DateOffset(months=6))],
            ["Expired", "Future", "Expiring within 6 months"], default="Active")
        msa.loc[~is_msa & (msa.ExpiryDate < self.as_of), "Status"] = "Closed"
        sp = self.t["FactSpend"]
        last12 = sp[sp.Month > add_months(self.last_actual, -12)]
        value = last12.groupby("ContractID")["SpendCAD"].sum()
        msa["Last12mSpendCAD"] = msa["ContractID"].map(value).fillna(0.0).round(0)
        msa["MonthsToExpiry"] = ((msa.ExpiryDate - self.as_of).dt.days / 30.44).round(1)
        msa["ProjectID"] = msa.get("ProjectID", pd.Series(dtype=str)).fillna("")
        self.t["FactContract"] = msa.drop(columns=["ValueCAD"], errors="ignore")
        scopes = self.scopes.copy()
        scopes["EngineeringMaturityPct"] = [round(self.maturity(s, self.as_of) * 100, 1) for _, s in scopes.iterrows()]
        awarded = scopes.Status.isin(["Awarded", "In progress", "Complete"]).tolist()
        calc = [self.slack_weeks(s, self.as_of) for _, s in scopes.iterrows()]
        scopes["SourcingProgressPct"] = [100.0 if a else round(self.sourcing_progress(s, self.as_of) * 100, 0)
                                         for a, (_, s) in zip(awarded, scopes.iterrows())]
        scopes["WeeksToNeedBy"] = ((scopes.NeedByDate - self.as_of).dt.days / 7).round(1)
        scopes["WeeksNeededToMobilize"] = [0.0 if a else round(r, 1) for a, (r, _) in zip(awarded, calc)]
        scopes["SlackWeeks"] = [np.nan if a else round(s, 1) for a, (_, s) in zip(awarded, calc)]
        self.t["ProjectScope"] = scopes.drop(columns=["MaturityLag"])

    def run(self) -> dict[str, pd.DataFrame]:
        self.contractors()
        self.msas()
        self.projects()
        self.long_lead()
        self.digs()
        self.tanks()
        self.runrate()
        self.spend_and_demand()
        self.capacity()
        self.sourcing()
        self.performance()
        self.finalize()
        return self.t
