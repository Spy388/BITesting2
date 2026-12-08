"""Market maths on small hand-made series: publication lags, 12-month changes, missing data."""
import math

import numpy as np
import pandas as pd
import pytest

from engine import config, market


def series(ind_id: str, start: str, values) -> pd.DataFrame:
    months = pd.date_range(start, periods=len(values), freq="MS")
    return pd.DataFrame({"IndicatorID": ind_id, "Month": months, "Value": values})


def all_flat(start="2023-01-01", n=36, value=100.0) -> pd.DataFrame:
    return pd.concat([series(i.id, start, [value] * n) for i in config.INDICATORS], ignore_index=True)


def test_publication_lags():
    monthly = pd.concat([series("LAB-LABOURER", "2025-01-01", [1.0] * 18),   # to Jun 2026
                         series("FX-USDCAD", "2025-01-01", [1.0] * 24)])     # to Dec 2026
    lags = market.publication_lags(monthly, pd.Timestamp("2026-12-01"))
    assert lags == {"LAB-LABOURER": 6, "FX-USDCAD": 0}


def test_snapshot_only_sees_data_published_by_then():
    monthly = all_flat()
    lags = {i.id: 2 for i in config.INDICATORS}
    stats = market.stats_as_of(monthly, pd.Timestamp("2025-06-01"), lags).set_index("IndicatorID")
    assert (stats.LatestMonth == pd.Timestamp("2025-04-01")).all()


def test_average_change_against_prior_twelve_months():
    values = [100.0] * 12 + [110.0] * 12          # prior year 100, latest year 110
    monthly = series("MAT-STEEL", "2024-01-01", values)
    stats = market.stats_as_of(monthly, pd.Timestamp("2025-12-01"), {}).set_index("IndicatorID")
    assert stats.loc["MAT-STEEL", "AvgChangePct"] == pytest.approx(10.0)
    assert stats.loc["MAT-STEEL", "PointChangePct"] == pytest.approx(10.0)


def test_short_history_gives_no_change():
    monthly = series("MAT-STEEL", "2025-06-01", [100.0] * 8)
    stats = market.stats_as_of(monthly, pd.Timestamp("2026-01-01"), {}).set_index("IndicatorID")
    assert math.isnan(stats.loc["MAT-STEEL", "AvgChangePct"])


def test_missing_indicator_weight_moves_to_its_driver_peers():
    sub = config.SUBCAT_BY_ID["ELEC"]
    monthly = all_flat()
    stats = market.stats_as_of(monthly, pd.Timestamp("2025-12-01"), {})
    stats.loc[stats.IndicatorID == "MAT-SWITCHGEAR", "AvgChangePct"] = np.nan
    p = market.category_pressure(stats, sub)
    assert p.missing == ["MAT-SWITCHGEAR"]
    core = p.contributions[p.contributions.IndicatorID != "FX-USDCAD"]
    assert core.Weight.sum() == pytest.approx(1.0)
    materials_weight = sum(w for i, w in sub.driver_weights().items() if config.INDICATOR_BY_ID[i].driver == "Materials")
    assert core[core.Driver == "Materials"].Weight.sum() == pytest.approx(materials_weight)


def test_no_data_at_all_gives_no_pressure():
    stats = market.stats_as_of(all_flat(n=6), pd.Timestamp("2023-06-01"), {})
    p = market.category_pressure(stats, config.SUBCAT_BY_ID["CORE"])
    assert math.isnan(p.pct)


def test_pressure_adds_fx_on_usd_share():
    values = [1.0] * 12 + [1.1] * 12              # USD/CAD up 10%
    monthly = pd.concat([all_flat("2024-01-01", 24), series("FX-USDCAD", "2024-01-01", values)])
    monthly = monthly.drop_duplicates(["IndicatorID", "Month"], keep="last")
    stats = market.stats_as_of(monthly, pd.Timestamp("2025-12-01"), {})
    sub = config.SUBCAT_BY_ID["HOT"]
    p = market.category_pressure(stats, sub)
    assert p.pct == pytest.approx(sub.usd_share * 10.0)
