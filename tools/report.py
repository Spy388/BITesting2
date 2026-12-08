"""Report pages for the cockpit, written as Power BI enhanced report format (PBIR) files.

The look follows the house style of the team's internal Power BI reports: a dark header with the page title, a grey
filter panel on the left with boxed slicers (search and "Select all" on long lists), white visuals with thin dark
borders and dark titles, yellow table headers with black total rows, yellow and charcoal charts, and KPI tiles with a
centred label over a large DIN value. Segoe UI throughout. Definitions sit in each visual's header tooltip.
Positions are pixels on a 1280 x 720 page; content sits on a 12-column grid.
"""
from __future__ import annotations

import math
import re
import shutil
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from tools.model import MEASURES, lineage, text_color
from tools.pbir import (BASE_THEME, FONT_DIN, FONT_SEGOE_UI, PBIR_SCHEMA, PLATFORM_SCHEMA, REPORT_SETTINGS,
                        THEME_SCHEMA, VERSION_AT_IMPORT, L, LInt, agg, col, color, color_by, filter_compare, filter_in,
                        filter_top_n, image_value, meas, obj, paragraph, proj, query, schema, sel_all_points,
                        sel_category, sel_cells, sel_field, text_run, visual, write_json)
from tools.textwidth import text_px

# ============================================================================= brand
YELLOW, GREY, SLATE, STEEL, DARK = "#FFB81C", "#555555", "#97999B", "#D0D0CE", "#353535"
WHITE, BLACK, PANEL, RULE, ALT_ROW = "#FFFFFF", "#000000", "#EAEAED", "#D9D9D9", "#F0F0F0"
INK, BORDER, CHARCOAL, ALERT, GRIDLINE = "#252423", "#404040", "#4D4D4D", "#E5484D", "#C8C8C8"
OCEAN, MINT, LEAF, MOSS, SKY = "#007DBA", "#3CDBC0", "#6CC24A", "#4A773C", "#59CBE8"
DUSK, PLUM, CLEMENTINE, CHERRY = "#5D538B", "#720062", "#FF6900", "#C8102E"
DATA_COLORS = [YELLOW, CHARCOAL, SLATE, OCEAN, MINT, LEAF, CLEMENTINE, CHERRY, SKY, DUSK, MOSS, PLUM]

BANDS = [("Critical", "70 and up", CHERRY), ("High", "55 to 70", CLEMENTINE), ("Medium", "40 to 55", YELLOW),
         ("Low", "below 40", LEAF)]
DIMENSION_COLORS = {"Market": YELLOW, "Schedule": CHARCOAL, "Supply Chain": SLATE, "Quality": OCEAN,
                    "Engineering": MINT}
SERVICE_LINE_COLORS = {"Coatings": YELLOW, "Cleaning": CHARCOAL, "Maintenance": SLATE, "Mechanical Repair": OCEAN}
ACTION_STATUS_COLORS = {"Open": CLEMENTINE, "In progress": OCEAN, "Done": MOSS}
DIG_STATUS_COLORS = {"Completed": CHARCOAL, "Planned": YELLOW, "Deferred": CHERRY}

FONT_UI, FONT_VALUE = FONT_SEGOE_UI, FONT_DIN
TEXT_PT, TITLE_PT, KPI_LABEL_PT, KPI_VALUE_PT = 9, 11, 10, 22
TILE_PT = 8                   # sub-category buttons: at 9pt only 11 of the 12 fit across the page

THEME_FILE = "CockpitTheme.json"
BRAND_FILES = {"filters": "background_filters.gif", "nofilters": "background_nofilters.gif"}

# ============================================================================= geometry
PAGE_W, PAGE_H = 1280, 720
HEADER_H = 55                 # dark header band of the background
STRIP_END = 75                # yellow "Filters" strip under the header (filters background)
PANEL_W = 184                 # grey filter panel (filters background)
GUTTER = 8
TOP, BOTTOM = HEADER_H + GUTTER, PAGE_H - GUTTER    # content rows: 63 to 712
SLICER_X, SLICER_W, SLICER_TOP, SLICER_GAP = 4, PANEL_W - 8, STRIP_END + 4, 4
SLICER_HEAD = 26              # slicer header at 10pt
SLICER_SEARCH = 26            # search box
SLICER_ROW = 20               # one list item at 9pt with 2px item padding
SLICER_DROPDOWN = 30          # the closed dropdown box
SLICER_RANGE = 64             # date boxes and slider of a date-range slicer
SLICER_PAD = 8
KPI_H = 60
ROW2 = TOP + KPI_H + GUTTER   # first row under the KPI tiles: 131
NAME_RE = re.compile(r"^[\w-]+$")
# Power BI pads a table cell by 10 px on the left and 5 on the right (a matrix cell by 5 and 5); add the 1 px grid line
# and 2 px of slack. A table box loses 14 px to its border and padding, and keeps 12 px for a vertical scroll bar.
CELL_PAD, MATRIX_CELL_PAD = 18, 13
TABLE_CHROME = 26


@dataclass(frozen=True)
class Grid:
    """12 columns between x0 and x1 with 8 px gutters."""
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
MONTH = c("DimMonth", "Month")               # a date: continuous axis with a few labels
MONTH_LABEL = c("DimMonth", "MonthLabel")    # "Jan 2027": matrix columns, wrapped onto two lines
QUARTER = c("DimMonth", "Quarter")
DIMENSION = c("DimDimension", "Dimension")
CONTRACTOR = c("DimContractor", "ContractorName")
CONTRACTOR_SHORT = c("DimContractor", "ShortName")   # "Glenvarr": legends
UNION = c("DimContractor", "UnionStatus")
REGION = c("DimRegion", "RegionName")
SERVICE_LINE = c("DimServiceLine", "ServiceLine")
INDICATOR = c("DimIndicator", "ShortName")
RULE_NAME = c("DimRule", "RuleName")
OPEN_STATUSES = ["Not started", "RFP issued", "Evaluating"]


# ============================================================================= formatting
def off() -> list:
    return [obj({"show": L(False)})]


def box_border() -> list:
    return [obj({"show": L(True), "color": color(BORDER), "width": L(1), "radius": L(0)})]


def frame(title: str | None = None, tip: str | None = None, *, background: bool = True, border: bool = True,
          align: str = "left", size: float = TITLE_PT) -> dict:
    """Container formatting: dark title, white background, thin dark border, small padding; tip = the definition
    shown by the header tooltip icon."""
    cont = {"title": [obj({"show": L(True), "text": L(title), "fontColor": color(INK), "fontSize": L(size),
                           "bold": L(False), "alignment": L(align), "fontFamily": L(FONT_UI),
                           "titleWrap": L(False)})] if title else off(),
            # without a subtitle, switch it off: otherwise Power BI shows an automatic one ("Actions by OwnerRole...")
            "subTitle": off(),
            "background": [obj({"show": L(True), "color": color(WHITE), "transparency": L(0)})] if background
            else off(),
            "border": box_border() if border else off(),
            "dropShadow": off(),
            "padding": [obj({"top": L(4), "bottom": L(4), "left": L(6), "right": L(6)})],
            "spacing": [obj({"customizeSpacing": L(True), "spaceBelowTitle": L(2), "spaceBelowSubTitle": L(2),
                             "spaceBelowTitleArea": L(4), "spaceAbovePlotArea": L(4)})]}
    if tip:
        cont["visualHeaderTooltip"] = [obj({"text": L(tip), "fontFamily": L(FONT_UI), "fontSize": L(TEXT_PT)})]
        cont["visualHeader"] = [obj({"showTooltipButton": L(True)})]
    return cont


def font(size: float = TEXT_PT) -> dict:
    return {"fontFamily": L(FONT_UI), "fontSize": L(size)}


def axis(*, show: bool = True, title: str | None = None) -> dict:
    p = {"show": L(show), "labelColor": color(INK), **font(), "showAxisTitle": L(bool(title))}
    if title:
        p.update({"titleText": L(title), "titleColor": color(INK), "titleFontSize": L(TEXT_PT),
                  "titleFontFamily": L(FONT_UI)})
    return p


def chart_objects(*, legend: str | None = None, legend_title: str | None = None, labels: dict | None = None,
                  x_title: str | None = None, y_title: str | None = None, y_show: bool = True, y_grid: bool = True,
                  colors: list | None = None, line: bool = False, dates: bool = False, label_room: int | None = None,
                  extra: dict | None = None) -> dict:
    """dates = a continuous date axis (a few horizontal labels instead of one rotated label per month);
    label_room = the share of the width, in percent, that category labels may take (long names on bar charts)."""
    cat_axis = axis(title=x_title)
    if dates:
        cat_axis["axisType"] = L("Scalar")
    if label_room:
        cat_axis["maxMarginFactor"] = LInt(label_room)
    o = {"categoryAxis": [obj(cat_axis)],
         "valueAxis": [obj({**axis(show=y_show, title=y_title), "gridlineShow": L(y_grid),
                            "gridlineColor": color(GRIDLINE), "gridlineStyle": L("dotted")})]}
    if legend:
        lg = {"show": L(True), "position": L(legend), "labelColor": color(INK), **font(),
              "showTitle": L(bool(legend_title))}
        if legend_title:
            lg["titleText"] = L(legend_title)
        o["legend"] = [obj(lg)]
    else:
        o["legend"] = off()
    if labels is not None:
        o["labels"] = [obj({"show": L(True), "color": color(INK), **font(), **labels})]
    if colors:
        o["dataPoint"] = colors
    if line:
        o["lineStyles"] = [obj({"lineChartType": L("linear"), "strokeWidth": L(2)})]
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


