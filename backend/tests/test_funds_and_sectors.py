"""The 20% check is about one company and the 35% check about one recognised sector.

A broad fund is neither. What the file does not break down is shown, not flagged, and every
reading of the file (company or fund, sector or not) stays visible and can be corrected.
"""
import pytest

from app import main
from app.classification import NOT_BROKEN_DOWN, OUTSIDE, UNCLASSIFIED, sector_of
from app.ingestion import IngestionError, load_portfolio
from app.rules import run_checks, run_rules
from tests.conftest import HEADER, SAMPLES_DIR, api_client, make_csv, save_old_analysis

VTI = "VTI,Vanguard Total Stock Market ETF,Equity,Diversified"
VXUS = "VXUS,Vanguard Total International Stock ETF,Equity,Diversified International"
BND = "BND,Vanguard Total Bond Market ETF,Fixed Income,Bond"
NVDA = "NVDA,NVIDIA Corp,Equity,Technology"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "funds.db")
    with api_client() as c:
        yield c


def row(holding, value, *extra, risk="Moderate", cost=None):
    return ",".join([holding, "1", str(value), str(value if cost is None else cost), "Roth IRA", risk, "Growth", *extra])


def typed(*rows):
    """A file with the optional security_type column."""
    return "\n".join([f"{HEADER},security_type", *rows]) + "\n"


def review(csv):
    portfolio = load_portfolio(csv)
    return run_rules(portfolio), {c["rule_id"]: c for c in run_checks(portfolio)}


# --- The table in the review: false alarms go, real findings stay ---


@pytest.mark.parametrize("rows,expected", [
    ([row(VTI, 30000), row(BND, 18000)], []),                              # The starter file: was 4.
    ([row(VTI, 60000), row(BND, 40000)], []),                              # 60/40: was 4.
    ([row(VTI, 42000), row(VXUS, 18000), row(BND, 40000)], []),            # Three index funds: was 4.
    ([row("VFORX,Vanguard Target Retirement 2040 Fund,Mixed Allocation,Diversified", 100000)], []),  # Was 2.
    ([row(NVDA, 21000), row(VTI, 79000)], [("concentration_single_holding", "NVDA")]),               # Was 3.
    ([row("XLK,Technology Select Sector SPDR ETF,Equity,Technology", 40000), row(VTI, 60000)],
     [("concentration_sector", "Technology")]),                            # Was 4.
])
def test_ordinary_funds_raise_nothing_and_real_concentrations_stay(rows, expected):
    flags, _ = review(make_csv(rows))
    assert [(f.rule_id, f.evidence.get("ticker") or f.evidence.get("sector")) for f in flags] == expected


def test_the_four_samples_keep_their_ten_findings():
    found = {p.name: [(f.rule_id, f.evidence.get("ticker") or f.evidence.get("sector")) for f in review(p.read_text())[0]]
             for p in SAMPLES_DIR.glob("*.csv")}
    assert sum(map(len, found.values())) == 10
    assert ("concentration_single_holding", "NVDA") in found["growth_concentrated.csv"]
    assert ("concentration_single_holding", "AAPL") in found["margaret_retiree_tech_heavy.csv"]
    assert all(("concentration_sector", "Technology") in found[f"{n}.csv"]
               for n in ("growth_concentrated", "margaret_retiree_tech_heavy"))


# --- What is left over is said, not hidden ---


def test_the_growth_sample_says_what_its_index_fund_leaves_open(client):
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    body = client.get(f"/analyses/{aid}").json()
    sector = next(f for f in body["flags"] if f["rule_id"] == "concentration_sector")
    assert sector["message"].startswith(
        "Reported Technology holdings are 56.1% of the portfolio, above the 35.0% review threshold. "
        "A further 18.3% is in a fund this file does not break down.")
    assert (sector["evidence"]["not_broken_down_pct"], sector["evidence"]["not_broken_down"]) == (18.33, ["VOO"])  # Not the bond fund.
    company = next(f for f in body["flags"] if f["rule_id"] == "concentration_single_holding")
    assert company["message"].startswith(
        "NVIDIA Corp (NVDA) is 24.0% of the portfolio in directly held shares, above the 20.0% review threshold for one company.")
    checks = {c["rule_id"]: c for c in body["summary"]["rule_checks"]}
    assert "18.3% is in a fund this file does not break down by sector" in checks["concentration_sector"]["note"]
    assert "31.7% is in funds, which this check leaves out" in checks["concentration_single_holding"]["note"]  # VOO and AGG.
    assert "18.3% is in a fund this file does not break down" in client.get(f"/analyses/{aid}/brief/markdown").text


