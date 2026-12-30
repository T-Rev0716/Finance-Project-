"""Every page decides a limit the same way: in whole cents, by multiplying, never by dividing.

"More than 10%" means exactly that. A share at the limit is within it on Review, in Compare,
in the brief and in the Portfolio chart (which marks the sectors that have a finding).
"""
import random

import pytest

from app import main
from app.ingestion import IngestionError, load_portfolio
from app.limits import exceeds, hidden_excess, one_decimal, pct_text, percent, share_text, shown, to_cents
from app.rules import run_rules
from tests.conftest import api_client, make_csv


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "limits.db")
    with api_client() as c:
        yield c


def _row(ticker, asset_class, sector, value, cost="1.00"):
    return f"{ticker},{ticker} name,{asset_class},{sector},1,{value},{cost},Taxable,Conservative,Income"


def _dollars(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _verdicts(client, rows) -> dict:
    """What each page says about each limit: {rule_id: {page: is it above?}}."""
    upload = client.post("/analyze/upload", files={"file": ("x.csv", make_csv(rows), "text/csv")})
    assert upload.status_code == 200, upload.text
    body = upload.json()
    aid, flags = body["analysis_id"], body["flags"]
    classes = sorted({h["asset_class"] for h in body["summary"]["holdings"]})
    preview = client.post(f"/analyses/{aid}/comparisons/preview", json={"targets": [
        {"asset_class": c, "target_pct": "100" if i == 0 else "0"} for i, c in enumerate(classes)]}).json()
    brief = client.get(f"/analyses/{aid}/brief").json()["sections"]["key_review_items"]
    compare = {t["rule_id"]: t["current_exceeds"] for t in preview["thresholds"]}
    result = {}
    for check in body["summary"]["rule_checks"]:
        if "measured_pct" in check:
            rule_id = check["rule_id"]
            result[rule_id] = {
                "review check": check["status"] == "exceeded",
                "review finding": any(f["rule_id"] == rule_id for f in flags),
                "brief": any(item["rule_id"] == rule_id for item in brief),
                **({"compare": compare[rule_id]} if rule_id in compare else {}),
            }
    return {"pages": result, "body": body, "compare": preview}


# Amounts chosen so that dividing in binary fractions reported "above" exactly at the limit.
AT_LIMIT = {
    "cash_drag": ("Cash", "Cash", 10_000_07, 100_000_70),
    "concentration_single_holding": ("Equity", "Technology", 20_000_08, 100_000_40),
    "concentration_sector": ("Equity", "Technology", 35_000_21, 100_000_60),
    "risk_tolerance_mismatch": ("Equity", "Technology", 60_000_09, 100_000_15),
}


@pytest.mark.parametrize("rule_id", AT_LIMIT)
@pytest.mark.parametrize("cents,above", [(-1, False), (0, False), (1, True)], ids=["below", "at", "above"])
def test_one_cent_decides_every_limit_on_every_page(client, rule_id, cents, above):
    asset_class, sector, part, total = AT_LIMIT[rule_id]
    part += cents
    rest = total - part
    filler = [_row(f"F{i}", "Fixed Income", f"Bond {i}", _dollars(value))
              for i, value in enumerate([rest // 5] * 4 + [rest - 4 * (rest // 5)])]
    pages = _verdicts(client, [_row("X", asset_class, sector, _dollars(part)), *filler])["pages"][rule_id]
    assert set(pages.values()) == {above}, pages


@pytest.mark.parametrize("cash,rest", [("39999.16", "359992.44"), ("10000.03", "90000.27"), ("10000.04", "90000.36")])
def test_cash_at_exactly_ten_percent_is_within(client, cash, rest):
    pages = _verdicts(client, [_row("C", "Cash", "Cash", cash), _row("E", "Equity", "Technology", rest)])["pages"]
    assert set(pages["cash_drag"].values()) == {False}


def test_random_amounts_near_every_limit_agree_with_whole_number_arithmetic():
    random.seed(1)
    for _ in range(20_000):
        limit = random.choice([10, 20, 35, 60])
        whole = random.randrange(1, 10 ** random.randrange(3, 14))
        part = whole * limit // 100 + random.randrange(-1, 2)
        assert exceeds(part, whole, limit) == (100 * part > limit * whole)
    assert exceeds(1251, 10_000, 12.5) and not exceeds(1250, 10_000, 12.5)
    assert exceeds(334, 1000, 33.3) and not exceeds(333, 1000, 33.3)  # 33.3 has no exact binary form.


# --- Whole cents, once, when the file is read ---


def test_fractions_of_a_cent_are_rounded_and_the_rows_are_listed(client):
    result = _verdicts(client, [_row("C", "Cash", "Cash", "10.004"), _row("E", "Equity", "Technology", "90"),
                                _row("B", "Fixed Income", "Bond", "0", cost="0.125")])
    assert set(result["pages"]["cash_drag"].values()) == {False}  # $10.00 of $100.00
    assert result["body"]["warnings"] == [
        "Amounts with fractions of a cent were rounded to the nearest cent (file rows 2 and 4)."]
    holdings = {h["ticker"]: h for h in result["body"]["summary"]["holdings"]}
    assert (holdings["C"]["market_value"], holdings["B"]["cost_basis"]) == (10.0, 0.13)


def test_rounding_is_half_up_on_the_number_as_written():
    # 1.005 and 10.075 have no exact binary form; rounding the float would give 1.00 and 10.07.
    assert [to_cents(v) for v in ("10.004", "1.005", "10.075", "0.995", "10.00", "1e3", "7")] == [
        (1000, True), (101, True), (1008, True), (100, True), (1000, False), (100_000, False), (700, False)]


def test_long_lists_of_rounded_rows_are_shortened():
    rows = [_row(f"T{i}", "Equity", "Technology", "10.001") for i in range(30)]
    warning = load_portfolio(make_csv(rows)).warnings[0]
    assert "file rows 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 and 20 more" in warning


def test_totals_add_up_to_the_cent(client):
    # Adding these as binary fractions gives 0.30000000000000004 and drifts further with every row.
    rows = [_row(f"T{i}", "Equity", f"Sector {i % 7}", "0.10") for i in range(2003)]
    summary = client.post("/analyze/upload", files={"file": ("x.csv", make_csv(rows), "text/csv")}).json()["summary"]
    assert summary["total_market_value"] == 200.30
    assert round(sum(s["market_value"] for s in summary["sector_allocation"]) * 100) == 20030


@pytest.mark.parametrize("value", ["1e14", "99999999999999999999", "1e999"])
def test_amounts_too_large_for_exact_cents_are_refused(value):
    with pytest.raises(IngestionError, match="Row 2: 'market_value' is above"):
        load_portfolio(make_csv([_row("A", "Equity", "Technology", value)]))


def test_the_total_has_the_same_ceiling():
    with pytest.raises(IngestionError, match="total"):
        load_portfolio(make_csv([_row(f"T{i}", "Equity", "Technology", "9e12") for i in range(2)]))


@pytest.mark.parametrize("value", ["TRUE", "1_000", "0x10", "ten", "--5", "nan", "Infinity", "", "٣"])
def test_text_that_is_not_an_amount_is_refused(value):
    with pytest.raises(IngestionError, match="Row 2: 'market_value'"):
        load_portfolio(make_csv([_row("A", "Equity", "Technology", value)]))


# --- When rounding hides the difference ---


def test_an_excess_hidden_by_rounding_is_stated_in_dollars(client):
    """$1,000,000 with every limit passed by one cent: each page has to say why it is "above"."""
    result = _verdicts(client, [
        _row("CASH", "Cash", "Cash", "100000.01"), _row("AAA", "Equity", "Technology", "200000.01"),
        _row("BBB", "Equity", "Technology", "150000.00"), _row("DDD", "Equity", "Energy", "190000.00"),
        _row("EEE", "Equity", "Utilities", "60000.00"), _row("FFF", "Fixed Income", "Corporate Bond", "150000.00"),
        _row("GGG", "Fixed Income", "Government Bond", "149999.98")])
    limits = {"cash_drag": 10.0, "concentration_single_holding": 20.0, "concentration_sector": 35.0,
              "risk_tolerance_mismatch": 60.0}
    findings = {f["rule_id"]: f for f in result["body"]["flags"]}
    checks = {c["rule_id"]: c for c in result["body"]["summary"]["rule_checks"]}
    brief = {i["rule_id"]: i for i in client.get(f"/analyses/{result['body']['analysis_id']}/brief").json()
             ["sections"]["key_review_items"]}
    assert findings.keys() == limits.keys()
    for rule_id, limit in limits.items():
        shares = " in directly held shares" if rule_id == "concentration_single_holding" else ""
        wording = f"{limit}% of the portfolio{shares}, $0.01 above the {limit}%"
        assert wording in findings[rule_id]["message"] and wording in brief[rule_id]["message"]
        assert findings[rule_id]["evidence"]["above_by"] == 0.01  # The Portfolio chart prints this one.
        assert (checks[rule_id]["measured_pct"], checks[rule_id]["threshold_pct"], checks[rule_id]["above_by"]) == (
            limit, limit, 0.01)
    for threshold in result["compare"]["thresholds"]:
        assert (threshold["current_pct"], threshold["current_above_by"]) == (f"{limits[threshold['rule_id']]:.2f}", "0.01")


def test_dollars_are_added_only_when_rounding_hides_the_excess():
    assert hidden_excess(1001, 10_000, 10) is None           # 10.01% says it already.
    assert hidden_excess(1000, 10_000, 10) is None           # At the limit: nothing to state.
    assert hidden_excess(100_049_99, 1_000_000_00, 10) == 49.99
    assert hidden_excess(100_000_01, 1_000_000_01, 10) == 0.01  # 0.9 of a cent is still above,
    assert hidden_excess(35_000_07, 100_000_19, 35) == 0.01     # and so is 0.35, never "$0.00 above".


def test_text_never_rounds_a_share_onto_its_limit_or_to_nothing():
    assert [shown(pct, 20.0) for pct in (19.96, 20.0, 20.04, 20.06, 25.0)] == [
        "19.96%", "20.0%", "20.04%", "20.1%", "25.0%"]
    assert [pct_text(pct) for pct in (20.0, 12.5, 12.25)] == ["20.0%", "12.5%", "12.25%"]
    assert [share_text(cents, 10_000) for cents in (0, 1, 4, 5, 1234)] == [
        "0.0%", "less than 0.1%", "less than 0.1%", "0.1%", "12.3%"]


def test_a_finding_and_the_bar_beside_it_show_the_same_share():
    """The bar is rounded by the browser. The texts on the right are the ones its Number.toFixed gives."""
    for pct, text in ((0.25, "0.3"), (1.15, "1.1"), (19.95, "19.9"), (22.25, "22.3"), (22.75, "22.8"), (34.95, "35.0")):
        assert one_decimal(pct) == text
    assert shown(22.25, 20.0) == share_text(2225, 10_000) == "22.3%"
    company = next(f for f in run_rules(load_portfolio(make_csv([
        _row("AAA", "Equity", "Technology", "22250.00"), _row("CCC", "Fixed Income", "Bond", "77750.00")])))
        if f.evidence.get("ticker") == "AAA")
    assert "is 22.3% of the portfolio" in company.message and "makes up 22.3% of the portfolio" in company.client["message"]


def test_review_and_compare_show_the_same_rounded_share(client):
    # Exactly 1.005%: rounding halves up in one place and to even in another gave 1.0 and 1.01.
    result = _verdicts(client, [_row("A", "Equity", "Technology", "1005.00"), _row("C", "Cash", "Cash", "98995.00")])
    shares = {a["name"]: a["weight_pct"] for a in result["body"]["summary"]["asset_allocation"]}
    rows = {r["asset_class"]: r["current_pct"] for r in result["compare"]["rows"]}
    assert (shares["Equity"], rows["Equity"], percent(1005_00, 100_000_00)) == (1.01, "1.01", 1.01)
