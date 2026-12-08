"""Report pages for the cockpit, written as Power BI enhanced report format (PBIR) files.

The layout follows the brand guide: a dark header with the page title, a grey filter panel on the left when a page
has more than one slicer, Arial throughout, yellow visual titles, grey slicer titles and grey table headers.
Positions are pixels on a 1920 x 1080 page; content sits on a 12-column grid.
"""
from __future__ import annotations

import re
import shutil
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from tools.model import MEASURES, lineage
from tools.pbir import (BASE_THEME, PBIR_SCHEMA, PLATFORM_SCHEMA, REPORT_SETTINGS, THEME_SCHEMA, VERSION_AT_IMPORT, L,
                        LInt, agg, col, color, color_by, filter_compare, filter_in, filter_top_n, image_value, meas, obj,
                        paragraph, proj, query, schema, sel_all_points, sel_category, sel_cells, sel_field, text_run,
                        visual, write_json)

# ============================================================================= brand
YELLOW, GREY, SLATE, STEEL, DARK = "#FFB81C", "#555555", "#97999B", "#D0D0CE", "#353535"
WHITE, BLACK, TEXT, PANEL, RULE, ALT_ROW = "#FFFFFF", "#000000", "#333333", "#EAEAED", "#CCCCCC", "#FAFAFA"
OCEAN, MINT, LEAF, MOSS, SKY = "#007DBA", "#3CDBC0", "#6CC24A", "#4A773C", "#59CBE8"
DUSK, PLUM, CLEMENTINE, CHERRY = "#5D538B", "#720062", "#FF6900", "#C8102E"
DATA_COLORS = [YELLOW, GREY, SLATE, OCEAN, MINT, LEAF, CLEMENTINE, CHERRY, SKY, DUSK, MOSS, PLUM]

BANDS = [("Critical", "70 and up", CHERRY), ("High", "55 to 70", CLEMENTINE), ("Medium", "40 to 55", YELLOW),
         ("Low", "below 40", LEAF)]
DIMENSION_COLORS = {"Market": YELLOW, "Schedule": GREY, "Supply Chain": SLATE, "Quality": OCEAN, "Engineering": MINT}
SERVICE_LINE_COLORS = {"Coatings": YELLOW, "Cleaning": GREY, "Maintenance": SLATE, "Mechanical Repair": OCEAN}
ACTION_STATUS_COLORS = {"Open": CLEMENTINE, "In progress": OCEAN, "Done": MOSS}
DIG_STATUS_COLORS = {"Completed": SLATE, "Planned": YELLOW, "Deferred": CHERRY}

THEME_FILE = "CockpitTheme.json"
BRAND_FILES = {"filters": "background_filters.gif", "nofilters": "background_nofilters.gif"}

# ============================================================================= geometry
PAGE_W, PAGE_H = 1920, 1080
HEADER_H = 83                 # dark header band of the background
STRIP_END = 113               # yellow "Filters" strip under the header (filters background)
PANEL_W = 276                 # grey filter panel (filters background)
GUTTER = 16
TOP, BOTTOM = 99, 1064        # content rows
SLICER_X, SLICER_W, SLICER_TOP = 12, 252, 125
SLICER_BAR = "#B3B3B3"        # slicer header bar
SLICER_HEAD = 22              # header bar at 9pt (renders about 16px)
SLICER_ROW = 24               # one list item at 9pt with 4px item padding (measured in Desktop)
SLICER_DROPDOWN = 40          # the closed dropdown box
SLICER_PAD = 8
KPI_H = 104
ROW2 = TOP + KPI_H + GUTTER   # first row under the KPI cards
NAME_RE = re.compile(r"^[\w-]+$")


@dataclass(frozen=True)
class Grid:
    """12 columns between x0 and x1 with 16 px gutters."""
    x0: int
    x1: int

    @property
    def cw(self) -> float:
        return (self.x1 - self.x0 - 11 * GUTTER) / 12

    def box(self, col0: int, span: int, y: int, h: int) -> tuple[int, int, int, int]:
        x = self.x0 + col0 * (self.cw + GUTTER)
        return round(x), y, round(span * self.cw + (span - 1) * GUTTER), h


PANEL_GRID = Grid(PANEL_W + GUTTER, PAGE_W - GUTTER)
FULL_GRID = Grid(GUTTER, PAGE_W - GUTTER)


@dataclass
class Page:
    name: str          # folder name
    tab: str           # page tab name
    title: str         # header title
    subtitle: str
    panel: bool        # filter panel on the left (filters background)
    filters: list = field(default_factory=list)
    visuals: list = field(default_factory=list)

    @property
    def grid(self) -> Grid:
        return PANEL_GRID if self.panel else FULL_GRID

    def fid(self, stem: str) -> str:
        """Filter names must be unique across the report."""
        return f"{self.name}_{stem}"

    def add(self, name: str, vtype: str, pos, **kw) -> dict:
        x, y, w, h = (int(round(v)) for v in pos)
        if not NAME_RE.match(name) or len(name) > 50:
            raise ValueError(f"bad visual name {name!r}")
        if any(v["name"] == name for v in self.visuals):
            raise ValueError(f"duplicate visual {name} on {self.name}")
        if min(x, y, w, h) < 0 or x + w > PAGE_W or y + h > PAGE_H:
            raise ValueError(f"{self.name}/{name} is off the page: {(x, y, w, h)}")
        z = (len(self.visuals) + 1) * 1000
        v = visual(name, vtype, (x, y, w, h), z=z, tab=z, **kw)
        self.visuals.append(v)
        return v


@dataclass
class Ctx:
    brand: bool                    # brand backgrounds available (they carry the logo and the "Filters" label)
    backgrounds: dict[str, str]    # "filters" / "nofilters" -> registered resource name


# ============================================================================= fields
def m(name: str) -> dict:
    return meas(MEASURES, name)


def c(table: str, column: str) -> dict:
    return col(table, column)


SHORT = c("DimCategory", "ShortName")
FAMILY = c("DimCategory", "Family")
MONTH_SHORT = c("DimMonth", "MonthShort")
QUARTER = c("DimMonth", "Quarter")
DIMENSION = c("DimDimension", "Dimension")
CONTRACTOR = c("DimContractor", "ContractorName")
SERVICE_LINE = c("DimServiceLine", "ServiceLine")
INDICATOR = c("DimIndicator", "ShortName")
OPEN_STATUSES = ["Not started", "RFP issued", "Evaluating"]


# ============================================================================= formatting
FONT = {"fontFamily": L("Arial"), "fontSize": L(9)}


def frame(title: str | None = None, subtitle: str | None = None, *, background: bool = True) -> dict:
    """Container formatting: brand title (bold yellow 10pt, left), white background, no border or shadow."""
    cont = {"title": [obj({"show": L(True), "text": L(title), "fontColor": color(YELLOW), "fontSize": L(10),
                           "bold": L(True), "alignment": L("left"), "fontFamily": L("Arial")})]
            if title else [obj({"show": L(False)})]}
    # without a subtitle, switch it off: otherwise Power BI shows an automatic one ("Actions by OwnerRole and ...")
    cont["subTitle"] = [obj({"show": L(True), "text": L(subtitle), "fontColor": color(GREY), "fontSize": L(9),
                             "fontFamily": L("Arial")}) if subtitle else obj({"show": L(False)})]
    cont["background"] = [obj({"show": L(True), "color": color(WHITE), "transparency": L(0)}
                              if background else {"show": L(False)})]
    cont["border"] = [obj({"show": L(False)})]
    cont["dropShadow"] = [obj({"show": L(False)})]
    return cont


def axis(*, show: bool = True, title: str | None = None) -> dict:
    p = {"show": L(show), "labelColor": color(GREY), **FONT, "showAxisTitle": L(bool(title))}
    if title:
        p.update({"titleText": L(title), "titleColor": color(GREY), "titleFontSize": L(9),
                  "titleFontFamily": L("Arial")})
    return p