def test_a_portfolio_of_funds_says_so_instead_of_naming_a_company():
    _, checks = review(make_csv([row(VTI, 60000), row(BND, 40000)]))
    company, sector = checks["concentration_single_holding"], checks["concentration_sector"]
    assert (company["subject"], company["measured_pct"], company["status"]) == (None, 0.0, "within")
    assert company["note"] == "100.0% is in funds, which this check leaves out."
    assert (sector["subject"], sector["measured_pct"], sector["status"]) == (None, 0.0, "within")
    assert sector["note"] == "60.0% is in a fund this file does not break down by sector."


# --- Company or fund ---


@pytest.mark.parametrize("name,asset_class,kind", [
    ("Vanguard Total Stock Market ETF", "Equity", "Fund"), ("Fidelity Contrafund", "Equity", "Fund"),
    ("Schwab Total Bond Market Fund", "Fixed Income", "Fund"), ("T. ROWE PRICE GROWTH STOCK FUND", "Equity", "Fund"),
    ("iShares Core ETFs", "Equity", "Fund"),
    ("NVIDIA Corp", "Equity", "Company"), ("Fundamental Holdings Inc", "Equity", "Company"),
    ("Treasury Wine Estates", "Equity", "Company"), ("Apple Inc 3.2% 2029", "Fixed Income", "Single holding"),
    ("Fictional Partners LP", "Private Equity", "Single holding"), ("Bitcoin", "Crypto", "Single holding"),
    ("US Treasury Note 4.25% 2034", "Fixed Income", "US Treasury"), ("T-Bill 2027-03-04", "Treasury Bills", "US Treasury"),
])
def test_a_blank_type_is_read_from_the_name_and_says_so(name, asset_class, kind):
    csv = typed(row(f"X,{name},{asset_class},Energy", 30000, ""), row(BND, 70000, "Fund"))
    portfolio = load_portfolio(csv)
    read = portfolio.holdings.set_index("ticker")[["security_type", "type_source"]].T.to_dict("list")
    one = {"Company": "a company, not a fund", "Single holding": "a single holding, not a fund"}.get(kind)
    assert read["X"] == [kind, "assumed" if one else "name"] and read["BND"] == ["Fund", "file"]
    check = next(c for c in run_checks(portfolio) if c["rule_id"] == "concentration_single_holding")
    assert (check["status"] == "exceeded") == bool(one)
    if one:
        assert f"The file does not give a type for X, so it is read as {one}." in check["note"]


def test_the_type_in_the_file_wins_over_the_name():
    # A single-company ETF is a fund by type and one company by risk. The advisor can say so.
    leveraged = "NVDX,Daily Target 2X Long NVIDIA ETF,Equity,Technology"
    assert "concentration_single_holding" not in {f.rule_id for f in review(typed(row(leveraged, 30000, ""), row(VTI, 70000, "")))[0]}
    flags, checks = review(typed(row(leveraged, 30000, "Company"), row(VTI, 70000, "")))
    assert [f.evidence["ticker"] for f in flags if f.rule_id == "concentration_single_holding"] == ["NVDX"]
    assert "does not give a type" not in checks["concentration_single_holding"]["note"]
    # An index fund without "ETF" or "Fund" in its name.
    index = "VFIAX,Vanguard 500 Index Admiral,Equity,Diversified"
    assert {f.rule_id for f in review(make_csv([row(index, 60000), row(BND, 40000)]))[0]} == {"concentration_single_holding"}
    assert review(typed(row(index, 60000, "Fund"), row(BND, 40000, "Fund")))[0] == []


@pytest.mark.parametrize("written,kind", [
    ("company", "Company"), ("STOCK", "Company"), ("Common Stock", "Company"), ("etf", "Fund"), ("Mutual Fund", "Fund"),
    ("Index Fund", "Fund"), ("US Treasury", "US Treasury"), ("treasury", "US Treasury")])
def test_common_words_for_a_type_are_accepted(written, kind):
    holdings = load_portfolio(typed(row(NVDA, 100, written))).holdings
    assert (holdings["security_type"].iloc[0], holdings["type_source"].iloc[0]) == (kind, "file")


def test_an_unknown_type_and_a_conflict_are_refused():
    with pytest.raises(IngestionError, match="Row 2: security_type 'Widget' is not one of Company, Fund or US Treasury"):
        load_portfolio(typed(row(NVDA, 100, "Widget")))
    with pytest.raises(IngestionError, match="Ticker 'VTI' has conflicting security_type values"):
        load_portfolio(typed(row(VTI, 100, "Fund"), row(VTI, 100, "Company")))


