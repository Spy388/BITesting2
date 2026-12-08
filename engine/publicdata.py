"""Real public market data: Statistics Canada, Bank of Canada and US BLS.

None of these sources needs an API key. Raw API responses are cached in
data/cache so the dashboard can be rebuilt (and demoed) without internet.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from . import config

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache"
STATCAN = "https://www150.statcan.gc.ca/t1/wds/rest"
BLS_V1 = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
BOC = "https://www.bankofcanada.ca/valet/observations/{series}/json"
HEADERS = {"User-Agent": "construction-market-intel-demo/1.0", "Content-Type": "application/json"}


class SourceError(RuntimeError):
    pass


def _cache_path(name: str) -> Path:
    return CACHE_DIR / name


def _write_json(name: str, payload) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(name).write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")


def _read_json(name: str):
    path = _cache_path(name)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _post(url: str, body, timeout: int):
    for attempt in range(3):
        try:
            resp = requests.post(url, data=json.dumps(body), headers=HEADERS, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            if attempt == 2:
                raise SourceError(f"POST {url} failed: {exc}") from exc
            time.sleep(2 * (attempt + 1))


def _get(url: str, params: dict, timeout: int):
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            if attempt == 2:
                raise SourceError(f"GET {url} failed: {exc}") from exc
            time.sleep(2 * (attempt + 1))


# ---------------------------------------------------------------- Statistics Canada
def _statcan_coordinate(meta: dict, members: tuple[str, ...]) -> str:
    dims = sorted(meta["dimension"], key=lambda d: d["dimensionPositionId"])
    if len(members) != len(dims):
        raise SourceError(f"expected {len(dims)} member names, got {len(members)}")
    ids = []
    for dim, wanted in zip(dims, members):
        match = [m for m in dim["member"] if m["memberNameEn"].strip().lower() == wanted.strip().lower()]
        if not match:
            raise SourceError(f"'{wanted}' not found in dimension '{dim['dimensionNameEn']}'")
        ids.append(str(match[0]["memberId"]))
    ids += ["0"] * (10 - len(ids))
    return ".".join(ids)


def fetch_statcan(timeout: int = 60, latest_n: int = 120) -> None:
    by_pid: dict[int, list[config.Indicator]] = {}
    for ind in config.INDICATORS:
        if ind.statcan_pid:
            by_pid.setdefault(ind.statcan_pid, []).append(ind)
    for pid, inds in by_pid.items():
        meta_resp = _post(f"{STATCAN}/getCubeMetadata", [{"productId": pid}], timeout)
        meta = meta_resp[0]["object"]
        requests_body = []
        coord_by_ind = {}
        for ind in inds:
            coord = _statcan_coordinate(meta, ind.statcan_members)
            coord_by_ind[ind.id] = coord
            requests_body.append({"productId": pid, "coordinate": coord, "latestN": latest_n})
        data = _post(f"{STATCAN}/getDataFromCubePidCoordAndLatestNPeriods", requests_body, timeout)
        _write_json(f"statcan_{pid}.json", {
            "productId": pid,
            "cubeTitleEn": meta.get("cubeTitleEn"),
            "cubeEndDate": meta.get("cubeEndDate"),
            "coordinates": coord_by_ind,
            "data": data,
        })


def _parse_statcan() -> list[dict]:
    rows = []
    pids = {ind.statcan_pid for ind in config.INDICATORS if ind.statcan_pid}
    for pid in pids:
        cached = _read_json(f"statcan_{pid}.json")
        if not cached:
            continue
        ind_by_coord = {coord: ind_id for ind_id, coord in cached["coordinates"].items()}
        for item in cached["data"]:
            obj = item.get("object") or {}
            ind_id = ind_by_coord.get(obj.get("coordinate"))
            if not ind_id or item.get("status") != "SUCCESS":
                continue
            for point in obj.get("vectorDataPoint", []):
                if point.get("value") is None:
                    continue
                rows.append({"IndicatorID": ind_id, "Month": point["refPer"][:7] + "-01", "Value": float(point["value"])})
    return rows


# ---------------------------------------------------------------- US BLS
def fetch_bls(as_of: date, timeout: int = 60) -> None:
    ids = [ind.bls_id for ind in config.INDICATORS if ind.bls_id]
    body = {"seriesid": ids, "startyear": str(as_of.year - 9), "endyear": str(as_of.year)}
    data = _post(BLS_V1, body, timeout)
    if data.get("status") != "REQUEST_SUCCEEDED":
        raise SourceError(f"BLS: {data.get('status')} {data.get('message')}")
    _write_json("bls.json", data)


def _parse_bls() -> list[dict]:
    cached = _read_json("bls.json")
    if not cached:
        return []
    ind_by_series = {ind.bls_id: ind.id for ind in config.INDICATORS if ind.bls_id}
    rows = []
    for series in cached["Results"]["series"]:
        ind_id = ind_by_series.get(series["seriesID"])
        if not ind_id:
            continue
        for point in series.get("data", []):
            period = point["period"]
            if not period.startswith("M") or period == "M13":
                continue
            try:
                value = float(point["value"])
            except (TypeError, ValueError):
                continue
            rows.append({"IndicatorID": ind_id, "Month": f"{point['year']}-{period[1:]}-01", "Value": value})
    return rows


# ---------------------------------------------------------------- Bank of Canada
def fetch_boc(as_of: date, timeout: int = 60) -> None:
    for ind in config.INDICATORS:
        if not ind.boc_id:
            continue
        data = _get(BOC.format(series=ind.boc_id), {"start_date": f"{as_of.year - 9}-01-01"}, timeout)
        _write_json(f"boc_{ind.boc_id}.json", data)


def _parse_boc() -> list[dict]:
    rows = []
    for ind in config.INDICATORS:
        if not ind.boc_id:
            continue
        cached = _read_json(f"boc_{ind.boc_id}.json")
        if not cached:
            continue
        daily = [
            (obs["d"], float(obs[ind.boc_id]["v"]))
            for obs in cached.get("observations", [])
            if obs.get(ind.boc_id, {}).get("v") not in (None, "")
        ]
        if not daily:
            continue
        frame = pd.DataFrame(daily, columns=["Date", "Value"])
        frame["Month"] = frame["Date"].str[:7] + "-01"
        monthly = frame.groupby("Month", as_index=False)["Value"].mean()
        for rec in monthly.itertuples(index=False):
            rows.append({"IndicatorID": ind.id, "Month": rec.Month, "Value": float(rec.Value)})
    return rows


# ---------------------------------------------------------------- public API
def refresh(as_of: date, timeout: int = 60) -> dict[str, str]:
    """Download fresh data from every source. Failures keep the previous cache."""
    status = {}
    for name, fn in (
        ("Statistics Canada", lambda: fetch_statcan(timeout)),
        ("US Bureau of Labor Statistics", lambda: fetch_bls(as_of, timeout)),
        ("Bank of Canada", lambda: fetch_boc(as_of, timeout)),
    ):
        try:
            fn()
            status[name] = "refreshed"
        except SourceError as exc:
            status[name] = f"kept cached copy ({exc})"
    log = _read_json("fetch_log.json") or {}
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for name, state in status.items():
        if state == "refreshed":
            log[name] = stamp
    _write_json("fetch_log.json", log)
    return status


def fetch_log() -> dict[str, str]:
    return _read_json("fetch_log.json") or {}


def load_monthly(as_of: date | None = None) -> pd.DataFrame:
    """Tidy monthly observations: IndicatorID, Month (Timestamp), Value."""
    rows = _parse_statcan() + _parse_bls() + _parse_boc()
    if not rows:
        raise SourceError("No public data cached. Run: python -m engine.build --refresh")
    frame = pd.DataFrame(rows)
    frame["Month"] = pd.to_datetime(frame["Month"])
    frame = frame.groupby(["IndicatorID", "Month"], as_index=False)["Value"].mean()
    if as_of is not None:
        frame = frame[frame["Month"] <= pd.Timestamp(as_of.year, as_of.month, 1)]
    return frame.sort_values(["IndicatorID", "Month"]).reset_index(drop=True)