def chart_objects(*, legend: str | None = None, labels: dict | None = None, x_title: str | None = None,
                  y_title: str | None = None, y_show: bool = True, y_grid: bool = True,
                  colors: list | None = None, extra: dict | None = None) -> dict:
    o = {"categoryAxis": [obj(axis(title=x_title))],
         "valueAxis": [obj({**axis(show=y_show, title=y_title), "gridlineShow": L(y_grid),
                            "gridlineColor": color("#E6E6E6")})],
         "legend": [obj({"show": L(True), "position": L(legend), "labelColor": color(GREY), **FONT,
                         "showTitle": L(False)} if legend else {"show": L(False)})]}
    if labels is not None:
        o["labels"] = [obj({"show": L(True), "color": color(BLACK), **FONT, **labels})]
    if colors:
        o["dataPoint"] = colors
    if extra:
        o.update(extra)
    return o


def series_colors(fld: dict, mapping: dict[str, str]) -> list:
    """One colour per legend value."""
    return [obj({"fill": color(hex_code)}, sel_category(fld, value)) for value, hex_code in mapping.items()]


def measure_colors(mapping: list[tuple[dict, str]]) -> list:
    """One colour per measure (series of a line or column chart)."""
    return [obj({"fill": color(hex_code)}, sel_field(f)) for f, hex_code in mapping]


def rule_colors(measure: str) -> list:
    """Bar colours from a measure that returns a hex code."""
    return [obj({"fill": color_by(m(measure))}, sel_all_points())]


def single_color(hex_code: str) -> list:
    return [obj({"fill": color(hex_code)})]


def table_objects(*, wrap: bool = False, widths=(), cf=(), units=(), url_icon: bool = False) -> dict:
    """Brand table: grey header with black text, white and #FAFAFA rows, 1px #CCCCCC grid, no totals.
    cf = [(field, "backColor" | "fontColor", colour measure)]; widths = [(field, px)];
    units = [(field, display units, decimals)]."""
    o = {"columnHeaders": [obj({"backColor": color(SLATE), "fontColor": color(BLACK), **FONT, "bold": L(True),
                                "wordWrap": L(True)})],
         "values": [obj({"backColorPrimary": color(WHITE), "backColorSecondary": color(ALT_ROW),
                         "fontColorPrimary": color(BLACK), "fontColorSecondary": color(BLACK), **FONT,
                         "wordWrap": L(wrap), "urlIcon": L(url_icon)})],
         "grid": [obj({"gridHorizontal": L(True), "gridHorizontalColor": color(RULE), "gridHorizontalWeight": L(1),
                       "gridVertical": L(True), "gridVerticalColor": color(RULE), "gridVerticalWeight": L(1),
                       "outlineColor": color(RULE), "rowPadding": L(3)})],
         "total": [obj({"totals": L(False)})],
         "actionButtonSection": [obj({"show": L(False)})]}   # the base theme's "Filter (n)" button
    for f, prop, measure in cf:
        o["values"].append(obj({prop: color_by(m(measure))}, sel_cells(f)))
    if widths:
        o["columnWidth"] = [obj({"value": L(px)}, sel_field(f)) for f, px in widths]
    if units:
        o["columnFormatting"] = [obj({"labelDisplayUnits": L(u), "labelPrecision": LInt(d)}, sel_field(f))
                                 for f, u, d in units]
    return o


def matrix_objects(cf=()) -> dict:
    """Brand matrix: #555555 row and column headers, yellow outline, no subtotals."""
    hdr = {"backColor": color(GREY), "fontColor": color(WHITE), **FONT}
    o = {"columnHeaders": [obj({**hdr, "bold": L(True)})],
         "rowHeaders": [obj(hdr)],
         "values": [obj({"backColorPrimary": color(WHITE), "backColorSecondary": color(ALT_ROW),
                         "fontColorPrimary": color(BLACK), "fontColorSecondary": color(BLACK), **FONT})],
         "grid": [obj({"outlineColor": color(YELLOW), "outlineWeight": L(1), "gridHorizontal": L(True),
                       "gridHorizontalColor": color(RULE), "gridVertical": L(True), "gridVerticalColor": color(RULE),
                       "rowPadding": L(3)})],
         "subTotals": [obj({"rowSubtotals": L(False), "columnSubtotals": L(False)})],
         "actionButtonSection": [obj({"show": L(False)})]}
    for f, prop, measure in cf:
        o["values"].append(obj({prop: color_by(m(measure))}, sel_cells(f)))
    return o


# ============================================================================= visual builders
def textbox(p: Page, name: str, pos, paragraphs: list, *, background: str | None = None) -> None:
    cont = {"title": [obj({"show": L(False)})],
            "background": [obj({"show": L(True), "color": color(background), "transparency": L(0)}
                               if background else {"show": L(False)})],
            "border": [obj({"show": L(False)})], "dropShadow": [obj({"show": L(False)})]}
    p.add(name, "textbox", pos, objects={"general": [obj({"paragraphs": paragraphs})]}, container=cont)


def bullet(*runs: dict) -> dict:
    return {"textRuns": list(runs), "listType": "bullet"}


def text_card(p: Page, name: str, measure: str, pos, *, size: float = 10, color_hex: str = WHITE,
              bold: bool = False) -> None:
    """A card showing a text measure (no title, no background, no padding: the base theme pads 14-16px)."""
    objects = {"labels": [obj({"color": color(color_hex), "fontSize": L(size), "fontFamily": L("Arial"),
                               "bold": L(bold)})],
               "categoryLabels": [obj({"show": L(False)})], "wordWrap": [obj({"show": L(True)})]}
    cont = frame(background=False)
    cont["padding"] = [obj({side: L(0) for side in ("top", "bottom", "left", "right")})]
    p.add(name, "card", pos, q=query({"Values": [proj(m(measure))]}), objects=objects, container=cont)


@dataclass
class Kpi:
    name: str
    measure: str
    title: str
    subtitle: str = ""
    units: float = 1          # display units: 0 auto, 1 none, 1e3 thousands, 1e6 millions
    decimals: int | None = None
    filters: list | None = None


def kpi_row(p: Page, kpis: list[Kpi], y: int = TOP, h: int = KPI_H) -> None:
    span = 12 // len(kpis)
    for i, k in enumerate(kpis):
        labels = {"color": color(BLACK), "fontSize": L(20), "fontFamily": L("Arial"), "bold": L(True),
                  "labelDisplayUnits": L(k.units)}
        if k.decimals is not None:
            labels["labelPrecision"] = LInt(k.decimals)
        p.add(k.name, "card", p.grid.box(i * span, span, y, h), q=query({"Values": [proj(m(k.measure))]}),
              objects={"labels": [obj(labels)], "categoryLabels": [obj({"show": L(False)})]},
              container=frame(k.title, k.subtitle or None), filters=k.filters)


def slicer(p: Page, name: str, fld: dict, title: str, pos, *, mode: str = "Basic", single: bool = False,
           tiles: bool = False, default: list | None = None) -> None:
    """Brand slicer: a #B3B3B3 header bar with dark bold 9pt text (the slicer header, which pads its text and
    carries the clear-selection button), items #333333 9pt, no background or border.

    A hidden visual filter drops the (Blank) item Power BI adds to a dimension when a fact table has rows
    without that key (non-tank rows have no service line, unassigned scopes no contractor)."""
    general = {"orientation": L(1 if tiles else 0)}
    if default:
        general["filter"] = {"filter": filter_in("default", fld, default)["filter"]}
    selection = {"selectAllCheckboxEnabled": L(False)}
    if single:
        selection["strictSingleSelect"] = L(True)
    items = {"fontColor": color(TEXT), "textSize": L(9), "fontFamily": L("Arial"), "padding": L(4)}
    if tiles:
        items["background"] = color(WHITE)
        general["outlineColor"] = color("#F2F2F2")
    head = {"show": L(True), "text": L(title), "fontColor": color(DARK), "background": color(SLICER_BAR),
            "textSize": L(9), "fontFamily": L("Arial"), "bold": L(True)}
    objects = {"data": [obj({"mode": L(mode)})], "general": [obj(general)], "selection": [obj(selection)],
               "header": [obj(head)], "items": [obj(items)]}
    cont = {"title": [obj({"show": L(False)})], "background": [obj({"show": L(False)})],
            "border": [obj({"show": L(False)})], "dropShadow": [obj({"show": L(False)})]}
    p.add(name, "slicer", pos, q=query({"Values": [proj(fld, active=True, name=title)]}, [(fld, "Ascending")]),
          objects=objects, container=cont, filters=[not_blank(p, f"{name}_nonblank", fld)])


