"""How a file is read: what is accepted, what is left out, and what the advisor is told about it."""
import json
import re

import pytest

from app import main
from app.account_types import IN_FILES, IN_HOUSEHOLDS, TAXABLE, account_type
from app.households import Account
from app.ingestion import IngestionError, load_portfolio
from app.rules import run_checks, run_rules
from tests.conftest import HEADER, REPO_ROOT, api_client, make_csv

VTI = "VTI,Vanguard Total Stock Market ETF,Equity,Diversified,100,{},{},Taxable,Moderate,Growth"
BND = "BND,Vanguard Total Bond Market ETF,Fixed Income,Bond,10,40000,40000,Traditional IRA,Moderate,Growth"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "files.db")
    return api_client()


def with_columns(names: str, *rows: str) -> str:
    return "\n".join([f"{HEADER},{names}", *rows]) + "\n"


def problems(csv: str) -> list[str]:
    with pytest.raises(IngestionError) as error:
        load_portfolio(csv)
    return error.value.errors


# --- Columns ---

def test_columns_that_are_not_read_are_listed_as_the_file_writes_them(client):
    csv = with_columns("Lot ID,notes,Lot ID,,", f"{VTI.format(60000, 50000)},7,keep,8,,", f"{BND},9,,8,loose,")
    response = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")}).json()
    assert response["warnings"] == [
        "This review does not read these columns of the file: “Lot ID”, “notes” and one without a name."]
    assert client.get(f"/analyses/{response['analysis_id']}").json()["warnings"] == response["warnings"]


def test_one_column_and_many_columns():
    one = load_portfolio(with_columns("custodian", f"{VTI.format(1, 1)},x"))
    assert one.warnings == ["This review does not read this column of the file: “custodian”."]
    names = [f"c{i}" for i in range(12)] + ["a long column name that goes on and on and on"]
    many = load_portfolio(with_columns(",".join(names), VTI.format(1, 1) + "," * 13))
    assert many.warnings[0].endswith("“c8”, “c9” and 3 more.")
    long = load_portfolio(with_columns(names[-1], f"{VTI.format(1, 1)},x"))
    assert long.warnings[0].endswith("“a long column name that goes on and on…”.")


def test_optional_columns_and_empty_trailing_columns_need_no_note():
    csv = with_columns("Security_Type,ISSUER,,", f"{VTI.format(1, 1)},Fund,Vanguard,,")
    assert load_portfolio(csv).warnings == []


@pytest.mark.parametrize("name", ["market_value", "Market_Value", " market_value "])
def test_a_column_that_appears_twice_is_not_guessed(name):
    csv = with_columns(name, f"{VTI.format(60000, 50000)},99")
    assert problems(csv) == ["The column 'market_value' appears 2 times. Keep one of them."]


def test_a_byte_order_mark_and_windows_line_ends_change_nothing():
    csv = make_csv([VTI.format(60000, 50000), BND])
    marked = ("\ufeff" + csv.replace("\n", "\r\n")).encode()
    assert load_portfolio(marked).holdings.equals(load_portfolio(csv).holdings)


NESTLE = "NSRGY,Nestlé SA,Equity,Consumer Staples,10,5000,4000,Taxable,Moderate,Growth,Nestlé S.A.,"
SP500 = "SPX,S&P 500® Index Fund – Class I,Equity,Diversified,10,5000,4000,Taxable,Moderate,Growth,,"


def test_a_plain_csv_from_excel_on_windows_is_read_and_its_special_characters_are_shown(client):
    """Excel saves "CSV (Comma delimited)" as Windows text. It used to be refused with a message about a codec."""
    csv = with_columns("issuer,Größe", NESTLE, SP500, f"{BND},,")
    def upload(encoding):
        return client.post("/analyze/upload", files={"file": ("x.csv", csv.encode(encoding), "text/csv")}).json()

    windows, unicode = upload("cp1252"), upload("utf-8")
    assert windows["summary"] == unicode["summary"] and windows["flags"] == unicode["flags"]
    not_read = "This review does not read this column of the file: “Größe”."
    assert unicode["warnings"] == [not_read]
    assert windows["warnings"] == [not_read, (
        "The file is not saved as UTF-8, so its special characters were read as Windows text: “Nestlé SA”, "
        "“S&P 500® Index Fund – Class I” and “Nestlé S.A.”. If one is wrong, save the file as “CSV UTF-8” and analyze it again.")]


def test_windows_text_without_special_characters_in_what_is_read_needs_no_note():
    csv = with_columns("Größe", f"{VTI.format(1, 1)},x").encode("cp1252")
    assert load_portfolio(csv).warnings == ["This review does not read this column of the file: “Größe”."]


