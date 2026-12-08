"""Consistency checks on the built model tables. Used by the build and the tests."""
from __future__ import annotations

import pandas as pd

from . import config

# (fact table, column, dimension table, key column)
FOREIGN_KEYS = [
    ("FactSpend", "CategoryID", "DimCategory", "CategoryID"),
    ("FactSpend", "ContractorID", "DimContractor", "ContractorID"),
    ("FactSpend", "RegionID", "DimRegion", "RegionID"),
    ("FactSpend", "ProjectID", "DimProject", "ProjectID"),
    ("FactSpend", "Month", "DimMonth", "Month"),
    ("FactDemand", "CategoryID", "DimCategory", "CategoryID"),
    ("FactDemand", "RegionID", "DimRegion", "RegionID"),
    ("FactDemand", "ProjectID", "DimProject", "ProjectID"),
    ("FactDemand", "ContractorID", "DimContractor", "ContractorID"),
    ("FactDemand", "Month", "DimMonth", "Month"),
    ("FactCapacity", "ContractorID", "DimContractor", "ContractorID"),
    ("FactCapacity", "CategoryID", "DimCategory", "CategoryID"),
    ("FactCapacity", "RegionID", "DimRegion", "RegionID"),
    ("FactCapacity", "Month", "DimMonth", "Month"),
    ("FactContract", "ContractorID", "DimContractor", "ContractorID"),
    ("FactContract", "CategoryID", "DimCategory", "CategoryID"),
    ("FactContract", "ProjectID", "DimProject", "ProjectID"),
    ("FactContract", "EscalationIndicatorID", "DimIndicator", "IndicatorID"),
    ("FactSourcing", "CategoryID", "DimCategory", "CategoryID"),
    ("FactSourcing", "AwardedContractorID", "DimContractor", "ContractorID"),
    ("FactSourcing", "ProjectID", "DimProject", "ProjectID"),
    ("FactSourcing", "ScopeID", "FactScope", "ScopeID"),
    ("FactPerformance", "ContractorID", "DimContractor", "ContractorID"),
    ("FactPerformance", "CategoryID", "DimCategory", "CategoryID"),
    ("FactScope", "ProjectID", "DimProject", "ProjectID"),
    ("FactScope", "CategoryID", "DimCategory", "CategoryID"),
    ("FactScope", "AwardedContractorID", "DimContractor", "ContractorID"),
    ("FactLongLead", "ScopeID", "FactScope", "ScopeID"),
    ("FactLongLead", "ProjectID", "DimProject", "ProjectID"),
    ("FactDig", "ContractorID", "DimContractor", "ContractorID"),
    ("FactDig", "RegionID", "DimRegion", "RegionID"),
    ("FactDig", "Month", "DimMonth", "Month"),
    ("FactTankOutage", "TerminalID", "DimTerminal", "TerminalID"),
    ("FactTankOutage", "ContractorID", "DimContractor", "ContractorID"),
    ("FactIndicator", "IndicatorID", "DimIndicator", "IndicatorID"),
    ("FactIndicator", "Month", "DimMonth", "Month"),
    ("FactRiskScore", "CategoryID", "DimCategory", "CategoryID"),
    ("FactRiskScore", "SnapshotMonth", "DimMonth", "Month"),
    ("FactRiskDimension", "CategoryID", "DimCategory", "CategoryID"),
    ("FactRiskDimension", "Dimension", "DimDimension", "Dimension"),
    ("FactMarketDriver", "IndicatorID", "DimIndicator", "IndicatorID"),
    ("FactMarketDriver", "CategoryID", "DimCategory", "CategoryID"),
    ("FactCategorySummary", "CategoryID", "DimCategory", "CategoryID"),
    ("FactCategorySummary", "TopContractorID", "DimContractor", "ContractorID"),
    ("FactAction", "CategoryID", "DimCategory", "CategoryID"),
    ("FactAction", "Dimension", "DimDimension", "Dimension"),
    ("FactAction", "Rule", "DimRule", "Rule"),
    ("DimRule", "Dimension", "DimDimension", "Dimension"),
    ("FactExplanation", "CategoryID", "DimCategory", "CategoryID"),
    # Further keys the Power BI model joins on (tools/model.py).
    ("FactSpend", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactDemand", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactCapacity", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactContract", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactSourcing", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactSourcing", "RegionID", "DimRegion", "RegionID"),
    ("FactSourcing", "IssueMonth", "DimMonth", "Month"),
    ("FactTankOutage", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactTankOutage", "RegionID", "DimRegion", "RegionID"),
    ("FactTankOutage", "Month", "DimMonth", "Month"),
    ("FactScope", "RegionID", "DimRegion", "RegionID"),
    ("FactLongLead", "CategoryID", "DimCategory", "CategoryID"),
    ("FactLongLead", "RegionID", "DimRegion", "RegionID"),
    ("FactDig", "CategoryID", "DimCategory", "CategoryID"),
    ("FactPerformance", "QuarterStart", "DimMonth", "Month"),
    ("FactRiskDimension", "SnapshotMonth", "DimMonth", "Month"),
    ("BridgeContractorCategory", "ContractorID", "DimContractor", "ContractorID"),
    ("BridgeContractorCategory", "CategoryID", "DimCategory", "CategoryID"),
    ("BridgeContractorCategory", "RegionID", "DimRegion", "RegionID"),
    ("BridgeContractorCategory", "ServiceLine", "DimServiceLine", "ServiceLine"),
]

UNIQUE_KEYS = {
    "DimCategory": ["CategoryID"], "DimRegion": ["RegionID"], "DimMonth": ["Month"], "DimIndicator": ["IndicatorID"],
    "DimContractor": ["ContractorID"], "DimProject": ["ProjectID"], "DimTerminal": ["TerminalID"],
    "DimDimension": ["Dimension"], "DimBand": ["Band"], "DimServiceLine": ["ServiceLine"], "DimRule": ["Rule"],
    "FactScope": ["ScopeID"], "FactContract": ["ContractID"],
    "FactLongLead": ["ItemID"], "FactSourcing": ["EventID"], "FactAction": ["ActionID"],
    "FactRiskScore": ["SnapshotMonth", "CategoryID"],
}

EVIDENCE_TABLES = {"Contract": ("FactContract", "ContractID"), "Scope": ("FactScope", "ScopeID"),
                   "Long-lead item": ("FactLongLead", "ItemID"), "Sourcing event": ("FactSourcing", "EventID"),
                   "Index": ("DimIndicator", "IndicatorID"), "Contractor": ("DimContractor", "ContractorID")}


def _blank(s: pd.Series) -> pd.Series:
    return s.isna() | (s.astype(str).str.strip() == "")


def check(tables: dict[str, pd.DataFrame], as_of: pd.Timestamp) -> list[str]:
    """Return a list of problems (empty when the model is consistent)."""
    problems = []
    for fact, col, dim, key in FOREIGN_KEYS:
        if fact not in tables or dim not in tables:
            problems.append(f"missing table {fact if fact not in tables else dim}")
            continue
        values = tables[fact][col]
        values = values[~_blank(values)]
        unknown = set(values) - set(tables[dim][key])
        if unknown:
            problems.append(f"{fact}.{col}: {len(unknown)} values not in {dim}.{key} (e.g. {sorted(map(str, unknown))[:3]})")
    for table, keys in UNIQUE_KEYS.items():
        if table in tables and tables[table].duplicated(keys).any():
            problems.append(f"{table}: duplicate keys on {keys}")

    as_of = pd.Timestamp(as_of)
    month = pd.Timestamp(as_of.year, as_of.month, 1)
    sp = tables["FactSpend"]
    if (sp.Month >= month).any():
        problems.append("FactSpend has actuals in or after the as-of month")
    if (tables["FactDemand"].Month < month).any():
        problems.append("FactDemand has forecast before the as-of month")

    risk = tables["FactRiskScore"]
    cols = {"Engineering": "Engineering", "Supply Chain": "SupplyChain", "Market": "Market",
            "Quality": "Quality", "Schedule": "Schedule"}
    for c in list(cols.values()) + ["TotalScore"]:
        if ((risk[c] < 0) | (risk[c] > 100)).any():
            problems.append(f"FactRiskScore.{c} outside 0-100")
    weighted = sum(risk[c] * config.WEIGHTS[d] for d, c in cols.items())
    if ((weighted - risk.TotalScore).abs() > 0.3).any():
        problems.append("FactRiskScore.TotalScore is not the weighted sum of the dimensions")
    if risk.groupby("CategoryID").IsCurrent.sum().ne(1).any():
        problems.append("FactRiskScore: each category needs exactly one current snapshot")

    drivers = tables["FactMarketDriver"].groupby("CategoryID").ContributionPct.sum()
    current = risk[risk.IsCurrent].set_index("CategoryID").PressurePct
    gap = (drivers - current.reindex(drivers.index)).abs()
    if (gap > 0.05).any():
        problems.append("FactMarketDriver contributions do not add up to PressurePct")

    acts = tables["FactAction"]
    for etype, (table, key) in EVIDENCE_TABLES.items():
        ids = acts.loc[acts.EvidenceType == etype, "EvidenceID"].astype(str).str.split("|").str[0]
        unknown = set(ids) - set(tables[table][key].astype(str))
        if unknown:
            problems.append(f"FactAction evidence {etype}: {sorted(unknown)[:3]} not in {table}")
    if not set(acts.Status) <= {"Open", "In progress", "Done"}:
        problems.append("FactAction has an unknown status")
    return problems