def slicer_height(n: int | None) -> int:
    """Height of a list slicer with n items, or of a dropdown (n None)."""
    return SLICER_HEAD + (SLICER_DROPDOWN if n is None else SLICER_ROW * n) + SLICER_PAD


def panel_slicers(p: Page, specs: list[tuple[str, dict, str, int | None]]) -> int:
    """Stack slicers in the filter panel. specs = (name, field, title, item count or None for a dropdown).
    Returns the next free y."""
    y = SLICER_TOP
    for name, fld, title, n in specs:
        h = slicer_height(n)
        slicer(p, name, fld, title, (SLICER_X, y, SLICER_W, h), mode="Dropdown" if n is None else "Basic")
        y += h + 14
    return y


def not_blank(p: Page, stem: str, fld: dict) -> dict:
    """Hidden visual filter: drop the (Blank) member of a dimension with optional keys."""
    return filter_in(p.fid(stem), fld, [None], exclude=True, hidden=True)


def chart(p: Page, name: str, vtype: str, title: str, pos, roles: dict, *, subtitle: str | None = None,
          sort=None, objects: dict | None = None, filters: list | None = None) -> None:
    p.add(name, vtype, pos, q=query(roles, sort), objects=objects, container=frame(title, subtitle), filters=filters)


def table(p: Page, name: str, title: str, pos, columns: list[tuple[dict, str]], *, subtitle: str | None = None,
          sort=None, cf=(), widths=(), units=(), wrap: bool = False, url_icon: bool = False,
          filters: list | None = None) -> None:
    projections = [proj(f, name=label) for f, label in columns]
    p.add(name, "tableEx", pos, q=query({"Values": projections}, sort),
          objects=table_objects(wrap=wrap, widths=widths, cf=cf, units=units, url_icon=url_icon),
          container=frame(title, subtitle), filters=filters)


def header(p: Page, ctx: Ctx) -> None:
    textbox(p, "hdr_title", (16, 4, 1060, 76),
            [paragraph(text_run(p.title, 20, WHITE, bold=True)), paragraph(text_run(p.subtitle, 10, STEEL))])
    text_card(p, "hdr_asof", "As Of", (1100, 22, 320, 40))
    textbox(p, "hdr_demo", (1436, 28, 240, 28),
            [paragraph(text_run("DEMO  ·  made-up data", 10, DARK, bold=True), align="center")],
            background=YELLOW)
    if p.panel and not ctx.brand:   # the brand background has "Filters" printed on the yellow strip
        textbox(p, "pnl_label", (4, HEADER_H + 1, 200, 28), [paragraph(text_run("Filters", 10, DARK, bold=True))])


# ---------------------------------------------------------------------------- shared filters
def snapshot_window(p: Page, stem: str) -> dict:
    return filter_in(p.fid(stem), c("DimMonth", "IsSnapshotWindow"), [True], hidden=True)


def next_24_months(p: Page, stem: str) -> dict:
    return filter_in(p.fid(stem), c("DimMonth", "Period"), ["Current", "Forecast"], hidden=True)


def months_from_as_of(p: Page, stem: str, lo: int, hi: int) -> dict:
    return filter_compare(p.fid(stem), c("DimMonth", "MonthsFromAsOf"), ">=", lo, integer=True, upper=("<=", hi),
                          hidden=True)


def money(f: dict, units: float = 1e6, decimals: int = 1) -> tuple[dict, float, int]:
    return f, units, decimals


