"""Static configuration for the construction market-intelligence engine.

Everything describing "the company" here (sub-category cost mixes, lead times,
regions, scoring thresholds) is a made-up demo assumption. The public
indicators are real series from Statistics Canada, the Bank of Canada and the
US Bureau of Labor Statistics.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SEED = 20261207
HISTORY_START = "2024-01-01"      # first month of made-up actuals
FORECAST_MONTHS = 24              # forecast horizon from the as-of month
SNAPSHOTS = 12                    # monthly risk snapshots kept for trends

# --------------------------------------------------------------------------
# Risk framework: five dimensions and their weights.
# --------------------------------------------------------------------------
WEIGHTS: dict[str, float] = {
    "Engineering": 0.10,
    "Supply Chain": 0.15,
    "Market": 0.40,
    "Quality": 0.15,
    "Schedule": 0.20,
}
DIMENSIONS = list(WEIGHTS)

DIMENSION_NOTES = {
    "Engineering": "Technical complexity and how complete the scope definition is for upcoming work.",
    "Supply Chain": "Contractor capacity versus demand, spend concentration, bid turnout and contract coverage.",
    "Market": "Cost pressure: 12-month change in the public price and wage indices linked to the sub-category's cost mix.",
    "Quality": "Contractor non-conformances (NCRs), safety (TRIF) and change orders over the last four quarters, weighted by spend.",
    "Schedule": "Float left to source and mobilize before work is needed, long-lead orders, peak-season crew load and contractor on-time delivery.",
}

# Score bands (lower bound, name, brand colour).
BANDS = [
    (70.0, "Critical", "#C8102E"),  # Cherry
    (55.0, "High", "#FF6900"),      # Clementine
    (40.0, "Medium", "#FFB81C"),    # Yellow
    (0.0, "Low", "#6CC24A"),        # Leaf
]
BAND_ORDER = {name: i for i, (_, name, _) in enumerate(reversed(BANDS), start=1)}  # Low=1 .. Critical=4


def band_for(score: float) -> tuple[str, str]:
    """Return (band name, colour) for a 0-100 risk score."""
    for lower, name, colour in BANDS:
        if score >= lower:
            return name, colour
    return BANDS[-1][1], BANDS[-1][2]


# Market score: cost pressure (% over 12 months) mapped linearly onto 0-100.
# 3% (roughly normal inflation) scores 40; every extra point adds 8.
MARKET_NEUTRAL_PCT = 3.0
MARKET_POINTS_PER_PCT = 8.0
MARKET_BASE_SCORE = 40.0


# --------------------------------------------------------------------------
# Regions (made-up operating footprint).
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Region:
    id: str
    name: str
    country: str
    wage_indicator: str
    sort: int
    lat: float          # a generic point inside the region, for map bubbles (not an asset location)
    lon: float


REGIONS = [
    Region("AB", "Alberta", "Canada", "REG-AB", 1, 53.2, -113.0),
    Region("SK", "Saskatchewan", "Canada", "REG-SK", 2, 51.2, -105.8),
    Region("MB", "Manitoba", "Canada", "REG-MB", 3, 50.2, -98.6),
    Region("ON", "Ontario", "Canada", "REG-ON", 4, 44.2, -80.2),
    Region("BC", "British Columbia", "Canada", "REG-BC", 5, 51.6, -121.2),
    Region("GL", "US Great Lakes", "United States", "REG-US", 6, 44.6, -89.6),
    Region("GC", "US Gulf Coast", "United States", "REG-US", 7, 30.6, -94.6),
]
REGION_IDS = [r.id for r in REGIONS]


# --------------------------------------------------------------------------
# Public indicators (real data).
# --------------------------------------------------------------------------
STATCAN_WAGES = 18100140   # Construction union wage rate index, monthly
STATCAN_FUEL = 18100001    # Monthly average retail prices for gasoline and fuel oil
WAGE_TYPE = "Construction union wage rate indexes including selected pay supplements"
DIESEL = "Diesel fuel at self service filling stations"
# Shorter labels where the full agency name does not fit (the report's filter panel)
SOURCE_SHORT = {"US Bureau of Labor Statistics": "US Labor Statistics"}


@dataclass(frozen=True)
class Indicator:
    id: str
    name: str
    short: str
    source: str
    series: str
    driver: str          # Labour | Equipment | Fuel | Materials | FX | Regional labour
    unit: str
    url: str
    statcan_pid: int | None = None
    statcan_members: tuple[str, ...] = ()
    bls_id: str | None = None
    boc_id: str | None = None
    note: str = ""


def _wage(ind_id: str, trade: str, short: str, note: str = "") -> Indicator:
    return Indicator(
        id=ind_id,
        name=f"Construction union wage index: {trade} (Canada)",
        short=short,
        source="Statistics Canada",
        series=f"Table 18-10-0140-01, Canada, {trade}, incl. pay supplements",
        driver="Labour",
        unit="Index",
        url="https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810014001",
        statcan_pid=STATCAN_WAGES,
        statcan_members=("Canada", trade, WAGE_TYPE),
        note=note,
    )


def _regional(ind_id: str, geo: str, short: str) -> Indicator:
    return Indicator(
        id=ind_id,
        name=f"Construction union wage index: all trades ({geo})",
        short=short,
        source="Statistics Canada",
        series=f"Table 18-10-0140-01, {geo}, Composite, incl. pay supplements",
        driver="Regional labour",
        unit="Index",
        url="https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810014001",
        statcan_pid=STATCAN_WAGES,
        statcan_members=(geo, "Composite", WAGE_TYPE),
    )


def _bls(ind_id: str, series_id: str, name: str, short: str, driver: str) -> Indicator:
    return Indicator(
        id=ind_id,
        name=name,
        short=short,
        source="US Bureau of Labor Statistics",
        series=f"Producer Price Index {series_id}",
        driver=driver,
        unit="Index",
        url=f"https://data.bls.gov/timeseries/{series_id}",
        bls_id=series_id,
    )


INDICATORS: list[Indicator] = [
    _wage("LAB-LABOURER", "Labourer", "Labourer wages"),
    _wage("LAB-OPERATOR", "Heavy equipment operator", "Equipment operator wages"),
    _wage("LAB-PLUMBER", "Plumber", "Pipefitter wages (plumber proxy)",
          note="StatCan does not publish a pipefitter or welder index; plumbers (same union family) are used as the proxy."),
    _wage("LAB-CRANE", "Crane operator", "Crane operator wages"),
    _wage("LAB-ELECTRICIAN", "Electrician", "Electrician wages"),
    _wage("LAB-STEEL", "Structural steel erector", "Steel erector wages"),
    _wage("LAB-PAINTER", "Painter", "Painter wages"),
    _wage("LAB-TRUCK", "Truck driver", "Truck driver wages"),
    _regional("REG-AB", "Edmonton, Alberta", "Alberta wages (Edmonton)"),
    _regional("REG-SK", "Regina, Saskatchewan", "Saskatchewan wages (Regina)"),
    _regional("REG-MB", "Winnipeg, Manitoba", "Manitoba wages (Winnipeg)"),
    _regional("REG-ON", "Ontario", "Ontario wages"),
    _regional("REG-BC", "British Columbia", "British Columbia wages"),
    Indicator(
        id="REG-US",
        name="US construction average hourly earnings",
        short="US construction wages",
        source="US Bureau of Labor Statistics",
        series="Current Employment Statistics CES2000000003",
        driver="Regional labour",
        unit="USD per hour",
        url="https://data.bls.gov/timeseries/CES2000000003",
        bls_id="CES2000000003",
    ),
    Indicator(
        id="FUEL-DIESEL",
        name="Diesel retail price, self-service (Edmonton)",
        short="Diesel price",
        source="Statistics Canada",
        series="Table 18-10-0001-01, Edmonton, diesel fuel at self-service stations",
        driver="Fuel",
        unit="Cents per litre",
        url="https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810000101",
        statcan_pid=STATCAN_FUEL,
        statcan_members=("Edmonton, Alberta", DIESEL),
        note="StatCan publishes diesel prices by city only; Edmonton is used as the field-construction proxy.",
    ),
    Indicator(
        id="FX-USDCAD",
        name="US dollar in Canadian dollars (monthly average)",
        short="USD/CAD",
        source="Bank of Canada",
        series="Valet FXUSDCAD, daily rates averaged by month",
        driver="FX",
        unit="CAD per USD",
        url="https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/",
        boc_id="FXUSDCAD",
    ),
    _bls("EQP-RENTAL", "PCU532412532412", "US PPI: construction equipment rental and leasing", "Equipment rental prices", "Equipment"),
    _bls("EQP-MACHINERY", "PCU333120333120", "US PPI: construction machinery", "Construction machinery prices", "Equipment"),
    _bls("MAT-LINEPIPE", "PCU331210331210", "US PPI: steel pipe and tube", "Steel pipe prices", "Materials"),
    _bls("MAT-FITTINGS", "PCU332996332996", "US PPI: fabricated pipe and fittings", "Pipe fittings prices", "Materials"),
    _bls("MAT-VALVES", "PCU332911332911", "US PPI: industrial valves", "Valve prices", "Materials"),
    _bls("MAT-SWITCHGEAR", "PCU335313335313", "US PPI: switchgear and switchboards", "Switchgear prices", "Materials"),
    _bls("MAT-TRANSFORMER", "PCU335311335311", "US PPI: power and distribution transformers", "Transformer prices", "Materials"),
    _bls("MAT-CABLE", "PCU335929335929", "US PPI: energy wire and cable", "Wire and cable prices", "Materials"),
    _bls("MAT-COATINGS", "PCU325510325510", "US PPI: paints and coatings", "Coatings prices", "Materials"),
    _bls("MAT-STEEL", "WPU1017", "US PPI: steel mill products", "Steel prices", "Materials"),
]
INDICATOR_BY_ID = {i.id: i for i in INDICATORS}

# Equipment cost is the same blend for every sub-category.
EQUIPMENT_MIX = {"EQP-RENTAL": 0.6, "EQP-MACHINERY": 0.4}
FUEL_MIX = {"FUEL-DIESEL": 1.0}


# --------------------------------------------------------------------------
# Construction sub-categories.
# --------------------------------------------------------------------------
FAMILIES = ["Capital Projects", "Integrity & Maintenance", "Tanks"]
TANK_SERVICE_LINES = ["Cleaning", "Maintenance", "Mechanical Repair", "Coatings"]


@dataclass(frozen=True)
class SubCategory:
    id: str
    name: str
    short: str
    family: str
    priority: bool
    sort: int
    complexity: int                    # 0-100 technical complexity (Engineering dimension)
    mix: dict[str, float]              # cost mix: Labour, Equipment, Fuel, Materials
    usd_share: float                   # share of cost priced in USD
    trades: dict[str, float]           # labour mix by wage indicator
    materials: dict[str, float]        # materials mix by price indicator
    sourcing_weeks: int                # RFP issue to award
    mobilization_weeks: int            # award to crews on site
    program_maturity: float = 0.75     # scope definition for programme work (non-project)
    notes: str = ""

    def driver_weights(self) -> dict[str, float]:
        """Weight of every indicator in this sub-category's cost (sums to 1, FX excluded)."""
        weights: dict[str, float] = {}
        parts = [
            (self.mix["Labour"], self.trades),
            (self.mix["Equipment"], EQUIPMENT_MIX),
            (self.mix["Fuel"], FUEL_MIX),
            (self.mix["Materials"], self.materials),
        ]
        for share, sub in parts:
            for ind, w in sub.items():
                weights[ind] = weights.get(ind, 0.0) + share * w
        return weights


