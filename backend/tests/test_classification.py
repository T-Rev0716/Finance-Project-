"""One reading of the file's asset class labels for Review, Compare and the brief.

A label that does not settle a check gives a range and "cannot tell", never zero.
"""
import itertools
import random

import pytest

from app import main
from app.classification import CASH, EQUITY, FIXED_INCOME, OTHER, UNCLASSIFIED, bounds, could_be, exposure, tidy_label
from app.limits import exceeds, outcome
from tests.conftest import SAMPLES_DIR, api_client, make_csv, save_old_analysis

CONSERVATIVE = (SAMPLES_DIR / "conservative_mismatch.csv").read_text()
RETIREE = (SAMPLES_DIR / "retiree_cash_drag.csv").read_text()
VTI = "Vanguard Total Stock Market ETF,Equity"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "classes.db")
    with api_client() as c:
        yield c


def analyze(client, csv, targets=None):
    """The analysis, its checks by rule, and what Compare says about the same limits."""
    response = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")})
    assert response.status_code == 200, response.text
    body = response.json()
    checks = {c["rule_id"]: c for c in body["summary"]["rule_checks"]}
    classes = sorted({h["asset_class"] for h in body["summary"]["holdings"]})
    targets = targets or {c: "100" if i == 0 else "0" for i, c in enumerate(classes)}
    preview = client.post(f"/analyses/{body['analysis_id']}/comparisons/preview", json={
        "targets": [{"asset_class": k, "target_pct": v} for k, v in targets.items()]}).json()
    return body, checks, {t["rule_id"]: t for t in preview["thresholds"]}


def finding(body, rule_id):
    return next((f for f in body["flags"] if f["rule_id"] == rule_id), None)


def relabel(csv, old, new):
    assert old in csv
    return csv.replace(old, new)


# --- Labels that settle the question ---


@pytest.mark.parametrize("old,new", [
    (VTI, VTI.replace(",Equity", ",Private Equity")),                        # Was 55%, within.
    ("Microsoft Corp,Equity", "Fictional Partners LP,Private Equity"),       # Was 56%, within.
    (",Equity,", ",Equities,"),                                              # Was 0%, within.
    (",Equity,", ",Stocks,"),
    (",Equity,", ",US Large-Cap Stock,"),
])
def test_every_word_for_equity_counts_on_review_and_compare(client, old, new):
    body, checks, compare = analyze(client, relabel(CONSERVATIVE, old, new))
    check, side = checks["risk_tolerance_mismatch"], compare["risk_tolerance_mismatch"]
    assert (check["status"], check["measured_pct"]) == ("exceeded", 70.0) and "highest_pct" not in check
    assert (side["current_exceeds"], side["current_pct"]) == (True, "70.00") and "current_highest_pct" not in side
    assert finding(body, "risk_tolerance_mismatch") and not finding(body, "classification_needed")


def test_a_portfolio_of_nothing_but_stocks_is_not_zero_percent_equity(client):
    body, checks, compare = analyze(client, make_csv(
        [f"T{i},Company {i},Stocks,Sector {i},1,10000,9000,Taxable,Conservative,Income" for i in range(10)]))
    assert checks["risk_tolerance_mismatch"]["measured_pct"] == 100.0
    assert finding(body, "risk_tolerance_mismatch") and compare["risk_tolerance_mismatch"]["current_exceeds"] is True


def test_money_market_is_cash(client):
    body, checks, compare = analyze(client, relabel(
        RETIREE, "Money Market Fund,Cash,", "Money Market Fund,Money Market,"))
    assert (checks["cash_drag"]["status"], checks["cash_drag"]["measured_pct"]) == ("exceeded", 18.0)
    assert compare["cash_drag"]["current_exceeds"] is True
    assert checks["concentration_single_holding"]["subject"] == "KO"  # Neither cash nor a fund is one company.
    assert {f["rule_id"] for f in body["flags"]} == {"cash_drag"}


def test_the_label_in_the_file_stays_visible_with_what_it_counts_as(client):
    body, _, _ = analyze(client, relabel(CONSERVATIVE, VTI, VTI.replace(",Equity", ",Private Equity")))
    assert {(a["name"], a["counted_as"], a["weight_pct"]) for a in body["summary"]["asset_allocation"]} == {
        ("Equity", "Equity", 55.0), ("Private Equity", "Equity", 15.0),
        ("Fixed Income", "Fixed Income", 22.0), ("Cash", "Cash", 8.0)}
    brief = client.get(f"/analyses/{body['analysis_id']}/brief/markdown").text
    assert "The checks count the file's label “Private Equity” as equity." in brief