# ============================================================================= pages
def page_pulse(ctx: Ctx) -> Page:
    p = Page("p1_pulse", "Construction Pulse", "Construction Pulse",
             "Risk across the 12 construction sub-categories, what is driving it and what to do next", panel=True)
    header(p, ctx)
    y = panel_slicers(p, [("slc_family", FAMILY, "Family", 3),
                          ("slc_priority", c("DimCategory", "Priority"), "Category priority", 2)])
    legend = [paragraph(text_run("Risk bands", 10, DARK, bold=True))]
    legend += [paragraph(text_run("■  ", 11, hex_code), text_run(f"{band}  ", 9, BLACK, bold=True),
                         text_run(rng, 9, GREY)) for band, rng, hex_code in BANDS]
    legend += [paragraph(text_run(" ", 6)), paragraph(text_run("Weights", 10, DARK, bold=True)),
               paragraph(text_run("Market 40%, Schedule 20%, Supply chain 15%, Quality 15%, Engineering 10%", 9,
                                  BLACK)),
               paragraph(text_run(" ", 6)),
               paragraph(text_run("Cost pressure is the 12-month change in the public price and wage indices of "
                                  "each sub-category's cost mix. Scores are recalculated monthly.", 9, GREY))]
    textbox(p, "pnl_legend", (SLICER_X, y + 10, SLICER_W, 330), legend)

    kpi_row(p, [
        Kpi("kpi_risk", "Portfolio Risk Score", "Portfolio risk score", "0-100, weighted by 24-month spend"),
        Kpi("kpi_high", "Categories High or Critical", "High or critical", "sub-categories scoring 55+"),
        Kpi("kpi_rising", "Categories Rising", "Rising fast", "up 5+ points in 3 months"),
        Kpi("kpi_pressure", "Cost Pressure", "Cost pressure", "12-month change in cost indices"),
        Kpi("kpi_uncommitted", "Uncommitted 24M", "Uncommitted spend", "next 24 months, not contracted", 0, 1),
        Kpi("kpi_actions", "Active Actions", "Active actions", "open and in progress"),
    ])
    g = p.grid
    score = m("Current Risk Score")
    dims = [("Market Score", "Market Color", "Market 40%"), ("Schedule Score", "Schedule Color", "Schedule 20%"),
            ("Supply Chain Score", "Supply Chain Color", "Supply chain 15%"),
            ("Quality Score", "Quality Color", "Quality 15%"),
            ("Engineering Score", "Engineering Color", "Engineering 10%")]
    table(p, "tbl_heat", "Risk by sub-category", g.box(0, 8, ROW2, 420),
          [(SHORT, "Sub-category"), (score, "Risk score"), (m("Current Band"), "Band"),
           (m("Risk Change 3m"), "3-month change"), *[(m(s), label) for s, _, label in dims],
           (m("Cost Pressure"), "Cost pressure"), (m("Value at Risk"), "Value at risk")],
          subtitle="Dimension scores 0-100, coloured by band. Value at risk = uncommitted 24-month spend x cost "
                   "pressure.",
          sort=[(score, "Descending")],
          cf=[(score, "backColor", "Risk Color"), *[(m(s), "backColor", colour) for s, colour, _ in dims]],
          units=[money(m("Value at Risk"))])
    chart(p, "line_trend", "lineChart", "Average risk score and cost pressure", g.box(8, 4, ROW2, 420),
          {"Category": [proj(MONTH_SHORT, active=True)], "Y": [proj(m("Risk Score"), name="Average risk score")],
           "Y2": [proj(m("Cost Pressure Trend"), name="Cost pressure")]},
          subtitle="Last 12 monthly snapshots", sort=[(MONTH_SHORT, "Ascending")],
          objects=chart_objects(legend="Top", colors=measure_colors([(m("Risk Score"), YELLOW),
                                                                       (m("Cost Pressure Trend"), GREY)])),
          filters=[snapshot_window(p, "trend_window")])
    y3 = ROW2 + 420 + GUTTER
    chart(p, "bar_market_moves", "clusteredBarChart", "Biggest market moves in the cost mix",
          g.box(0, 4, y3, BOTTOM - y3),
          {"Category": [proj(INDICATOR, active=True)], "Y": [proj(m("Driver Change"), name="12-month change")]},
          subtitle="Public indices behind the selected sub-categories",
          sort=[(m("Driver Change"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Indicator Color")),
          filters=[filter_top_n(p.fid("top_moves"), INDICATOR, m("Driver Change"), 10)])
    act = "FactAction"
    table(p, "tbl_actions", "Active actions", g.box(4, 8, y3, BOTTOM - y3),
          [(c(act, "ActionID"), "ID"), (SHORT, "Sub-category"), (c(act, "Title"), "Action"),
           (c(act, "OwnerRole"), "Owner"), (c(act, "Priority"), "Priority"), (c(act, "Status"), "Status"),
           (c(act, "DueDate"), "Due"), (m("Value at Stake"), "Value")],
          subtitle="Raised by the rules from the evidence; see the Action Tracker for detail",
          sort=[(c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")],
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "Status"), "fontColor", "Status Color"),
              (c(act, "DueDate"), "fontColor", "Due Color")],
          widths=[(c(act, "Title"), 330)], units=[money(m("Value at Stake"))],
          filters=[filter_in(p.fid("active_only"), c(act, "Status"), ["Open", "In progress"])])
    return p


def page_deep_dive(ctx: Ctx) -> Page:
    p = Page("p2_deep_dive", "Deep Dive", "Sub-category Deep Dive",
             "Why a sub-category scores what it does, the evidence behind it and the actions raised", panel=False)
    header(p, ctx)
    g = p.grid
    slicer(p, "slc_category", SHORT, "Sub-category", (GUTTER, TOP, PAGE_W - 2 * GUTTER, 70), single=True,
           tiles=True, default=["Hot Tap"])
    text_card(p, "card_title", "Deep Dive Title", (GUTTER, TOP + 74, PAGE_W - 2 * GUTTER, 48), size=14,
              color_hex=DARK, bold=True)
    kpi_y = TOP + 126
    kpi_row(p, [
        Kpi("kpi_score", "Current Risk Score", "Risk score", "0-100, current"),
        Kpi("kpi_pressure", "Cost Pressure", "Cost pressure", "12-month change in the cost mix"),
        Kpi("kpi_var", "Value at Risk", "Value at risk", "uncommitted 24M x cost pressure", 1e6, 1),
        Kpi("kpi_load", "Tightest Pool Load", "Peak crew load", "busiest 3 months, tightest pool"),
        Kpi("kpi_top", "Top Contractor Share", "Largest contractor share", "of last-12-month spend"),
        Kpi("kpi_actions", "Active Actions", "Active actions", "open and in progress"),
    ], y=kpi_y, h=100)
    ya, ha = kpi_y + 100 + GUTTER, 400
    chart(p, "bar_buildup", "clusteredBarChart", "Score build-up", g.box(0, 3, ya, ha),
          {"Category": [proj(DIMENSION, active=True)], "Y": [proj(m("Weighted Points"), name="Points")],
           "Tooltips": [proj(m("Current Dimension Score"), name="Dimension score"),
                        proj(m("Points Change 3m"), name="Change in 3 months")]},
          subtitle="Points each dimension adds (score x weight), coloured by band",
          sort=[(m("Weighted Points"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Dimension Color")))
    ex = "FactExplanation"
    table(p, "tbl_explanation", "Why the score is what it is", g.box(3, 6, ya, ha),
          [(c(ex, "Section"), "Topic"), (c(ex, "Text"), "Explanation"), (c(ex, "Evidence"), "Evidence")],
          sort=[(c(ex, "Section"), "Ascending")], wrap=True,
          widths=[(c(ex, "Section"), 90), (c(ex, "Text"), 600), (c(ex, "Evidence"), 150)])
    chart(p, "bar_drivers", "clusteredBarChart", "What drives cost pressure", g.box(9, 3, ya, ha),
          {"Category": [proj(INDICATOR, active=True)], "Y": [proj(m("Driver Contribution"), name="Contribution")],
           "Tooltips": [proj(m("Driver Change"), name="12-month change"), proj(m("Driver Weight"), name="Weight")]},
          subtitle="Weight in the cost mix x 12-month change",
          sort=[(m("Driver Contribution"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Indicator Color")))
    yb = ya + ha + GUTTER
    hb = BOTTOM - yb
    chart(p, "col_points_trend", "columnChart", "Score trend by dimension", g.box(0, 4, yb, hb),
          {"Category": [proj(MONTH_SHORT, active=True)], "Series": [proj(DIMENSION)],
           "Y": [proj(m("Weighted Points Trend"), name="Points")]},
          subtitle="Weighted points, last 12 monthly snapshots", sort=[(MONTH_SHORT, "Ascending")],
          objects=chart_objects(legend="Top", colors=series_colors(DIMENSION, DIMENSION_COLORS)),
          filters=[snapshot_window(p, "trend_window")])
    chart(p, "line_crews", "lineChart", "Crews needed vs crews available", g.box(4, 4, yb, hb),
          {"Category": [proj(MONTH_SHORT, active=True)],
           "Y": [proj(m("Crew Demand"), name="Crews needed"), proj(m("Crews Available"), name="Crews available")]},
          subtitle="Next 24 months, all qualified contractors", sort=[(MONTH_SHORT, "Ascending")],
          objects=chart_objects(legend="Top", colors=measure_colors([(m("Crew Demand"), YELLOW),
                                                                       (m("Crews Available"), GREY)])),
          filters=[next_24_months(p, "crews_window")])
    act = "FactAction"
    table(p, "tbl_actions", "Active actions", g.box(8, 4, yb, hb),
          [(c(act, "Title"), "Action"), (c(act, "Priority"), "Priority"), (c(act, "Status"), "Status"),
           (c(act, "DueDate"), "Due"), (m("Value at Stake"), "Value")],
          sort=[(c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")], wrap=True,
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "Status"), "fontColor", "Status Color"),
              (c(act, "DueDate"), "fontColor", "Due Color")],
          widths=[(c(act, "Title"), 250)], units=[money(m("Value at Stake"))],
          filters=[filter_in(p.fid("active_only"), c(act, "Status"), ["Open", "In progress"])])
    return p


def page_capital(ctx: Ctx) -> Page:
    p = Page("p3_capital", "Capital Projects", "Capital Projects",
             "Awards running out of float, long-lead orders coming due and thin bidding", panel=True,
             filters=[filter_in("p3_capital_family", FAMILY, ["Capital Projects"], locked=True)])
    header(p, ctx)
    panel_slicers(p, [("slc_category", SHORT, "Sub-category", 6),
                      ("slc_project", c("DimProject", "ProjectName"), "Project", None),
                      ("slc_region", c("DimRegion", "RegionName"), "Region", None)])
    kpi_row(p, [
        Kpi("kpi_open", "Open Scopes", "Open scopes", "not yet awarded"),
        Kpi("kpi_at_risk", "Scopes at Risk", "Scopes at risk", "under 2 weeks of float"),
        Kpi("kpi_open_value", "Open Scope Value", "Open scope value", "not yet awarded", 0, 1),
        Kpi("kpi_ll", "Long-Lead at Risk", "Long-lead orders at risk", "due within 8 weeks or overdue"),
        Kpi("kpi_ll_value", "Long-Lead Value at Risk", "Long-lead value at risk", "not yet ordered", 1e6, 1),
        Kpi("kpi_thin", "Thin-Bid Events", "Thin-bid events", "live events with 2 bids or fewer"),
    ])
    g = p.grid
    sc = "FactScope"
    slack = m("Min Slack (weeks)")
    open_scopes = filter_in(p.fid("float_open"), c(sc, "Status"), OPEN_STATUSES, hidden=True)
    chart(p, "bar_float", "clusteredBarChart", "Open scopes with the least float", g.box(0, 5, ROW2, 420),
          {"Category": [proj(c(sc, "ScopeName"), active=True)], "Y": [proj(slack, name="Float (weeks)")]},
          subtitle="Weeks left to source and mobilize before the need-by date; under 2 weeks is late",
          sort=[(slack, "Ascending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Slack Color")),
          filters=[open_scopes,
                   filter_compare(p.fid("float_horizon"), c(sc, "WeeksToNeedBy"), "<=", 104, hidden=True),
                   filter_top_n(p.fid("float_bottom"), c(sc, "ScopeName"), slack, 12, top=False)])
    table(p, "tbl_scopes", "Open scopes", g.box(5, 7, ROW2, 420),
          [(c(sc, "ScopeName"), "Scope"), (SHORT, "Sub-category"), (c(sc, "Status"), "Status"),
           (c(sc, "NeedByDate"), "Needed on site"), (m("Open Scope Value"), "Value"), (slack, "Float (weeks)"),
           (m("Engineering Maturity"), "Engineering complete")],
          subtitle="Sorted by float, least first",
          sort=[(slack, "Ascending")], cf=[(slack, "backColor", "Slack Color")],
          units=[money(m("Open Scope Value"))],
          filters=[filter_in(p.fid("scopes_open"), c(sc, "Status"), OPEN_STATUSES)])
    y3 = ROW2 + 420 + GUTTER
    ll = "FactLongLead"
    ll_value = agg(c(ll, "ValueCAD"), "Sum")
    table(p, "tbl_long_lead", "Long-lead equipment not yet ordered", g.box(0, 7, y3, BOTTOM - y3),
          [(c(ll, "ItemID"), "ID"), (c(ll, "Item"), "Item"), (c("DimProject", "ProjectName"), "Project"),
           (c(ll, "OrderByDate"), "Order by"), (c(ll, "LeadTimeWeeks"), "Lead time (weeks)"),
           (c(ll, "RequiredOnSiteDate"), "Needed on site"), (ll_value, "Value"), (c(ll, "OrderFlag"), "Flag")],
          subtitle="Order-by date = on-site date minus lead time",
          sort=[(c(ll, "OrderByDate"), "Ascending")], cf=[(c(ll, "OrderFlag"), "backColor", "Order Flag Color")],
          units=[money(ll_value)],
          filters=[filter_in(p.fid("ll_not_ordered"), c(ll, "Status"), ["Not ordered"])])
    se = "FactSourcing"
    table(p, "tbl_sourcing", "Sourcing events, last 12 months", g.box(7, 5, y3, BOTTOM - y3),
          [(c(se, "EventID"), "Event"), (SHORT, "Sub-category"), (c(se, "Status"), "Status"),
           (agg(c(se, "Invited"), "Sum"), "Invited"), (agg(c(se, "Responded"), "Sum"), "Bids"),
           (m("Bid Turnout"), "Turnout")],
          subtitle="Lowest turnout first",
          sort=[(m("Bid Turnout"), "Ascending")], cf=[(m("Bid Turnout"), "backColor", "Turnout Color")],
          filters=[months_from_as_of(p, "events_window", -12, 0)])
    return p


def page_tanks(ctx: Ctx) -> Page:
    p = Page("p4_tanks", "Tanks", "Tanks Program",
             "Tank outage workload by service line, crew capacity, contractor concentration and MSA renewals",
             panel=True, filters=[filter_in("p4_tanks_category", c("DimCategory", "CategoryID"), ["TANK"],
                                            locked=True)])
    header(p, ctx)
    panel_slicers(p, [("slc_service_line", SERVICE_LINE, "Service line", 4),
                      ("slc_terminal", c("DimTerminal", "TerminalName"), "Terminal", 6)])
    kpi_row(p, [
        Kpi("kpi_score", "Current Risk Score", "Tank risk score", "0-100, current"),
        Kpi("kpi_outages", "Outages Next 12M", "Outages, next 12 months", "tank outages starting"),
        Kpi("kpi_unassigned", "Unassigned Lines Next 12M", "Unassigned scope lines", "next 12 months, no contractor"),
        Kpi("kpi_load", "Tightest Pool Load", "Tightest service line", "busiest 3 months vs crews available"),
        Kpi("kpi_top", "Top Contractor Share", "Largest contractor share", "per service line, last 12 months"),
        Kpi("kpi_msas", "MSAs Expiring 12M", "MSAs expiring", "next 12 months"),
    ])
    g = p.grid
    h2 = 410
    chart(p, "line_load", "lineChart", "Crew load by service line", g.box(0, 7, ROW2, h2),
          {"Category": [proj(MONTH_SHORT, active=True)], "Series": [proj(SERVICE_LINE)],
           "Y": [proj(m("Crew Load"), name="Crew load")]},
          subtitle="Crews needed as a share of crews available, next 24 months; above 100% the work cannot all "
                   "be crewed",
          sort=[(MONTH_SHORT, "Ascending")],
          objects=chart_objects(legend="Top", colors=series_colors(SERVICE_LINE, SERVICE_LINE_COLORS)),
          filters=[next_24_months(p, "load_window"), not_blank(p, "load_nonblank", SERVICE_LINE)])
    chart(p, "col_outages", "columnChart", "Outage scope lines by quarter", g.box(7, 5, ROW2, h2),
          {"Category": [proj(QUARTER, active=True)], "Series": [proj(SERVICE_LINE)],
           "Y": [proj(m("Outage Scope Lines"), name="Scope lines")]},
          subtitle="Next 24 months, by service line", sort=[(QUARTER, "Ascending")],
          objects=chart_objects(legend="Top", colors=series_colors(SERVICE_LINE, SERVICE_LINE_COLORS)),
          filters=[months_from_as_of(p, "outage_window", 0, 23), not_blank(p, "outage_nonblank", SERVICE_LINE)])
    y3 = ROW2 + h2 + GUTTER
    chart(p, "bar_share", "hundredPercentStackedBarChart", "Share of spend by service line",
          g.box(0, 5, y3, BOTTOM - y3),
          {"Category": [proj(SERVICE_LINE, active=True)], "Series": [proj(CONTRACTOR)],
           "Y": [proj(m("Spend L12M"), name="Spend, last 12 months")]},
          subtitle="Last 12 months; one contractor above 60% is a concentration risk",
          objects=chart_objects(legend="Bottom"))
    k = "FactContract"
    spend = agg(c(k, "Last12mSpendCAD"), "Sum")
    table(p, "tbl_msas", "Tank MSAs", g.box(5, 7, y3, BOTTOM - y3),
          [(c(k, "ContractID"), "Contract"), (CONTRACTOR, "Contractor"), (c(k, "ServiceLine"), "Service line"),
           (c(k, "PricingType"), "Pricing"), (c(k, "ExpiryDate"), "Expires"), (m("Months to Expiry"), "Months left"),
           (agg(c(k, "ShareOfWallet"), "Avg"), "Share of wallet"), (spend, "Spend, last 12 months")],
          subtitle="Active master services agreements, soonest expiry first",
          sort=[(m("Months to Expiry"), "Ascending")], cf=[(m("Months to Expiry"), "backColor", "Expiry Color")],
          units=[money(spend)],
          filters=[filter_in(p.fid("msa_type"), c(k, "ContractType"), ["Master services agreement"], hidden=True),
                   filter_in(p.fid("msa_status"), c(k, "Status"), ["Active", "Expiring within 6 months"])])
    return p


def page_digs(ctx: Ctx) -> Page:
    p = Page("p5_digs", "Digs", "Dig Program",
             "Integrity and complex digs: regional crew load, dig volumes and contractor performance", panel=True,
             filters=[filter_in("p5_digs_category", c("DimCategory", "CategoryID"), ["CDIG", "IDIG"], locked=True)])
    header(p, ctx)
    panel_slicers(p, [("slc_dig_type", SHORT, "Dig type", 2),
                      ("slc_region", c("DimRegion", "RegionName"), "Region", 7)])
    next_12 = filter_in(p.fid("avg_cost_window"), c("DimMonth", "IsNext12Months"), [True], hidden=True)
    kpi_row(p, [
        Kpi("kpi_digs", "Digs Next 12M", "Digs, next 12 months", "planned"),
        Kpi("kpi_uncommitted", "Uncommitted Digs Next 12M", "Uncommitted digs", "next 12 months, no contract"),
        Kpi("kpi_deferred", "Deferred Digs", "Deferred digs", "moved out of their window"),
        Kpi("kpi_avg_cost", "Avg Cost per Dig", "Average cost per dig", "next 12 months", 1e3, 0, [next_12]),
        Kpi("kpi_load", "Max Pool Load", "Peak regional crew load", "busiest 3 months, tightest region"),
        Kpi("kpi_actions", "Active Actions", "Active actions", "open and in progress"),
    ])
    g = p.grid
    h2 = 330
    chart(p, "mtx_load", "pivotTable", "Dig crew load by region", g.box(0, 12, ROW2, h2),
          {"Rows": [proj(c("DimRegion", "RegionName"), active=True, name="Region")],
           "Columns": [proj(MONTH_SHORT, active=True)],
           "Values": [proj(m("Crew Load"), name="Crew load")]},
          subtitle="Crews needed as a share of crews available, next 24 months. Red 100%+, orange 85%+, "
                   "yellow 70%+",
          objects=matrix_objects(cf=[(m("Crew Load"), "backColor", "Load Color")]),
          filters=[next_24_months(p, "load_window")])
    y3 = ROW2 + h2 + GUTTER
    dig_status = c("FactDig", "Status")
    chart(p, "col_status", "columnChart", "Digs by quarter and status", g.box(0, 6, y3, BOTTOM - y3),
          {"Category": [proj(QUARTER, active=True)], "Series": [proj(dig_status)],
           "Y": [proj(m("Digs"), name="Digs")]},
          subtitle="Last 12 months and next 24", sort=[(QUARTER, "Ascending")],
          objects=chart_objects(legend="Top", colors=series_colors(dig_status, DIG_STATUS_COLORS)),
          filters=[months_from_as_of(p, "status_window", -12, 23)])
    perf = [(m("On-Time % L4Q"), "On-time", "On-Time Color"), (m("NCRs per $1M L4Q"), "NCRs per $1M", "NCR Color"),
            (m("Performance Score L4Q"), "Score", "Performance Color")]
    table(p, "tbl_contractors", "Dig contractors", g.box(6, 6, y3, BOTTOM - y3),
          [(CONTRACTOR, "Contractor"), (m("Spend L12M"), "Spend, last 12 months"),
           (m("Share of Spend L12M"), "Share"), perf[0][:2], perf[1][:2], (m("TRIF L4Q"), "TRIF"), perf[2][:2]],
          subtitle="Delivery, quality and safety over the last four quarters",
          sort=[(m("Spend L12M"), "Descending")], cf=[(f, "backColor", colour) for f, _, colour in perf],
          units=[money(m("Spend L12M"))])
    return p


def page_contractors(ctx: Ctx) -> Page:
    p = Page("p6_contractors", "Contractors", "Contractor Early Warning",
             "Delivery, quality and safety trends, spend concentration and contracts coming up for renewal",
             panel=True)
    header(p, ctx)
    panel_slicers(p, [("slc_family", FAMILY, "Family", 3), ("slc_category", SHORT, "Sub-category", 12),
                      ("slc_size", c("DimContractor", "SizeTier"), "Contractor size", 3)])
    kpi_row(p, [
        Kpi("kpi_active", "Active Contractors", "Active contractors", "spend in the last 12 months"),
        Kpi("kpi_ontime", "Contractors Below 85% On-Time", "Below 85% on time", "last four quarters"),
        Kpi("kpi_ncr", "Contractors NCR Above 1.5", "Over 1.5 NCRs per $1M", "last four quarters"),
        Kpi("kpi_msas", "MSAs Expiring 12M", "MSAs expiring", "next 12 months"),
        Kpi("kpi_thin", "Thin-Bid Events", "Thin-bid events", "live events with 2 bids or fewer"),
        Kpi("kpi_spend", "Spend L12M", "Spend, last 12 months", "all selected contractors", 0, 1),
    ])
    g = p.grid
    h2 = 440
    perf = [(m("On-Time % L4Q"), "On-time", "On-Time Color"), (m("NCRs per $1M L4Q"), "NCRs per $1M", "NCR Color"),
            (m("Performance Score L4Q"), "Score", "Performance Color")]
    table(p, "tbl_scorecard", "Contractor scorecard", g.box(0, 8, ROW2, h2),
          [(CONTRACTOR, "Contractor"), (c("DimContractor", "SizeTier"), "Size"),
           (m("Spend L12M"), "Spend, last 12 months"), (m("Share of Spend L12M"), "Share"), perf[0][:2],
           (m("On-Time Change (pts)"), "On-time change (pts)"), perf[1][:2], (m("TRIF L4Q"), "TRIF"),
           (m("Change Orders % L4Q"), "Change orders"), perf[2][:2]],
          subtitle="Last four quarters, weighted by spend; weakest score first. Red on-time below 85% or NCRs above "
                   "1.5 triggers a performance review",
          sort=[(m("Performance Score L4Q"), "Ascending")], cf=[(f, "backColor", colour) for f, _, colour in perf],
          units=[money(m("Spend L12M"))])
    chart(p, "sct_ontime_ncr", "scatterChart", "On-time delivery vs quality", g.box(8, 4, ROW2, h2),
          {"Category": [proj(CONTRACTOR, active=True)], "X": [proj(m("On-Time % L4Q"), name="On-time")],
           "Y": [proj(m("NCRs per $1M L4Q"), name="NCRs per $1M")], "Size": [proj(m("Spend L4Q"), name="Spend")]},
          subtitle="Each bubble is a contractor; size = spend, colour = performance score",
          objects=chart_objects(x_title="On-time delivery", y_title="NCRs per $1M",
                                colors=rule_colors("Performance Color"),
                                extra={"categoryLabels": [obj({"show": L(False)})]}))
    y3 = ROW2 + h2 + GUTTER
    chart(p, "bar_concentration", "clusteredBarChart", "Largest contractor's share of spend",
          g.box(0, 4, y3, BOTTOM - y3),
          {"Category": [proj(SHORT, active=True)], "Y": [proj(m("Top Contractor Share"), name="Largest share")],
           "Tooltips": [proj(m("Top Contractor"), name="Contractor")]},
          subtitle="Last 12 months (tanks: per service line). Red 75%+, orange 60%+",
          sort=[(m("Top Contractor Share"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Top Share Color")))
    k = "FactContract"
    spend = agg(c(k, "Last12mSpendCAD"), "Sum")
    table(p, "tbl_expiring", "Contracts expiring in the next 12 months", g.box(4, 8, y3, BOTTOM - y3),
          [(c(k, "ContractID"), "Contract"), (CONTRACTOR, "Contractor"), (SHORT, "Sub-category"),
           (c(k, "ContractType"), "Type"), (c(k, "PricingType"), "Pricing"), (c(k, "ExpiryDate"), "Expires"),
           (m("Months to Expiry"), "Months left"), (spend, "Spend, last 12 months")],
          subtitle="Soonest first; main contracts expiring within 9 months raise a renewal action",
          sort=[(m("Months to Expiry"), "Ascending")], cf=[(m("Months to Expiry"), "backColor", "Expiry Color")],
          units=[money(spend)],
          filters=[filter_compare(p.fid("expiry_window"), c(k, "MonthsToExpiry"), ">=", 0, upper=("<=", 12),
                                  hidden=True)])
    return p


def page_actions(ctx: Ctx) -> Page:
    p = Page("p7_actions", "Actions", "Action Tracker",
             "Every action the rules raised: owner, priority, due date, evidence and value", panel=True)
    header(p, ctx)
    act = "FactAction"
    panel_slicers(p, [("slc_status", c(act, "Status"), "Status", 3), ("slc_priority", c(act, "Priority"), "Priority", 2),
                      ("slc_owner", c(act, "OwnerRole"), "Owner", 6), ("slc_category", SHORT, "Sub-category", None)])
    kpi_row(p, [
        Kpi("kpi_active", "Active Actions", "Active actions", "open and in progress"),
        Kpi("kpi_high", "High Priority Active", "High priority", "active"),
        Kpi("kpi_overdue", "Overdue Actions", "Overdue", "active and past the due date"),
        Kpi("kpi_done", "Done Actions", "Done", "trigger cleared"),
        Kpi("kpi_stake", "Value at Stake", "Value at stake", "spend covered by active actions", 0, 1),
        Kpi("kpi_protected", "Value Protected", "Value protected", "cost avoided by done actions", 0, 1),
    ])
    g = p.grid
    h2 = 520
    value = agg(c(act, "ValueAtStakeCAD"), "Sum")
    table(p, "tbl_actions", "Actions", g.box(0, 12, ROW2, h2),
          [(c(act, "ActionID"), "ID"), (SHORT, "Sub-category"), (c(act, "Title"), "Action"),
           (c(act, "Detail"), "Detail"), (c(act, "OwnerRole"), "Owner"), (c(act, "Priority"), "Priority"),
           (c(act, "Status"), "Status"), (c(act, "DueDate"), "Due"), (c(act, "EvidenceID"), "Evidence"),
           (value, "Value")],
          subtitle="Open = raised at the latest review; In progress = raised earlier and still triggered; Done = "
                   "trigger cleared",
          sort=[(c(act, "Status"), "Ascending"), (c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")],
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "Status"), "fontColor", "Status Color"),
              (c(act, "DueDate"), "fontColor", "Due Color")],
          widths=[(c(act, "Title"), 250), (c(act, "Detail"), 560), (c(act, "OwnerRole"), 170)],
          units=[money(value)], wrap=True)
    y3 = ROW2 + h2 + GUTTER
    status = c(act, "Status")
    chart(p, "bar_owner_status", "barChart", "Actions by owner and status", g.box(0, 6, y3, BOTTOM - y3),
          {"Category": [proj(c(act, "OwnerRole"), active=True)], "Series": [proj(status)],
           "Y": [proj(m("Actions"), name="Actions")]},
          sort=[(m("Actions"), "Descending")],
          objects=chart_objects(legend="Top", colors=series_colors(status, ACTION_STATUS_COLORS)))
    chart(p, "bar_dimension", "clusteredBarChart", "Active actions by risk dimension", g.box(6, 6, y3, BOTTOM - y3),
          {"Category": [proj(DIMENSION, active=True)], "Y": [proj(m("Active Actions"), name="Active actions")]},
          sort=[(m("Active Actions"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=single_color(YELLOW)))
    return p


METHOD = [
    ("How the risk score works", [
        "Each sub-category gets a 0-100 score on five dimensions. The total is their weighted sum: Market 40%, "
        "Schedule 20%, Supply Chain 15%, Quality 15%, Engineering 10%. Bands: Critical 70 and up, High 55 to 70, "
        "Medium 40 to 55, Low below 40.",
        "Market uses cost pressure: the average of the latest 12 published months of each public price and wage "
        "index in the sub-category's cost mix (labour, equipment, fuel, materials) against the 12 months before, "
        "weighted by the mix, plus the USD/CAD move on the share of costs priced in US dollars. 3% pressure scores "
        "40 and each extra point adds 8.",
        "Scores are recalculated for each of the last 12 months using only data published by then, so the trend "
        "shows how the picture changed.",
    ]),
    ("How actions are raised", [
        "Rules check every sub-category at each review and raise an action with an owner, a due date and the "
        "evidence behind it:",
        ("Capacity: crew demand in the busiest three months reaches 100% of available crews.",
         "Late award: an open scope has under 2 weeks of float to source and mobilize.",
         "Long-lead: an equipment order is due within 8 weeks, or is overdue.",
         "Renewal: a main contract expires within 9 months.",
         "Alternate contractor: one contractor holds 60% or more of spend, or 3 or fewer are qualified.",
         "Performance review: on-time delivery below 85%, a drop of more than 6 points, or more than 1.5 NCRs per "
         "$1M.",
         "Market sounding: bid turnout below 55% over 3 or more events. Thin bid: a live event has 2 bids or fewer.",
         "Price lock: cost pressure of 5% or more with $4M or more of uncommitted spend exposed.",
         "Design gap: a scope needed within 12 months is less than 60% engineered."),
        "Actions come from three reviews: six months ago, three months ago and now. Raised at the latest review = "
        "Open; raised earlier and still triggered = In progress; trigger cleared = Done. Value protected is "
        "estimated for completed renewal, capacity, long-lead and award actions as value x cost pressure when "
        "raised.",
    ]),
    ("Data", [
        "Internal data (contractors, projects, contracts, spend, capacity and performance) is made up for this "
        "demo. Market indices are real public data from Statistics Canada, the US Bureau of Labor Statistics and "
        "the Bank of Canada; the tables on the right show how current each one is.",
    ]),
]


def method_paragraphs() -> list[dict]:
    out = []
    for i, (heading, blocks) in enumerate(METHOD):
        if i:
            out.append(paragraph(text_run(" ", 6)))
        out.append(paragraph(text_run(heading, 10, DARK, bold=True)))
        for block in blocks:
            if isinstance(block, tuple):
                out += [bullet(text_run(line, 9, BLACK)) for line in block]
            else:
                out.append(paragraph(text_run(block, 9, BLACK)))
    return out


def page_sources(ctx: Ctx) -> Page:
    p = Page("p8_sources", "Sources & Method", "Sources & Method",
             "How the scores are built, where the market data comes from and how current it is", panel=False)
    header(p, ctx)
    g = p.grid
    left_x, _, left_w, _ = g.box(0, 5, TOP, 0)
    method_h = 440   # the text needs about 370px at 9pt; the rest is slack for font differences
    textbox(p, "txt_method", (left_x, TOP, left_w, method_h), method_paragraphs(), background=WHITE)
    dim_y = TOP + method_h + GUTTER
    dd = "DimDimension"
    table(p, "tbl_dimensions", "Risk dimensions", g.box(0, 5, dim_y, BOTTOM - dim_y),
          [(DIMENSION, "Dimension"), (c(dd, "WeightLabel"), "Weight"), (c(dd, "Description"), "What it measures")],
          sort=[(DIMENSION, "Ascending")], wrap=True,
          widths=[(DIMENSION, 110), (c(dd, "WeightLabel"), 60), (c(dd, "Description"), 520)])
    slicer(p, "slc_driver", c("DimIndicator", "Driver"), "Cost driver", g.box(5, 7, TOP, 70), single=True,
           tiles=True, default=["Materials"])
    y = TOP + 70 + GUTTER
    chart(p, "line_indices", "lineChart", "Public indices, 2019 average = 100", g.box(5, 7, y, 370),
          {"Category": [proj(c("DimMonth", "Month"), active=True)], "Series": [proj(INDICATOR)],
           "Y": [proj(m("Indicator Index"), name="Index")]},
          subtitle="Monthly values rebased so different units can be compared",
          sort=[(c("DimMonth", "Month"), "Ascending")], objects=chart_objects(legend="Top"))
    y += 370 + GUTTER
    di = "DimIndicator"
    table(p, "tbl_indicators", "Indicators used", g.box(5, 7, y, 288),
          [(INDICATOR, "Indicator"), (c(di, "Source"), "Source"), (c(di, "LatestMonth"), "Latest data"),
           (m("Indicator Change"), "12-month change"), (c(di, "LagMonths"), "Lag (months)"), (c(di, "URL"), "Source link")],
          subtitle="12-month change = latest 12 published months vs the 12 before",
          sort=[(m("Indicator Change"), "Descending")], cf=[(m("Indicator Change"), "backColor", "Indicator Color")],
          url_icon=True)
    y += 288 + GUTTER
    table(p, "tbl_notes", "Data notes", g.box(5, 7, y, BOTTOM - y),
          [(c("Meta", "Key"), "Item"), (c("Meta", "Value"), "Note")], wrap=True,
          widths=[(c("Meta", "Key"), 220), (c("Meta", "Value"), 800)],
          filters=[filter_in(p.fid("notes"), c("Meta", "Key"), ["AsOfDate", "AsOfLabel", "GeneratedAtUTC", "Seed"],
                             exclude=True, hidden=True)])
    return p


PAGE_BUILDERS = [page_pulse, page_deep_dive, page_capital, page_tanks, page_digs, page_contractors, page_actions,
                 page_sources]


# ============================================================================= theme
def _fill(hex_code: str) -> dict:
    return {"solid": {"color": hex_code}}


def theme() -> dict:
    """Custom theme: brand colours and fonts for every visual, including ones added later in Desktop."""
    title = {"show": True, "fontColor": _fill(YELLOW), "fontSize": 10, "bold": True, "alignment": "left",
             "fontFamily": "Arial"}
    axis_style = {"labelColor": _fill(GREY), "fontSize": 9, "fontFamily": "Arial", "titleColor": _fill(GREY),
                  "titleFontSize": 9, "titleFontFamily": "Arial", "gridlineColor": _fill("#E6E6E6")}
    values = {"backColorPrimary": _fill(WHITE), "backColorSecondary": _fill(ALT_ROW), "fontColorPrimary": _fill(BLACK),
              "fontColorSecondary": _fill(BLACK), "fontFamily": "Arial", "fontSize": 9}
    total = {"backColor": _fill(WHITE), "fontColor": _fill(BLACK), "fontFamily": "Arial", "fontSize": 9}
    grid = {"gridHorizontal": True, "gridHorizontalColor": _fill(RULE), "gridHorizontalWeight": 1,
            "gridVertical": True, "gridVerticalColor": _fill(RULE), "gridVerticalWeight": 1,
            "outlineColor": _fill(RULE), "outlineWeight": 1, "rowPadding": 3}
    t_header = {"backColor": _fill(SLATE), "fontColor": _fill(BLACK), "fontFamily": "Arial", "fontSize": 9,
                "bold": True}
    m_header = {"backColor": _fill(GREY), "fontColor": _fill(WHITE), "fontFamily": "Arial", "fontSize": 9}
    no_buttons = [{"show": False}]   # the base theme turns on a "Filter (n)" button on every table and matrix
    table_style = {"columnHeaders": [t_header], "values": [values], "total": [total], "grid": [grid],
                   "actionButtonSection": no_buttons}
    matrix_style = {"columnHeaders": [dict(m_header, bold=True)], "rowHeaders": [m_header], "values": [values],
                    "grid": [dict(grid, outlineColor=_fill(YELLOW))], "total": [total], "rowTotal": [total],
                    "columnTotal": [total], "subTotals": [total], "actionButtonSection": no_buttons}
    return {
        "$schema": THEME_SCHEMA,
        "name": "Construction Cockpit",
        "dataColors": DATA_COLORS,
        "foreground": TEXT, "background": WHITE, "tableAccent": YELLOW,
        "good": LEAF, "neutral": YELLOW, "bad": CHERRY, "hyperlink": OCEAN,
        "textClasses": {
            "callout": {"fontFace": "Arial", "fontSize": 20, "color": BLACK},
            "title": {"fontFace": "Arial", "fontSize": 9, "color": GREY},
            "largeTitle": {"fontFace": "Arial", "fontSize": 10, "color": YELLOW},
            "header": {"fontFace": "Arial", "fontSize": 12, "color": BLACK},
            "label": {"fontFace": "Arial", "fontSize": 9, "color": BLACK},
        },
        "visualStyles": {
            "*": {"*": {
                "title": [title],
                "subTitle": [{"show": False, "fontColor": _fill(GREY), "fontSize": 9, "fontFamily": "Arial"}],
                "border": [{"show": False}],
                "dropShadow": [{"show": False}],
                "background": [{"show": True, "color": _fill(WHITE), "transparency": 0}],
                "categoryAxis": [axis_style],
                "valueAxis": [axis_style],
                "legend": [{"labelColor": _fill(GREY), "fontSize": 9, "fontFamily": "Arial", "showTitle": False}],
                "labels": [{"color": _fill(BLACK), "fontSize": 9, "fontFamily": "Arial"}],
            }},
            "page": {"*": {"background": [{"color": _fill(WHITE), "transparency": 0}],
                           "outspace": [{"color": _fill(WHITE)}]}},
            "slicer": {"*": {
                "title": [{"show": False}],
                "header": [{"show": True, "fontColor": _fill(DARK), "background": _fill(SLICER_BAR), "textSize": 9,
                            "bold": True, "fontFamily": "Arial"}],
                "background": [{"show": False}],
                "border": [{"show": False}],
                "items": [{"fontColor": _fill(TEXT), "textSize": 9, "fontFamily": "Arial", "padding": 4}],
            }},
            "card": {"*": {
                "labels": [{"color": _fill(BLACK), "fontSize": 20, "fontFamily": "Arial", "bold": True}],
                "categoryLabels": [{"color": _fill(GREY), "fontSize": 9, "fontFamily": "Arial"}],
            }},
            "tableEx": {"*": {"title": [title], **table_style}, "None": table_style},
            "pivotTable": {"*": {"title": [title], **matrix_style}, "None": matrix_style},
        },
    }


# ============================================================================= backgrounds
def _rgb(hex_code: str) -> bytes:
    return bytes(int(hex_code[i:i + 2], 16) for i in (1, 3, 5))


def background_png(panel: bool) -> bytes:
    """Plain stand-in for the brand backgrounds (same header, strip and panel, no logo), as a PNG."""
    header_row = b"\x00" + _rgb(DARK) * PAGE_W
    white_row = b"\x00" + _rgb(WHITE) * PAGE_W
    strip_row = b"\x00" + _rgb(YELLOW) * PANEL_W + _rgb(WHITE) * (PAGE_W - PANEL_W)
    panel_row = b"\x00" + _rgb(PANEL) * PANEL_W + _rgb("#F4F4F5") + _rgb(WHITE) * (PAGE_W - PANEL_W - 1)
    rows = []
    for y in range(PAGE_H):
        if y < HEADER_H:
            rows.append(header_row)
        elif not panel:
            rows.append(white_row)
        else:
            rows.append(strip_row if y < STRIP_END else panel_row)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", PAGE_W, PAGE_H, 8, 2, 0, 0, 0)   # 8-bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
            + chunk(b"IEND", b""))


# ============================================================================= writer
def write_report(rp: Path, name: str, *, base_theme: Path, brand_dir: Path | None) -> dict:
    """Write <name>.Report into rp. Brand backgrounds are used when brand_dir holds them."""
    defn = rp / "definition"
    reg = rp / "StaticResources" / "RegisteredResources"
    reg.mkdir(parents=True, exist_ok=True)
    brand = brand_dir is not None and all((brand_dir / f).is_file() for f in BRAND_FILES.values())
    backgrounds = {}
    for key, src in BRAND_FILES.items():
        if brand:
            item = f"brand_{key}.gif"
            shutil.copyfile(brand_dir / src, reg / item)
        else:
            item = f"bg_{key}.png"
            (reg / item).write_bytes(background_png(key == "filters"))
        backgrounds[key] = item
    write_json(reg / THEME_FILE, theme())
    base = rp / "StaticResources" / "SharedResources" / "BaseThemes" / f"{BASE_THEME}.json"
    base.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(base_theme, base)

    ctx = Ctx(brand, backgrounds)
    pages = [build(ctx) for build in PAGE_BUILDERS]
    for p in pages:
        pd_ = defn / "pages" / p.name
        page = {"$schema": schema("page"), "name": p.name, "displayName": p.tab, "displayOption": "FitToPage",
                "height": PAGE_H, "width": PAGE_W,
                "objects": {"background": [obj({"image": image_value(backgrounds["filters" if p.panel else "nofilters"],
                                                                     "Fit"),
                                                 "transparency": L(0)})]}}
        if p.filters:
            page["filterConfig"] = {"filters": p.filters}
        write_json(pd_ / "page.json", page)
        for v in p.visuals:
            write_json(pd_ / "visuals" / v["name"] / "visual.json", v)
    write_json(defn / "pages" / "pages.json", {"$schema": schema("pagesMetadata"),
                                               "pageOrder": [p.name for p in pages], "activePageName": pages[0].name})
    write_json(defn / "version.json", {"$schema": schema("versionMetadata"), "version": "2.0.0"})
    write_json(defn / "report.json", {
        "$schema": schema("report"),
        "themeCollection": {
            "baseTheme": {"name": BASE_THEME, "reportVersionAtImport": VERSION_AT_IMPORT, "type": "SharedResources"},
            "customTheme": {"name": THEME_FILE, "reportVersionAtImport": VERSION_AT_IMPORT,
                            "type": "RegisteredResources"}},
        "objects": {"section": [obj({"verticalAlignment": L("Top")})]},
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources",
             "items": [{"name": BASE_THEME, "path": f"BaseThemes/{BASE_THEME}.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources",
             "items": [{"name": THEME_FILE, "path": THEME_FILE, "type": "CustomTheme"}]
             + [{"name": item, "path": item, "type": "Image"} for item in backgrounds.values()]}],
        "settings": REPORT_SETTINGS,
    })
    write_json(rp / "definition.pbir", {"$schema": PBIR_SCHEMA, "version": "4.0",
                                        "datasetReference": {"byPath": {"path": f"../{name}.SemanticModel"}}})
    write_json(rp / ".platform", {"$schema": PLATFORM_SCHEMA, "metadata": {"type": "Report", "displayName": name},
                                  "config": {"version": "2.0", "logicalId": lineage("logicalId", "Report")}})
    return {"pages": [(p.tab, len(p.visuals)) for p in pages], "brand": brand}