@dataclass(frozen=True)
class Fit:
    """A table column as wide as its widest value on one line, with its header on at most two lines;
    total = the widest figure in the bold total row."""
    widest: str = ""
    total: str = ""

    def px(self, header: str) -> int:
        need = max(text_px(self.widest, TEXT_PT), text_px(self.total, TEXT_PT, bold=True), header_px(header))
        return math.ceil(need) + CELL_PAD


@dataclass(frozen=True)
class Rest(Fit):
    """The table column that takes the width the other columns leave (long text, which wraps); it must still be as
    wide as a Fit of the same values."""


SHORT_FIT = Fit("Commissioning")        # the longest sub-category name
DATE_FIT = Fit("28 May 2027")           # the widest date


def header_px(label: str, pt: float = TEXT_PT) -> float:
    """Width a column header needs to wrap onto at most two lines."""
    words = label.split()
    return min(max(text_px(" ".join(words[:i]), pt), text_px(" ".join(words[i:]), pt))
               for i in range(1, len(words))) if len(words) > 1 else text_px(label, pt)


def column_widths(name: str, box_w: int, columns: list[tuple[dict, str]], widths) -> list[tuple[dict, int]]:
    """Pixel widths for [(field, Fit | Rest | px)]. Raises if the columns do not fit the box side by side."""
    fields = [f for f, _ in columns]
    out, rest = [], None
    for f, spec in widths:
        label = columns[fields.index(f)][1]
        if isinstance(spec, Rest):
            rest = (len(out), f, spec.px(label))
            spec = 0
        elif isinstance(spec, Fit):
            spec = spec.px(label)
        out.append((f, int(spec)))
    room = box_w - TABLE_CHROME - sum(w for _, w in out)
    if rest:
        i, f, least = rest
        if room < least:
            raise ValueError(f"{name}: {room} px left for {columns[fields.index(f)][1]!r}, which needs {least}")
        out[i] = (f, room)
    elif room < 0:
        raise ValueError(f"{name}: the columns are {-room} px wider than the box")
    return out


def cell_colors(cf) -> list:
    """Conditional cell colours, cf = [(field, "backColor" | "fontColor", colour measure)]. A background brings its
    text colour measure along, so the text on a red cell is white."""
    rules = []
    for f, prop, measure in cf:
        props = {prop: color_by(m(measure))}
        if prop == "backColor":
            props["fontColor"] = color_by(m(text_color(measure)))
        rules.append(obj(props, sel_cells(f)))
    return rules


def table_objects(*, wrap: bool = False, widths=(), cf=(), units=(), url_icon: bool = False,
                  totals: bool = False) -> dict:
    """House table: yellow header with black text, white and light grey rows, light grid, black total row.
    cf = [(field, "backColor" | "fontColor", colour measure)]; widths = [(field, px)];
    units = [(field, display units, decimals)]."""
    o = {"columnHeaders": [obj({"backColor": color(YELLOW), "fontColor": color(BLACK), **font(), "bold": L(False),
                                "wordWrap": L(True)})],
         "values": [obj({"backColorPrimary": color(WHITE), "backColorSecondary": color(ALT_ROW),
                         "fontColorPrimary": color(INK), "fontColorSecondary": color(INK), **font(),
                         "wordWrap": L(wrap), "urlIcon": L(url_icon)})],
         "grid": [obj({"gridHorizontal": L(True), "gridHorizontalColor": color(RULE), "gridHorizontalWeight": L(1),
                       "gridVertical": L(True), "gridVerticalColor": color(RULE), "gridVerticalWeight": L(1),
                       "outlineColor": color(RULE), "rowPadding": L(2)})],
         "total": [obj({"totals": L(totals), "backColor": color(BLACK), "fontColor": color(WHITE), "bold": L(True),
                        **font()})],
         "actionButtonSection": off()}   # the base theme's "Filter (n)" button
    o["values"] += cell_colors(cf)
    if widths:
        o["columnWidth"] = [obj({"value": L(px)}, sel_field(f)) for f, px in widths]
    if units:
        o["columnFormatting"] = [obj({"labelDisplayUnits": L(u), "labelPrecision": LInt(d)}, sel_field(f))
                                 for f, u, d in units]
    return o


def matrix_objects(cf=(), size: float = TEXT_PT, widths=()) -> dict:
    """House matrix: black row and column headers with white text, no subtotals. widths = [(field, px)]: a value
    field's width applies to each of its columns."""
    hdr = {"backColor": color(BLACK), "fontColor": color(WHITE), **font(size)}
    o = {"columnHeaders": [obj({**hdr, "wordWrap": L(True)})],
         "rowHeaders": [obj(hdr)],
         "values": [obj({"backColorPrimary": color(WHITE), "backColorSecondary": color(WHITE),
                         "fontColorPrimary": color(INK), "fontColorSecondary": color(INK), **font(size)})],
         "grid": [obj({"outlineColor": color(BORDER), "outlineWeight": L(1), "gridHorizontal": L(True),
                       "gridHorizontalColor": color(WHITE), "gridVertical": L(True), "gridVerticalColor": color(WHITE),
                       "rowPadding": L(2)})],
         "subTotals": [obj({"rowSubtotals": L(False), "columnSubtotals": L(False)})],
         "actionButtonSection": off()}
    o["values"] += cell_colors(cf)
    if widths:
        o["columnWidth"] = [obj({"value": L(px)}, sel_field(f)) for f, px in widths]
    return o


# ============================================================================= visual builders
def textbox(p: Page, name: str, pos, paragraphs: list, *, background: str | None = None, border: bool = False,
            pad: int = 0) -> None:
    cont = {"title": off(),
            "background": [obj({"show": L(True), "color": color(background), "transparency": L(0)})] if background
            else off(),
            "border": box_border() if border else off(), "dropShadow": off(),
            # always set: otherwise the theme's padding for all visuals applies and clips large text
            "padding": [obj({"top": L(pad), "bottom": L(pad), "left": L(pad + 2 if pad else 0),
                             "right": L(pad + 2 if pad else 0)})]}
    p.add(name, "textbox", pos, objects={"general": [obj({"paragraphs": paragraphs})]}, container=cont)


def bullet(*runs: dict) -> dict:
    return {"textRuns": list(runs), "listType": "bullet"}


def text_card(p: Page, name: str, measure: str, pos, *, size: float = 10, color_hex: str = WHITE,
              bold: bool = False) -> None:
    """A card showing a text measure (no title, border, background or padding)."""
    objects = {"labels": [obj({"color": color(color_hex), "fontSize": L(size), "fontFamily": L(FONT_UI),
                               "bold": L(bold)})],
               "categoryLabels": off(), "wordWrap": [obj({"show": L(True)})]}
    cont = frame(background=False, border=False)
    cont["padding"] = [obj({side: L(0) for side in ("top", "bottom", "left", "right")})]
    p.add(name, "card", pos, q=query({"Values": [proj(m(measure))]}), objects=objects, container=cont)


@dataclass
class Kpi:
    name: str
    measure: str
    title: str
    tip: str = ""
    units: float = 1          # display units: 0 auto, 1 none, 1e3 thousands, 1e6 millions
    decimals: int | None = None
    filters: list | None = None


def kpi_row(p: Page, kpis: list[Kpi], y: int = TOP, h: int = KPI_H) -> None:
    """KPI tiles across the content width, touching: a centred label over a large DIN value."""
    g = p.grid
    edges = [round(g.x0 + i * (g.x1 - g.x0) / len(kpis)) for i in range(len(kpis) + 1)]
    for k, x, x_next in zip(kpis, edges, edges[1:]):
        labels = {"color": color(INK), "fontSize": L(KPI_VALUE_PT), "fontFamily": L(FONT_VALUE), "bold": L(False),
                  "labelDisplayUnits": L(k.units)}
        if k.decimals is not None:
            labels["labelPrecision"] = LInt(k.decimals)
        p.add(k.name, "card", (x, y, x_next - x, h), q=query({"Values": [proj(m(k.measure))]}),
              objects={"labels": [obj(labels)], "categoryLabels": off()},
              container=frame(k.title, k.tip or None, align="center", size=KPI_LABEL_PT), filters=k.filters)


@dataclass
class Slc:
    """A slicer. items = values in a list (0 = dropdown); rows = visible rows of a long list (it scrolls);
    relevant = a measure that must be above 0 for a value to be listed (hides contractors with no work here)."""
    name: str
    fld: dict
    title: str
    items: int = 0
    rows: int | None = None
    search: bool = False
    select_all: bool = False
    between: bool = False
    single: bool = False
    default: list | None = None
    relevant: str | None = None

    @property
    def height(self) -> int:
        if self.between:
            body = SLICER_RANGE
        elif not self.items:
            body = SLICER_DROPDOWN
        else:
            n = self.items + (1 if self.select_all else 0)
            if self.rows and n > self.rows:
                # a list that scrolls is sized to whole rows, so no half row shows at the bottom (measured in Desktop:
                # 21 px to the first row, 21 for the search box, 20.2 a row, 3 below the last)
                return 21 + (21 if self.search else 0) + math.ceil(self.rows * 20.2) + 3
            body = (SLICER_SEARCH if self.search else 0) + SLICER_ROW * n
        return SLICER_HEAD + body + SLICER_PAD