@pytest.mark.parametrize("label,expected", [
    ("EQUITIES", {EQUITY}), ("  Private   Equity ", {EQUITY}), ("Equity - US Large Cap", {EQUITY}),
    ("U.S. Equity", {EQUITY}), ("International Stock Funds", {EQUITY}), ("Small Cap", {EQUITY}), ("ADR", {EQUITY}),
    ("bonds", {FIXED_INCOME}), ("Fixed-Income", {FIXED_INCOME}), ("TIPS", {FIXED_INCOME}),
    ("High Yield Corporate Bond", {FIXED_INCOME}), ("Municipal Bonds", {FIXED_INCOME}), ("US Treasuries", {FIXED_INCOME}),
    ("Private Credit", {FIXED_INCOME}), ("Mortgage-Backed Securities", {FIXED_INCOME}),
    ("Money Market", {CASH}), ("Cash & Cash Equivalents", {CASH}), ("Treasury Money Market Fund", {CASH}),
    ("Prime Money Market", {CASH}), ("Cash Sweep", {CASH}), ("High-Yield Savings", {CASH}),
    ("Gold", {OTHER}), ("Digital Assets", {OTHER}), ("Commodities", {OTHER}),
    ("CDs", {CASH, FIXED_INCOME}), ("Treasury Bills", {CASH, FIXED_INCOME}), ("Certificates of Deposit", {CASH, FIXED_INCOME}),
    ("Stocks and Bonds", {EQUITY, FIXED_INCOME}),
    # Ruled out as cash, but not settled between the rest.
    ("Real Estate", {EQUITY, FIXED_INCOME, OTHER}), ("REIT", {EQUITY, FIXED_INCOME, OTHER}),
    ("Alternatives", {EQUITY, FIXED_INCOME, OTHER}), ("Preferred Stock", {EQUITY, FIXED_INCOME, OTHER}),
    ("Long/Short Equity", {EQUITY, FIXED_INCOME, OTHER}), ("Convertible Bonds", {EQUITY, FIXED_INCOME, OTHER}),
    ("Balanced", {EQUITY, FIXED_INCOME, OTHER}), ("Mixed Allocation", {EQUITY, FIXED_INCOME, OTHER}),
    ("Target-Date Fund", {EQUITY, FIXED_INCOME, OTHER}), ("Multi-Asset", {EQUITY, FIXED_INCOME, OTHER}),
    # Says nothing: a money market fund is a mutual fund too.
    ("ETF", {EQUITY, FIXED_INCOME, CASH, OTHER}), ("Mutual Fund", {EQUITY, FIXED_INCOME, CASH, OTHER}),
    ("Other", {EQUITY, FIXED_INCOME, CASH, OTHER}), ("Growth", {EQUITY, FIXED_INCOME, CASH, OTHER}),
    ("???", {EQUITY, FIXED_INCOME, CASH, OTHER}), ("股票", {EQUITY, FIXED_INCOME, CASH, OTHER}),
])
def test_what_a_label_can_stand_for(label, expected):
    assert could_be(label) == expected
    assert exposure(label) == (next(iter(expected)) if len(expected) == 1 else UNCLASSIFIED)


# --- Labels that do not ---


def test_an_unknown_label_that_matters_is_reported_as_undecided(client):
    body, checks, compare = analyze(client, relabel(CONSERVATIVE, VTI, VTI.replace(",Equity", ",ETF")))
    equity, cash = checks["risk_tolerance_mismatch"], checks["cash_drag"]
    assert (equity["status"], equity["measured_pct"], equity["highest_pct"]) == ("undetermined", 55.0, 70.0)
    assert (cash["status"], cash["measured_pct"], cash["highest_pct"]) == ("undetermined", 8.0, 23.0)
    for rule_id, low, high in (("risk_tolerance_mismatch", "55.00", "70.00"), ("cash_drag", "8.00", "23.00")):
        side = compare[rule_id]
        assert (side["current_exceeds"], side["current_pct"], side["current_highest_pct"]) == (None, low, high)

    flag = finding(body, "classification_needed")
    assert (flag["severity"], flag["title"]) == ("medium", "Label to confirm: ETF")
    assert "“ETF”, on $37,500.00 (15.0% of the portfolio), does not say how much of it is cash or equity" in flag["message"]
    assert "cash is 8.0% to 23.0% against 10.0%, equity is 55.0% to 70.0% against 60.0%" in flag["message"]
    assert flag["evidence"]["asset_classes"] == ["ETF"] and flag["evidence"]["tickers"] == ["VTI"]
    assert flag["evidence"]["unclassified_market_value"] == 37500.0
    assert not finding(body, "risk_tolerance_mismatch") and not finding(body, "cash_drag")

    # It can be tracked, and neither document calls the portfolio clear.
    aid = body["analysis_id"]
    assert "classification_needed" in {i["flag"]["rule_id"] for i in client.get(f"/analyses/{aid}/reviews").json()["items"]}
    sections = client.get(f"/analyses/{aid}/brief").json()["sections"]
    assert "Label to confirm: ETF" in {i["title"] for i in sections["key_review_items"]}
    assert any("“ETF”" in point and "VTI" in point for point in sections["advisor_talking_points"])
    assert any("“ETF”" in note and "does not settle" in note for note in sections["data_assumptions"])
    assert "No review thresholds were exceeded" not in client.get(f"/analyses/{aid}/brief/markdown").text


