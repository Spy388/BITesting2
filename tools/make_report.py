"""Generate the Power BI project for the cockpit: powerbi/Demo.pbip with its semantic model and report.

    python -m tools.make_report            # write powerbi/Demo.pbip, Demo.SemanticModel and Demo.Report
    python -m tools.make_report --force    # also overwrite files changed since the last generation

Run python -m engine.build first: the model reads the CSV files in data/model. The project holds the absolute path
of that folder, so powerbi/ is not committed. Open powerbi/Demo.pbip in Power BI Desktop and press Refresh.

Files saved from Power BI Desktop are protected: the generator records a hash of every file it writes and stops if
any of them changed (or new ones appeared) since, unless --force is given.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from tools.model import build_model
from tools.pbir import BASE_THEME, PBIP_SCHEMA, write_json
from tools.report import check_layout, write_report

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "model"
BRAND = ROOT / "assets" / "brand"
BASE_THEME_FILE = ROOT / "assets" / "powerbi" / f"{BASE_THEME}.json"
MANIFEST = ".generated.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def project_files(out: Path) -> list[Path]:
    """Files of the project, without Desktop's local cache and settings (.pbi folders)."""
    if not out.exists():
        return []
    return sorted(p for p in out.rglob("*")
                  if p.is_file() and ".pbi" not in p.relative_to(out).parts and p.name != MANIFEST)


def changes_since_generation(out: Path) -> list[str]:
    files = project_files(out)
    manifest = out / MANIFEST
    if not manifest.exists():
        return [f"{len(files)} files not written by this tool"] if files else []
    known = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    changes = []
    for p in files:
        rel = p.relative_to(out).as_posix()
        if rel not in known:
            changes.append(f"new: {rel}")
        elif sha256(p) != known[rel]:
            changes.append(f"changed: {rel}")
    changes += [f"deleted: {rel}" for rel in known if not (out / rel).exists()]
    return changes


def clear_project(out: Path, name: str) -> None:
    """Remove the generated files, keeping Desktop's .pbi folders (local settings and data cache)."""
    for folder in (out / f"{name}.Report", out / f"{name}.SemanticModel"):
        if folder.exists():
            for child in folder.iterdir():
                if child.name == ".pbi":
                    continue
                shutil.rmtree(child) if child.is_dir() else child.unlink()
    for f in (out / f"{name}.pbip", out / MANIFEST):
        f.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=ROOT / "powerbi", help="output folder (default: powerbi)")
    ap.add_argument("--name", default="Demo", help="project name (default: Demo)")
    ap.add_argument("--data", type=Path, default=DATA, help="folder with the model CSV files (default: data/model)")
    ap.add_argument("--force", action="store_true", help="overwrite files changed since the last generation")
    args = ap.parse_args(argv)
    out, name, data = args.out.resolve(), args.name, args.data.resolve()

    if not (data / "_schema.json").exists():
        print(f"No model data in {data}. Run: python -m engine.build", file=sys.stderr)
        return 2
    changes = changes_since_generation(out)
    if changes and not args.force:
        print(f"{out} has changes since it was generated (saved from Power BI Desktop?):", file=sys.stderr)
        for line in changes[:20]:
            print(f"  {line}", file=sys.stderr)
        if len(changes) > 20:
            print(f"  ... and {len(changes) - 20} more", file=sys.stderr)
        print("Keep a copy of anything you want, then run again with --force to overwrite.", file=sys.stderr)
        return 1
    try:
        check_layout()
    except ValueError as e:
        print(f"Layout problem, nothing written: {e}", file=sys.stderr)
        return 2

    clear_project(out, name)
    problems = build_model(out / f"{name}.SemanticModel", data, str(data) + "\\", name)
    if problems:
        print("The data does not fit the model:", file=sys.stderr)
        for line in problems:
            print(f"  {line}", file=sys.stderr)
        return 2
    summary = write_report(out / f"{name}.Report", name, base_theme=BASE_THEME_FILE, brand_dir=BRAND)
    write_json(out / f"{name}.pbip", {"$schema": PBIP_SCHEMA, "version": "1.0",
                                      "artifacts": [{"report": {"path": f"{name}.Report"}}],
                                      "settings": {"enableAutoRecovery": True}})
    files = project_files(out)
    write_json(out / MANIFEST, {"note": "Written by python -m tools.make_report; used to detect edits.",
                                "files": {p.relative_to(out).as_posix(): sha256(p) for p in files}})

    visuals = sum(n for _, n in summary["pages"])
    print(f"Wrote {out / (name + '.pbip')}: {len(summary['pages'])} pages, {visuals} visuals, {len(files)} files.")
    for tab, n in summary["pages"]:
        print(f"  {tab:<20} {n:>3} visuals")
    print("Backgrounds: " + ("brand files from assets/brand" if summary["brand"] else
                            "plain stand-ins (put the brand GIFs in assets/brand to use them)"))
    print("Open the .pbip in Power BI Desktop and press Refresh to load the data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