@pytest.mark.parametrize("data", [make_csv([BND]).encode("utf-16"), b"PK\x03\x04\x14\x00\x06\x00", make_csv([BND]).encode() + b"\x81\xff"])
def test_a_file_that_is_not_text_is_refused_in_plain_words(data):
    assert problems(data) == [
        "This is not a CSV text file. Save it from the spreadsheet as “CSV UTF-8” and choose that file."]


# --- Cells without a value ---

NA = "NA,{},Equity,Technology,10,{},4000,Taxable,Moderate,Growth"


def test_na_is_a_ticker_when_it_stands_for_one_security():
    """Nano Labs trades as NA. Pandas reads that as an empty cell."""
    portfolio = load_portfolio(make_csv([NA.format("Nano Labs Ltd", 30000), NA.format("NANO LABS LTD ", 1000), VTI.format(69000, 1)]))
    assert portfolio.holdings["ticker"].tolist() == ["NA", "NA", "VTI"]
    assert [f.evidence["ticker"] for f in run_rules(portfolio) if f.rule_id == "concentration_single_holding"] == ["NA"]
    another = NA.format("Another Company", 1).replace("NA,", "N/A,", 1)
    assert problems(make_csv([NA.format("Nano Labs Ltd", 1), another])) == ["Row 3: 'ticker' is empty."]


def test_na_means_no_ticker_when_it_stands_for_several():
    """Counted as one security, they would look like one large holding."""
    assert problems(make_csv([NA.format("Nano Labs Ltd", 12000), VTI.format(1, 1), NA.format("Another Company", 12000)])) == [
        "Row 2: 'ticker' is empty.", "Row 4: 'ticker' is empty."]


@pytest.mark.parametrize("nothing", ["", " ", "N/A", "None", "NaN", "null", "#N/A"])
def test_a_cell_that_says_there_is_no_value_is_empty(nothing):
    row = "{},{},Equity,Diversified,1,1,1,Taxable,Moderate,Growth"
    assert problems(make_csv([row.format(nothing, "Alpha")])) == ["Row 2: 'ticker' is empty."]
    assert problems(make_csv([row.format("AAA", nothing)])) == ["Row 2: 'security_name' is empty."]
    optional = load_portfolio(with_columns("security_type,issuer", f"{row.format('AAA', 'Alpha Fund')},{nothing},{nothing}"))
    assert optional.holdings[["security_type", "type_source", "issuer"]].values.tolist() == [["Fund", "name", None]]


# --- Numbers ---

@pytest.mark.parametrize("written,cents", [
    ("60000", 6_000_000), ("$60000", 6_000_000), ('"$60,000"', 6_000_000), ('"60,000.50"', 6_000_050), ('"$ 1,234,567.89"', 123_456_789),
    ('"$999"', 99_900), ("$.5", 50), ("6e4", 6_000_000), ("+$5", 500),
])
def test_amounts_may_have_dollar_signs_and_commas(written, cents):
    portfolio = load_portfolio(make_csv([VTI.format(written, written)]))
    assert portfolio.holdings[["market_value_cents", "cost_basis_cents"]].values.tolist() == [[cents, cents]]
    assert portfolio.warnings == []


@pytest.mark.parametrize("written", ['"60,00"', '"6,0000"', '"60.000,00"', '",500"', '"1,,000"', "€60000", "$", "$$5", "60000 USD", "inf", "0x10"])
def test_an_amount_that_could_be_misread_is_refused(written):
    text = written.strip('"')
    assert problems(make_csv([VTI.format(written, 1)])) == [
        f"Row 2: 'market_value' is '{text}', not a number such as 60000 or $60,000.00."]


def test_a_missing_amount_and_a_negative_one():
    assert problems(make_csv([VTI.format("", 1)])) == ["Row 2: 'market_value' is missing."]
    assert problems(make_csv([VTI.format("N/A", 1)])) == ["Row 2: 'market_value' is missing."]
    for negative in ("-$500", '"$-1,500"'):
        assert problems(make_csv([VTI.format(negative, 1)])) == ["Row 2: 'market_value' must not be negative."]


def test_shares_take_commas_but_no_dollar_sign():
    """A dollar sign there means that two columns are swapped."""
    row = "VTI,Vanguard Total Stock Market ETF,Equity,Diversified,{},5,5,Taxable,Moderate,Growth"
    assert load_portfolio(make_csv([row.format('"1,250.5"')])).holdings["shares"].tolist() == [1250.5]
    assert problems(make_csv([row.format("$100")])) == ["Row 2: 'shares' is '$100', not a number such as 120 or 1,250.5."]