def test_only_labels_that_matter_are_listed_and_each_one_once(client):
    csv = relabel(CONSERVATIVE, VTI, VTI.replace(",Equity", ",Real Estate"))
    csv = relabel(csv, "Interm-Term Corp Bond ETF,Fixed Income", "Interm-Term Corp Bond ETF,CDs")  # Never equity.
    csv = relabel(csv, "International Stock ETF,Equity", "International Stock ETF,Real Estate")
    body, checks, _ = analyze(client, csv)
    assert (checks["risk_tolerance_mismatch"]["measured_pct"], checks["risk_tolerance_mismatch"]["highest_pct"]) == (49.0, 70.0)
    assert (checks["cash_drag"]["measured_pct"], checks["cash_drag"]["highest_pct"]) == (8.0, 18.0)
    flag = finding(body, "classification_needed")
    assert flag["title"] == "Labels to confirm: CDs and Real Estate"
    assert flag["evidence"]["tickers"] == ["VCIT", "VTI", "VXUS"]
    body, checks, _ = analyze(client, relabel(csv, ",Cash,Cash,", ",Gold,Gold,"))  # Now 0% to 10% cash: within.
    assert checks["cash_drag"]["status"] == "within"
    assert finding(body, "classification_needed")["evidence"]["asset_classes"] == ["Real Estate"]


def test_an_unknown_label_that_cannot_change_the_answer_is_not_a_finding(client):
    # Equity is above the limit even without BND, and the message says "at least".
    body, checks, compare = analyze(client, relabel(
        CONSERVATIVE, "Total Bond Market ETF,Fixed Income", "Total Bond Market ETF,Balanced"))
    assert checks["risk_tolerance_mismatch"]["status"] == "exceeded"
    assert (checks["risk_tolerance_mismatch"]["measured_pct"], checks["risk_tolerance_mismatch"]["highest_pct"]) == (70.0, 82.0)
    assert compare["risk_tolerance_mismatch"]["current_highest_pct"] == "82.00"
    assert "at least 70.0%" in finding(body, "risk_tolerance_mismatch")["message"]
    assert not finding(body, "classification_needed")
    # 1% cash plus 5% unknown can never pass 10%.
    body, checks, _ = analyze(client, make_csv([
        *[f"T{i},N{i},Fixed Income,S{i},1,18.80,1,Taxable,Moderate,Growth" for i in range(5)],
        "C,Cash,Cash,Cash,1,1,1,Taxable,Moderate,Growth", "U,Unknown thing,Mystery,Other,1,5,1,Taxable,Moderate,Growth"]))
    assert checks["cash_drag"]["status"] == "within" and body["flags"] == []
    assert {a["name"]: a["counted_as"] for a in body["summary"]["asset_allocation"]}["Mystery"] == UNCLASSIFIED


@pytest.mark.parametrize("risk,status", [("Moderate", "not_applicable"), ("Conservative", "undetermined")])
def test_a_target_date_fund_is_not_cash_but_its_equity_is_unknown(client, risk, status):
    body, checks, _ = analyze(client, make_csv(
        [f"VFORX,Target Retirement 2040 Fund,Mixed Allocation,Diversified,1,100000,100000,Roth IRA,{risk},Growth"]))
    assert checks["cash_drag"]["status"] == "within" and checks["risk_tolerance_mismatch"]["status"] == status
    assert bool(finding(body, "classification_needed")) == (risk == "Conservative")


