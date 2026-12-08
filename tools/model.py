"""Power BI semantic model (TMDL) for the cockpit: tables read the CSVs in data/model through a DataFolder
parameter; relationships form a star schema; measures live in the _Measures table.

TMDL rules followed here (checked against Microsoft's TMDL parser):
  * TABs for structure; a multi-line DAX/M body sits two TABs deeper than its "=" line;
  * names that are not plain identifiers are 'quoted'; property values are raw text to the end of the line;
  * every .tmdl file ends with one empty line, CRLF line ends, UTF-8 without BOM.
"""
from __future__ import annotations

import json
import re
import textwrap
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from tools.pbir import PBISM_SCHEMA, PLATFORM_SCHEMA, write_json

TAB = "\t"
EOL = "\r\n"
MEASURES = "_Measures"
_NS = uuid.uuid5(uuid.NAMESPACE_URL, "urn:construction-cockpit:model")


def lineage(*parts: str) -> str:
    """Deterministic GUID per object path, so regenerating gives stable diffs."""
    return str(uuid.uuid5(_NS, "/".join(parts)))


_SIMPLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def tn(name: str) -> str:
    return name if _SIMPLE.match(name) else "'" + name.replace("'", "''") + "'"


def tref(table: str, column: str) -> str:
    return f"{tn(table)}.{tn(column)}"


