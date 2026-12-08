"""Scoring rules: weights, bands, market mapping and the weighted total."""
import math

import pytest

from engine import config, market
from engine.scoring import clamp


def test_weights_follow_the_framework():
    assert config.WEIGHTS == {"Engineering": 0.10, "Supply Chain": 0.15, "Market": 0.40,
                              "Quality": 0.15, "Schedule": 0.20}
    assert math.isclose(sum(config.WEIGHTS.values()), 1.0)


@pytest.mark.parametrize("score, band", [(100, "Critical"), (70, "Critical"), (69.9, "High"), (55, "High"),
                                         (54.9, "Medium"), (40, "Medium"), (39.9, "Low"), (0, "Low")])
def test_band_boundaries(score, band):
    assert config.band_for(score)[0] == band


def test_market_score_mapping():
    assert market.market_score(config.MARKET_NEUTRAL_PCT) == config.MARKET_BASE_SCORE
    assert market.market_score(5.0) == pytest.approx(40 + 8 * 2)
    assert market.market_score(50.0) == 100.0
    assert market.market_score(-20.0) == 0.0
    assert math.isnan(market.market_score(float("nan")))


def test_clamp():
    assert clamp(-5) == 0 and clamp(105) == 100 and clamp(42.5) == 42.5


def test_total_is_weighted_sum_of_dimensions(pipeline):
    for r in pipeline.results.values():
        assert all(0 <= s <= 100 for s in r.scores.values())
        expected = sum(config.WEIGHTS[d] * s for d, s in r.scores.items())
        assert r.total == pytest.approx(expected)


def test_twelve_snapshots_and_unique_ranks(tables):
    risk = tables["FactRiskScore"]
    assert risk.SnapshotMonth.nunique() == config.SNAPSHOTS
    current = risk[risk.IsCurrent]
    assert len(current) == len(config.SUBCATEGORIES)
    assert sorted(current.Rank) == list(range(1, len(config.SUBCATEGORIES) + 1))


def test_dimension_rows_match_scores(tables):
    risk, dims = tables["FactRiskScore"], tables["FactRiskDimension"]
    assert len(dims) == len(risk) * len(config.DIMENSIONS)
    totals = dims.groupby(["SnapshotMonth", "CategoryID"]).WeightedPoints.sum()
    merged = risk.set_index(["SnapshotMonth", "CategoryID"]).TotalScore
    assert (totals - merged.reindex(totals.index)).abs().max() < 0.3


def test_scenario_categories_stand_out(tables):
    """The made-up stories (Kelvarra, coatings crunch) should put Hot Tapping and Tanks at the top."""
    current = tables["FactRiskScore"].query("IsCurrent").sort_values("Rank")
    assert set(current.head(3).CategoryID) >= {"HOT", "TANK"}