@pytest.mark.parametrize("rows", [[VTI.format("60,000", 1)], [VTI.format("60,000", 1)] * 2, [BND, VTI.format("60,000", 1)]])
def test_a_comma_without_quotation_marks_is_explained(rows):
    """Pandas would shift every column by one when all rows are longer than the header."""
    assert problems(make_csv(rows)) == [
        f'Row {len(rows) + 1 if rows[0] == BND else 2} has 11 values for 10 columns. A value with a comma in it needs '
        'quotation marks, as in "60,000".']


# --- Account types ---

@pytest.mark.parametrize("written,listed", [
    ("401k", "401(k)"), ("401(K)", "401(k)"), ("401 (k)", "401(k)"), ("403b", "403(b)"), ("roth ira", "Roth IRA"), ("SAVINGS", "Savings"),
    ("traditional  ira", "Traditional IRA"), ("Margin", None), ("Other", None), ("Unknown", None),
])
def test_one_spelling_for_each_account_type(written, listed):
    assert account_type(written) == listed


def test_a_savings_account_is_taxable_and_an_unknown_type_is_refused():
    row = "SPAXX,Fidelity Money Market Fund,Cash,Cash,10,5,{},{},Moderate,Growth"
    savings, plan = (load_portfolio(make_csv([row.format(5, kind)])).holdings.iloc[0] for kind in ("savings", "401k"))
    assert (savings["account_type"], bool(savings["is_retirement_account"])) == ("Savings", False)
    assert (plan["account_type"], bool(plan["is_retirement_account"])) == ("401(k)", True)
    assert problems(make_csv([row.format(5, "Margin")])) == [
        "Row 2: account_type 'Margin' is not one of Taxable, Individual, Joint, Savings, Traditional IRA, Rollover IRA, Roth IRA, "
        "401(k) or 403(b)."]
    assert problems(make_csv([row.format(5, "")])) == ["Row 2: 'account_type' is empty."]


def test_households_files_and_the_household_page_share_one_list():
    page = (REPO_ROOT / "frontend/lib/households.ts").read_text(encoding="utf-8")
    shown = re.search(r"ACCOUNT_TYPES = \[(.*?)\] as const", page, re.DOTALL).group(1)
    assert sorted(re.findall(r"'([^']+)'", shown)) == sorted(IN_HOUSEHOLDS)
    assert set(Account.model_json_schema()["properties"]["account_type"]["enum"]) == set(IN_HOUSEHOLDS) > set(IN_FILES) > set(TAXABLE)


# --- Issuers ---

GOOGL = "GOOGL,Alphabet Inc Class A,Equity,Communication Services,1,{},1,Taxable,Moderate,Growth,{},{}"
GOOG = "GOOG,Alphabet Inc Class C,Equity,Communication Services,1,{},1,Taxable,Moderate,Growth,{},{}"
REST = "VTI,Vanguard Total Stock Market ETF,Equity,Diversified,1,{},1,Taxable,Moderate,Growth,{},{}"


def company_check(csv: str) -> tuple[dict, list]:
    portfolio = load_portfolio(csv)
    return (run_checks(portfolio)[0], [f for f in run_rules(portfolio) if f.rule_id == "concentration_single_holding"])


def share_classes(first="Alphabet", second="Alphabet", rest="Vanguard") -> str:
    return with_columns("security_type,issuer", GOOGL.format(11, "Company", first), GOOG.format(11, "Company", second),
                        REST.format(78, "Fund", rest))


def test_two_share_classes_of_one_company_are_added_together(client):
    """The acceptance test: 11% and 11% used to read as 11%."""
    check, [flag] = company_check(share_classes())
    assert (check["name"], check["subject"], check["status"], check["measured_pct"]) == (
        "Largest single company", "Alphabet (GOOG and GOOGL)", "exceeded", 22.0)
    assert flag.title == "Concentration review: Alphabet"
    assert flag.message == ("Alphabet (GOOG and GOOGL) is 22.0% of the portfolio in directly held shares, above the 20.0% review "
                            "threshold for one company.")
    assert flag.evidence == {
        "issuer": "Alphabet", "tickers": ["GOOG", "GOOGL"], "security_type": "Company", "type_source": "file",
        "market_value": 22.0, "portfolio_total": 100.0, "weight_pct": 22.0}
    assert flag.client == {"title": "Alphabet", "message": (
        "One company, Alphabet (GOOG and GOOGL), makes up 22.0% of the portfolio. We would like to talk through how much depends on it.")}
    body = client.post("/analyze/upload", files={"file": ("x.csv", share_classes(), "text/csv")}).json()
    assert [h.get("issuer") for h in body["summary"]["holdings"]] == ["Alphabet", "Alphabet", "Vanguard"]
    brief = client.get(f"/analyses/{body['analysis_id']}/brief/markdown").text
    assert "Review position sizing for Alphabet (GOOG and GOOGL), which represents 22.0% of portfolio value" in brief


