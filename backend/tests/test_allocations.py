"""Current-versus-target comparison. Expected figures are worked out by hand from the CSVs."""
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from app import db, main
from tests.conftest import api_client, make_csv


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "allocations.db")
    with api_client() as c:
        yield c


def analyze(client, sample="growth_concentrated.csv"):
    return client.post(f"/analyze/sample/{sample}").json()["analysis_id"]


def targets(**pcts):
    return [{"asset_class": k.replace("_", " "), "target_pct": v} for k, v in pcts.items()]


BALANCED = targets(Equity="60", Fixed_Income="30", Cash="10")


def preview(client, aid, rows=BALANCED, **extra):
    return client.post(f"/analyses/{aid}/comparisons/preview", json={"targets": rows, **extra})


def test_differences_match_a_hand_calculation(client):
    # Equity 71,200 + fixed income 12,000 + cash 6,800 = 90,000.
    body = preview(client, analyze(client)).json()
    assert body["scope_value"] == "90000.00"
    got = {r["asset_class"]: (r["current_pct"], r["difference_pp"], r["difference_value"]) for r in body["rows"]}
    assert got == {
        "Equity": ("79.11", "-19.11", "-17200.00"),
        "Fixed Income": ("13.33", "16.67", "15000.00"),
        "Cash": ("7.56", "2.44", "2200.00"),
    }
    assert (body["reallocated_value"], body["reallocated_pct"]) == ("17200.00", "19.11")
    assert "not a recommendation" in body["statement"]


def test_matching_targets_report_zero_without_a_negative_sign(client):
    csv = make_csv([
        "VTI,Total Market,Equity,Diversified,1,60000,50000,Taxable,Moderate,Growth",
        "BND,Total Bond,Fixed Income,Bond,1,40000,40000,Taxable,Moderate,Growth",
    ])
    aid = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()["analysis_id"]
    body = preview(client, aid, targets(Equity="60", Fixed_Income="40")).json()
    assert {r["difference_pp"] for r in body["rows"]} == {"0.00"}
    assert {r["difference_value"] for r in body["rows"]} == {"0.00"}
    assert body["reallocated_value"] == "0.00"


def test_rounding_is_display_only(client):
    # Thirds cannot be shown exactly; the dollar change still comes from the exact value.
    csv = make_csv([f"T{i},Fund {i},{c},Mixed {i},1,100.00,100,Taxable,Moderate,Growth"
                    for i, c in enumerate(["Equity", "Fixed Income", "Cash"])])
    aid = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()["analysis_id"]
    rows = {r["asset_class"]: r for r in preview(client, aid, targets(
        Equity="33.33", Fixed_Income="33.33", Cash="33.34")).json()["rows"]}
    assert rows["Equity"]["current_pct"] == "33.33"
    assert rows["Equity"]["difference_pp"] == "0.00"        # exactly -0.00333…
    assert rows["Equity"]["difference_value"] == "-0.01"    # 300 x 33.33% - 100
    assert rows["Cash"]["difference_value"] == "0.02"


def test_a_new_asset_class_can_be_a_target(client):
    rows = targets(Equity="50", Fixed_Income="30", Cash="10", real_assets="10")
    added = [r for r in preview(client, analyze(client), rows).json()["rows"] if not r["held"]]
    assert [(r["asset_class"], r["current_pct"], r["target_value"]) for r in added] == [("Real Assets", "0.00", "9000.00")]


def test_scope_limits_the_comparison_to_one_account_type(client):
    # Roth IRA rows: AAPL 11,500 + VOO 16,500 equity, AGG 12,000 fixed income = 40,000.
    body = preview(client, analyze(client), targets(Equity="50", Fixed_Income="50"), scope="Roth IRA").json()
    assert body["scope_value"] == "40000.00" and body["holdings_in_scope"] == 3
    assert body["rows"][0]["difference_value"] == "-8000.00"
    assert body["thresholds"] == []  # Thresholds are defined for the whole file.
    assert body["available_scopes"] == ["Roth IRA", "Taxable"]


