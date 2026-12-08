"""Helpers for writing Power BI enhanced report format (PBIR) JSON by hand.

Conventions:
  * formatting values are expressions: strings "'text'", numbers "10D", integers "2L", booleans "true";
  * page and visual names match ^[\\w-]+$ (max 50 characters) and equal their folder names;
  * files are UTF-8 without BOM.
"""
from __future__ import annotations

import json
from pathlib import Path

FABRIC = "https://developer.microsoft.com/json-schemas/fabric"
# Newest published schema versions. Desktop 2.160 itself writes report 3.4.0 / visualContainer 2.15.0,
# which are not published, and reads these older versions.
VERSIONS = {"visualContainer": "2.13.0", "page": "2.1.0", "pagesMetadata": "1.1.0", "versionMetadata": "1.0.0",
            "report": "3.3.0"}
PBIR_SCHEMA = f"{FABRIC}/item/report/definitionProperties/2.0.0/schema.json"
PBISM_SCHEMA = f"{FABRIC}/item/semanticModel/definitionProperties/1.0.0/schema.json"
PBIP_SCHEMA = f"{FABRIC}/pbip/pbipProperties/1.0.0/schema.json"
PLATFORM_SCHEMA = f"{FABRIC}/gitIntegration/platformProperties/2.0.0/schema.json"
THEME_SCHEMA = ("https://raw.githubusercontent.com/microsoft/powerbi-desktop-samples/main/"
                "Report%20Theme%20JSON%20Schema/reportThemeSchema-2.160.json")
VERSION_AT_IMPORT = {"visual": "2.15.0", "report": "3.4.0", "page": "2.3.1"}  # as written by Desktop 2.160
BASE_THEME = "Fluent2-CY26SU11"
# Font stacks as Power BI's format pane writes them; a bare "DIN" is not a font the browser knows (it falls back
# to a serif face). Theme text classes take the display names instead ("Segoe UI", "DIN").
FONT_SEGOE_UI = "'Segoe UI', wf_segoe-ui_normal, helvetica, arial, sans-serif"
FONT_DIN = "wf_standard-font, helvetica, arial, sans-serif"
REPORT_SETTINGS = {"useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
                   "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True,
                   "useEnhancedTooltips": True, "useDefaultAggregateDisplayName": True}


def schema(kind: str) -> str:
    return f"{FABRIC}/item/report/definition/{kind}/{VERSIONS[kind]}/schema.json"


# ----------------------------------------------------------------------------- literals
def lit_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        f = float(v)
        return f"{int(f)}D" if f.is_integer() else f"{f!r}D"
    return "'" + str(v).replace("'", "''") + "'"


def L(v) -> dict:
    """A formatting value holding a literal."""
    return {"expr": {"Literal": {"Value": lit_value(v)}}}


def LInt(v: int) -> dict:
    """Integer literal, for integer-typed properties (labelPrecision, shapeAngle, ...)."""
    return {"expr": {"Literal": {"Value": f"{int(v)}L"}}}


def color(hex_code: str) -> dict:
    return {"solid": {"color": L(hex_code)}}


def color_by(field: dict) -> dict:
    """Colour taken from a measure that returns a hex code (conditional formatting by field value)."""
    return {"solid": {"color": {"expr": field}}}


def resource_item(item_name: str) -> dict:
    return {"expr": {"ResourcePackageItem": {"PackageName": "RegisteredResources", "PackageType": 1,
                                             "ItemName": item_name}}}


def image_value(item_name: str, scaling: str = "Fit") -> dict:
    return {"image": {"name": L(item_name), "url": resource_item(item_name), "scaling": L(scaling)}}


# ----------------------------------------------------------------------------- fields
AGG = {"Sum": 0, "Avg": 1, "DistinctCount": 2, "Min": 3, "Max": 4, "CountNonNull": 5}
_AGG_NAME = {v: k for k, v in AGG.items()}
_AGG_NATIVE = {0: "Sum of {}", 1: "Average of {}", 2: "Count of {}", 3: "First {}", 4: "Last {}", 5: "Count of {}"}