@pytest.mark.parametrize("order", [1, -1])
def test_one_row_with_a_type_settles_every_row_of_that_ticker(order):
    rows = [row(NVDA, 10000, ""), row(NVDA, 15000, "Company"), row(BND, 75000, "")][::order]
    portfolio = load_portfolio(typed(*rows))
    assert set(portfolio.holdings.query("ticker == 'NVDA'")["type_source"]) == {"file"}


def test_a_bond_or_a_coin_is_one_holding_not_a_company():
    flags, checks = review(make_csv([row("FORD29,Ford Motor Credit 5.1% 2029,Fixed Income,Corporate Bond", 30000), row(BND, 70000)]))
    assert flags[0].message.startswith("Ford Motor Credit 5.1% 2029 (FORD29) is 30.0% of the portfolio, above the 20.0% review threshold for one holding.")
    assert checks["concentration_single_holding"]["name"] == "Largest single holding"
    flags, _ = review(make_csv([row("FPLP,Fictional Partners LP,Private Equity,Diversified", 30000), row(BND, 70000)]))
    assert "shares" not in flags[0].message and "one holding" in flags[0].message


def test_the_reading_reaches_the_screen_and_old_records_do_not_need_it(client):
    body = client.post("/analyze/sample/growth_concentrated.csv").json()
    held = {h["ticker"]: (h.get("security_type"), h.get("type_source")) for h in body["summary"]["holdings"]}
    assert (held["VOO"], held["NVDA"], held["SWVXX"]) == (("Fund", "name"), ("Company", "assumed"), (None, None))
    old = save_old_analysis(main.DB_PATH, "margaret_retiree_tech_heavy.csv")
    for path in ("", "/reviews", "/brief", "/brief/markdown", "/brief/html"):
        assert client.get(f"/analyses/{old}{path}").status_code == 200, path


# --- Recognised sectors ---


@pytest.mark.parametrize("label,expected", [
    ("Technology", "Information Technology"), ("tech", "Information Technology"), ("Information Technology", "Information Technology"),
    ("Semiconductors", "Information Technology"), ("Technology Sector ETF", "Information Technology"),
    ("Healthcare", "Health Care"), ("Health-Care", "Health Care"), ("Biotechnology", "Health Care"),
    ("Financial Services", "Financials"), ("Banks", "Financials"), ("Oil & Gas", "Energy"), ("Oil and Gas", "Energy"),
    ("Consumer Cyclical", "Consumer Discretionary"), ("Consumer Defensive", "Consumer Staples"),
    ("Basic Materials", "Materials"), ("REITs", "Real Estate"), ("Utilities", "Utilities"), ("Industrials", "Industrials"),
    ("Communication Services", "Communication Services"), ("Telecom", "Communication Services"),
    ("Diversified", NOT_BROKEN_DOWN), ("Diversified International", NOT_BROKEN_DOWN), ("Dividend Equity", NOT_BROKEN_DOWN),
    ("Total Stock Market", NOT_BROKEN_DOWN), ("Large Cap Blend", NOT_BROKEN_DOWN), ("Multi-Sector", NOT_BROKEN_DOWN),
    ("Emerging Markets", NOT_BROKEN_DOWN), ("S&P 500", NOT_BROKEN_DOWN), ("Equity", NOT_BROKEN_DOWN),
    ("Corporate Bond", OUTSIDE), ("Cash", OUTSIDE), ("Gold", "Materials"),
    ("Consumer", UNCLASSIFIED), ("Widgets", UNCLASSIFIED), ("Other", UNCLASSIFIED), ("N/A?", UNCLASSIFIED),
])
def test_how_a_sector_label_is_read_for_a_stock(label, expected):
    assert sector_of(label, "Equity") == expected


@pytest.mark.parametrize("label,asset_class,expected", [
    ("Bond", "Fixed Income", OUTSIDE), ("Corporate", "Fixed Income", OUTSIDE), ("Widgets", "Bonds", OUTSIDE),
    ("Technology", "Fixed Income", "Information Technology"),  # A bond of a technology company still counts.
    ("Technology", "Cash", OUTSIDE), ("Widgets", "Money Market", OUTSIDE), ("Bond", "ETF", OUTSIDE), ("Widgets", "ETF", UNCLASSIFIED),
    ("Gold", "Commodities", OUTSIDE), ("Digital Assets", "Crypto", OUTSIDE),
])
def test_bonds_and_cash_stay_outside_the_sector_check(label, asset_class, expected):
    assert sector_of(label, asset_class) == expected


