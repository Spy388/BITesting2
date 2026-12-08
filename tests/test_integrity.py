"""The model tables join up, respect the as-of date, and contain only made-up internal data."""
import hashlib
import re
from datetime import date

import pandas as pd

from engine import build, synthetic

from .conftest import AS_OF


def test_validation_passes(pipeline):
    assert pipeline.problems == []


def test_actuals_and_forecast_split_at_as_of(tables):
    as_of_month = pd.Timestamp(AS_OF.year, AS_OF.month, 1)
    assert tables["FactSpend"].Month.max() < as_of_month
    assert tables["FactDemand"].Month.min() == as_of_month
    assert tables["FactDemand"].Month.nunique() == 24


# SHA-256 of lower-case real company names that must never appear in the made-up tables (kept as hashes so the
# names themselves are not published).
REAL_NAME_HASHES = {"60b65a790ce6bd51759349fd933a7d64a92baaef4468703616e61f14a087195b"}


def test_no_real_company_names_in_made_up_tables(tables):
    for name in ["DimContractor", "DimProject", "DimTerminal", "FactContract", "FactAction", "FactExplanation"]:
        words = set(re.findall(r"[a-z]+", " ".join(map(str, tables[name].to_numpy().ravel())).lower()))
        hits = [w for w in words if hashlib.sha256(w.encode()).hexdigest() in REAL_NAME_HASHES]
        assert not hits, name


def test_every_category_has_spend_forecast_and_capacity(tables):
    cats = set(tables["DimCategory"].CategoryID)
    assert set(tables["FactSpend"].CategoryID) == cats
    assert set(tables["FactDemand"].CategoryID) == cats
    assert set(tables["FactCapacity"].CategoryID) == cats


def test_generator_is_deterministic(pipeline):
    from engine import publicdata
    again = synthetic.Generator(AS_OF, publicdata.load_monthly(AS_OF)).run()
    first = pipeline.tables
    pd.testing.assert_frame_equal(again["DimContractor"], first["DimContractor"])
    assert again["FactSpend"].SpendCAD.sum() == first["FactSpend"].SpendCAD.sum()


def test_scenario_dates_move_with_the_as_of_date():
    other = date(2026, 9, 15)
    p = build.run_pipeline(other)
    scope = p.tables["FactScope"]
    ember = scope[scope.ScopeName == "Ember: Station electrical"].iloc[0]
    assert ember.NeedByDate == pd.Timestamp(other) + pd.Timedelta(weeks=20)
    assert p.tables["FactSpend"].Month.max() < pd.Timestamp(2026, 9, 1)
    assert p.problems == []