def col(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def meas(entity: str, prop: str) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def agg(field: dict, fn: str) -> dict:
    return {"Aggregation": {"Expression": field, "Function": AGG[fn]}}


def query_ref(field: dict) -> str:
    if "Aggregation" in field:
        a = field["Aggregation"]
        return f"{_AGG_NAME[a['Function']]}({query_ref(a['Expression'])})"
    kind = "Column" if "Column" in field else "Measure"
    return f'{field[kind]["Expression"]["SourceRef"]["Entity"]}.{field[kind]["Property"]}'


def native_ref(field: dict) -> str:
    if "Aggregation" in field:
        a = field["Aggregation"]
        return _AGG_NATIVE[a["Function"]].format(native_ref(a["Expression"]))
    kind = "Column" if "Column" in field else "Measure"
    return field[kind]["Property"]


def proj(field: dict, *, active: bool | None = None, name: str | None = None) -> dict:
    """One field-well entry; name renames the field in this visual only."""
    p = {"field": field, "queryRef": query_ref(field), "nativeQueryRef": name or native_ref(field)}
    if name:
        p["displayName"] = name
    if active is not None:
        p["active"] = active
    return p


def query(roles: dict[str, list[dict]], sort: list[tuple[dict, str]] | None = None) -> dict:
    q = {"queryState": {role: {"projections": ps} for role, ps in roles.items() if ps}}
    if sort:
        q["sortDefinition"] = {"sort": [{"field": f, "direction": d} for f, d in sort]}
    return q


# ----------------------------------------------------------------------------- formatting objects
def obj(props: dict, selector: dict | None = None) -> dict:
    entry = {"properties": props}
    if selector is not None:
        entry["selector"] = selector
    return entry


def sel_field(field: dict) -> dict:
    """Selector for one measure or column of a visual."""
    return {"metadata": query_ref(field)}


def sel_cells(field: dict) -> dict:
    """Selector for all value cells of one field (conditional formatting)."""
    return {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": query_ref(field)}


def sel_all_points() -> dict:
    """Selector for every data point of a chart (rule-based colours)."""
    return {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}


def sel_category(field: dict, value) -> dict:
    return {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": field,
                                                 "Right": {"Literal": {"Value": lit_value(value)}}}}}]}


# ----------------------------------------------------------------------------- filters
def _alias(entity: str, used: set[str]) -> str:
    base = (entity.strip("_") or "t")[0].lower()
    name, i = base, 1
    while name in used:
        name, i = f"{base}{i}", i + 1
    used.add(name)
    return name


def _rebind(field: dict, aliases: dict[str, str]) -> dict:
    kind = "Column" if "Column" in field else "Measure"
    ent = field[kind]["Expression"]["SourceRef"]["Entity"]
    return {kind: {"Expression": {"SourceRef": {"Source": aliases[ent]}}, "Property": field[kind]["Property"]}}


def filter_in(name: str, field: dict, values: list, *, hidden: bool = False, locked: bool = False,
              exclude: bool = False) -> dict:
    """Basic filter: field IN (values), or NOT IN with exclude=True."""
    ent = field["Column"]["Expression"]["SourceRef"]["Entity"]
    aliases = {ent: _alias(ent, set())}
    cond = {"In": {"Expressions": [_rebind(field, aliases)],
                   "Values": [[{"Literal": {"Value": lit_value(v)}}] for v in values]}}
    if exclude:
        cond = {"Not": {"Expression": cond}}
    flt = {"name": name, "field": field, "type": "Categorical",
           "filter": {"Version": 2, "From": [{"Name": aliases[ent], "Entity": ent, "Type": 0}],
                      "Where": [{"Condition": cond}]},
           "howCreated": "User"}
    if hidden:
        flt["isHiddenInViewMode"] = True
    if locked:
        flt["isLockedInViewMode"] = True
    return flt


_OPS = {"=": 0, ">": 1, ">=": 2, "<": 3, "<=": 4}


def _num(value, integer: bool) -> dict:
    """Number literal: whole-number columns compare with 12L, decimal columns with 12D."""
    return {"Literal": {"Value": f"{int(value)}L" if integer else lit_value(float(value))}}