@pytest.mark.parametrize("csv", [
    share_classes("Alphabet", ""), share_classes("", ""), share_classes("Alphabet A", "Alphabet C"), share_classes("Unknown", "unknown"),
    share_classes("N/A", "N/A"), share_classes("-", "-"),
    with_columns("security_type", *(row.rsplit(",", 1)[0] for row in share_classes().splitlines()[1:])),
], ids=["one blank", "both blank", "two names", "unknown", "not applicable", "dash", "no column"])
def test_securities_without_one_shared_issuer_stay_apart(csv):
    check, flags = company_check(csv)
    assert (check["subject"], check["measured_pct"], check["status"], flags) == ("GOOG", 11.0, "within", [])


@pytest.mark.parametrize("second", ["alphabet", " ALPHABET ", "Alphabet."])
def test_capitals_and_punctuation_do_not_split_an_issuer(second):
    assert company_check(share_classes("Alphabet", second))[0]["measured_pct"] == 22.0


def test_an_issuer_given_on_one_row_settles_the_ticker_whatever_the_order():
    rows = [GOOGL.format(6, "Company", "Alphabet"), GOOGL.format(5, "", ""), GOOG.format(11, "", "Alphabet"), REST.format(78, "Fund", "")]
    for order in (rows, rows[::-1]):
        check, [flag] = company_check(with_columns("security_type,issuer", *order))
        assert check["subject"] == "Alphabet (GOOG and GOOGL)" and flag.evidence["weight_pct"] == 22.0
        assert flag.evidence["type_source"] == "assumed"  # The file does not say what GOOG is.
        assert "The file does not give a type for GOOG, so it is read as a company, not a fund." in check["note"]


def test_two_issuers_for_one_ticker_are_refused():
    rows = [GOOG.format(6, "", "Alphabet"), GOOG.format(5, "", "Google")]
    assert problems(with_columns("security_type,issuer", *rows)) == ["Ticker 'GOOG' has conflicting issuer values."]


def test_an_issuer_never_makes_two_funds_one_company():
    rows = [REST.format(50, "Fund", "Vanguard"), REST.format(50, "Fund", "Vanguard").replace("VTI", "VXUS")]
    check, flags = company_check(with_columns("security_type,issuer", *rows))
    assert (check["subject"], check["measured_pct"], flags) == (None, 0.0, [])


def test_an_issuer_and_an_unrelated_ticker_with_the_same_letters_stay_apart():
    rows = [GOOGL.format(15, "Company", "FORD"), GOOG.format(15, "Company", "").replace("GOOG,Alphabet Inc Class C", "FORD,Forward Industries"),
            REST.format(70, "Fund", "")]
    assert company_check(with_columns("security_type,issuer", *rows))[0]["measured_pct"] == 15.0


def test_shares_and_a_bond_of_one_company_count_together():
    bond = "F29,Ford Motor Credit 2029 Note,Fixed Income,Corporate Bond,1,12,1,Taxable,Moderate,Growth,,Ford"
    share = "F,Ford Motor Co,Equity,Consumer Discretionary,1,12,1,Taxable,Moderate,Growth,Company,Ford"
    check, [flag] = company_check(with_columns("security_type,issuer", bond, share, REST.format(76, "Fund", "")))
    assert flag.message == "Ford (F and F29) is 24.0% of the portfolio, above the 20.0% review threshold for one company."
    second = bond.replace("F29", "F31").replace("2029", "2031")
    check, [flag] = company_check(with_columns("security_type,issuer", bond, second, REST.format(76, "Fund", "")))
    assert check["name"] == "Largest single issuer"
    assert flag.message == "Ford (F29 and F31) is 24.0% of the portfolio, above the 20.0% review threshold for one issuer."
    assert flag.client["message"].startswith("Holdings issued by Ford (F29 and F31) make up 24.0% of the portfolio.")


def test_an_issuer_with_a_banned_word_in_its_name_reaches_every_document(client):
    rows = [GOOGL.format(11, "Company", "Best Buy"), GOOG.format(11, "Company", "Best Buy"), REST.format(78, "Fund", "")]
    body = client.post("/analyze/upload", files={"file": ("x.csv", with_columns("security_type,issuer", *rows), "text/csv")}).json()
    brief = client.get(f"/analyses/{body['analysis_id']}/brief")
    assert brief.status_code == 200 and "Best Buy (GOOG and GOOGL)" in json.dumps(brief.json(), ensure_ascii=False)
    assert client.get(f"/analyses/{body['analysis_id']}/reports/draft").status_code == 200