def test_industries_and_other_spellings_add_up_to_one_sector(client):
    csv = make_csv([row("AAA,Alpha Inc,Equity,Semiconductors", 19000), row("BBB,Beta Inc,Equity,Software", 18000), row(BND, 63000)])
    flags, _ = review(csv)
    assert [f.evidence["sector"] for f in flags] == ["Information Technology"]
    assert flags[0].evidence["sector_labels"] == ["Semiconductors", "Software"] and flags[0].evidence["weight_pct"] == 37.0
    # One spelling throughout keeps the file's own word.
    flags, _ = review(make_csv([row("AAA,Alpha Inc,Equity,Tech", 19000), row("BBB,Beta Inc,Equity,Tech", 18000), row(BND, 63000)]))
    assert flags[0].evidence["sector"] == "Tech" and "sector_labels" not in flags[0].evidence
    body = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()
    assert {s["name"]: s["counted_as"] for s in body["summary"]["sector_allocation"]} == {
        "Semiconductors": "Information Technology", "Software": "Information Technology", "Bond": OUTSIDE}


def test_an_unknown_sector_that_could_matter_is_one_finding_to_confirm():
    flags, checks = review(make_csv([row("AAA,Alpha Inc,Equity,Technology", 18000), row("BBB,Beta Inc,Equity,Widgets", 19000),
                                     row(BND, 63000)]))
    check = checks["concentration_sector"]
    assert (check["status"], check["subject"], check["measured_pct"], check["highest_pct"]) == ("undetermined", "Technology", 18.0, 37.0)
    assert [f.rule_id for f in flags] == ["classification_needed"]
    assert flags[0].title == "Label to confirm: Widgets" and flags[0].evidence["sectors"] == ["Widgets"]
    assert flags[0].evidence["tickers"] == ["BBB"] and "asset_classes" not in flags[0].evidence
    assert "“Widgets”, on $19,000.00 (19.0% of the portfolio), is not a sector this review recognizes" in flags[0].message
    assert "the largest sector is 18.0% to 37.0% against 35.0%" in flags[0].message
    # 18% + 17% is exactly the limit: within, so there is nothing to confirm.
    flags, checks = review(make_csv([row("AAA,Alpha Inc,Equity,Technology", 18000), row("BBB,Beta Inc,Equity,Widgets", 17000),
                                     row(BND, 65000)]))
    assert flags == [] and checks["concentration_sector"]["status"] == "within"


def test_an_unknown_sector_beside_one_already_above_the_limit():
    flags, checks = review(make_csv([row("AAA,Alpha Inc,Equity,Technology", 36000), row("BBB,Beta Inc,Equity,Widgets", 4000),
                                     row(BND, 60000)]))
    assert "Reported Technology holdings are at least 36.0% of the portfolio, above the 35.0% review threshold." in flags[1].message
    assert [f.rule_id for f in flags] == ["concentration_single_holding", "concentration_sector"]  # Nothing left to confirm.
    assert (checks["concentration_sector"]["measured_pct"], checks["concentration_sector"]["highest_pct"]) == (36.0, 40.0)


def test_the_brief_says_how_the_file_was_read(client):
    csv = make_csv([row(VTI, 60000), row(NVDA, 19000), row("BBB,Beta Inc,Equity,Widgets", 4000), row(BND, 17000)])
    aid = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()["analysis_id"]
    notes = client.get(f"/analyses/{aid}/brief").json()["sections"]["data_assumptions"]
    assert "Read as funds from the security name, so left out of the single-company check: BND and VTI." in notes
    assert "The file gives no security type for BBB and NVDA, so each is read as one holding, not a fund." in notes
    assert "The sector check covers recognized sectors, so it does not measure “Diversified” and “Bond”." in notes
    assert "“Widgets” is not a sector this review recognizes. The sector check gives a range instead of zero." in notes


def test_both_kinds_of_label_share_one_finding(client):
    csv = make_csv([row("AAA,Alpha Inc,Widget Units,Technology", 18000, risk="Conservative"),
                    row("BBB,Beta Inc,Equity,Widgets", 19000, risk="Conservative"),
                    row("CCC,Gamma ETF,Equity,Diversified", 30000, risk="Conservative"), row(BND, 33000, risk="Conservative")])
    body = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()
    found = [f for f in body["flags"] if f["rule_id"] == "classification_needed"]
    assert len(found) == 1 and found[0]["title"] == "Labels to confirm: Widget Units and Widgets"
    assert found[0]["evidence"]["asset_classes"] == ["Widget Units"] and found[0]["evidence"]["sectors"] == ["Widgets"]
    assert found[0]["evidence"]["tickers"] == ["AAA", "BBB"] and found[0]["evidence"]["unclassified_market_value"] == 37000.0
    points = client.get(f"/analyses/{body['analysis_id']}/brief").json()["sections"]["advisor_talking_points"]
    assert any("“Widget Units” and “Widgets”" in p for p in points)
