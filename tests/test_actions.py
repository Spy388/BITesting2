"""Actions follow from the evidence, and the explanations are complete."""
import pandas as pd

from engine import config


def find(actions: pd.DataFrame, **match) -> pd.DataFrame:
    sel = pd.Series(True, index=actions.index)
    for col, value in match.items():
        sel &= actions[col] == value
    return actions[sel]


def test_scenario_actions_are_raised(tables):
    acts, scope, ll = tables["FactAction"], tables["FactScope"], tables["FactLongLead"]
    ember_elec = scope[scope.ScopeName == "Ember: Station electrical"].ScopeID.iloc[0]
    transformer = ll[(ll.ScopeID == ember_elec) & (ll.Item == "Power transformer")].ItemID.iloc[0]
    overdue = find(acts, Rule="LONG_LEAD", EvidenceID=transformer)
    assert len(overdue) == 1 and overdue.Priority.iloc[0] == "High" and overdue.Status.iloc[0] == "Open"
    basalt_hdd = scope[scope.ScopeName == "Basalt: Trenchless crossings"].ScopeID.iloc[0]
    assert len(find(acts, Rule="LATE_AWARD", EvidenceID=basalt_hdd)) == 1
    assert len(find(acts, Rule="SRM_REVIEW", CategoryID="HOT")) >= 1
    assert len(find(acts, Rule="MSA_RENEWAL", CategoryID="TANK")) >= 1
    assert len(find(acts, Rule="THIN_BID", CategoryID="ELEC")) >= 1


def test_action_lifecycle_is_consistent(tables):
    acts = tables["FactAction"]
    assert acts.ActionID.is_unique
    assert set(acts.Status) == {"Open", "In progress", "Done"}
    done = acts[acts.Status == "Done"]
    assert done.ClosedDate.notna().all() and (done.ClosedDate > done.RaisedDate).all()
    live = acts[acts.Status != "Done"]
    assert live.ClosedDate.isna().all()
    assert (acts.DueDate >= acts.RaisedDate).all()
    assert set(acts.OwnerRole) <= set(config.ROLES.by_family.values()) | {
        config.ROLES.srm, config.ROLES.project, config.ROLES.contracts}


def test_explanations_cover_every_section(tables):
    expl = tables["FactExplanation"]
    sections = ["Summary", "Market", "Supply Chain", "Schedule", "Quality", "Engineering", "Next step", "Data notes"]
    for cat in config.SUBCAT_BY_ID:
        got = list(expl[expl.CategoryID == cat].sort_values("SortOrder").Section)
        assert got == sections, cat
    assert not expl.Text.str.contains(r"\bnan\b|NaT|None", regex=True).any()


def test_explanations_cite_existing_records(tables):
    known = set()
    for table, key in [("FactContract", "ContractID"), ("FactScope", "ScopeID"), ("FactLongLead", "ItemID"),
                       ("FactSourcing", "EventID"), ("DimIndicator", "IndicatorID"), ("DimContractor", "ContractorID"),
                       ("FactAction", "ActionID")]:
        known |= set(tables[table][key].astype(str))
    cited = {e.strip() for row in tables["FactExplanation"].Evidence.dropna() for e in row.split(",") if e.strip()}
    assert cited <= known, sorted(cited - known)[:5]