def filter_compare(name: str, field: dict, op: str, value, *, integer: bool = False, hidden: bool = False,
                   upper: tuple[str, float] | None = None) -> dict:
    """Advanced filter on a column or measure: field <op> value [and field <op2> value2]."""
    kind = "Column" if "Column" in field else "Measure"
    ent = field[kind]["Expression"]["SourceRef"]["Entity"]
    aliases = {ent: _alias(ent, set())}
    left = _rebind(field, aliases)
    cond = {"Comparison": {"ComparisonKind": _OPS[op], "Left": left, "Right": _num(value, integer)}}
    if upper:
        cond = {"And": {"Left": cond, "Right": {"Comparison": {"ComparisonKind": _OPS[upper[0]], "Left": left,
                                                               "Right": _num(upper[1], integer)}}}}
    flt = {"name": name, "field": field, "type": "Advanced",
           "filter": {"Version": 2, "From": [{"Name": aliases[ent], "Entity": ent, "Type": 0}],
                      "Where": [{"Condition": cond}]},
           "howCreated": "User"}
    if hidden:
        flt["isHiddenInViewMode"] = True
    return flt


def filter_top_n(name: str, field: dict, by: dict, n: int, *, top: bool = True, hidden: bool = True) -> dict:
    f_ent = field["Column"]["Expression"]["SourceRef"]["Entity"]
    b_kind = "Measure" if "Measure" in by else "Column"
    b_ent = by[b_kind]["Expression"]["SourceRef"]["Entity"]
    used: set[str] = set()
    inner = {f_ent: _alias(f_ent, used)}
    if b_ent not in inner:
        inner[b_ent] = _alias(b_ent, used)
    sub = {"Version": 2, "From": [{"Name": a, "Entity": e, "Type": 0} for e, a in inner.items()],
           "Select": [dict(_rebind(field, inner), Name="field")],
           "OrderBy": [{"Direction": 2 if top else 1, "Expression": _rebind(by, inner)}], "Top": n}
    outer = {f_ent: _alias(f_ent, {"subquery"})}
    flt = {"name": name, "field": field, "type": "TopN",
           "filter": {"Version": 2,
                      "From": [{"Name": "subquery", "Expression": {"Subquery": {"Query": sub}}, "Type": 2},
                               {"Name": outer[f_ent], "Entity": f_ent, "Type": 0}],
                      "Where": [{"Condition": {"In": {"Expressions": [_rebind(field, outer)],
                                                      "Table": {"SourceRef": {"Source": "subquery"}}}}}]},
           "howCreated": "User"}
    if hidden:
        flt["isHiddenInViewMode"] = True
    return flt


# ----------------------------------------------------------------------------- containers & files
def visual(name: str, visual_type: str, pos: tuple, *, q: dict | None = None, objects: dict | None = None,
           container: dict | None = None, filters: list | None = None, z: int = 0, tab: int | None = None,
           extra_visual: dict | None = None, extra: dict | None = None) -> dict:
    """visual.json content. pos = (x, y, width, height)."""
    x, y, w, h = pos
    v: dict = {"visualType": visual_type}
    if q:
        v["query"] = q
    if objects:
        v["objects"] = objects
    if container:
        v["visualContainerObjects"] = container
    v["drillFilterOtherVisuals"] = True
    if extra_visual:
        v.update(extra_visual)
    d = {"$schema": schema("visualContainer"), "name": name,
         "position": {"x": x, "y": y, "z": z, "height": h, "width": w, "tabOrder": z if tab is None else tab},
         "visual": v}
    if filters:
        d["filterConfig"] = {"filters": filters}
    if extra:
        d.update(extra)
    return d


def text_run(value: str, size: float = 10, color_hex: str = "#000000", bold: bool = False, italic: bool = False,
             url: str | None = None, font: str = FONT_SEGOE_UI) -> dict:
    style = {"fontFamily": font, "fontSize": f"{size:g}pt", "color": color_hex}
    if bold:
        style["fontWeight"] = "bold"
    if italic:
        style["fontStyle"] = "italic"
    run = {"value": value, "textStyle": style}
    if url:
        run["url"] = url
    return run


def paragraph(*runs: dict, align: str | None = None) -> dict:
    p = {"textRuns": list(runs)}
    if align:
        p["horizontalTextAlignment"] = align
    return p


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