def test_only_certain_cash_is_exempt_from_the_concentration_checks(client):
    # An unfamiliar asset class label must not weaken a finding about the holding itself.
    _, checks, _ = analyze(client, make_csv([
        "NVDA,NVIDIA Corp,Mystery,Technology,1,40000,1,Taxable,Moderate,Growth",
        "BND,Bond ETF,Fixed Income,Bond,1,30000,1,Taxable,Moderate,Growth",
        "SPAXX,Government Money Market Fund,Money Market,Cash,1,30000,1,Taxable,Moderate,Growth"]))
    assert (checks["concentration_single_holding"]["status"], checks["concentration_single_holding"]["subject"]) == ("exceeded", "NVDA")
    assert (checks["concentration_sector"]["status"], checks["concentration_sector"]["subject"]) == ("exceeded", "Technology")


def test_targets_are_read_the_same_way_as_holdings(client):
    _, _, compare = analyze(client, CONSERVATIVE, {"Equity": "50", "Private Equity": "20", "Fixed Income": "22", "Cash": "8"})
    side = compare["risk_tolerance_mismatch"]
    assert (side["target_exceeds"], side["target_pct"]) == (True, "70.00")
    _, _, compare = analyze(client, CONSERVATIVE, {"Equity": "50", "Fund of Funds": "20", "Fixed Income": "22", "Cash": "8"})
    side = compare["risk_tolerance_mismatch"]
    assert (side["target_exceeds"], side["target_pct"], side["target_highest_pct"]) == (None, "50.00", "70.00")
    assert side["current_exceeds"] is True  # The current side is settled and says so.


@pytest.mark.parametrize("low,high,expected", [
    (59, 60, False), (60, 60, False), (60, 61, None), (61, 61, True), (61, 90, True), (0, 100, None)])
def test_exactly_at_the_limit_is_within_at_both_ends(low, high, expected):
    assert outcome(low, high, 100, 60) is expected


def test_ranges_match_trying_every_possible_classification():
    random.seed(5)
    labels = ["Equity", "Private Equity", "Cash", "Bonds", "ETF", "Balanced", "Real Estate", "T-Bills", "Gold"]
    for _ in range(3000):
        amounts = [(random.choice(labels), random.randrange(1, 100)) for _ in range(random.randrange(1, 6))]
        total = sum(v for _, v in amounts)
        for wanted, limit in ((EQUITY, 60), (CASH, 10)):
            answers = {exceeds(sum(v for (_, v), chosen in zip(amounts, world) if chosen == wanted), total, limit)
                       for world in itertools.product(*(could_be(label) for label, _ in amounts))}
            expected = answers.pop() if len(answers) == 1 else None
            assert outcome(*bounds(amounts, wanted), total, limit) is expected


# --- One spelling per label ---


@pytest.mark.parametrize("written,shown", [
    ("etf", "ETF"), ("ETFs", "ETFs"), ("us equity", "US Equity"), ("REAL  ESTATE", "Real Estate"), ("reits", "REITs"),
    ("tips", "TIPS"), ("t-bills", "T-Bills"), ("cash & equivalents", "Cash & Equivalents"), ("fixed income", "Fixed Income"),
    ("investor's choice", "Investor's Choice"), ("S&P 500", "S&P 500")])
def test_labels_have_one_spelling_whatever_the_capitals(written, shown):
    assert tidy_label(written) == shown == tidy_label(shown.upper()) == tidy_label(shown)


def test_compare_accepts_any_capitals_and_records_from_before_acronyms_were_kept(client):
    body, _, _ = analyze(client, relabel(CONSERVATIVE, VTI, VTI.replace(",Equity", ",etf")))
    assert "ETF" in {a["name"] for a in body["summary"]["asset_allocation"]}
    old = save_old_analysis(main.DB_PATH, "two_answers.csv")
    assert "Etf" in {h["asset_class"] for h in client.get(f"/analyses/{old}").json()["summary"]["holdings"]}
    targets = [{"asset_class": c, "target_pct": p} for c, p in
               [("EQUITY", "55"), ("Etf", "15"), ("fixed income", "22"), ("Cash", "8")]]
    for aid in (body["analysis_id"], old):
        response = client.post(f"/analyses/{aid}/comparisons/preview", json={"targets": targets})
        assert response.status_code == 200, response.text
        assert {r["asset_class"]: r["held"] for r in response.json()["rows"]} == {
            "Equity": True, "ETF": True, "Fixed Income": True, "Cash": True}