def test_thresholds_compare_current_and_target(client):
    aid = analyze(client, "conservative_mismatch.csv")  # 70% equity, 8% cash, Conservative
    found = {t["rule_id"]: t for t in preview(client, aid, targets(Equity="60", Fixed_Income="25", Cash="15")).json()["thresholds"]}
    assert (found["risk_tolerance_mismatch"]["current_exceeds"], found["risk_tolerance_mismatch"]["target_exceeds"]) == (True, False)
    assert (found["cash_drag"]["current_exceeds"], found["cash_drag"]["target_exceeds"]) == (False, True)
    # The equity threshold only applies to Conservative profiles.
    assert [t["rule_id"] for t in preview(client, analyze(client)).json()["thresholds"]] == ["cash_drag"]


@pytest.mark.parametrize("rows,reason", [
    (targets(Equity="60", Fixed_Income="30", Cash="9.99"), "add up to 100%"),
    (targets(Equity="60", Fixed_Income="40"), "Cash"),
    (targets(Equity="60", equity="30", Cash="10"), "once"),
    (targets(Equity="-10", Fixed_Income="100", Cash="10"), "greater than or equal to 0"),
    (targets(Equity="60.001", Fixed_Income="29.999", Cash="10"), "decimal"),
    (targets(Equity="NaN", Fixed_Income="30", Cash="10"), ""),
    ([], ""),
])
def test_invalid_targets_are_rejected(client, rows, reason):
    aid = analyze(client)
    for path, extra in [("/preview", {}), ("", {"name": "Bad"})]:
        response = client.post(f"/analyses/{aid}/comparisons{path}", json={"targets": rows, **extra})
        assert response.status_code == 422
        assert reason in response.text
    assert client.get(f"/analyses/{aid}/comparisons").json() == {"comparisons": []}


def test_unknown_scope_and_analysis(client):
    aid = analyze(client)
    assert preview(client, aid, scope="401k").status_code == 422
    assert preview(client, 999).status_code == 404
    assert client.get("/analyses/999/comparisons").status_code == 404


def test_saved_comparisons_are_listed_audited_and_immutable(client):
    aid, other = analyze(client), analyze(client)
    payload = {"name": "Discussion draft", "rationale": "Income within five years", "constraints": "", "targets": BALANCED}
    first = client.post(f"/analyses/{aid}/comparisons", json=payload)
    assert first.status_code == 201
    client.post(f"/analyses/{aid}/comparisons", json={**payload, "name": "Revision"})
    listed = client.get(f"/analyses/{aid}/comparisons").json()["comparisons"]
    assert [c["name"] for c in listed] == ["Revision", "Discussion draft"]
    assert listed[1] == first.json()
    assert client.get(f"/analyses/{other}/comparisons").json()["comparisons"] == []
    events = [e["event"] for e in client.get(f"/analyses/{aid}").json()["audit_log"]]
    assert events.count("allocation_comparison_saved") == 2
    with closing(db._connect(main.DB_PATH)) as conn:
        for statement in ("UPDATE allocation_comparisons SET name = 'x'", "DELETE FROM allocation_comparisons"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                conn.execute(statement)


def test_comparisons_stay_out_of_briefs_and_leave_findings_unchanged(client):
    aid = analyze(client)
    before = client.get(f"/analyses/{aid}").json()
    client.post(f"/analyses/{aid}/comparisons", json={
        "name": "INTERNAL-NAME", "rationale": "INTERNAL-RATIONALE", "targets": BALANCED})
    after = client.get(f"/analyses/{aid}").json()
    assert (after["flags"], after["summary"]) == (before["flags"], before["summary"])
    client.post(f"/analyses/{aid}/brief")
    assert "INTERNAL" not in client.get(f"/analyses/{aid}/brief/markdown").text


def test_changes_always_net_to_zero(client):
    for sample in client.get("/samples").json()["samples"]:
        aid = analyze(client, sample)
        rows = preview(client, aid, targets(Equity="41.37", Fixed_Income="47.11", Cash="11.52")).json()["rows"]
        assert abs(sum(Decimal(r["difference_value"]) for r in rows)) <= Decimal("0.02")