def _mix(labour: float, equipment: float, fuel: float, materials: float) -> dict[str, float]:
    return {"Labour": labour, "Equipment": equipment, "Fuel": fuel, "Materials": materials}


SUBCATEGORIES: list[SubCategory] = [
    SubCategory(
        "MAJ", "Major Projects", "Major", "Capital Projects", True, 1, 80,
        _mix(0.45, 0.20, 0.07, 0.28), 0.25,
        {"LAB-LABOURER": 0.30, "LAB-OPERATOR": 0.30, "LAB-PLUMBER": 0.25, "LAB-CRANE": 0.15},
        {"MAT-LINEPIPE": 0.70, "MAT-VALVES": 0.15, "MAT-FITTINGS": 0.15},
        sourcing_weeks=26, mobilization_weeks=12,
        notes="Mainline construction spreads for large pipeline projects.",
    ),
    SubCategory(
        "CORE", "Core Construction", "Core", "Capital Projects", True, 2, 60,
        _mix(0.50, 0.15, 0.05, 0.30), 0.20,
        {"LAB-PLUMBER": 0.35, "LAB-LABOURER": 0.25, "LAB-ELECTRICIAN": 0.20, "LAB-STEEL": 0.20},
        {"MAT-FITTINGS": 0.40, "MAT-VALVES": 0.40, "MAT-STEEL": 0.20},
        sourcing_weeks=16, mobilization_weeks=8,
        notes="Station and facility construction, smaller capital scopes.",
    ),
    SubCategory(
        "HDD", "Horizontal Directional Drilling", "HDD", "Capital Projects", False, 3, 75,
        _mix(0.35, 0.35, 0.12, 0.18), 0.30,
        {"LAB-OPERATOR": 0.60, "LAB-LABOURER": 0.40},
        {"MAT-LINEPIPE": 1.0},
        sourcing_weeks=14, mobilization_weeks=10,
        notes="Trenchless crossings of rivers, roads and wetlands.",
    ),
    SubCategory(
        "HOT", "Hot Tapping", "Hot Tap", "Capital Projects", True, 4, 85,
        _mix(0.45, 0.15, 0.05, 0.35), 0.40,
        {"LAB-PLUMBER": 0.70, "LAB-LABOURER": 0.30},
        {"MAT-FITTINGS": 0.70, "MAT-VALVES": 0.30},
        sourcing_weeks=10, mobilization_weeks=6,
        notes="Live-line tie-ins and line stops; few qualified specialists.",
    ),
    SubCategory(
        "ELEC", "Electrical Construction", "Electrical", "Capital Projects", True, 5, 65,
        _mix(0.55, 0.08, 0.03, 0.34), 0.35,
        {"LAB-ELECTRICIAN": 0.85, "LAB-LABOURER": 0.15},
        {"MAT-SWITCHGEAR": 0.40, "MAT-TRANSFORMER": 0.35, "MAT-CABLE": 0.25},
        sourcing_weeks=16, mobilization_weeks=8,
        notes="Station power, motor control and instrumentation installation.",
    ),
    SubCategory(
        "COMM", "Commissioning", "Commissioning", "Capital Projects", False, 6, 55,
        _mix(0.70, 0.10, 0.03, 0.17), 0.10,
        {"LAB-ELECTRICIAN": 0.50, "LAB-PLUMBER": 0.50},
        {"MAT-VALVES": 1.0},
        sourcing_weeks=10, mobilization_weeks=4,
        notes="Pre-commissioning, start-up and handover support.",
    ),
    SubCategory(
        "PMS", "Pipeline Maintenance Std", "Maint. Std", "Integrity & Maintenance", False, 7, 35,
        _mix(0.50, 0.25, 0.10, 0.15), 0.05,
        {"LAB-LABOURER": 0.50, "LAB-OPERATOR": 0.35, "LAB-TRUCK": 0.15},
        {"MAT-STEEL": 0.50, "MAT-COATINGS": 0.50},
        sourcing_weeks=12, mobilization_weeks=4, program_maturity=0.85,
        notes="Routine right-of-way and pipeline maintenance.",
    ),
    SubCategory(
        "CDIG", "Complex Digs", "Complex Digs", "Integrity & Maintenance", True, 8, 70,
        _mix(0.45, 0.28, 0.09, 0.18), 0.10,
        {"LAB-LABOURER": 0.40, "LAB-OPERATOR": 0.35, "LAB-CRANE": 0.10, "LAB-TRUCK": 0.15},
        {"MAT-STEEL": 0.60, "MAT-COATINGS": 0.40},
        sourcing_weeks=12, mobilization_weeks=6, program_maturity=0.65,
        notes="Deep or constrained excavations, often with sleeves or cut-outs.",
    ),
    SubCategory(
        "IDIG", "Integrity Digs", "Integrity Digs", "Integrity & Maintenance", True, 9, 45,
        _mix(0.50, 0.27, 0.11, 0.12), 0.05,
        {"LAB-LABOURER": 0.50, "LAB-OPERATOR": 0.35, "LAB-TRUCK": 0.15},
        {"MAT-COATINGS": 0.50, "MAT-STEEL": 0.50},
        sourcing_weeks=10, mobilization_weeks=4, program_maturity=0.80,
        notes="Investigative excavations driven by in-line inspection results.",
    ),
    SubCategory(
        "GEO", "Geohazards", "Geohazards", "Integrity & Maintenance", False, 10, 60,
        _mix(0.45, 0.35, 0.10, 0.10), 0.05,
        {"LAB-LABOURER": 0.50, "LAB-OPERATOR": 0.50},
        {"MAT-STEEL": 1.0},
        sourcing_weeks=12, mobilization_weeks=6, program_maturity=0.70,
        notes="Slope stabilization and ground-movement mitigation.",
    ),
    SubCategory(
        "HYD", "Hydrohazards", "Hydrohazards", "Integrity & Maintenance", False, 11, 60,
        _mix(0.45, 0.35, 0.10, 0.10), 0.05,
        {"LAB-LABOURER": 0.45, "LAB-OPERATOR": 0.45, "LAB-TRUCK": 0.10},
        {"MAT-STEEL": 1.0},
        sourcing_weeks=12, mobilization_weeks=6, program_maturity=0.70,
        notes="Water-crossing protection: scour, erosion and flood mitigation.",
    ),
    SubCategory(
        "TANK", "Tanks Maintenance, Cleaning, Mechanical Repair & Coatings", "Tanks", "Tanks", True, 12, 55,
        _mix(0.55, 0.12, 0.05, 0.28), 0.15,
        {"LAB-PAINTER": 0.30, "LAB-STEEL": 0.30, "LAB-PLUMBER": 0.20, "LAB-LABOURER": 0.20},
        {"MAT-COATINGS": 0.60, "MAT-STEEL": 0.40},
        sourcing_weeks=14, mobilization_weeks=6, program_maturity=0.75,
        notes="Tank outages: cleaning, inspection repairs, maintenance and coatings.",
    ),
]
SUBCAT_BY_ID = {s.id: s for s in SUBCATEGORIES}
CAPITAL_IDS = [s.id for s in SUBCATEGORIES if s.family == "Capital Projects"]
PROGRAM_IDS = [s.id for s in SUBCATEGORIES if s.family != "Capital Projects"]


def capacity_segment(cat: str) -> str | None:
    """Column that splits crew capacity into separate pools.

    Capital contractors move crews between regions for a project, so their capacity is one
    national pool. Programme crews work locally (split by region), and tank crews are
    specialised by service line.
    """
    if cat == "TANK":
        return "ServiceLine"
    return None if cat in CAPITAL_IDS else "RegionID"


@dataclass(frozen=True)
class OwnerRoles:
    """Made-up roles used as action owners (no personal names)."""
    by_family: dict[str, str] = field(default_factory=lambda: {
        "Capital Projects": "Category Manager, Capital Construction",
        "Integrity & Maintenance": "Category Manager, Integrity & Maintenance",
        "Tanks": "Category Lead, Tanks",
    })
    srm: str = "Supplier Relationship Manager"
    project: str = "Project Procurement Lead"
    contracts: str = "Contracts Specialist"


ROLES = OwnerRoles()