def slicer(p: Page, s: Slc, pos, *, tiles: bool = False) -> None:
    """House slicer: a box with a thin dark border on the grey panel, a 10pt header, 9pt items; tiles for a single
    row of buttons. A hidden visual filter drops the (Blank) item Power BI adds to a dimension when a fact table has
    rows without that key (non-tank rows have no service line, unassigned scopes no contractor)."""
    mode = "Between" if s.between else "Basic" if (s.items or tiles) else "Dropdown"
    general = {"orientation": L(1 if tiles else 0)}
    if s.search:
        general["selfFilterEnabled"] = L(True)
    if s.default:
        general["filter"] = {"filter": filter_in("default", s.fld, s.default)["filter"]}
    selection = {"selectAllCheckboxEnabled": L(s.select_all)}
    if s.single:
        selection["strictSingleSelect"] = L(True)
    items = {"fontColor": color(INK), "textSize": L(TEXT_PT), "fontFamily": L(FONT_UI), "padding": L(2)}
    if tiles:
        # Power BI sizes every button for the longest word plus 18 px and shows as many as fit, rounding
        items.update(background=color(WHITE), padding=L(4), textSize=L(TILE_PT))
        general["outlineColor"] = color(RULE)
    head = (off()[0]["properties"] if tiles else
            {"show": L(True), "text": L(s.title), "fontColor": color(INK), "textSize": L(10), "fontFamily": L(FONT_UI),
             "bold": L(False)})
    objects = {"data": [obj({"mode": L(mode)})], "general": [obj(general)], "selection": [obj(selection)],
               "header": [obj(head)], "items": [obj(items)]}
    if s.between:
        objects["date"] = [obj({"fontColor": color(INK), "textSize": L(TEXT_PT), "fontFamily": L(FONT_UI)})]
        objects["slider"] = [obj({"show": L(True), "color": color(CHARCOAL)})]
    elif mode == "Dropdown":
        objects["dropdown"] = [obj({"accentBarShow": L(False), "borderRadius": LInt(0), "borderColor": color(SLATE)})]
    pad = (0, 0, 0, 0) if tiles else (2, 2, 6, 4)
    cont = {"title": off(), "subTitle": off(), "background": off(),
            "border": off() if tiles else box_border(), "dropShadow": off(),
            "padding": [obj({side: L(v) for side, v in zip(("top", "bottom", "left", "right"), pad)})]}
    filters = [] if s.between else [not_blank(p, f"{s.name}_nonblank", s.fld)]
    if s.relevant:
        filters.append(filter_compare(p.fid(f"{s.name}_relevant"), m(s.relevant), ">", 0, hidden=True))
    p.add(s.name, "slicer", pos, q=query({"Values": [proj(s.fld, active=True, name=s.title)]}, [(s.fld, "Ascending")]),
          objects=objects, container=cont, filters=filters or None)


def panel_slicers(p: Page, specs: list[Slc], y: int = SLICER_TOP) -> int:
    """Stack slicers in the filter panel. Returns the next free y."""
    for s in specs:
        slicer(p, s, (SLICER_X, y, SLICER_W, s.height))
        y += s.height + SLICER_GAP
    if y - SLICER_GAP > BOTTOM:
        raise ValueError(f"{p.name}: the filter panel runs off the page ({y - SLICER_GAP} px)")
    return y


def not_blank(p: Page, stem: str, fld: dict) -> dict:
    """Hidden visual filter: drop the (Blank) member of a dimension with optional keys."""
    return filter_in(p.fid(stem), fld, [None], exclude=True, hidden=True)


def chart(p: Page, name: str, vtype: str, title: str, pos, roles: dict, *, tip: str | None = None,
          sort=None, objects: dict | None = None, filters: list | None = None) -> None:
    p.add(name, vtype, pos, q=query(roles, sort), objects=objects, container=frame(title, tip), filters=filters)


def table(p: Page, name: str, title: str, pos, columns: list[tuple[dict, str]], *, tip: str | None = None,
          sort=None, cf=(), widths=(), units=(), wrap: bool = False, url_icon: bool = False, totals: bool = False,
          filters: list | None = None) -> None:
    """widths = [(field, Fit(widest value) | Rest() | px)] for every column, so the table fits its box without a
    sideways scroll bar."""
    projections = [proj(f, name=label) for f, label in columns]
    px = column_widths(f"{p.name}/{name}", round(pos[2]), columns, widths)
    p.add(name, "tableEx", pos, q=query({"Values": projections}, sort),
          objects=table_objects(wrap=wrap, widths=px, cf=cf, units=units, url_icon=url_icon, totals=totals),
          container=frame(title, tip), filters=filters)


def clear_button(p: Page, pos) -> None:
    """Yellow "Clear all slicers" button in the header."""
    sel = {"id": "default"}
    objects = {"icon": [obj({"show": L(False)}, sel)],
               "text": [obj({"show": L(True), "text": L("Clear all slicers"), "fontColor": color(CHARCOAL),
                             "fontSize": L(10), "fontFamily": L(FONT_UI), "horizontalAlignment": L("center"),
                             "verticalAlignment": L("middle")}, sel)],
               "fill": [obj({"show": L(True), "fillColor": color(YELLOW), "transparency": L(0)}, sel)],
               "outline": [obj({"show": L(False)}, sel)],
               "shape": [obj({"roundEdge": LInt(0)}, sel)]}
    cont = {"title": off(), "background": off(), "border": off(), "dropShadow": off(),
            "visualLink": [obj({"show": L(True), "type": L("ClearAllSlicers")})]}
    p.add("btn_clear", "actionButton", pos, objects=objects, container=cont)


def header(p: Page, ctx: Ctx) -> None:
    textbox(p, "hdr_title", (10, 1, 430, 34), [paragraph(text_run(p.title, 16, WHITE, bold=True))])
    text_card(p, "hdr_asof", "As Of", (10, 35, 200, 18), size=9, color_hex=STEEL)
    textbox(p, "hdr_demo", (450, 11, 380, 34),
            [paragraph(text_run("DEMO  ·  made-up data", 14, ALERT, bold=True), align="center")])
    if p.panel:
        clear_button(p, (980, 9, 140, 37))
        if not ctx.brand:   # the brand background has "Filters" printed on the yellow strip
            textbox(p, "pnl_label", (6, HEADER_H + 1, 170, 18), [paragraph(text_run("Filters", 9, WHITE, bold=True))])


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


def contractor_slicers(relevant: str | None = None) -> list[Slc]:
    return [Slc("slc_contractor", CONTRACTOR, "Contractor", search=True, relevant=relevant),
            Slc("slc_union", UNION, "Union status", 3)]