def tv(value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError(f"single-line property with a newline: {value!r}")
    if value == "" or value != value.strip() or value.startswith('"'):
        return '"' + value.replace('"', '""') + '"'
    return value


def expr_lines(head: str, text: str, indent: int) -> list[str]:
    body = textwrap.dedent(text.replace("\r\n", "\n")).strip("\n")
    lines = [ln.rstrip() for ln in body.split("\n")]
    if len(lines) == 1:
        return [TAB * indent + head + " " + lines[0].strip()]
    return [TAB * indent + head] + [(TAB * (indent + 2) + ln) if ln.strip() else "" for ln in lines]


def write_text(path: Path, lines: list[str] | str) -> None:
    text = lines if isinstance(lines, str) else EOL.join(lines)
    text = text.replace("\r\n", "\n").replace("\n", EOL)
    if not text.endswith(EOL):
        text += EOL
    if path.suffix == ".tmdl":
        text += EOL
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


# ============================================================================= tables and columns
M_TYPE = {"string": "type text", "int64": "Int64.Type", "double": "type number", "dateTime": "type date",
          "boolean": "type logical"}

MONEY = r"CAD$"
MONTH_COLUMNS = {"Month", "SnapshotMonth", "IssueMonth", "ExpiryMonth", "OrderByMonth", "DueMonth", "QuarterStart",
                 "TightestSegmentMonth", "LatestMonth", "AsOfMonth"}
# Numbers that add up. Other numbers are averages (scores, percentages) or labels (IDs, orders).
SUM_COLUMNS = {"CrewCapacity", "CrewsBookedElsewhere", "CrewsAvailable", "CrewDemand", "Invited", "Responded",
               "Tanks", "QualifiedContractors", "ActiveContractors", "ScopesAtRisk", "LongLeadAtRisk", "Weeks"}
LABEL_NUMBERS = {"SortOrder", "FamilySort", "BandOrder", "DimensionOrder", "PriorityOrder", "StatusOrder", "Rank",
                 "Year", "MonthNumber", "YearMonth", "MonthsFromAsOf", "QuartersAgo", "Seed", "Term",
                 "ReviewsRaised", "LagMonths", "Complexity", "SourcingWeeks", "MobilizationWeeks",
                 "LeadTimeWeeks", "DaysToOrderBy", "DaysToDue", "MonthsToExpiry", "LowerBound", "UpperBound",
                 "WeeksToNeedBy", "WeeksNeededToMobilize", "SlackWeeks"}
FRACTIONS = {"ShareOfWallet", "ExternalUtilization", "Weight"}  # 0-1 values
PERCENT_UNITS = re.compile(r"(Pct|PctUncommitted)$")           # values already in percent (5.7 = 5.7%)

FK_HIDE = {"CategoryID", "ContractorID", "RegionID", "ProjectID", "ServiceLine", "Month", "IndicatorID",
           "TerminalID", "SnapshotMonth", "AwardedContractorID", "IssueMonth", "QuarterStart"}


@dataclass
class TableSpec:
    description: str
    hidden: bool = False
    sort_by: dict[str, str] = field(default_factory=dict)
    hide: set[str] = field(default_factory=set)       # extra hidden columns
    show: set[str] = field(default_factory=set)       # FK-looking columns to keep visible
    fmt: dict[str, str] = field(default_factory=dict)
    category: dict[str, str] = field(default_factory=dict)
    desc: dict[str, str] = field(default_factory=dict)


TABLES: dict[str, TableSpec] = {
    "DimCategory": TableSpec(
        "Construction sub-categories (12), their family, priority and cost mix.",
        sort_by={"CategoryName": "SortOrder", "ShortName": "SortOrder", "Family": "FamilySort"},
        hide={"SortOrder", "FamilySort"}, show={"CategoryID"},
        desc={"USDSharePct": "Share of costs priced in US dollars.",
              "CapacityPool": "How crew capacity is pooled when checking load: nationally, by region or by "
                              "tank service line."}),
    "DimContractor": TableSpec("Made-up contractors.", show={"ContractorID"},
                               hide={"HQRegionID", "PrimaryCategoryID", "CategoryIDs"},
                               desc={"ShortName": "First word of the name, unique: for chart legends."}),
    "DimRegion": TableSpec("Regions, with a generic map point inside each.", sort_by={"RegionName": "SortOrder"},
                           hide={"SortOrder", "WageIndicatorID"}, show={"RegionID"},
                           fmt={"Latitude": "0.00", "Longitude": "0.00"},
                           category={"Latitude": "Latitude", "Longitude": "Longitude"}),
    "DimMonth": TableSpec(
        "Months, with their position relative to the as-of date (MonthsFromAsOf 0 = current month).",
        sort_by={"MonthName": "MonthNumber", "MonthLabel": "YearMonth", "MonthShort": "YearMonth"},
        hide={"MonthNumber", "YearMonth"}, show={"Month"}),
    "DimProject": TableSpec("Made-up capital projects.", show={"ProjectID"}, hide={"RegionID"}),
    "DimIndicator": TableSpec(
        "Public market indicators (real data) and their latest 12-month change.",
        sort_by={"IndicatorName": "SortOrder", "ShortName": "SortOrder"}, hide={"SortOrder", "HasData"},
        show={"IndicatorID"}, category={"URL": "WebUrl"},
        desc={"SourceShort": "Source, with a shorter label where the agency name is long: for filter lists.",
              "AvgChangePct": "Average of the latest 12 published months vs the 12 before, in percent.",
              "LagMonths": "Months between the latest published value and the as-of date."}),
    "DimDimension": TableSpec("The five risk dimensions and their weights.", sort_by={"Dimension": "DimensionOrder"},
                              hide={"DimensionOrder"}),
    "DimBand": TableSpec("Risk bands.", sort_by={"Band": "BandOrder"}, hide={"BandOrder"}),
    "DimTerminal": TableSpec("Made-up tank terminals at made-up map points.", show={"TerminalID"}, hide={"RegionID"},
                             fmt={"Latitude": "0.00", "Longitude": "0.00"},
                             category={"Latitude": "Latitude", "Longitude": "Longitude"}),
    "DimRule": TableSpec("The rules that raise actions: one row per action type.", sort_by={"RuleName": "SortOrder"},
                         hide={"SortOrder"}),
    "DimServiceLine": TableSpec("Tank service lines (the capacity pools for Tanks).",
                                sort_by={"ServiceLine": "SortOrder"}, hide={"SortOrder"}, show={"ServiceLine"}),
    "BridgeContractorCategory": TableSpec("Which contractors are qualified for which sub-category, region and "
                                          "service line.", hidden=True),
    "FactSpend": TableSpec("Monthly spend actuals (made up), before the as-of month."),
    "FactDemand": TableSpec("Monthly demand forecast for the next 24 months (made up): spend and crews."),
    "FactCapacity": TableSpec("Crews each contractor can offer per month (made up), after work booked elsewhere."),
    "FactContract": TableSpec("Contracts (made up): MSAs and project contracts.", show={"ServiceLine"},
                              fmt={"ShareOfWallet": "0%", "MonthsToExpiry": "0.0"}),
    "FactSourcing": TableSpec("Sourcing events (made up) and bid turnout."),
    "FactPerformance": TableSpec("Quarterly contractor performance (made up).",
                                 sort_by={"QuarterLabel": "QuarterStart"}, hide={"QuartersAgo"}),
    "FactScope": TableSpec("Capital project scopes (made up) and their schedule float.",
                           desc={"SlackWeeks": "Weeks of float left after the remaining sourcing and "
                                               "mobilization time. Below 2 weeks = late."}),
    "FactLongLead": TableSpec("Long-lead equipment orders (made up)."),
    "FactDig": TableSpec("Integrity and complex digs (made up)."),
    "FactTankOutage": TableSpec("Tank outage scope lines (made up)."),
    "FactIndicator": TableSpec("Monthly values of the public indicators (real data).",
                               desc={"Index100": "Value rebased to the 2019 average = 100."}),
    "FactRiskScore": TableSpec("Monthly risk snapshots per sub-category (last 12 months).",
                               sort_by={"Band": "BandOrder"}, hide={"BandOrder", "BandColor"}),
    "FactRiskDimension": TableSpec("Risk snapshots by dimension.", hide={"DimensionOrder", "BandColor", "Dimension"}),
    "FactMarketDriver": TableSpec("What drives each sub-category's cost pressure: indicator weight x change."),
    "FactCategorySummary": TableSpec("Current figures per sub-category, as used by the scores and explanations.",
                                     hide={"TopContractorID"}),
    "FactAction": TableSpec("Procurement actions raised by the rules, with owner, due date and status.",
                            sort_by={"Priority": "PriorityOrder", "Status": "StatusOrder"},
                            hide={"PriorityOrder", "StatusOrder", "Dimension", "DueMonth", "Rule"}),
    "FactExplanation": TableSpec("Plain-language explanation of each sub-category's score, with evidence IDs.",
                                 sort_by={"Section": "SortOrder"}, hide={"SortOrder"}),
    "Meta": TableSpec("Build information: as-of date, disclaimer and data notes.", hidden=True),
}

RELATIONSHIPS = [  # (many side table, column, one side table, column)
    ("FactSpend", "Month", "DimMonth", "Month"), ("FactSpend", "CategoryID", "DimCategory", "CategoryID"),
    ("FactSpend", "ContractorID", "DimContractor", "ContractorID"), ("FactSpend", "RegionID", "DimRegion", "RegionID"),
    ("FactSpend", "ProjectID", "DimProject", "ProjectID"),
    ("FactSpend", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactDemand", "Month", "DimMonth", "Month"), ("FactDemand", "CategoryID", "DimCategory", "CategoryID"),
    ("FactDemand", "ContractorID", "DimContractor", "ContractorID"),
    ("FactDemand", "RegionID", "DimRegion", "RegionID"), ("FactDemand", "ProjectID", "DimProject", "ProjectID"),
    ("FactDemand", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactCapacity", "Month", "DimMonth", "Month"), ("FactCapacity", "CategoryID", "DimCategory", "CategoryID"),
    ("FactCapacity", "ContractorID", "DimContractor", "ContractorID"),
    ("FactCapacity", "RegionID", "DimRegion", "RegionID"),
    ("FactCapacity", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactContract", "CategoryID", "DimCategory", "CategoryID"),
    ("FactContract", "ContractorID", "DimContractor", "ContractorID"),
    ("FactContract", "ProjectID", "DimProject", "ProjectID"),
    ("FactContract", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactSourcing", "IssueMonth", "DimMonth", "Month"), ("FactSourcing", "CategoryID", "DimCategory", "CategoryID"),
    ("FactSourcing", "AwardedContractorID", "DimContractor", "ContractorID"),
    ("FactSourcing", "RegionID", "DimRegion", "RegionID"), ("FactSourcing", "ProjectID", "DimProject", "ProjectID"),
    ("FactSourcing", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactPerformance", "QuarterStart", "DimMonth", "Month"),
    ("FactPerformance", "CategoryID", "DimCategory", "CategoryID"),
    ("FactPerformance", "ContractorID", "DimContractor", "ContractorID"),
    ("FactScope", "CategoryID", "DimCategory", "CategoryID"), ("FactScope", "ProjectID", "DimProject", "ProjectID"),
    ("FactScope", "RegionID", "DimRegion", "RegionID"),
    ("FactScope", "AwardedContractorID", "DimContractor", "ContractorID"),
    ("FactLongLead", "CategoryID", "DimCategory", "CategoryID"),
    ("FactLongLead", "ProjectID", "DimProject", "ProjectID"), ("FactLongLead", "RegionID", "DimRegion", "RegionID"),
    ("FactDig", "Month", "DimMonth", "Month"), ("FactDig", "CategoryID", "DimCategory", "CategoryID"),
    ("FactDig", "ContractorID", "DimContractor", "ContractorID"), ("FactDig", "RegionID", "DimRegion", "RegionID"),
    ("FactTankOutage", "Month", "DimMonth", "Month"), ("FactTankOutage", "TerminalID", "DimTerminal", "TerminalID"),
    ("FactTankOutage", "ContractorID", "DimContractor", "ContractorID"),
    ("FactTankOutage", "RegionID", "DimRegion", "RegionID"),
    ("FactTankOutage", "ServiceLine", "DimServiceLine", "ServiceLine"),
    ("FactIndicator", "Month", "DimMonth", "Month"), ("FactIndicator", "IndicatorID", "DimIndicator", "IndicatorID"),
    ("FactRiskScore", "SnapshotMonth", "DimMonth", "Month"),
    ("FactRiskScore", "CategoryID", "DimCategory", "CategoryID"),
    ("FactRiskDimension", "SnapshotMonth", "DimMonth", "Month"),
    ("FactRiskDimension", "CategoryID", "DimCategory", "CategoryID"),
    ("FactRiskDimension", "Dimension", "DimDimension", "Dimension"),
    ("FactMarketDriver", "CategoryID", "DimCategory", "CategoryID"),
    ("FactMarketDriver", "IndicatorID", "DimIndicator", "IndicatorID"),
    ("FactCategorySummary", "CategoryID", "DimCategory", "CategoryID"),
    ("FactAction", "CategoryID", "DimCategory", "CategoryID"),
    ("FactAction", "Dimension", "DimDimension", "Dimension"),
    ("FactAction", "Rule", "DimRule", "Rule"),
    ("FactExplanation", "CategoryID", "DimCategory", "CategoryID"),
    ("BridgeContractorCategory", "CategoryID", "DimCategory", "CategoryID"),
    ("BridgeContractorCategory", "ContractorID", "DimContractor", "ContractorID"),
    ("BridgeContractorCategory", "RegionID", "DimRegion", "RegionID"),
    ("BridgeContractorCategory", "ServiceLine", "DimServiceLine", "ServiceLine"),
]


@dataclass
class Column:
    name: str
    dtype: str
    hidden: bool
    fmt: str | None
    summarize: str
    sort_by: str | None
    category: str | None
    desc: str | None


def column_for(table: str, name: str, dtype: str, spec: TableSpec) -> Column:
    if dtype == "string" or dtype == "boolean":
        summarize, fmt = "none", None
    elif dtype == "dateTime":
        summarize, fmt = "none", "mmm yyyy" if name in MONTH_COLUMNS else "d mmm yyyy"
    elif re.search(MONEY, name):
        summarize, fmt = "sum", r"\$#,0"
    elif name in SUM_COLUMNS:
        summarize, fmt = "sum", "#,0.0" if dtype == "double" else "#,0"
    elif name in LABEL_NUMBERS:
        whole = dtype == "int64" or name in {"LowerBound", "UpperBound"} or name.startswith("Days")
        summarize, fmt = "none", "0" if whole else "0.0"
    elif name in FRACTIONS:
        summarize, fmt = "average", "0%"
    elif PERCENT_UNITS.search(name) or name in {"TRIF", "NCRsPer1M"}:
        summarize, fmt = "average", r"0.0\%" if PERCENT_UNITS.search(name) else "0.00"
    elif dtype == "double":
        summarize, fmt = "average", "0.0"
    else:
        summarize, fmt = "none", "0"
    fmt = spec.fmt.get(name, fmt)
    is_fk = name in FK_HIDE and table.startswith(("Fact", "Bridge")) and name not in spec.show
    hidden = name in spec.hide or is_fk
    return Column(name, dtype, hidden, fmt, summarize, spec.sort_by.get(name), spec.category.get(name),
                  spec.desc.get(name))


def csv_m(table: str, columns: list[Column]) -> str:
    typed = ", ".join('{"%s", %s}' % (c.name, M_TYPE[c.dtype]) for c in columns)
    return textwrap.dedent(f"""\
        let
            Source = Csv.Document(File.Contents(DataFolder & "{table}.csv"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
            Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
            Blanks = Table.ReplaceValue(Headers, "", null, Replacer.ReplaceValue, Table.ColumnNames(Headers)),
            Typed = Table.TransformColumnTypes(Blanks, {{{typed}}}, "en-US")
        in
            Typed""")


def check_sort_columns(data_dir: Path, schema: dict) -> list[str]:
    """Sort-by columns need one sort value per value of the sorted column, or Power BI refuses to refresh."""
    problems = []
    for table, spec in TABLES.items():
        if not spec.sort_by or table not in schema:
            continue
        df = pd.read_csv(data_dir / f"{table}.csv", dtype=str, keep_default_na=False)
        for c, by in spec.sort_by.items():
            n = df.groupby(c)[by].nunique()
            if (n > 1).any():
                problems.append(f"{table}[{c}] has more than one {by} value for {list(n[n > 1].index)[:3]}")
    return problems


# ============================================================================= measures
@dataclass
class Measure:
    folder: str
    name: str
    expr: str
    fmt: str
    desc: str = ""


MONEY_FMT = r"\$#,0"
PCT = "0.0%;-0.0%;0.0%"
PCT0 = "0%"
SIGNED_PCT = "+0.0%;-0.0%;0.0%"
SIGNED = "+0.0;-0.0;0.0"
COUNT = "#,0"

OPEN_SCOPE = 'FactScope[Status] IN { "Not started", "RFP issued", "Evaluating" }'
L12M = "DimMonth[MonthsFromAsOf] >= -12, DimMonth[MonthsFromAsOf] <= -1"
L4Q = "FactPerformance[QuartersAgo] >= 1, FactPerformance[QuartersAgo] <= 4"
P4Q = "FactPerformance[QuartersAgo] >= 5, FactPerformance[QuartersAgo] <= 8"


def band_lookup(score: str, what: str) -> str:
    """DAX that maps a score to its DimBand row (Band or Color)."""
    return f"""
        VAR s = {score}
        RETURN
            IF (
                NOT ISBLANK ( s ),
                MAXX (
                    TOPN ( 1, FILTER ( ALL ( DimBand ), DimBand[LowerBound] <= s ), DimBand[LowerBound], DESC ),
                    DimBand[{what}]
                )
            )"""


def thresholds(value: str, rules: list[tuple[str, str]], default: str) -> str:
    """SWITCH(TRUE()) colour ladder: rules = [(condition on v, colour)], first match wins."""
    lines = [f"VAR v = {value}", "RETURN", "    SWITCH (", "        TRUE (),", "        ISBLANK ( v ), BLANK (),"]
    lines += [f'        {cond}, "{colour}",' for cond, colour in rules]
    lines += [f'        "{default}"', "    )"]
    return "\n".join(lines)


def weighted(col: str, scale: str = "") -> str:
    return (f"DIVIDE ( SUMX ( FactPerformance, FactPerformance[{col}] * FactPerformance[SpendCAD] ), "
            f"SUM ( FactPerformance[SpendCAD] ) ){scale}")


RED, ORANGE, YELLOW, GREEN, GREY, BLUE = "#C8102E", "#FF6900", "#FFB81C", "#6CC24A", "#97999B", "#007DBA"
DARK_GREY, MOSS = "#555555", "#4A773C"   # readable as text on white, where yellow and leaf green are not

MEASURE_LIST: list[Measure] = [
    # ---------------------------------------------------------------- risk
    Measure("Risk", "Risk Score", "AVERAGE ( FactRiskScore[TotalScore] )", "0.0",
            "Total risk score (0-100) in the current filter context. Use with a month axis for the trend."),
    Measure("Risk", "Current Risk Score",
            "CALCULATE ( AVERAGE ( FactRiskScore[TotalScore] ), FactRiskScore[IsCurrent] = TRUE () )", "0.0",
            "Total risk score (0-100) at the as-of date."),
    Measure("Risk", "Current Band", band_lookup("[Current Risk Score]", "Band"), "",
            "Risk band of the current score: Critical 70+, High 55+, Medium 40+, Low."),
    Measure("Risk", "Risk Color", band_lookup("[Current Risk Score]", "Color"), "",
            "Band colour of the current score, for conditional formatting."),
    Measure("Risk", "Risk Change 3m",
            "CALCULATE ( AVERAGE ( FactRiskScore[Change3m] ), FactRiskScore[IsCurrent] = TRUE () )", SIGNED,
            "Change in the total score over the last three months, in points."),
    Measure("Risk", "Risk Change 1m",
            "CALCULATE ( AVERAGE ( FactRiskScore[Change1m] ), FactRiskScore[IsCurrent] = TRUE () )", SIGNED,
            "Change in the total score over the last month, in points."),
    Measure("Risk", "Risk Rank",
            "CALCULATE ( MIN ( FactRiskScore[Rank] ), FactRiskScore[IsCurrent] = TRUE () )", "0",
            "Rank among the 12 sub-categories (1 = highest risk)."),
    Measure("Risk", "Categories High or Critical", """
        VAR high = CALCULATE ( MIN ( DimBand[LowerBound] ), DimBand[Band] = "High" )
        RETURN
            CALCULATE (
                COUNTROWS ( FactRiskScore ),
                FactRiskScore[IsCurrent] = TRUE (),
                FactRiskScore[TotalScore] >= high
            ) + 0""", "0", "Sub-categories currently in the High or Critical band."),
    Measure("Risk", "Categories Rising", """
        CALCULATE (
            COUNTROWS ( FactRiskScore ),
            FactRiskScore[IsCurrent] = TRUE (),
            FactRiskScore[Change3m] >= 5
        ) + 0""", "0", "Sub-categories whose score rose 5 points or more in three months."),
    Measure("Risk", "Top Risk Category", """
        VAR t =
            TOPN (
                1,
                CALCULATETABLE ( FactRiskScore, FactRiskScore[IsCurrent] = TRUE () ),
                FactRiskScore[TotalScore], DESC
            )
        RETURN
            CONCATENATEX ( t, RELATED ( DimCategory[ShortName] ), " & " )""", "",
            "Sub-category with the highest current score."),
    Measure("Risk", "Portfolio Risk Score", """
        VAR t =
            ADDCOLUMNS (
                VALUES ( DimCategory[CategoryID] ),
                "@score", [Current Risk Score],
                "@weight", CALCULATE ( SUM ( FactCategorySummary[Forecast24mCAD] ) )
            )
        RETURN
            DIVIDE ( SUMX ( t, [@score] * [@weight] ), SUMX ( t, [@weight] ) )""", "0.0",
            "Current risk score averaged over the selected sub-categories, weighted by 24-month forecast spend."),
    Measure("Risk", "Dimension Score", "AVERAGE ( FactRiskDimension[Score] )", "0.0",
            "Dimension score (0-100) in the current filter context."),
    Measure("Risk", "Current Dimension Score",
            "CALCULATE ( AVERAGE ( FactRiskDimension[Score] ), FactRiskDimension[IsCurrent] = TRUE () )", "0",
            "Dimension score (0-100) at the as-of date."),
    Measure("Risk", "Dimension Color", band_lookup("[Current Dimension Score]", "Color"), "",
            "Band colour of the current dimension score."),
    Measure("Risk", "Weighted Points",
            "CALCULATE ( SUM ( FactRiskDimension[WeightedPoints] ), FactRiskDimension[IsCurrent] = TRUE () )",
            "0.0", "Points each dimension adds to the total score (score x weight)."),
    Measure("Risk", "Weighted Points Trend", "SUM ( FactRiskDimension[WeightedPoints] )", "0.0",
            "Points each dimension adds to the total score, per snapshot month."),
    Measure("Risk", "Points Change 3m",
            "CALCULATE ( SUM ( FactRiskDimension[PointsChange3m] ), FactRiskDimension[IsCurrent] = TRUE () )",
            SIGNED, "Change in a dimension's weighted points over three months."),
    *[m for dim, col in (("Engineering", "Engineering"), ("Supply Chain", "SupplyChain"), ("Quality", "Quality"),
                         ("Schedule", "Schedule"))
      for m in (Measure("Risk", f"{dim} Score",
                        f"CALCULATE ( AVERAGE ( FactRiskScore[{col}] ), FactRiskScore[IsCurrent] = TRUE () )", "0",
                        f"{dim} dimension score (0-100) at the as-of date."),
                Measure("Risk", f"{dim} Color", band_lookup(f"[{dim} Score]", "Color"), "",
                        f"Band colour of the {dim.lower()} score."))],
    Measure("Risk", "Market Color", band_lookup("[Market Score]", "Color"), "", "Band colour of the market score."),
    # ---------------------------------------------------------------- market
    Measure("Market", "Cost Pressure", """
        VAR t =
            ADDCOLUMNS (
                VALUES ( DimCategory[CategoryID] ),
                "@p", CALCULATE ( SUM ( FactCategorySummary[PressurePct] ) ),
                "@w", CALCULATE ( SUM ( FactCategorySummary[Forecast24mCAD] ) )
            )
        RETURN
            DIVIDE ( SUMX ( t, [@p] * [@w] ), SUMX ( t, [@w] ) ) / 100""", PCT,
            "Cost pressure: average change of the cost-mix indices over the latest 12 months vs the prior 12, "
            "plus USD/CAD on the US-dollar share. Weighted by 24-month forecast spend."),
    Measure("Market", "Cost Pressure Trend", "AVERAGE ( FactRiskScore[PressurePct] ) / 100", PCT,
            "Cost pressure at each monthly snapshot, using only data published by then."),
    Measure("Market", "Market Score",
            "CALCULATE ( AVERAGE ( FactRiskScore[Market] ), FactRiskScore[IsCurrent] = TRUE () )", "0",
            "Market dimension score: 40 at 3% cost pressure, 8 points per percentage point."),
    Measure("Market", "Driver Contribution", "SUM ( FactMarketDriver[ContributionPct] ) / 100",
            "+0.00%;-0.00%;0.00%", "Cost pressure added by an indicator: its weight in the cost mix x its change."),
    Measure("Market", "Driver Change", """
        DIVIDE (
            SUMX ( FactMarketDriver, FactMarketDriver[ChangePct] * FactMarketDriver[WeightPct] ),
            SUM ( FactMarketDriver[WeightPct] )
        ) / 100""", SIGNED_PCT, "12-month average change of the indicator (weighted when several are shown)."),
    Measure("Market", "Driver Weight", "SUM ( FactMarketDriver[WeightPct] ) / 100", PCT0,
            "Weight of the indicator in the sub-category's cost mix."),
    Measure("Market", "Indicator Change", "AVERAGE ( DimIndicator[AvgChangePct] ) / 100", SIGNED_PCT,
            "Latest 12 published months vs the 12 before (average level)."),
    Measure("Market", "Indicator Color",
            thresholds("[Indicator Change]", [("v >= 0.05", RED), ("v >= 0.02", ORANGE), ("v >= 0", YELLOW)],
                       GREEN), "", "Red 5%+, orange 2%+, yellow up to 2%, green falling."),
    Measure("Market", "Indicator Index", "AVERAGE ( FactIndicator[Index100] )", "0.0",
            "Indicator value rebased to its 2019 average = 100."),
    Measure("Market", "Indicator YoY", "AVERAGE ( FactIndicator[YoYPct] ) / 100", SIGNED_PCT,
            "Change vs the same month a year earlier."),
    Measure("Market", "Indicators Tracked",
            "CALCULATE ( COUNTROWS ( DimIndicator ), DimIndicator[HasData] = TRUE () ) + 0", "0",
            "Public indicators with published data."),
    Measure("Market", "Indicators Rising 5%",
            "CALCULATE ( COUNTROWS ( DimIndicator ), DimIndicator[AvgChangePct] >= 5 ) + 0", "0",
            "Indicators up 5% or more: latest 12 published months vs the 12 before."),
    Measure("Market", "Latest Indicator Month", 'FORMAT ( MAX ( DimIndicator[LatestMonth] ), "mmm yyyy" )', "",
            "Most recent month of published data among the selected indicators."),
    # ---------------------------------------------------------------- spend and demand
    Measure("Spend", "Spend", "SUM ( FactSpend[SpendCAD] )", MONEY_FMT, "Actual spend (made up)."),
    Measure("Spend", "Spend L12M", f"CALCULATE ( [Spend], {L12M} )", MONEY_FMT,
            "Actual spend over the last 12 complete months."),
    Measure("Spend", "Forecast 24M", "SUM ( FactDemand[ForecastCAD] )", MONEY_FMT,
            "Forecast spend for the next 24 months."),
    Measure("Spend", "Committed 24M", "SUM ( FactDemand[CommittedCAD] )", MONEY_FMT,
            "Part of the 24-month forecast already under contract or award."),
    Measure("Spend", "Uncommitted 24M", "SUM ( FactDemand[UncommittedCAD] )", MONEY_FMT,
            "Part of the 24-month forecast not yet contracted: exposed to market prices."),
    Measure("Spend", "Uncommitted %", "DIVIDE ( [Uncommitted 24M], [Forecast 24M] )", PCT0,
            "Share of the 24-month forecast not yet contracted."),
    Measure("Spend", "Value at Risk", "SUM ( FactCategorySummary[ValueAtRiskCAD] )", MONEY_FMT,
            "Uncommitted 24-month spend x cost pressure: the extra cost if prices keep moving at today's rate."),
    # ---------------------------------------------------------------- capacity
    Measure("Capacity", "Crew Demand", """
        VAR d = SUM ( FactDemand[CrewDemand] )
        RETURN
            IF ( ISBLANK ( d ) && NOT ISEMPTY ( FactCapacity ), 0, d )""", "#,0.0",
            "Crews needed per month by the forecast work; 0 where crews exist but no work is planned."),
    Measure("Capacity", "Crews Available", "SUM ( FactCapacity[CrewsAvailable] )", "#,0.0",
            "Crews qualified contractors can offer per month, after work booked elsewhere."),
    Measure("Capacity", "Crew Load", "DIVIDE ( [Crew Demand], [Crews Available] )", PCT0,
            "Crew demand as a share of available crews. Above 100% the work cannot all be crewed."),
    Measure("Capacity", "Load Color",
            thresholds("[Crew Load]", [("v >= 1", RED), ("v >= 0.85", ORANGE), ("v >= 0.7", YELLOW)], GREEN), "",
            "Red 100%+, orange 85%+, yellow 70%+."),
    Measure("Capacity", "Peak Load", "AVERAGE ( FactCategorySummary[PeakLoadPct] ) / 100", PCT0,
            "Load in the busiest three months of the next 24 (whole capacity pool)."),
    Measure("Capacity", "Tightest Pool Load", "AVERAGE ( FactCategorySummary[TightestSegmentLoadPct] ) / 100", PCT0,
            "Load in the busiest three months of the tightest region or service line."),
    Measure("Capacity", "Max Pool Load", "MAX ( FactCategorySummary[TightestSegmentLoadPct] ) / 100", PCT0,
            "Highest busiest-three-month load of any region or service line in the selection."),
    # ---------------------------------------------------------------- contractors
    Measure("Contractors", "Qualified Contractors", "DISTINCTCOUNT ( BridgeContractorCategory[ContractorID] ) + 0",
            "0", "Contractors qualified for the selection."),
    Measure("Contractors", "Active Contractors",
            f"CALCULATE ( DISTINCTCOUNT ( FactSpend[ContractorID] ), {L12M} ) + 0", "0",
            "Contractors with spend in the last 12 months."),
    Measure("Contractors", "Share of Spend L12M",
            "DIVIDE ( [Spend L12M], CALCULATE ( [Spend L12M], REMOVEFILTERS ( DimContractor ) ) )", PCT0,
            "Contractor's share of the last-12-month spend in the selection."),
    Measure("Contractors", "Top Contractor Share", "AVERAGE ( FactCategorySummary[TopContractorSharePct] ) / 100",
            PCT0, "Largest contractor's share of last-12-month spend (per service line for Tanks)."),
    Measure("Contractors", "Top Share Color",
            thresholds("[Top Contractor Share]", [("v >= 0.75", RED), ("v >= 0.6", ORANGE), ("v >= 0.45", YELLOW)],
                       GREEN), "", "Red 75%+ (one contractor dominates), orange 60%+, yellow 45%+."),
    Measure("Contractors", "Contractors Below 85% On-Time", """
        COUNTROWS (
            FILTER (
                VALUES ( DimContractor[ContractorID] ),
                VAR v = [On-Time % L4Q]
                RETURN NOT ISBLANK ( v ) && v < 0.85
            )
        ) + 0""", "0", "Contractors delivering under 85% on time over the last four quarters."),
    Measure("Contractors", "Contractors NCR Above 1.5", """
        COUNTROWS (
            FILTER (
                VALUES ( DimContractor[ContractorID] ),
                VAR v = [NCRs per $1M L4Q]
                RETURN NOT ISBLANK ( v ) && v > 1.5
            )
        ) + 0""", "0", "Contractors with more than 1.5 non-conformance reports per $1M over the last four quarters."),
    Measure("Contractors", "Top Contractor", """
        LOOKUPVALUE (
            DimContractor[ContractorName],
            DimContractor[ContractorID], SELECTEDVALUE ( FactCategorySummary[TopContractorID] )
        )""", "", "Contractor with the largest share of the sub-category's last-12-month spend."),
    Measure("Contractors", "Spend L4Q", f"CALCULATE ( SUM ( FactPerformance[SpendCAD] ), {L4Q} )", MONEY_FMT,
            "Spend in the last four complete quarters."),
    Measure("Contractors", "On-Time % by Quarter", weighted("OnTimePct", " / 100"), PCT,
            "Share of work delivered on time, weighted by spend."),
    Measure("Contractors", "On-Time % L4Q", f"CALCULATE ( [On-Time % by Quarter], {L4Q} )", PCT,
            "On-time delivery over the last four complete quarters, weighted by spend."),
    Measure("Contractors", "On-Time Change (pts)", f"""
        VAR cur = [On-Time % L4Q]
        VAR prior = CALCULATE ( [On-Time % by Quarter], {P4Q} )
        RETURN
            IF ( NOT ISBLANK ( cur ) && NOT ISBLANK ( prior ), ROUND ( ( cur - prior ) * 100, 1 ) )""", SIGNED,
            "On-time delivery vs the four quarters before, in percentage points."),
    Measure("Contractors", "NCRs per $1M by Quarter", weighted("NCRsPer1M"), "0.00",
            "Non-conformance reports per $1M of spend."),
    Measure("Contractors", "NCRs per $1M L4Q", f"CALCULATE ( [NCRs per $1M by Quarter], {L4Q} )", "0.00",
            "Non-conformance reports per $1M of spend, last four complete quarters."),
    Measure("Contractors", "TRIF by Quarter", weighted("TRIF"), "0.00",
            "Total recordable injury frequency, weighted by spend."),
    Measure("Contractors", "TRIF L4Q", f"CALCULATE ( [TRIF by Quarter], {L4Q} )", "0.00",
            "Total recordable injury frequency, last four complete quarters."),
    Measure("Contractors", "Change Orders % by Quarter", weighted("ChangeOrderPct", " / 100"), PCT,
            "Change orders as a share of contract value, weighted by spend."),
    Measure("Contractors", "Change Orders % L4Q", f"CALCULATE ( [Change Orders % by Quarter], {L4Q} )", PCT,
            "Change orders as a share of contract value, last four complete quarters."),
    Measure("Contractors", "Performance Score by Quarter", weighted("PerformanceScore"), "0",
            "Overall contractor performance score (0-100), weighted by spend."),
    Measure("Contractors", "Performance Score L4Q", f"CALCULATE ( [Performance Score by Quarter], {L4Q} )", "0",
            "Overall contractor performance score (0-100), last four complete quarters."),
    Measure("Contractors", "Performance Color",
            thresholds("[Performance Score L4Q]", [("v < 60", RED), ("v < 70", ORANGE), ("v < 80", YELLOW)],
                       GREEN), "", "Red below 60, orange below 70, yellow below 80."),
    Measure("Contractors", "On-Time Color",
            thresholds("[On-Time % L4Q]", [("v < 0.85", RED), ("v < 0.9", ORANGE), ("v < 0.95", YELLOW)], GREEN),
            "", "Red below 85% (triggers a supplier review), orange below 90%, yellow below 95%."),
    Measure("Contractors", "NCR Color",
            thresholds("[NCRs per $1M L4Q]", [("v > 1.5", RED), ("v > 1", ORANGE), ("v > 0.6", YELLOW)], GREEN),
            "", "Red above 1.5 (triggers a supplier review), orange above 1.0, yellow above 0.6."),
    # ---------------------------------------------------------------- contracts
    Measure("Contracts", "Contracts", "COUNTROWS ( FactContract ) + 0", COUNT, "Number of contracts."),
    Measure("Contracts", "MSAs Expiring 12M", """
        CALCULATE (
            COUNTROWS ( FactContract ),
            FactContract[ContractType] = "Master services agreement",
            FactContract[MonthsToExpiry] >= 0,
            FactContract[MonthsToExpiry] <= 12
        ) + 0""", "0", "Master services agreements expiring in the next 12 months."),
    Measure("Contracts", "Months to Expiry", "MIN ( FactContract[MonthsToExpiry] )", "0.0",
            "Months until the contract expires (negative = expired)."),
    Measure("Contracts", "Expiry Color",
            thresholds("[Months to Expiry]", [("v < 0", GREY), ("v <= 6", RED), ("v <= 9", ORANGE),
                                              ("v <= 12", YELLOW)], GREEN), "",
            "Red within 6 months, orange within 9, yellow within 12, grey expired."),
    # ---------------------------------------------------------------- capital projects
    Measure("Capital Projects", "Open Scopes", f"CALCULATE ( COUNTROWS ( FactScope ), {OPEN_SCOPE} ) + 0", "0",
            "Scopes not yet awarded."),
    Measure("Capital Projects", "Scopes at Risk", f"""
        CALCULATE (
            COUNTROWS ( FactScope ),
            {OPEN_SCOPE},
            NOT ISBLANK ( FactScope[SlackWeeks] ),
            FactScope[SlackWeeks] < 2,
            FactScope[WeeksToNeedBy] <= 78
        ) + 0""", "0", "Open scopes needed within 18 months with under 2 weeks of float left."),
    Measure("Capital Projects", "Open Scope Value", f"CALCULATE ( SUM ( FactScope[ValueCAD] ), {OPEN_SCOPE} )",
            MONEY_FMT, "Value of scopes not yet awarded."),
    Measure("Capital Projects", "Min Slack (weeks)", f"CALCULATE ( MIN ( FactScope[SlackWeeks] ), {OPEN_SCOPE} )",
            "0.0", "Least float left among open scopes, in weeks."),
    Measure("Capital Projects", "Slack Color",
            thresholds("MIN ( FactScope[SlackWeeks] )", [("v < 0", RED), ("v < 2", ORANGE), ("v < 6", YELLOW)],
                       GREEN), "", "Red when late, orange under 2 weeks of float, yellow under the 6-week buffer."),
    Measure("Capital Projects", "Long-Lead at Risk", """
        CALCULATE (
            COUNTROWS ( FactLongLead ),
            FactLongLead[OrderFlag] IN { "Overdue", "Order within 8 weeks" }
        ) + 0""", "0", "Long-lead items not ordered whose order-by date is past or within 8 weeks."),
    Measure("Capital Projects", "Long-Lead Value at Risk", """
        CALCULATE (
            SUM ( FactLongLead[ValueCAD] ),
            FactLongLead[OrderFlag] IN { "Overdue", "Order within 8 weeks" }
        )""", MONEY_FMT, "Value of long-lead items at risk."),
    Measure("Capital Projects", "Order Flag Color", f"""
        SWITCH (
            SELECTEDVALUE ( FactLongLead[OrderFlag] ),
            "Overdue", "{RED}",
            "Order within 8 weeks", "{ORANGE}",
            "On track", "{GREEN}",
            "Ordered", "{GREY}"
        )""", "", "Colour of the long-lead order flag."),
    Measure("Capital Projects", "Engineering Maturity", "AVERAGE ( FactScope[EngineeringMaturityPct] ) / 100", PCT0,
            "How complete the engineering is for the scope."),
    # ---------------------------------------------------------------- sourcing
    Measure("Sourcing", "Bid Turnout", "DIVIDE ( SUM ( FactSourcing[Responded] ), SUM ( FactSourcing[Invited] ) )",
            PCT0, "Share of invited contractors who bid."),
    Measure("Sourcing", "Bid Turnout L18M",
            "CALCULATE ( [Bid Turnout], DimMonth[MonthsFromAsOf] >= -18, DimMonth[MonthsFromAsOf] <= 0 )", PCT0,
            "Share of invited contractors who bid, events issued in the last 18 months."),
    Measure("Sourcing", "Live Events",
            'CALCULATE ( COUNTROWS ( FactSourcing ), FactSourcing[Status] IN { "Open", "Evaluating" } ) + 0', "0",
            "Sourcing events open or under evaluation."),
    Measure("Sourcing", "Thin-Bid Events", """
        CALCULATE (
            COUNTROWS ( FactSourcing ),
            FactSourcing[Status] IN { "Open", "Evaluating" },
            FactSourcing[Responded] <= 2,
            FactSourcing[Invited] >= 3
        ) + 0""", "0", "Live events with two bids or fewer."),
    Measure("Sourcing", "Turnout Color",
            thresholds("[Bid Turnout]", [("v < 0.4", RED), ("v < 0.55", ORANGE), ("v < 0.7", YELLOW)], GREEN), "",
            "Red below 40%, orange below 55%, yellow below 70%."),
    # ---------------------------------------------------------------- actions
    Measure("Actions", "Actions", "COUNTROWS ( FactAction ) + 0", "0", "Actions raised."),
    # KEEPFILTERS throughout: the Status and Priority slicers must still narrow these (Active = 0 when only "Done"
    # is ticked), not be replaced by the measure's own condition
    Measure("Actions", "Open Actions",
            'CALCULATE ( COUNTROWS ( FactAction ), KEEPFILTERS ( FactAction[Status] = "Open" ) ) + 0', "0",
            "Actions raised at the latest review and not started."),
    Measure("Actions", "In Progress Actions",
            'CALCULATE ( COUNTROWS ( FactAction ), KEEPFILTERS ( FactAction[Status] = "In progress" ) ) + 0', "0",
            "Actions raised at an earlier review and still needed."),
    Measure("Actions", "Done Actions",
            'CALCULATE ( COUNTROWS ( FactAction ), KEEPFILTERS ( FactAction[Status] = "Done" ) ) + 0', "0",
            "Actions whose trigger has cleared."),
    Measure("Actions", "Active Actions",
            'CALCULATE ( COUNTROWS ( FactAction ), KEEPFILTERS ( FactAction[Status] <> "Done" ) ) + 0', "0",
            "Open and in-progress actions."),
    Measure("Actions", "Overdue Actions",
            "CALCULATE ( COUNTROWS ( FactAction ), KEEPFILTERS ( FactAction[IsOverdue] = TRUE () ) ) + 0", "0",
            "Active actions past their due date."),
    Measure("Actions", "High Priority Active", """
        CALCULATE (
            COUNTROWS ( FactAction ),
            KEEPFILTERS ( FactAction[Status] <> "Done" ),
            KEEPFILTERS ( FactAction[Priority] = "High" )
        ) + 0""", "0", "Open and in-progress actions with high priority."),
    Measure("Actions", "Value at Stake",
            'CALCULATE ( SUM ( FactAction[ValueAtStakeCAD] ), KEEPFILTERS ( FactAction[Status] <> "Done" ) )',
            MONEY_FMT, "Spend covered by open and in-progress actions."),
    # not "+ 0" in the measure above: a table of actions by sub-category would then list every pairing
    Measure("Actions", "Value at Stake Card", "[Value at Stake] + 0", MONEY_FMT,
            "Value at Stake, 0 rather than blank when no active action is selected: for KPI cards."),
    Measure("Actions", "Value Protected", "SUM ( FactAction[EstValueProtectedCAD] ) + 0", MONEY_FMT,
            "Estimated cost avoided by completed actions: value x cost pressure when raised."),
    Measure("Actions", "Priority Color", f"""
        SWITCH ( SELECTEDVALUE ( FactAction[Priority] ), "High", "{RED}", "Medium", "{DARK_GREY}" )""", "",
            "Text colour of the action priority."),
    Measure("Actions", "Status Color", f"""
        SWITCH (
            SELECTEDVALUE ( FactAction[Status] ),
            "Open", "{ORANGE}",
            "In progress", "{BLUE}",
            "Done", "{MOSS}"
        )""", "", "Text colour of the action status."),
    Measure("Actions", "Due Color", f"""
        IF ( SELECTEDVALUE ( FactAction[IsOverdue] ) = TRUE (), "{RED}" )""", "", "Red when overdue."),
    Measure("Actions", "Action Detail", """
        IF (
            HASONEVALUE ( FactAction[ActionID] ),
            SELECTEDVALUE ( FactAction[ActionID] ) & ": " & SELECTEDVALUE ( FactAction[Detail] ),
            "Select an action in the table to see why it was raised and what to do next."
        )""", "", "Why the selected action was raised; a prompt when none or several are selected."),
    # ---------------------------------------------------------------- tanks
    Measure("Tanks", "Tank Outages", "DISTINCTCOUNT ( FactTankOutage[OutageID] ) + 0", "0", "Tank outages."),
    Measure("Tanks", "Outage Scope Lines", "COUNTROWS ( FactTankOutage ) + 0", "0",
            "Service-line scopes within tank outages (an outage can need several service lines)."),
    Measure("Tanks", "Outages Next 12M", "CALCULATE ( [Tank Outages], DimMonth[IsNext12Months] = TRUE () )", "0",
            "Tank outages starting in the next 12 months."),
    Measure("Tanks", "Outage Cost", "SUM ( FactTankOutage[CostCAD] )", MONEY_FMT, "Cost of tank outage scopes."),
    Measure("Tanks", "Unassigned Lines Next 12M", """
        CALCULATE (
            COUNTROWS ( FactTankOutage ),
            FactTankOutage[Status] = "Unassigned",
            DimMonth[IsNext12Months] = TRUE ()
        ) + 0""", "0", "Outage scope lines in the next 12 months with no contractor yet."),
    Measure("Tanks", "Tanks in Service", "SUM ( DimTerminal[Tanks] )", "0", "Tanks at the terminals."),
    # ---------------------------------------------------------------- digs
    Measure("Digs", "Digs", "COUNTROWS ( FactDig ) + 0", COUNT, "Digs."),
    Measure("Digs", "Dig Cost", "SUM ( FactDig[CostCAD] )", MONEY_FMT, "Cost of digs."),
    Measure("Digs", "Avg Cost per Dig", "DIVIDE ( [Dig Cost], [Digs] )", MONEY_FMT, "Average cost per dig."),
    Measure("Digs", "Digs Next 12M", "CALCULATE ( [Digs], DimMonth[IsNext12Months] = TRUE () )", COUNT,
            "Digs planned in the next 12 months."),
    Measure("Digs", "Uncommitted Digs Next 12M", """
        CALCULATE ( [Digs], DimMonth[IsNext12Months] = TRUE (), FactDig[Committed] = "No" )""", COUNT,
            "Digs in the next 12 months not yet assigned to a contract."),
    # KEEPFILTERS: with "Completed" ticked in the status slicer this is 0, not every deferred dig
    Measure("Digs", "Deferred Digs", 'CALCULATE ( [Digs], KEEPFILTERS ( FactDig[Status] = "Deferred" ) )', COUNT,
            "Deferred digs."),
    # ---------------------------------------------------------------- labels
    Measure("Labels", "As Of", '"Data as of " & LOOKUPVALUE ( Meta[Value], Meta[Key], "AsOfLabel" )', "",
            "As-of date of the build."),
    Measure("Labels", "Disclaimer", 'LOOKUPVALUE ( Meta[Value], Meta[Key], "Disclaimer" )', "",
            "What is real and what is made up."),
    Measure("Labels", "Market Data Note", 'LOOKUPVALUE ( Meta[Value], Meta[Key], "Market data" )', "",
            "How current each public data source is."),
    Measure("Labels", "Selected Category", 'SELECTEDVALUE ( DimCategory[CategoryName], "Select a sub-category" )',
            "", "Name of the selected sub-category."),
    Measure("Labels", "Deep Dive Title", """
        IF (
            HASONEVALUE ( DimCategory[CategoryID] ),
            [Selected Category] & "  |  risk " & FORMAT ( [Current Risk Score], "0" ) & " ("
                & [Current Band] & "), " & FORMAT ( [Risk Change 3m], "+0.0;-0.0;0.0" ) & " pts in 3 months",
            "Pick one sub-category in the tiles above"
        )""", "", "Title line for the sub-category deep dive."),
    Measure("Labels", "Summary Text",
            'CALCULATE ( SELECTEDVALUE ( FactExplanation[Text] ), FactExplanation[Section] = "Summary" )', "",
            "One-paragraph summary of the selected sub-category's score."),
    Measure("Labels", "Next Step Text",
            'CALCULATE ( SELECTEDVALUE ( FactExplanation[Text] ), FactExplanation[Section] = "Next step" )', "",
            "Recommended next step for the selected sub-category."),
]


def text_color(background: str) -> str:
    """The text colour measure that goes with a cell background measure: "Load Color" -> "Load Text Color"."""
    return background.removesuffix(" Color") + " Text Color"


# Text over a coloured cell: white on red, where dark text is hard to read (2.6:1 against 5.9:1 for white); blank,
# which keeps the table's dark text, on the lighter colours. One for each colour the report uses as a cell background.
CELL_BACKGROUNDS = ("Risk Color", "Market Color", "Schedule Color", "Supply Chain Color", "Quality Color",
                    "Engineering Color", "Load Color", "On-Time Color", "NCR Color", "Performance Color",
                    "Expiry Color", "Slack Color", "Order Flag Color", "Turnout Color", "Indicator Color")
_FOLDER = {x.name: x.folder for x in MEASURE_LIST}
MEASURE_LIST += [Measure(_FOLDER[bg], text_color(bg), f'IF ( [{bg}] = "{RED}", "#FFFFFF" )', "",
                         f"White text on a red cell coloured by {bg}; blank (the table's own text colour) otherwise.")
                 for bg in CELL_BACKGROUNDS]


# ============================================================================= writer
def emit_column(table: str, c: Column) -> list[str]:
    out = [""]
    if c.desc:
        out.append(TAB + "/// " + c.desc)
    out.append(TAB + "column " + tn(c.name))
    p = TAB * 2
    out.append(p + "dataType: " + c.dtype)
    if c.hidden:
        out.append(p + "isHidden")
    if c.fmt:
        out.append(p + "formatString: " + tv(c.fmt))
    out.append(p + "lineageTag: " + lineage("column", table, c.name))
    if c.category:
        out.append(p + "dataCategory: " + c.category)
    out.append(p + "summarizeBy: " + c.summarize)
    out.append(p + "sourceColumn: " + tv(c.name))
    if c.sort_by:
        out.append(p + "sortByColumn: " + tn(c.sort_by))
    default = "sum" if c.dtype in ("int64", "double") else "none"
    out += ["", p + "annotation SummarizationSetBy = " + ("Automatic" if c.summarize == default else "User")]
    if c.dtype == "dateTime":
        out += ["", p + "annotation UnderlyingDateTimeDataType = Date"]
    return out


def emit_measure(m: Measure) -> list[str]:
    out = [""]
    if m.desc:
        out.append(TAB + "/// " + m.desc)
    out += expr_lines("measure " + tn(m.name) + " =", m.expr, 1)
    p = TAB * 2
    if m.fmt:
        out.append(p + "formatString: " + tv(m.fmt))
    out.append(p + "displayFolder: " + tv(m.folder))
    out.append(p + "lineageTag: " + lineage("measure", MEASURES, m.name))
    return out


def emit_table(name: str, columns: list[Column], m_code: str, spec: TableSpec | None,
               measures: list[Measure] = ()) -> list[str]:
    out = []
    if spec and spec.description:
        out.append("/// " + spec.description)
    out += ["table " + tn(name)]
    if spec and spec.hidden:
        out.append(TAB + "isHidden")
    out.append(TAB + "lineageTag: " + lineage("table", name))
    for m in measures:
        out += emit_measure(m)
    for c in columns:
        out += emit_column(name, c)
    out += ["", TAB + "partition " + tn(name) + " = m", TAB * 2 + "mode: import"]
    out += expr_lines("source =", m_code, 2)
    out += ["", TAB + "annotation PBI_NavigationStepName = Navigation", "", TAB + "annotation PBI_ResultType = Table"]
    return out


def build_model(sm: Path, data_dir: Path, data_folder: str, display_name: str) -> list[str]:
    """Write <name>.SemanticModel. Returns problems found in the data that would break the model."""
    schema = json.loads((data_dir / "_schema.json").read_text(encoding="utf-8"))
    problems = [f"table {t} in the data has no model spec" for t in schema if t not in TABLES]
    problems += [f"model spec {t} has no data table" for t in TABLES if t not in schema]
    problems += check_sort_columns(data_dir, schema)
    names = [m.name for m in MEASURE_LIST]
    problems += [f"duplicate measure {n}" for n in sorted({n for n in names if names.count(n) > 1})]
    for ft, fc, tt, tc in RELATIONSHIPS:
        for t, c in ((ft, fc), (tt, tc)):
            if c not in schema.get(t, {}):
                problems.append(f"relationship column {t}[{c}] not in the data")
    for t, spec in TABLES.items():
        for c in list(spec.sort_by) + list(spec.sort_by.values()) + list(spec.hide):
            if c not in schema.get(t, {}):
                problems.append(f"{t}: spec column {c} not in the data")

    d = sm / "definition"
    write_json(sm / "definition.pbism", {"$schema": PBISM_SCHEMA, "version": "4.2", "settings": {}})
    write_json(sm / ".platform", {"$schema": PLATFORM_SCHEMA,
                                  "metadata": {"type": "SemanticModel", "displayName": display_name},
                                  "config": {"version": "2.0", "logicalId": lineage("logicalId", "SemanticModel")}})
    write_text(d / "database.tmdl", ["database", TAB + "compatibilityLevel: 1600"])
    tables = [t for t in TABLES if t in schema] + [MEASURES]
    write_text(d / "model.tmdl", [
        "model Model", TAB + "culture: en-US", TAB + "defaultPowerBIDataSourceVersion: powerBI_V3",
        TAB + "sourceQueryCulture: en-US", TAB + "dataAccessOptions", TAB * 2 + "legacyRedirects",
        TAB * 2 + "returnErrorValuesAsNull", "",
        "annotation PBI_QueryOrder = " + json.dumps(["DataFolder"] + tables, separators=(",", ":")), "",
        "annotation __PBI_TimeIntelligenceEnabled = 0", "",
        'annotation PBI_ProTooling = ["DevMode"]', "",
        *["ref table " + tn(t) for t in tables], "",
        "ref cultureInfo en-US",
    ])
    write_text(d / "expressions.tmdl", [
        "/// Folder with the CSV files written by python -m engine.build (ends with a backslash).",
        'expression DataFolder = "' + data_folder.replace('"', '""')
        + '" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
        TAB + "lineageTag: " + lineage("expression", "DataFolder"), "",
        TAB + "annotation PBI_ResultType = Text",
    ])
    rel = []
    for ft, fc, tt, tc in RELATIONSHIPS:
        rel += ["relationship " + lineage("relationship", ft, fc, tt, tc),
                TAB + "fromColumn: " + tref(ft, fc), TAB + "toColumn: " + tref(tt, tc), ""]
    write_text(d / "relationships.tmdl", rel[:-1])
    for t in tables[:-1]:
        spec = TABLES[t]
        cols = [column_for(t, c, dtype, spec) for c, dtype in schema[t].items()]
        write_text(d / "tables" / f"{t}.tmdl", emit_table(t, cols, csv_m(t, cols), spec))
    placeholder = [Column("Value", "string", True, None, "none", None, None, None)]
    write_text(d / "tables" / f"{MEASURES}.tmdl",
               emit_table(MEASURES, placeholder, "#table(type table [Value = text], {})",
                          TableSpec("Measures used by the report."), MEASURE_LIST))
    write_text(d / "cultures" / "en-US.tmdl", [
        "cultureInfo en-US", "", TAB + "linguisticMetadata =",
        *[TAB * 3 + ln for ln in json.dumps({"Version": "1.0.0", "Language": "en-US"}, indent=2).split("\n")],
        TAB * 2 + "contentType: json",
    ])
    return problems
