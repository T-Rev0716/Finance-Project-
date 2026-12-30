"""Rule-check outcomes, follow-up dates, the cross-analysis worklist, and LLM template values."""
import sqlite3
from contextlib import closing

import pytest

from app import db, main
from app.ingestion import load_portfolio
from app.llm import LLMConfig, placeholder_settings
from app.rules import run_checks, run_rules
from tests.conftest import SAMPLES_DIR, api_client, make_csv


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "worklist.db")
    with api_client() as c:
        yield c


def _portfolios(simple_csv):
    boundary = make_csv([  # Exactly 20% / 35% / 10% / 60%: at a threshold is within it.
        "AAA,A,Equity,Tech,1,20000,1,Taxable,Conservative,Income",
        "BBB,B,Equity,Tech,1,15000,1,Taxable,Conservative,Income",
        "CCC,C,Equity,Health,1,20000,1,Taxable,Conservative,Income",
        "DDD,D,Equity,Energy,1,5000,1,Taxable,Conservative,Income",
        "EEE,E,Fixed Income,Bond,1,20000,1,Taxable,Conservative,Income",
        "FFF,F,Fixed Income,Corporate,1,10000,1,Taxable,Conservative,Income",
        "GGG,G,Cash,Cash,1,10000,1,Taxable,Conservative,Income",
    ])
    all_cash = make_csv(["GGG,G,Cash,Cash,1,10000,10000,Taxable,Moderate,Income"])
    return [load_portfolio(p.read_bytes()) for p in sorted(SAMPLES_DIR.glob("*.csv"))] + [
        load_portfolio(simple_csv), load_portfolio(boundary), load_portfolio(all_cash)]


def test_checks_agree_with_findings_for_every_rule(simple_csv):
    for portfolio in _portfolios(simple_csv):
        fired = {f.rule_id for f in run_rules(portfolio)}
        checks = run_checks(portfolio)
        assert len(checks) == 5
        assert {c["rule_id"] for c in checks if c["status"] in ("exceeded", "noted")} == fired


def test_check_details(simple_csv):
    checks = {c["rule_id"]: c for c in run_checks(load_portfolio((SAMPLES_DIR / "growth_concentrated.csv").read_bytes()))}
    assert checks["concentration_single_holding"] == {
        "rule_id": "concentration_single_holding", "name": "Largest single company", "status": "exceeded",
        "subject": "NVDA", "measured_pct": 24.0, "threshold_pct": 20.0,
        "note": "31.7% is in funds, which this check leaves out. "
                "The file does not give a type for NVDA, so it is read as a company, not a fund."}
    assert checks["cash_drag"]["status"] == "within"
    assert checks["risk_tolerance_mismatch"]["status"] == "not_applicable"  # Moderate profile
    assert (checks["tax_review_taxable_loss"]["count"], checks["tax_review_taxable_loss"]["amount"]) == (1, -1800.0)


def _save(client, aid, index, **fields):
    item = client.get(f"/analyses/{aid}/reviews").json()["items"][index]
    return client.put(f"/analyses/{aid}/reviews/{item['finding_id']}", json={
        "status": "follow_up", "note": "", "expected_version": item["version"], **fields})


def test_due_dates_are_versioned_with_the_decision(client):
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    assert _save(client, aid, 0, due_date="2027-01-15").json()["due_date"] == "2027-01-15"
    assert _save(client, aid, 0, due_date="2027-01-15").json()["version"] == 1  # Unchanged: no new revision.
    assert _save(client, aid, 0, due_date="2027-02-01").json()["version"] == 2
    assert _save(client, aid, 0, status="resolved", note="Done.").json()["due_date"] is None
    item = client.get(f"/analyses/{aid}/reviews").json()["items"][0]
    assert item["due_date"] is None
    assert [e["due_date"] for e in item["history"]] == [None, "2027-02-01", "2027-01-15"]


@pytest.mark.parametrize("fields", [
    {"status": "open", "due_date": "2027-01-15"},
    {"status": "resolved", "note": "Done.", "due_date": "2027-01-15"},
    {"due_date": "2027-02-30"},
    {"due_date": "soon"},
])
def test_invalid_due_dates_are_rejected(client, fields):
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    assert _save(client, aid, 0, **fields).status_code == 422
    assert client.get(f"/analyses/{aid}/reviews").json()["items"][0]["version"] == 0


def test_worklist_orders_started_items_and_skips_the_rest(client):
    first = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    second = client.post("/analyze/sample/margaret_retiree_tech_heavy.csv").json()["analysis_id"]
    assert client.get("/worklist").json() == {"items": []}
    _save(client, first, 0, due_date="2027-03-01", note="Later")
    _save(client, second, 0, due_date="2027-01-10", note="Sooner")
    _save(client, second, 1, status="discussed", note="No date")
    _save(client, first, 1, status="resolved", note="Closed")
    items = client.get("/worklist").json()["items"]
    assert [(i["analysis_id"], i["note"], i["due_date"]) for i in items] == [
        (second, "Sooner", "2027-01-10"), (first, "Later", "2027-03-01"), (second, "No date", None)]
    assert items[1]["title"] == "Concentration review: NVDA"
    listed = {a["id"]: a for a in client.get("/analyses").json()["analyses"]}
    assert (listed[first]["resolved_count"], listed[first]["in_progress_count"]) == (1, 1)
    assert (listed[second]["resolved_count"], listed[second]["in_progress_count"]) == (0, 2)


def test_household_name_reaches_lists_from_the_frozen_snapshot(client):
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    profile = {"name": "Original name", "as_of": "2026-12-01"}
    hid = client.post("/households", json=profile).json()["id"]
    client.post(f"/analyses/{aid}/household", json={"household_id": hid, "expected_version": 1})
    client.put(f"/households/{hid}", json={"profile": {**profile, "name": "Renamed"}, "expected_version": 1})
    _save(client, aid, 0)
    assert client.get("/worklist").json()["items"][0]["household_name"] == "Original name"
    assert client.get("/analyses").json()["analyses"][0]["household_name"] == "Original name"


def test_databases_from_before_these_features_keep_working(client):
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    _save(client, aid, 0, note="Existing note")
    with closing(sqlite3.connect(main.DB_PATH)) as conn, conn:
        conn.executescript("DROP TABLE review_due_dates; DROP TABLE allocation_comparisons;")
    item = client.get(f"/analyses/{aid}/reviews").json()["items"][0]
    assert (item["note"], item["due_date"]) == ("Existing note", None)
    assert _save(client, aid, 0, due_date="2027-01-15").status_code == 200


def test_template_text_does_not_count_as_llm_configuration(monkeypatch):
    monkeypatch.setenv("ADVISORLENS_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("ADVISORLENS_LLM_MODEL", "<your model name>")
    monkeypatch.setenv("ADVISORLENS_LLM_API_KEY", "REPLACE_ME")
    config = LLMConfig.from_env()
    assert not config.is_configured and config.api_key is None and config.model is None
    assert placeholder_settings() == ["ADVISORLENS_LLM_API_KEY", "ADVISORLENS_LLM_MODEL"]
    monkeypatch.setenv("ADVISORLENS_LLM_MODEL", "a-model")
    monkeypatch.setenv("ADVISORLENS_LLM_API_KEY", "a-key")
    assert LLMConfig.from_env().is_configured
