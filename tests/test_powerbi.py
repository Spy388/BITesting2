"""The Power BI project generator: fields exist, visuals fit the page, edits made in Desktop are not overwritten."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine import build
from tools import make_report, model, report


@pytest.fixture(scope="session")
def data_dir(tables, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("model_data")
    build.write(tables, out)
    return out


@pytest.fixture(scope="session")
def project(data_dir, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("powerbi")
    assert make_report.main(["--data", str(data_dir), "--out", str(out)]) == 0
    return out


def field_refs(node):
    """(kind, table, name) of every field referenced by table name (filters use aliases and are skipped)."""
    if isinstance(node, dict):
        for kind in ("Column", "Measure"):
            ref = node.get(kind)
            if isinstance(ref, dict) and "Entity" in ref.get("Expression", {}).get("SourceRef", {}):
                yield kind, ref["Expression"]["SourceRef"]["Entity"], ref["Property"]
        for v in node.values():
            yield from field_refs(v)
    elif isinstance(node, list):
        for v in node:
            yield from field_refs(v)


def visuals(project: Path) -> dict[str, list[dict]]:
    pages = project / "Demo.Report" / "definition" / "pages"
    return {p.name: [json.loads(f.read_text(encoding="utf-8")) for f in sorted(p.glob("visuals/*/visual.json"))]
            for p in sorted(pages.iterdir()) if p.is_dir()}


def test_every_field_exists_in_the_model(project, data_dir):
    schema = json.loads((data_dir / "_schema.json").read_text(encoding="utf-8"))
    measures = {m.name for m in model.MEASURE_LIST}
    files = list((project / "Demo.Report" / "definition" / "pages").rglob("*.json"))
    bad = []
    for f in files:
        for kind, table, name in field_refs(json.loads(f.read_text(encoding="utf-8"))):
            ok = (table == model.MEASURES and name in measures) if kind == "Measure" else name in schema.get(table, {})
            if not ok:
                bad.append(f"{f.parent.name}: {kind} {table}[{name}]")
    assert not bad, bad


def test_pages_and_visuals_fit(project):
    pages = visuals(project)
    order = json.loads((project / "Demo.Report" / "definition" / "pages" / "pages.json").read_text())["pageOrder"]
    assert order == sorted(pages) and len(order) == len(report.PAGE_BUILDERS) == 9
    for page, vs in pages.items():
        boxes = [(v["name"], v["position"]) for v in vs]
        for name, p in boxes:
            assert 0 <= p["x"] and p["x"] + p["width"] <= report.PAGE_W, (page, name)
            assert 0 <= p["y"] and p["y"] + p["height"] <= report.PAGE_H, (page, name)
        for i, (a, p) in enumerate(boxes):       # no two visuals overlap
            for b, q in boxes[i + 1:]:
                apart = (p["x"] + p["width"] <= q["x"] or q["x"] + q["width"] <= p["x"]
                         or p["y"] + p["height"] <= q["y"] or q["y"] + q["height"] <= p["y"])
                assert apart, f"{page}: {a} overlaps {b}"


def test_table_columns_fit_their_box(project):
    """Every table column has a width and together they fit the box, so no table scrolls sideways."""
    for page, vs in visuals(project).items():
        for v in vs:
            if v["visual"]["visualType"] != "tableEx":
                continue
            refs = [p["queryRef"] for p in v["visual"]["query"]["queryState"]["Values"]["projections"]]
            widths = {e["selector"]["metadata"]: float(e["properties"]["value"]["expr"]["Literal"]["Value"][:-1])
                      for e in v["visual"]["objects"]["columnWidth"]}     # "136D" -> 136
            assert sorted(widths) == sorted(refs), f"{page}/{v['name']}"
            assert sum(widths.values()) <= v["position"]["width"] - report.TABLE_CHROME, f"{page}/{v['name']}"


def test_long_values_fit_their_columns():
    assert report.Fit("Commissioning").px("Sub-category") >= 82 + 15      # Power BI pads cells by 15 px
    assert report.header_px("Engineering complete") == report.header_px("Engineering")    # wraps onto two lines
    with pytest.raises(ValueError):
        report.column_widths("t", 200, [({"a": 1}, "Name"), ({"b": 1}, "Date")],
                             [({"a": 1}, report.Rest("A long name that cannot fit")), ({"b": 1}, report.DATE_FIT)])


def test_formatting_selectors_match_the_query(project):
    """A selector naming a field the visual does not query is silently ignored by Power BI."""
    for page, vs in visuals(project).items():
        for v in vs:
            refs = {p["queryRef"] for role in v["visual"].get("query", {}).get("queryState", {}).values()
                    for p in role["projections"]}
            for obj_name, entries in v["visual"].get("objects", {}).items():
                for e in entries:
                    meta = e.get("selector", {}).get("metadata")
                    assert meta is None or meta in refs, f"{page}/{v['name']}: {obj_name} selector {meta}"


def test_every_page_has_the_demo_tag(project):
    for page, vs in visuals(project).items():
        tags = [v for v in vs if v["name"] == "hdr_demo"]
        assert tags, page
        text = tags[0]["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]["value"]
        assert "made-up data" in text


def test_regenerating_keeps_desktop_edits(data_dir, tmp_path):
    args = ["--data", str(data_dir), "--out", str(tmp_path)]
    assert make_report.main(args) == 0
    assert make_report.main(args) == 0                     # unchanged: regenerates freely
    page = tmp_path / "Demo.Report" / "definition" / "pages" / "p1_pulse" / "page.json"
    page.write_text(page.read_text(encoding="utf-8").replace("Construction Pulse", "Edited"), encoding="utf-8")
    assert make_report.main(args) == 1                     # edited: refuses
    assert "Edited" in page.read_text(encoding="utf-8")
    assert make_report.main(args + ["--force"]) == 0       # --force overwrites
    assert "Edited" not in page.read_text(encoding="utf-8")