# ============================================================================= pages
def page_pulse(ctx: Ctx) -> Page:
    p = Page("p1_pulse", "Construction Pulse", "Construction Pulse", panel=True)
    header(p, ctx)
    y = panel_slicers(p, [Slc("slc_family", FAMILY, "Family", 3),
                          Slc("slc_priority", c("DimCategory", "Priority"), "Category priority", 2),
                          Slc("slc_category", SHORT, "Sub-category", 12, rows=8, search=True, select_all=True)])
    legend = [paragraph(text_run("Risk bands", 10, INK))]
    legend += [paragraph(text_run("■  ", 10, hex_code), text_run(f"{band}  ", 9, INK, bold=True),
                         text_run(rng, 9, GREY)) for band, rng, hex_code in BANDS]
    legend += [paragraph(text_run(" ", 5)), paragraph(text_run("Weights", 10, INK))]
    legend += [paragraph(text_run(f"{dim}  ", 9, INK, bold=True), text_run(weight, 9, GREY)) for dim, weight in
               (("Market", "40%"), ("Schedule", "20%"), ("Supply chain", "15%"), ("Quality", "15%"),
                ("Engineering", "10%"))]
    textbox(p, "pnl_legend", (SLICER_X, y, SLICER_W, BOTTOM - y), legend, border=True, pad=4)

    kpi_row(p, [
        Kpi("kpi_risk", "Portfolio Risk Score", "Portfolio risk score", "0-100, weighted by 24-month spend"),
        Kpi("kpi_high", "Categories High or Critical", "High or critical", "Sub-categories scoring 55 or more"),
        Kpi("kpi_rising", "Categories Rising", "Rising fast", "Sub-categories up 5 or more points in 3 months"),
        Kpi("kpi_pressure", "Cost Pressure", "Cost pressure", "12-month change in the cost indices, weighted by spend"),
        Kpi("kpi_uncommitted", "Uncommitted 24M", "Uncommitted, 24 months",
            "Forecast spend in the next 24 months not yet under contract", 0, 1),
        Kpi("kpi_actions", "Active Actions", "Active actions", "Open and in progress"),
    ])
    g = p.grid
    h2 = 336                       # all 12 sub-categories under a two-line header, without a scroll bar
    y3 = ROW2 + h2 + GUTTER
    score = m("Current Risk Score")
    dims = [("Market Score", "Market Color", "Market"), ("Schedule Score", "Schedule Color", "Schedule"),
            ("Supply Chain Score", "Supply Chain Color", "Supply chain"),
            ("Quality Score", "Quality Color", "Quality"),
            ("Engineering Score", "Engineering Color", "Engineering")]
    table(p, "tbl_heat", "Risk by sub-category", g.box(0, 8, ROW2, h2),
          [(SHORT, "Sub-category"), (score, "Risk score"), (m("Risk Change 3m"), "3-month change"),
           *[(m(s), label) for s, _, label in dims], (m("Cost Pressure"), "Cost pressure"),
           (m("Value at Risk"), "Value at risk")],
          tip="Scores 0-100 by dimension, coloured by band (red critical 70+, orange high 55+, yellow medium 40+); "
              "the weights are in the panel on the left. Value at risk = uncommitted 24-month spend x cost pressure.",
          sort=[(score, "Descending")],
          cf=[(score, "backColor", "Risk Color"), *[(m(s), "backColor", colour) for s, colour, _ in dims]],
          widths=[(SHORT, Rest("Commissioning")), (score, Fit("61.1")), (m("Risk Change 3m"), Fit("+16.2")),
                  *[(m(s), Fit("100")) for s, _, _ in dims], (m("Cost Pressure"), Fit("10.0%")),
                  (m("Value at Risk"), Fit("$123.4M"))],
          units=[money(m("Value at Risk"))])
    chart(p, "line_trend", "lineChart", "Average risk score and cost pressure", g.box(8, 4, ROW2, h2),
          {"Category": [proj(MONTH, active=True)], "Y": [proj(m("Risk Score"), name="Average risk score")],
           "Y2": [proj(m("Cost Pressure Trend"), name="Cost pressure")]},
          tip="Last 12 monthly snapshots, each using only the market data published by then",
          sort=[(MONTH, "Ascending")],
          objects=chart_objects(legend="Top", line=True, dates=True,
                                colors=measure_colors([(m("Risk Score"), YELLOW),
                                                       (m("Cost Pressure Trend"), CHARCOAL)])),
          filters=[snapshot_window(p, "trend_window")])
    chart(p, "bar_market_moves", "clusteredBarChart", "Biggest market moves in the cost mix",
          g.box(0, 5, y3, BOTTOM - y3),
          {"Category": [proj(INDICATOR, active=True)], "Y": [proj(m("Driver Change"), name="12-month change")]},
          tip="12-month change of the public indices behind the selected sub-categories. Red 5%+, orange 2%+",
          sort=[(m("Driver Change"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, label_room=45,
                                colors=rule_colors("Indicator Color")),
          filters=[filter_top_n(p.fid("top_moves"), INDICATOR, m("Driver Change"), 8)])
    act = "FactAction"
    table(p, "tbl_actions", "Active actions", g.box(5, 7, y3, BOTTOM - y3),
          [(SHORT, "Sub-category"), (c(act, "Title"), "Action"), (c(act, "Priority"), "Priority"),
           (c(act, "Status"), "Status"), (c(act, "DueDate"), "Due"), (m("Value at Stake"), "Value")],
          tip="Raised by the rules from the evidence; see the Actions page for owners and detail",
          sort=[(c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")], wrap=True,
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "Status"), "fontColor", "Status Color"),
              (c(act, "DueDate"), "fontColor", "Due Color")],
          widths=[(SHORT, SHORT_FIT), (c(act, "Title"), Rest()), (c(act, "Priority"), Fit("Medium")),
                  (c(act, "Status"), Fit("In progress")), (c(act, "DueDate"), DATE_FIT),
                  (m("Value at Stake"), Fit("$154.0M", "$961.6M"))],
          units=[money(m("Value at Stake"))], totals=True,
          filters=[filter_in(p.fid("active_only"), c(act, "Status"), ["Open", "In progress"])])
    return p


def page_deep_dive(ctx: Ctx) -> Page:
    p = Page("p2_deep_dive", "Deep Dive", "Sub-category Deep Dive", panel=False)
    header(p, ctx)
    g = p.grid
    slicer(p, Slc("slc_category", SHORT, "Sub-category", 12, single=True, default=["Hot Tap"]),
           (GUTTER, TOP, PAGE_W - 2 * GUTTER, 34), tiles=True)
    text_card(p, "card_title", "Deep Dive Title", (GUTTER, TOP + 38, PAGE_W - 2 * GUTTER, 26), size=13,
              color_hex=INK, bold=True)
    kpi_y = TOP + 68
    kpi_row(p, [
        Kpi("kpi_score", "Current Risk Score", "Risk score", "0-100, current"),
        Kpi("kpi_pressure", "Cost Pressure", "Cost pressure", "12-month change in the cost mix"),
        Kpi("kpi_var", "Value at Risk", "Value at risk", "Uncommitted 24-month spend x cost pressure", 1e6, 1),
        Kpi("kpi_load", "Tightest Pool Load", "Peak crew load", "Busiest 3 months of the next 24, tightest pool"),
        Kpi("kpi_top", "Top Contractor Share", "Largest contractor share", "Of last-12-month spend"),
        Kpi("kpi_actions", "Active Actions", "Active actions", "Open and in progress"),
    ], y=kpi_y)
    ya = kpi_y + KPI_H + GUTTER
    half = (BOTTOM - ya - GUTTER) // 2
    yb = ya + half + GUTTER
    chart(p, "bar_buildup", "clusteredBarChart", "Score build-up", g.box(0, 3, ya, half),
          {"Category": [proj(DIMENSION, active=True)], "Y": [proj(m("Weighted Points"), name="Points")],
           "Tooltips": [proj(m("Current Dimension Score"), name="Dimension score"),
                        proj(m("Points Change 3m"), name="Change in 3 months")]},
          tip="Points each dimension adds to the score (dimension score x weight), coloured by band",
          sort=[(m("Weighted Points"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Dimension Color")))
    chart(p, "bar_drivers", "clusteredBarChart", "What drives cost pressure", g.box(0, 3, yb, BOTTOM - yb),
          {"Category": [proj(INDICATOR, active=True)], "Y": [proj(m("Driver Contribution"), name="Contribution")],
           "Tooltips": [proj(m("Driver Change"), name="12-month change"), proj(m("Driver Weight"), name="Weight")]},
          tip="Each index's weight in the cost mix x its 12-month change",
          sort=[(m("Driver Contribution"), "Descending")],
          # room for the longest index name, "Pipefitter wages (plumber proxy)"
          objects=chart_objects(labels={}, y_show=False, y_grid=False, label_room=62,
                                colors=rule_colors("Indicator Color")))
    ex = "FactExplanation"
    # Six columns wide, and without the next-step and data-notes rows (the actions table beside it and the Market
    # Data page show those), so the explanation fits without scrolling for every sub-category.
    table(p, "tbl_explanation", "Why the score is what it is", g.box(3, 6, ya, BOTTOM - ya),
          [(c(ex, "Section"), "Topic"), (c(ex, "Text"), "Explanation"), (c(ex, "Evidence"), "Evidence")],
          tip="Written by fixed rules from the scored data; evidence IDs point to the contract, scope, event or index",
          sort=[(c(ex, "Section"), "Ascending")], wrap=True,
          widths=[(c(ex, "Section"), 84), (c(ex, "Text"), 410), (c(ex, "Evidence"), 104)],
          filters=[filter_in(p.fid("why_sections"), c(ex, "Section"), ["Next step", "Data notes"], exclude=True,
                             hidden=True)])
    chart(p, "line_crews", "lineChart", "Crews needed vs available, next 24 months", g.box(9, 3, ya, half),
          {"Category": [proj(MONTH, active=True)],
           "Y": [proj(m("Crew Demand"), name="Crews needed"), proj(m("Crews Available"), name="Crews available")]},
          tip="Crews per month: forecast work vs what qualified contractors can offer",
          sort=[(MONTH, "Ascending")],
          objects=chart_objects(legend="Top", line=True, dates=True,
                                colors=measure_colors([(m("Crew Demand"), YELLOW), (m("Crews Available"), CHARCOAL)])),
          filters=[next_24_months(p, "crews_window")])
    act = "FactAction"
    table(p, "tbl_actions", "Active actions", g.box(9, 3, yb, BOTTOM - yb),
          [(c(act, "Title"), "Action"), (c(act, "Priority"), "Priority"), (c(act, "DueDate"), "Due")],
          tip="Open and in-progress actions for this sub-category; the Actions page has owners and values",
          sort=[(c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")], wrap=True,
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "DueDate"), "fontColor", "Due Color")],
          widths=[(c(act, "Title"), Rest()), (c(act, "Priority"), Fit("Medium")), (c(act, "DueDate"), DATE_FIT)],
          filters=[filter_in(p.fid("active_only"), c(act, "Status"), ["Open", "In progress"])])
    return p


def page_capital(ctx: Ctx) -> Page:
    p = Page("p3_capital", "Capital Projects", "Capital Projects", panel=True,
             filters=[filter_in("p3_capital_family", FAMILY, ["Capital Projects"], locked=True)])
    header(p, ctx)
    panel_slicers(p, [Slc("slc_category", SHORT, "Sub-category", 6, select_all=True),
                      Slc("slc_project", c("DimProject", "ProjectName"), "Project", search=True),
                      Slc("slc_phase", c("DimProject", "Phase"), "Project phase", 4),
                      Slc("slc_region", REGION, "Region")])
    kpi_row(p, [
        Kpi("kpi_open", "Open Scopes", "Open scopes", "Scopes not yet awarded"),
        Kpi("kpi_at_risk", "Scopes at Risk", "Scopes at risk", "Open scopes with under 2 weeks of float"),
        Kpi("kpi_open_value", "Open Scope Value", "Open scope value", "Value of scopes not yet awarded", 0, 1),
        Kpi("kpi_ll", "Long-Lead at Risk", "Long-lead at risk", "Equipment orders due within 8 weeks or overdue"),
        Kpi("kpi_ll_value", "Long-Lead Value at Risk", "Long-lead value at risk", "Value not yet ordered", 1e6, 1),
        Kpi("kpi_thin", "Thin-Bid Events", "Thin-bid events", "Live events with 2 bids or fewer"),
    ])
    g = p.grid
    h2 = 290
    y3 = ROW2 + h2 + GUTTER
    sc = "FactScope"
    slack = m("Min Slack (weeks)")
    open_scopes = filter_in(p.fid("float_open"), c(sc, "Status"), OPEN_STATUSES, hidden=True)
    chart(p, "bar_float", "clusteredBarChart", "Open scopes with the least float", g.box(0, 5, ROW2, h2),
          {"Category": [proj(c(sc, "ScopeName"), active=True)], "Y": [proj(slack, name="Float (weeks)")]},
          tip="Weeks left to source and mobilize before the need-by date; under 2 weeks is late",
          sort=[(slack, "Ascending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Slack Color")),
          filters=[open_scopes,
                   filter_compare(p.fid("float_horizon"), c(sc, "WeeksToNeedBy"), "<=", 104, hidden=True),
                   filter_top_n(p.fid("float_bottom"), c(sc, "ScopeName"), slack, 10, top=False)])
    # The scope name says what the work is ("Ember: Station electrical"), so no sub-category column.
    table(p, "tbl_scopes", "Open scopes", g.box(5, 7, ROW2, h2),
          [(c(sc, "ScopeName"), "Scope"), (c(sc, "Status"), "Status"), (c(sc, "NeedByDate"), "Needed on site"),
           (m("Open Scope Value"), "Value"), (slack, "Float (weeks)"),
           (m("Engineering Maturity"), "Engineering complete")],
          tip="Scopes not yet awarded, least float first. Red late, orange under 2 weeks, yellow under 6",
          sort=[(slack, "Ascending")], cf=[(slack, "backColor", "Slack Color")], wrap=True,
          widths=[(c(sc, "ScopeName"), Rest("Driftwood: Commissioning support")),
                  (c(sc, "Status"), Fit("Not started")), (c(sc, "NeedByDate"), DATE_FIT),
                  (m("Open Scope Value"), Fit("$320.5M", "$1,512.4M")), (slack, Fit("-13.5", "-4.0")),
                  (m("Engineering Maturity"), Fit("100%", "100%"))],
          units=[money(m("Open Scope Value"))], totals=True,
          filters=[filter_in(p.fid("scopes_open"), c(sc, "Status"), OPEN_STATUSES)])
    # Bottom row, split so both tables keep their values on one line: the long-lead table needs 627 px, the sourcing
    # table 440 (column_widths raises if either stops fitting).
    sourcing_w = 445
    ll_w = g.x1 - g.x0 - GUTTER - sourcing_w
    ll = "FactLongLead"
    ll_value = agg(c(ll, "ValueCAD"), "Sum")
    table(p, "tbl_long_lead", "Long-lead equipment not yet ordered", (g.x0, y3, ll_w, BOTTOM - y3),
          [(c(ll, "Item"), "Item"), (c("DimProject", "ProjectName"), "Project"), (c(ll, "OrderByDate"), "Order by"),
           (c(ll, "LeadTimeWeeks"), "Lead time (weeks)"), (ll_value, "Value"), (c(ll, "OrderFlag"), "Flag")],
          tip="Soonest order-by date first. Order-by date = needed-on-site date minus lead time",
          sort=[(c(ll, "OrderByDate"), "Ascending")], cf=[(c(ll, "OrderFlag"), "backColor", "Order Flag Color")],
          wrap=True, widths=[(c(ll, "Item"), Rest("Motor control centres")),
                             (c("DimProject", "ProjectName"), Fit("Project Driftwood")),
                             (c(ll, "OrderByDate"), DATE_FIT), (c(ll, "LeadTimeWeeks"), Fit("100")),
                             (ll_value, Fit("$77.4M", "$236.9M")), (c(ll, "OrderFlag"), Fit("Order within 8 weeks"))],
          units=[money(ll_value)], totals=True,
          filters=[filter_in(p.fid("ll_not_ordered"), c(ll, "Status"), ["Not ordered"])])
    se = "FactSourcing"
    table(p, "tbl_sourcing", "Sourcing events, last 12 months", (g.x1 - sourcing_w, y3, sourcing_w, BOTTOM - y3),
          [(c(se, "EventID"), "Event"), (SHORT, "Sub-category"), (c(se, "Status"), "Status"),
           (agg(c(se, "Invited"), "Sum"), "Invited"), (agg(c(se, "Responded"), "Sum"), "Bids"),
           (m("Bid Turnout"), "Turnout")],
          tip="Lowest bid turnout first; turnout = bids / contractors invited",
          sort=[(m("Bid Turnout"), "Ascending")], cf=[(m("Bid Turnout"), "backColor", "Turnout Color")], totals=True,
          widths=[(c(se, "EventID"), Fit("SE-2025-009")), (SHORT, Rest("Commissioning")),
                  (c(se, "Status"), Fit("Evaluating")), (agg(c(se, "Invited"), "Sum"), Fit("10", "141")),
                  (agg(c(se, "Responded"), "Sum"), Fit("10", "100")), (m("Bid Turnout"), Fit("100%", "71%"))],
          filters=[months_from_as_of(p, "events_window", -12, 0)])
    return p


def page_tanks(ctx: Ctx) -> Page:
    p = Page("p4_tanks", "Tanks", "Tanks Program", panel=True,
             filters=[filter_in("p4_tanks_category", c("DimCategory", "CategoryID"), ["TANK"], locked=True)])
    header(p, ctx)
    panel_slicers(p, [Slc("slc_service_line", SERVICE_LINE, "Service line", 4),
                      Slc("slc_terminal", c("DimTerminal", "TerminalName"), "Terminal", 6, select_all=True),
                      *contractor_slicers("Contracts")])
    kpi_row(p, [
        Kpi("kpi_score", "Current Risk Score", "Tank risk score", "0-100, current"),
        Kpi("kpi_outages", "Outages Next 12M", "Outages, next 12 months",
            "Tank outages starting in the next 12 months"),
        Kpi("kpi_unassigned", "Unassigned Lines Next 12M", "Unassigned scope lines",
            "Outage scope lines in the next 12 months with no contractor"),
        Kpi("kpi_load", "Tightest Pool Load", "Tightest service line",
            "Busiest 3 months of crew demand vs crews available, tightest service line"),
        Kpi("kpi_top", "Top Contractor Share", "Largest contractor share", "Per service line, last 12 months"),
        Kpi("kpi_msas", "MSAs Expiring 12M", "MSAs expiring, 12 months", "Master services agreements"),
    ])
    g = p.grid
    h2 = 290
    y3 = ROW2 + h2 + GUTTER
    chart(p, "line_load", "lineChart", "Crew load by service line, next 24 months", g.box(0, 6, ROW2, h2),
          {"Category": [proj(MONTH, active=True)], "Series": [proj(SERVICE_LINE, name="Service line")],
           "Y": [proj(m("Crew Load"), name="Crew load")]},
          tip="Crews needed as a share of crews available; above 100% the work cannot all be crewed",
          sort=[(MONTH, "Ascending")],
          objects=chart_objects(legend="Top", legend_title="Service line", line=True, dates=True,
                                colors=series_colors(SERVICE_LINE, SERVICE_LINE_COLORS)),
          filters=[next_24_months(p, "load_window"), not_blank(p, "load_nonblank", SERVICE_LINE)])
    chart(p, "col_outages", "columnChart", "Outage scope lines by quarter", g.box(6, 6, ROW2, h2),
          {"Category": [proj(QUARTER, active=True)], "Series": [proj(SERVICE_LINE, name="Service line")],
           "Y": [proj(m("Outage Scope Lines"), name="Scope lines")]},
          tip="Next 24 months; an outage can need several service lines", sort=[(QUARTER, "Ascending")],
          objects=chart_objects(legend="Top", legend_title="Service line", y_title="Scope lines",
                                colors=series_colors(SERVICE_LINE, SERVICE_LINE_COLORS)),
          filters=[months_from_as_of(p, "outage_window", 0, 23), not_blank(p, "outage_nonblank", SERVICE_LINE)])
    chart(p, "bar_share", "hundredPercentStackedBarChart", "Share of spend by service line",
          g.box(0, 5, y3, BOTTOM - y3),
          {"Category": [proj(SERVICE_LINE, active=True)], "Series": [proj(CONTRACTOR_SHORT, name="Contractor")],
           "Y": [proj(m("Spend L12M"), name="12-month spend")]},
          tip="Last 12 months; one contractor above 60% is a concentration risk. The table beside it has the full "
              "contractor names",
          objects=chart_objects(legend="Right", legend_title="Contractor"),
          filters=[not_blank(p, "share_nonblank", SERVICE_LINE)])
    k = "FactContract"
    spend = agg(c(k, "Last12mSpendCAD"), "Sum")
    table(p, "tbl_msas", "Tank MSAs", g.box(5, 7, y3, BOTTOM - y3),
          [(c(k, "ContractID"), "Contract"), (CONTRACTOR, "Contractor"), (c(k, "ServiceLine"), "Service line"),
           (c(k, "ExpiryDate"), "Expires"), (m("Months to Expiry"), "Months left"),
           (agg(c(k, "ShareOfWallet"), "Avg"), "Share of wallet"), (spend, "12-month spend")],
          tip="Active master services agreements, soonest expiry first. Red within 6 months, orange 9, yellow 12",
          sort=[(m("Months to Expiry"), "Ascending")], cf=[(m("Months to Expiry"), "backColor", "Expiry Color")],
          wrap=True, widths=[(c(k, "ContractID"), Fit("MSA-069")), (CONTRACTOR, Rest()),
                             (c(k, "ServiceLine"), Fit("Mechanical Repair")), (c(k, "ExpiryDate"), DATE_FIT),
                             (m("Months to Expiry"), Fit("14.2")), (agg(c(k, "ShareOfWallet"), "Avg"), Fit("100%")),
                             (spend, Fit("$12.3M"))],
          units=[money(spend)],
          filters=[filter_in(p.fid("msa_type"), c(k, "ContractType"), ["Master services agreement"], hidden=True),
                   filter_in(p.fid("msa_status"), c(k, "Status"), ["Active", "Expiring within 6 months"])])
    return p


def page_digs(ctx: Ctx) -> Page:
    p = Page("p5_digs", "Digs", "Dig Program", panel=True,
             filters=[filter_in("p5_digs_category", c("DimCategory", "CategoryID"), ["CDIG", "IDIG"], locked=True)])
    header(p, ctx)
    dig_status = c("FactDig", "Status")
    panel_slicers(p, [Slc("slc_dig_type", SHORT, "Dig type", 2),
                      Slc("slc_region", REGION, "Region", 7, select_all=True),
                      Slc("slc_status", dig_status, "Dig status", 3),
                      *contractor_slicers("Digs")])
    next_12 = filter_in(p.fid("avg_cost_window"), c("DimMonth", "IsNext12Months"), [True], hidden=True)
    kpi_row(p, [
        Kpi("kpi_digs", "Digs Next 12M", "Digs, next 12 months", "Digs planned in the next 12 months"),
        Kpi("kpi_uncommitted", "Uncommitted Digs Next 12M", "Uncommitted digs",
            "Digs in the next 12 months with no contract yet"),
        Kpi("kpi_deferred", "Deferred Digs", "Deferred digs", "Digs moved out of their window"),
        Kpi("kpi_avg_cost", "Avg Cost per Dig", "Average cost per dig", "Next 12 months", 1e3, 0, [next_12]),
        Kpi("kpi_load", "Max Pool Load", "Peak regional crew load", "Busiest 3 months, tightest region"),
        Kpi("kpi_actions", "Active Actions", "Active actions", "Open and in progress"),
    ])
    g = p.grid
    h2 = 232
    # 24 months across: each month header ("Jan 2027") wraps onto two lines over a column just wide enough for
    # "116%", so the whole horizon fits without a sideways scroll bar.
    load_w = math.ceil(max(text_px("100%", 8), text_px("2027", 8), text_px("May", 8))) + MATRIX_CELL_PAD
    region_w = math.ceil(text_px("British Columbia", 8)) + MATRIX_CELL_PAD
    chart(p, "mtx_load", "pivotTable", "Dig crew load by region, next 24 months", g.box(0, 12, ROW2, h2),
          {"Rows": [proj(REGION, active=True, name="Region")], "Columns": [proj(MONTH_LABEL, active=True)],
           "Values": [proj(m("Crew Load"), name="Crew load")]},
          tip="Crews needed as a share of crews available. Red 100%+, orange 85%+, yellow 70%+",
          objects=matrix_objects(cf=[(m("Crew Load"), "backColor", "Load Color")], size=8,
                                 widths=[(REGION, region_w), (m("Crew Load"), load_w)]),
          filters=[next_24_months(p, "load_window")])
    y3 = ROW2 + h2 + GUTTER
    h3 = BOTTOM - y3
    chart(p, "bar_region", "clusteredBarChart", "Digs by region, next 12 months", g.box(0, 3, y3, h3),
          {"Category": [proj(REGION, active=True)],
           "Y": [proj(m("Digs Next 12M"), name="Digs"), proj(m("Uncommitted Digs Next 12M"), name="Uncommitted")]},
          tip="Digs planned in the next 12 months, and how many of them have no contract yet",
          sort=[(REGION, "Ascending")],
          objects=chart_objects(legend="Top", labels={}, y_show=False, y_grid=False, label_room=40,
                                colors=measure_colors([(m("Digs Next 12M"), CHARCOAL),
                                                       (m("Uncommitted Digs Next 12M"), YELLOW)])),
          filters=[not_blank(p, "region_nonblank", REGION)])
    chart(p, "col_status", "columnChart", "Digs by month and status", g.box(3, 4, y3, h3),
          {"Category": [proj(MONTH, active=True)], "Series": [proj(dig_status, name="Status")],
           "Y": [proj(m("Digs"), name="Digs")]},
          tip="Last 12 months and next 24", sort=[(MONTH, "Ascending")],
          objects=chart_objects(legend="Top", legend_title="Status", y_title="Digs", dates=True,
                                colors=series_colors(dig_status, DIG_STATUS_COLORS)),
          filters=[months_from_as_of(p, "status_window", -12, 23)])
    perf = [(m("On-Time % L4Q"), "On-time", "On-Time Color"), (m("NCRs per $1M L4Q"), "NCRs per $1M", "NCR Color"),
            (m("Performance Score L4Q"), "Score", "Performance Color")]
    table(p, "tbl_contractors", "Dig contractors", g.box(7, 5, y3, h3),
          [(CONTRACTOR, "Contractor"), (m("Spend L12M"), "12-month spend"),
           (m("Share of Spend L12M"), "Share"), perf[0][:2], perf[1][:2], perf[2][:2]],
          tip="Delivery and quality over the last four quarters, weighted by spend",
          sort=[(m("Spend L12M"), "Descending")], cf=[(f, "backColor", colour) for f, _, colour in perf],
          wrap=True, widths=[(CONTRACTOR, Rest()), (m("Spend L12M"), Fit("$21.8M", "$61.6M")),
                             (m("Share of Spend L12M"), Fit("100%", "100%")), (perf[0][0], Fit("100.0%", "93.7%")),
                             (perf[1][0], Fit("0.75", "0.64")), (perf[2][0], Fit("100", "76"))],
          units=[money(m("Spend L12M"))], totals=True,
          filters=[filter_compare(p.fid("contractors_active"), m("Spend L12M"), ">", 0, hidden=True)])
    return p


def page_contractors(ctx: Ctx) -> Page:
    p = Page("p6_contractors", "Contractors", "Contractor Early Warning", panel=True)
    header(p, ctx)
    panel_slicers(p, [Slc("slc_family", FAMILY, "Family", 3),
                      Slc("slc_category", SHORT, "Sub-category", 12, rows=6, search=True, select_all=True),
                      Slc("slc_size", c("DimContractor", "SizeTier"), "Contractor size", 3),
                      *reversed(contractor_slicers())])
    kpi_row(p, [
        Kpi("kpi_active", "Active Contractors", "Active contractors", "Spend in the last 12 months"),
        Kpi("kpi_ontime", "Contractors Below 85% On-Time", "Below 85% on time", "Last four quarters"),
        Kpi("kpi_ncr", "Contractors NCR Above 1.5", "Over 1.5 NCRs per $1M", "Last four quarters"),
        Kpi("kpi_msas", "MSAs Expiring 12M", "MSAs expiring, 12 months", "Master services agreements"),
        Kpi("kpi_thin", "Thin-Bid Events", "Thin-bid events", "Live events with 2 bids or fewer"),
        Kpi("kpi_spend", "Spend L12M", "Spend, last 12 months", "All selected contractors", 0, 1),
    ])
    g = p.grid
    h2 = 280                       # leaves room for ten bars below without a scroll bar
    y3 = ROW2 + h2 + GUTTER
    perf = [(m("On-Time % L4Q"), "On-time", "On-Time Color"), (m("NCRs per $1M L4Q"), "NCRs per $1M", "NCR Color"),
            (m("Performance Score L4Q"), "Score", "Performance Color")]
    # Nine columns wide, so every contractor name fits on one line and more rows show.
    table(p, "tbl_scorecard", "Contractor scorecard", g.box(0, 9, ROW2, h2),
          [(CONTRACTOR, "Contractor"), (m("Spend L12M"), "12-month spend"),
           (m("Share of Spend L12M"), "Share"), perf[0][:2], (m("On-Time Change (pts)"), "On-time change (pts)"),
           perf[1][:2], (m("TRIF L4Q"), "TRIF"), (m("Change Orders % L4Q"), "Change orders"), perf[2][:2]],
          tip="Last four quarters, weighted by spend; weakest score first. On-time below 85% or more than 1.5 NCRs "
              "per $1M triggers a performance review",
          sort=[(m("Performance Score L4Q"), "Ascending")], cf=[(f, "backColor", colour) for f, _, colour in perf],
          wrap=True, widths=[(CONTRACTOR, Rest("Farrowind Geotechnical Contractors Corp.")),
                             (m("Spend L12M"), Fit("$63.6M", "$921.3M")),
                             (m("Share of Spend L12M"), Fit("100%", "100%")),
                             (perf[0][0], Fit("100.0%", "92.6%")), (m("On-Time Change (pts)"), Fit("-13.5", "-1.1")),
                             (perf[1][0], Fit("0.75", "0.72")), (m("TRIF L4Q"), Fit("0.80", "0.59")),
                             (m("Change Orders % L4Q"), Fit("10.0%", "5.4%")), (perf[2][0], Fit("100", "72"))],
          units=[money(m("Spend L12M"))], totals=True,
          filters=[filter_compare(p.fid("scorecard_active"), m("Spend L12M"), ">", 0, hidden=True)])
    chart(p, "sct_ontime_ncr", "scatterChart", "On-time delivery vs quality", g.box(9, 3, ROW2, h2),
          {"Category": [proj(CONTRACTOR, active=True)], "X": [proj(m("On-Time % L4Q"), name="On-time")],
           "Y": [proj(m("NCRs per $1M L4Q"), name="NCRs per $1M")], "Size": [proj(m("Spend L4Q"), name="Spend")]},
          tip="Each bubble is a contractor; size = spend, colour = performance score. Bottom right is best",
          objects=chart_objects(x_title="On-time delivery", y_title="NCRs per $1M",
                                colors=rule_colors("Performance Color"),
                                extra={"categoryLabels": off()}))
    chart(p, "bar_concentration", "clusteredBarChart", "Largest contractor's share of spend, top 10",
          g.box(0, 5, y3, BOTTOM - y3),
          {"Category": [proj(SHORT, active=True)], "Y": [proj(m("Top Contractor Share"), name="Largest share")],
           "Tooltips": [proj(m("Top Contractor"), name="Contractor")]},
          tip="Sub-categories where one contractor takes the most of the last 12 months' spend (tanks: per service "
              "line). Red 75%+, orange 60%+",
          sort=[(m("Top Contractor Share"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, colors=rule_colors("Top Share Color")),
          filters=[filter_top_n(p.fid("top_concentration"), SHORT, m("Top Contractor Share"), 10)])
    k = "FactContract"
    spend = agg(c(k, "Last12mSpendCAD"), "Sum")
    # The contract ID says the type (MSA- for master services agreements, PC- for project contracts).
    table(p, "tbl_expiring", "Contracts expiring in the next 12 months", g.box(5, 7, y3, BOTTOM - y3),
          [(c(k, "ContractID"), "Contract"), (CONTRACTOR, "Contractor"), (SHORT, "Sub-category"),
           (c(k, "ExpiryDate"), "Expires"), (m("Months to Expiry"), "Months left"), (spend, "12-month spend")],
          tip="Soonest first; main contracts expiring within 9 months raise a renewal action. MSA = master services "
              "agreement, PC = project contract",
          sort=[(m("Months to Expiry"), "Ascending")], cf=[(m("Months to Expiry"), "backColor", "Expiry Color")],
          wrap=True, widths=[(c(k, "ContractID"), Fit("MSA-069")), (CONTRACTOR, Rest()), (SHORT, SHORT_FIT),
                             (c(k, "ExpiryDate"), DATE_FIT), (m("Months to Expiry"), Fit("14.2")),
                             (spend, Fit("$154.0M"))],
          units=[money(spend)],
          filters=[filter_compare(p.fid("expiry_window"), c(k, "MonthsToExpiry"), ">=", 0, upper=("<=", 12),
                                  hidden=True)])
    return p


def page_actions(ctx: Ctx) -> Page:
    p = Page("p7_actions", "Actions", "Action Tracker", panel=True)
    header(p, ctx)
    act = "FactAction"
    panel_slicers(p, [Slc("slc_status", c(act, "Status"), "Status", 3),
                      Slc("slc_priority", c(act, "Priority"), "Priority", 2),
                      Slc("slc_type", RULE_NAME, "Action type", 10, rows=5, select_all=True),
                      Slc("slc_owner", c(act, "OwnerRole"), "Owner"),
                      Slc("slc_category", SHORT, "Sub-category", search=True),
                      Slc("slc_due", c(act, "DueDate"), "Due date", between=True)])
    kpi_row(p, [
        Kpi("kpi_active", "Active Actions", "Active", "Open and in progress"),
        Kpi("kpi_high", "High Priority Active", "High priority", "Active actions with high priority"),
        Kpi("kpi_overdue", "Overdue Actions", "Overdue", "Active and past the due date"),
        Kpi("kpi_done", "Done Actions", "Done", "Trigger cleared"),
        Kpi("kpi_stake", "Value at Stake Card", "Value at stake", "Spend covered by active actions", 1e6, 1),
        Kpi("kpi_protected", "Value Protected", "Value protected", "Estimated cost avoided by done actions", 1e6, 1),
    ])
    g = p.grid
    h2 = 300                       # leaves room for all nine active action types below
    value = agg(c(act, "ValueAtStakeCAD"), "Sum")
    # The long "why" text is not a column (it made every row six lines tall): the box at the bottom right shows it for
    # the selected row, so a row here takes one or two lines.
    table(p, "tbl_actions", "Actions", g.box(0, 12, ROW2, h2),
          [(c(act, "ActionID"), "ID"), (SHORT, "Sub-category"), (RULE_NAME, "Type"), (c(act, "Title"), "Action"),
           (c(act, "OwnerRole"), "Owner"), (c(act, "Priority"), "Priority"),
           (c(act, "Status"), "Status"), (c(act, "DueDate"), "Due"), (value, "Value")],
          tip="Open = raised at the latest review; In progress = raised earlier and still triggered; Done = trigger "
              "cleared. Select a row to see why the action was raised.",
          sort=[(c(act, "Status"), "Ascending"), (c(act, "Priority"), "Ascending"), (c(act, "DueDate"), "Ascending")],
          cf=[(c(act, "Priority"), "fontColor", "Priority Color"), (c(act, "Status"), "fontColor", "Status Color"),
              (c(act, "DueDate"), "fontColor", "Due Color")],
          # widths for the most one-line rows: the longer titles, owners and types wrap onto two lines
          widths=[(c(act, "ActionID"), Fit("ACT-014")), (SHORT, SHORT_FIT), (RULE_NAME, Fit("Contract renewal")),
                  (c(act, "Title"), Rest()), (c(act, "OwnerRole"), Fit("Project Procurement Lead")),
                  (c(act, "Priority"), Fit("Medium")), (c(act, "Status"), Fit("In progress")),
                  (c(act, "DueDate"), DATE_FIT), (value, Fit("$154.0M", "$1,509.1M"))],
          units=[money(value)], wrap=True, totals=True)
    y3 = ROW2 + h2 + GUTTER
    status = c(act, "Status")
    chart(p, "bar_owner_status", "barChart", "Actions by owner and status", g.box(0, 5, y3, BOTTOM - y3),
          {"Category": [proj(c(act, "OwnerRole"), active=True)], "Series": [proj(status, name="Status")],
           "Y": [proj(m("Actions"), name="Actions")]},
          sort=[(m("Actions"), "Descending")],
          objects=chart_objects(legend="Top", legend_title="Status", y_grid=False, label_room=60,
                                colors=series_colors(status, ACTION_STATUS_COLORS)))
    chart(p, "bar_type", "clusteredBarChart", "Active actions by type", g.box(5, 4, y3, BOTTOM - y3),
          {"Category": [proj(RULE_NAME, active=True)], "Y": [proj(m("Active Actions"), name="Active actions")],
           "Tooltips": [proj(c("DimRule", "Dimension"), name="Risk dimension")]},
          tip="What raised the open and in-progress actions; the Method page lists each rule",
          sort=[(m("Active Actions"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, label_room=40, colors=single_color(YELLOW)))
    # a one-cell table: its yellow header names the box and the text wraps
    table(p, "tbl_why", "", g.box(9, 3, y3, BOTTOM - y3), [(m("Action Detail"), "Why this action")],
          tip="Select a row in the Actions table to see why the action was raised and what to do next",
          wrap=True, widths=[(m("Action Detail"), Rest())])
    return p


def page_market(ctx: Ctx) -> Page:
    p = Page("p8_market", "Market Data", "Market Data", panel=True)
    header(p, ctx)
    di = "DimIndicator"
    panel_slicers(p, [Slc("slc_driver", c(di, "Driver"), "Cost driver", 6, default=["Materials"]),
                      # the full "US Bureau of Labor Statistics" is cut off in a list this narrow
                      Slc("slc_source", c(di, "SourceShort"), "Source", 3),
                      Slc("slc_indicator", INDICATOR, "Indicator", 26, rows=10, search=True, select_all=True)])
    kpi_row(p, [
        Kpi("kpi_tracked", "Indicators Tracked", "Indices tracked", "Public indices with published data"),
        Kpi("kpi_rising", "Indicators Rising 5%", "Up 5% or more", "Latest 12 published months vs the 12 before"),
        Kpi("kpi_change", "Indicator Change", "Average 12-month change", "Simple average of the selected indices"),
        Kpi("kpi_latest", "Latest Indicator Month", "Latest data", "Most recent published month"),
    ])
    g = p.grid
    h2 = 300
    y3 = ROW2 + h2 + GUTTER
    # series and value need different names: two projections named alike break the query
    chart(p, "line_indices", "lineChart", "Public indices, 2019 average = 100", g.box(0, 12, ROW2, h2),
          {"Category": [proj(MONTH, active=True)], "Series": [proj(INDICATOR, name="Indicator")],
           "Y": [proj(m("Indicator Index"), name="Index")]},
          tip="Monthly values rebased to their 2019 average so different units can be compared",
          sort=[(MONTH, "Ascending")],
          objects=chart_objects(legend="Top", line=True, dates=True, y_title="Index (2019 = 100)"))
    table(p, "tbl_indicators", "Indicators", g.box(0, 8, y3, BOTTOM - y3),
          [(INDICATOR, "Indicator"), (c(di, "Driver"), "Driver"), (c(di, "Source"), "Source"),
           (c(di, "LatestMonth"), "Latest data"), (m("Indicator Change"), "12-month change"),
           (c(di, "LagMonths"), "Lag (months)"), (c(di, "URL"), "Link")],
          tip="12-month change = average of the latest 12 published months vs the 12 before",
          sort=[(m("Indicator Change"), "Descending")], cf=[(m("Indicator Change"), "backColor", "Indicator Color")],
          # "Regional labour" wraps onto two lines; the rest stays on one
          wrap=True, widths=[(INDICATOR, Rest("Pipefitter wages (plumber proxy)")), (c(di, "Driver"), Fit("Equipment")),
                             (c(di, "Source"), Fit("US Bureau of Labor Statistics")),
                             (c(di, "LatestMonth"), Fit("Nov 2026")),
                             (m("Indicator Change"), Fit("+18.5%")), (c(di, "LagMonths"), Fit("12")),
                             (c(di, "URL"), Fit())],
          url_icon=True)
    chart(p, "bar_changes", "clusteredBarChart", "12-month change by indicator", g.box(8, 4, y3, BOTTOM - y3),
          {"Category": [proj(INDICATOR, active=True)], "Y": [proj(m("Indicator Change"), name="12-month change")]},
          tip="Red 5%+, orange 2%+, yellow up to 2%, green falling",
          sort=[(m("Indicator Change"), "Descending")],
          objects=chart_objects(labels={}, y_show=False, y_grid=False, label_room=55,
                                colors=rule_colors("Indicator Color")))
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
        "evidence behind it; the table on the right lists them. Actions come from three reviews: six months ago, "
        "three months ago and now. Raised at the latest review = Open; raised earlier and still triggered = In "
        "progress; trigger cleared = Done.",
        "Value protected is estimated for completed renewal, capacity, long-lead and award actions as value x cost "
        "pressure when raised.",
    ]),
]   # what is made up and what is public data: the data notes table under this text


def method_paragraphs() -> list[dict]:
    out = []
    for i, (heading, blocks) in enumerate(METHOD):
        if i:
            out.append(paragraph(text_run(" ", 5)))
        out.append(paragraph(text_run(heading, 11, INK, bold=True)))
        for block in blocks:
            if isinstance(block, tuple):
                out += [bullet(text_run(line, TEXT_PT, INK)) for line in block]
            else:
                out.append(paragraph(text_run(block, TEXT_PT, INK)))
    return out


def page_method(ctx: Ctx) -> Page:
    p = Page("p9_method", "Method", "Method", panel=False)
    header(p, ctx)
    g = p.grid
    left_x, _, left_w, _ = g.box(0, 6, TOP, 0)
    method_h = 340
    textbox(p, "txt_method", (left_x, TOP, left_w, method_h), method_paragraphs(), background=WHITE, border=True,
            pad=8)
    notes_y = TOP + method_h + GUTTER
    table(p, "tbl_notes", "Data notes", (left_x, notes_y, left_w, BOTTOM - notes_y),
          [(c("Meta", "Key"), "Item"), (c("Meta", "Value"), "Note")], wrap=True,
          widths=[(c("Meta", "Key"), Fit("Refreshed: US Labor Statistics")), (c("Meta", "Value"), Rest())],
          filters=[filter_in(p.fid("notes"), c("Meta", "Key"), ["AsOfDate", "AsOfLabel", "GeneratedAtUTC", "Seed"],
                             exclude=True, hidden=True)])
    dd = "DimDimension"
    dims_h = 240                   # all five dimensions without a scroll bar
    table(p, "tbl_dimensions", "Risk dimensions", g.box(6, 6, TOP, dims_h),
          [(DIMENSION, "Dimension"), (c(dd, "WeightLabel"), "Weight"), (c(dd, "Description"), "What it measures")],
          sort=[(c(dd, "WeightLabel"), "Descending")], wrap=True,
          widths=[(DIMENSION, Fit("Supply Chain")), (c(dd, "WeightLabel"), Fit("40%")), (c(dd, "Description"), Rest())])
    rules_y = TOP + dims_h + GUTTER
    table(p, "tbl_rules", "What raises an action", g.box(6, 6, rules_y, BOTTOM - rules_y),
          [(RULE_NAME, "Action type"), (c("DimRule", "Dimension"), "Dimension"), (c("DimRule", "Trigger"), "Trigger")],
          tip="Checked for every sub-category at each review",
          sort=[(RULE_NAME, "Ascending")], wrap=True,
          widths=[(RULE_NAME, Fit("Alternate contractor")), (c("DimRule", "Dimension"), Fit("Supply Chain")),
                  (c("DimRule", "Trigger"), Rest())])
    return p


PAGE_BUILDERS = [page_pulse, page_deep_dive, page_capital, page_tanks, page_digs, page_contractors, page_actions,
                 page_market, page_method]


# ============================================================================= theme
def _fill(hex_code: str) -> dict:
    return {"solid": {"color": hex_code}}


def theme() -> dict:
    """Custom theme: house colours and fonts for every visual, including ones added later in Desktop."""
    title = {"show": True, "fontColor": _fill(INK), "fontSize": TITLE_PT, "bold": False, "alignment": "left",
             "fontFamily": FONT_UI, "titleWrap": False}
    border = {"show": True, "color": _fill(BORDER), "width": 1, "radius": 0}
    axis_style = {"labelColor": _fill(INK), "fontSize": TEXT_PT, "fontFamily": FONT_UI, "titleColor": _fill(INK),
                  "titleFontSize": TEXT_PT, "titleFontFamily": FONT_UI, "gridlineColor": _fill(GRIDLINE),
                  "gridlineStyle": "dotted"}
    values = {"backColorPrimary": _fill(WHITE), "backColorSecondary": _fill(ALT_ROW), "fontColorPrimary": _fill(INK),
              "fontColorSecondary": _fill(INK), "fontFamily": FONT_UI, "fontSize": TEXT_PT}
    total = {"backColor": _fill(BLACK), "fontColor": _fill(WHITE), "fontFamily": FONT_UI, "fontSize": TEXT_PT,
             "bold": True}
    grid = {"gridHorizontal": True, "gridHorizontalColor": _fill(RULE), "gridHorizontalWeight": 1,
            "gridVertical": True, "gridVerticalColor": _fill(RULE), "gridVerticalWeight": 1,
            "outlineColor": _fill(RULE), "outlineWeight": 1, "rowPadding": 2}
    t_header = {"backColor": _fill(YELLOW), "fontColor": _fill(BLACK), "fontFamily": FONT_UI, "fontSize": TEXT_PT,
                "bold": False, "wordWrap": True}
    m_header = {"backColor": _fill(BLACK), "fontColor": _fill(WHITE), "fontFamily": FONT_UI, "fontSize": TEXT_PT}
    no_buttons = [{"show": False}]   # the base theme turns on a "Filter (n)" button on every table and matrix
    table_style = {"columnHeaders": [t_header], "values": [values], "total": [total], "grid": [grid],
                   "actionButtonSection": no_buttons}
    matrix_style = {"columnHeaders": [m_header], "rowHeaders": [m_header], "values": [values],
                    "grid": [dict(grid, outlineColor=_fill(BORDER))], "total": [total], "rowTotal": [total],
                    "columnTotal": [total], "subTotals": [total], "actionButtonSection": no_buttons}
    return {
        "$schema": THEME_SCHEMA,
        "name": "Construction Cockpit",
        "dataColors": DATA_COLORS,
        "foreground": INK, "background": WHITE, "tableAccent": YELLOW,
        "good": LEAF, "neutral": YELLOW, "bad": CHERRY, "hyperlink": OCEAN,
        "textClasses": {   # display names here; the visual styles below take Power BI's font stacks
            "callout": {"fontFace": "DIN", "fontSize": KPI_VALUE_PT, "color": INK},
            "title": {"fontFace": "Segoe UI", "fontSize": TITLE_PT, "color": INK},
            "largeTitle": {"fontFace": "Segoe UI", "fontSize": 14, "color": INK},
            "header": {"fontFace": "Segoe UI", "fontSize": 10, "color": INK},
            "label": {"fontFace": "Segoe UI", "fontSize": TEXT_PT, "color": INK},
        },
        "visualStyles": {
            "*": {"*": {
                "title": [title],
                "subTitle": [{"show": False, "fontColor": _fill(GREY), "fontSize": TEXT_PT, "fontFamily": FONT_UI}],
                "border": [border],
                "dropShadow": [{"show": False}],
                "background": [{"show": True, "color": _fill(WHITE), "transparency": 0}],
                "padding": [{"top": 4, "bottom": 4, "left": 6, "right": 6}],
                "spacing": [{"customizeSpacing": True, "spaceBelowTitle": 2, "spaceBelowSubTitle": 2,
                             "spaceBelowTitleArea": 4, "spaceAbovePlotArea": 4}],
                "categoryAxis": [axis_style],
                "valueAxis": [axis_style],
                "legend": [{"position": "Top", "labelColor": _fill(INK), "fontSize": TEXT_PT, "fontFamily": FONT_UI,
                            "showTitle": True}],
                "labels": [{"color": _fill(INK), "fontSize": TEXT_PT, "fontFamily": FONT_UI}],
            }},
            "page": {"*": {"background": [{"color": _fill(WHITE), "transparency": 0}],
                           "outspace": [{"color": _fill(WHITE)}]}},
            "lineChart": {"*": {"lineStyles": [{"lineChartType": "linear", "strokeWidth": 2}]}},
            "slicer": {"*": {
                "title": [{"show": False}],
                "header": [{"show": True, "fontColor": _fill(INK), "textSize": 10, "bold": False,
                            "fontFamily": FONT_UI}],
                "background": [{"show": False}],
                "border": [border],
                "items": [{"fontColor": _fill(INK), "textSize": TEXT_PT, "fontFamily": FONT_UI, "padding": 2}],
                "dropdown": [{"accentBarShow": False, "borderRadius": 0}],
            }},
            "card": {"*": {
                "title": [dict(title, alignment="center", fontSize=KPI_LABEL_PT)],
                "labels": [{"color": _fill(INK), "fontSize": KPI_VALUE_PT, "fontFamily": FONT_VALUE, "bold": False}],
                "categoryLabels": [{"show": False}],
            }},
            "textbox": {"*": {"border": [{"show": False}], "background": [{"show": False}]}},
            "actionButton": {"*": {"border": [{"show": False}], "background": [{"show": False}]}},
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
def check_layout() -> None:
    """Build every page in memory, so a layout error (columns that do not fit, a visual off the page) stops the
    generator before it clears the old project."""
    ctx = Ctx(False, {key: f"bg_{key}.png" for key in BRAND_FILES})
    for build in PAGE_BUILDERS:
        build(ctx)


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
