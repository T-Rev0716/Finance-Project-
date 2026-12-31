"""The report check: a client report has to match its file, and every figure in it needs a source."""
import json
import random
import re
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from app import analytics, main, tieout
from app.ingestion import load_portfolio
from app.limits import to_cents
from app.tieout import figures
from tests.conftest import (
    SAMPLES_DIR, api_client, approve_report, as_text, make_csv, report_draft, report_files, save_old_analysis,
)
from tests.test_reports import _profile

MARGARET = "margaret_retiree_tech_heavy.csv"
MARGARET_CSV = (SAMPLES_DIR / MARGARET).read_text()
SAMPLES = sorted(path.name for path in SAMPLES_DIR.glob("*.csv"))
MATCHES = "Total value, gain and loss, 3 asset classes and 9 holdings match the uploaded file: $850,000.00."
ALL_SOURCED = "Every dollar and percent figure has a source in this analysis."


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "tieout.db")
    return api_client()


def holding(ticker, asset_class, value, cost, **changes) -> str:
    cells = {"name": f"{ticker} Holding", "sector": ticker, "account": "Taxable", "goal": "Growth", **changes}
    return (f'{ticker},"{cells["name"]}",{asset_class},{cells["sector"]},1,{value},{cost},{cells["account"]},Moderate,'
            f'"{cells["goal"]}"' + (f",{cells['issuer']}" if "issuer" in cells else ""))


def upload(client, csv: str | bytes, name: str = "portfolio.csv") -> int:
    response = client.post("/analyze/upload", files={"file": (name, csv, "text/csv")})
    assert response.status_code == 200, response.text
    aid = response.json()["analysis_id"]
    assert client.get(f"/analyses/{aid}/brief").status_code == 200
    return aid


def change_saved(aid: int, column: str, change) -> None:
    """Plant an error in a saved analysis, before its brief is written again."""
    with closing(sqlite3.connect(main.DB_PATH)) as conn, conn:
        stored = json.loads(conn.execute(f"SELECT {column} FROM analyses WHERE id = ?", (aid,)).fetchone()[0])
        change(stored)
        conn.execute(f"UPDATE analyses SET {column} = ? WHERE id = ?", (json.dumps(stored), aid))


def preview(client, aid: int, summary: str | None = None, **changes) -> tuple[dict, dict]:
    """The draft and its preview."""
    draft = report_draft(client, aid)
    draft.update(changes, **({"client_summary": summary} if summary else {}))
    response = client.post(f"/analyses/{aid}/reports/preview", json=draft)
    assert response.status_code == 200, response.text
    return draft, response.json()


def check(client, aid: int, summary: str | None = None, **changes) -> dict[str, str]:
    """What the check says about a draft: the lines of each state as one text."""
    result = preview(client, aid, summary, **changes)[1]["sources"]["check"]
    return {state: " ".join(line["text"] for line in result["lines"] if line["state"] == state)
            for state in ("stop", "unknown", "note", "ok")}


def approve(client, aid: int, draft: dict, digest: str):
    return client.post(f"/analyses/{aid}/reports", json={"draft": draft, "preview_sha256": digest})


# --- The seven reports the feature was built for ---

_A_TENTH = make_csv([holding("CSH", "Cash", "39999.16", "39999.16"), holding("A", "Equity", "71992.44", "1"),
                     *(holding(ticker, "Equity", "72000.00", "1") for ticker in "BCDE")])
_THIRDS = make_csv([holding("AAA", "Equity", "10000.00", "9000"), holding("BBB", "Fixed Income", "10000.00", "10000"),
                    holding("CSH", "Cash", "10000.00", "10000")])


def _exactly_a_tenth(flags: list) -> None:
    flags.append({"rule_id": "cash_drag", "severity": "medium", "title": "Cash allocation review", "threshold": "cash > 10.0% of portfolio",
                  "message": "Cash is 10.0% of the portfolio, above the 10.0% review threshold.",
                  "evidence": {"cash_market_value": 39999.16, "portfolio_total": 399991.60, "weight_pct": 10.0}})


def _a_cent_too_much(summary: dict) -> None:
    summary["total_market_value"] = 30000.01


@pytest.mark.parametrize("csv,plant,summary,refused_for", [
    (MARGARET_CSV, None, "Your portfolio is worth $885,000.", "No source found for $885,000."),
    (MARGARET_CSV, None, "Apple makes up 25% of it.", "No source found for 25%."),
    (_A_TENTH, ("flags_json", _exactly_a_tenth), None, "says more than 10.0%, but $39,999.16 of $399,991.60 is not."),
    (_THIRDS, ("summary_json", _a_cent_too_much), None, "the total value is $30,000.01 instead of $30,000.00."),
    (MARGARET_CSV, None, "Apple makes up 22% of the $850,000 portfolio.", None),
    # What the check cannot see: 29% is on record, for the bonds. And nobody told the app about the missing fund.
    (MARGARET_CSV, None, "Apple makes up 29% of it.", None),
    ("\n".join(line for line in MARGARET_CSV.splitlines() if not line.startswith("BND,")), None, None, None),
], ids=["wrong-total", "wrong-share", "exactly-at-the-limit", "a-cent-apart", "right", "missed-other-holding", "missed-not-in-file"])
def test_the_seven_reports(client, csv, plant, summary, refused_for):
    aid = upload(client, csv)
    if plant:
        change_saved(aid, *plant)
        assert client.post(f"/analyses/{aid}/brief").status_code == 200
    draft, shown = preview(client, aid, summary)
    response = approve(client, aid, draft, shown["preview_sha256"])
    if refused_for is None:
        assert response.status_code == 201, response.text
        return
    assert response.status_code == 422
    assert response.json()["detail"].startswith("Nothing was approved. ") and refused_for in response.json()["detail"]
    assert client.get(f"/analyses/{aid}/reports").json()["reports"] == []
    assert refused_for in " ".join(line["text"] for line in shown["sources"]["check"]["lines"] if line["state"] == "stop")


# --- What the advisor reads ---


def test_what_the_advisor_reads(client):
    aid = upload(client, MARGARET_CSV)
    assert check(client, aid) == {"stop": "", "unknown": "", "note": "", "ok": f"{MATCHES} {ALL_SOURCED}"}
    draft, shown = preview(client, aid, "Your portfolio is worth $885,000.00.")
    assert approve(client, aid, draft, shown["preview_sha256"]).json()["detail"] == (
        "Nothing was approved. No source found for $885,000.00. Correct it, remove it, or confirm that you typed it.")


def test_the_lines_that_stop_the_approval_come_first(client):
    aid = upload(client, MARGARET_CSV)
    lines = preview(client, aid, "Apple is 25% and bonds are $1,000.")[1]["sources"]["check"]["lines"]
    assert [line["state"] for line in lines] == ["stop", "ok"]
    assert lines[0]["text"] == ("No source found for 25% and $1,000. Correct them, remove them, or confirm that you typed them.")


@pytest.mark.parametrize("name", SAMPLES)
def test_the_starting_draft_of_every_sample_passes(client, name):
    aid = client.post(f"/analyze/sample/{name}").json()["analysis_id"]
    assert client.get(f"/analyses/{aid}/brief").status_code == 200
    approve_report(client, aid, report_draft(client, aid))


def test_one_holding_is_not_written_as_several(client):
    aid = upload(client, make_csv([holding("AAA", "Equity", "100", "100")]))
    assert "1 asset class and 1 holding match the uploaded file: $100.00." in check(client, aid)["ok"]


# --- The file, added up a second time ---


def totals_of(csv: str | bytes) -> tuple[dict, dict]:
    """The totals from the analysis and from the second reader."""
    data = csv.encode() if isinstance(csv, str) else csv
    summary = analytics.build_summary(load_portfolio(data))
    analysis = {"rows": summary["holdings_count"], "market_value_cents": to_cents(summary["total_market_value"])[0],
                "cost_basis_cents": to_cents(summary["total_cost_basis"])[0],
                "asset_class_cents": {a["name"]: to_cents(a["market_value"])[0] for a in summary["asset_allocation"]}}
    return analysis, tieout.file_totals(data)


def test_each_holding_is_rounded_before_anything_is_added(client):
    """Three times 10,000.004 is 30,000.012. Rounded at the end that is $30,000.01, and the report prints $30,000.00."""
    csv = make_csv([holding(t, c, "10000.004", "10000.004") for t, c in (("AAA", "Equity"), ("BBB", "Bonds"), ("CSH", "Cash"))])
    assert tieout.file_totals(csv.encode())["market_value_cents"] == 3000000
    assert check(client, upload(client, csv))["stop"] == ""


def test_correct_reports_are_never_refused_for_fractions_of_a_cent():
    rng = random.Random(20261231)
    for _ in range(150):
        rows = [holding(f"T{i}", rng.choice(["Equity", "Fixed Income", "Cash"]), f"{rng.randrange(1, 10**6)}.{rng.randrange(10**3):03d}",
                        f"{rng.randrange(1, 10**6)}.{rng.randrange(10**4):04d}") for i in range(rng.randrange(2, 30))]
        analysis, file = totals_of(make_csv(rows))
        assert analysis == file, rows


def _with_header(*rows: str) -> str:
    return make_csv(list(rows))


ODD_FILES = {
    "written amounts": _with_header(holding("A", "Equity", '"$60,000.00"', "6e4"), holding("B", "Cash", '"$ 1,250"', "+950."),
                                    holding("C", "Cash", ".5", " 0.125 ")),
    "excel text": _with_header(holding("A", "Crédit", "100", "100")).encode("cp1252"),
    "byte order mark": _with_header(holding("A", "Equity", "100", "100")).encode("utf-8-sig"),
    "windows lines": _with_header(holding("A", "Equity", "100", "90"), holding("B", "Cash", "5", "5")).replace("\n", "\r\n"),
    "old mac lines": _with_header(holding("A", "Equity", "100", "90"), holding("B", "Cash", "5", "5")).replace("\n", "\r"),
    "blank lines": "\n  \n" + _with_header(holding("A", "Equity", "100", "90"), "", "   ", holding("B", "Cash", "5", "5")) + "\n\n",
    "a line break in a name": _with_header(holding("A", "Equity", "100", "90", name="Two\nLines"), holding("B", "Cash", "5", "5")),
    "a very long name": _with_header(holding("A", "Equity", "100", "90", name="X" * 200_000)),
    "spellings of one class": _with_header(holding("A", "US EQUITY", "100", "90"), holding("B", "us  equity", "5", "5")),
    "unusual line characters in a label": _with_header(holding("A", "Cash\x85Sweep", "100", "90"), holding("B", "Gold\u2028Bars", "5", "5")),
    "other columns and order": 'Notes,MARKET_VALUE, Cost_Basis ,ticker,security_name,asset_class,sector,shares,account_type,risk_tolerance,'
                               'client_goal\n"a, b","1,000.10",900,A,A Holding,Equity,Tech,1,Taxable,Moderate,Growth\n',
    "short rows": make_csv([holding("A", "Equity", "100", "90")]).replace("client_goal\n", "client_goal,security_type,issuer\n"),
}


@pytest.mark.parametrize("csv", ODD_FILES.values(), ids=ODD_FILES)
def test_the_second_reader_accepts_what_the_analysis_accepts(csv):
    analysis, file = totals_of(csv)
    assert analysis == file


def test_the_report_is_compared_with_the_file_not_with_the_saved_analysis(client):
    """Every saved total still agrees with every other one. Only the file says something else."""
    def ten_thousand_more(summary):
        summary["total_market_value"] += 10000
        summary["total_unrealized_gain_loss"] += 10000
        next(a for a in summary["asset_allocation"] if a["name"] == "Equity")["market_value"] += 10000

    aid = upload(client, MARGARET_CSV)
    change_saved(aid, "summary_json", ten_thousand_more)
    client.post(f"/analyses/{aid}/brief")
    said = check(client, aid)
    assert ("The report does not match the uploaded file: the total value is $860,000.00 instead of $850,000.00, the gain or loss is "
            "$223,500.00 instead of $213,500.00 and Equity is $537,000.00 instead of $527,000.00.") in said["stop"]
    assert "match the uploaded file" not in said["ok"]


@pytest.mark.parametrize("change,said", [
    (lambda s: s.update(holdings_count=8), "it counts 8 holdings instead of 9"),
    (lambda s: s.update(total_unrealized_gain_loss=-213500.0), "the gain or loss is -$213,500.00 instead of $213,500.00"),
    (lambda s: s["asset_allocation"].pop(), "Cash is $0.00 instead of $76,500.00"),
    (lambda s: s["asset_allocation"][0].update(name="Stocks"), "Equity is $0.00 instead of $527,000.00 and Stocks is $527,000.00 instead of $0.00"),
    (lambda s: s["asset_allocation"][0].update(weight_pct=26.0), "The weight of Equity does not follow from the dollar amounts."),
], ids=["holdings", "sign", "a class left out", "a class renamed", "a weight"])
def test_every_total_of_the_report_is_compared(client, change, said):
    aid = upload(client, MARGARET_CSV)
    change_saved(aid, "summary_json", change)
    client.post(f"/analyses/{aid}/brief")
    assert said in check(client, aid)["stop"]


def test_weights_that_do_not_reach_100_are_explained(client):
    assert check(client, upload(client, _THIRDS))["note"] == (
        "The weights add up to 99.99% because each one is rounded. The dollar amounts add up exactly.")


# --- An analysis from before the totals were stored ---


def test_an_older_analysis_cannot_be_compared_and_never_matches(client):
    aid = save_old_analysis(main.DB_PATH, MARGARET, with_brief=True)
    said = check(client, aid)
    assert "the totals in this report cannot be compared with the uploaded file. Analyze the file again" in said["unknown"]
    assert "match" not in " ".join(said.values())
    assert said["stop"] == "" and ALL_SOURCED in said["ok"]
    assert "No source found for $885,000." in check(client, aid, "It is worth $885,000.")["stop"]
    approve_report(client, aid, report_draft(client, aid))


def test_an_older_analysis_still_has_to_add_up(client):
    aid = upload(client, _THIRDS)
    change_saved(aid, "summary_json", lambda s: (s.pop("file_totals"), _a_cent_too_much(s)))
    client.post(f"/analyses/{aid}/brief")
    assert "The asset classes add up to $30,000.00, but the total value is $30,000.01." in check(client, aid)["stop"]


# --- Findings ---


@pytest.mark.parametrize("change,said", [
    (lambda ev: ev.update(market_value=170000.0), "says more than 20.0%, but $170,000.00 of $850,000.00 is not."),
    (lambda ev: ev.update(weight_pct=25.0), "says 25.0%, but $187,000.00 of $850,000.00 is 22.0%."),
], ids=["not above the limit", "another share"])
def test_a_finding_has_to_follow_from_its_own_dollars(client, change, said):
    aid = upload(client, MARGARET_CSV)
    change_saved(aid, "flags_json", lambda flags: change(next(f for f in flags if f["title"].endswith("AAPL"))["evidence"]))
    assert f"“Concentration review: AAPL” {said} Untick it, or analyze the file again." in check(client, aid)["stop"]
    draft = report_draft(client, aid, leave_out=("concentration_single_holding",))
    assert check(client, aid, **draft)["stop"] == ""  # Unticked, it is not in the report.


def test_a_finding_is_compared_with_the_limits_its_analysis_used(client):
    aid = upload(client, MARGARET_CSV)
    change_saved(aid, "summary_json", lambda summary: summary["review_settings"].update(single_company_max_pct=22.5))
    assert "says more than 22.5%, but $187,000.00 of $850,000.00 is not." in check(client, aid)["stop"]


def test_a_sentence_for_the_client_has_to_state_its_own_evidence(client):
    aid = upload(client, MARGARET_CSV)
    change_saved(aid, "flags_json", lambda flags: flags[0]["client"].update(message="It is 24.0% of the portfolio."))
    assert "tells the client 24.0%, which its evidence does not show. Untick it" in check(client, aid)["stop"]


@pytest.mark.parametrize("rule_id,rows", [
    ("cash_drag", [holding("CSH", "Cash", "{0}", "1"), holding("A", "Bonds", "{1}", "1")]),
    ("concentration_sector", [holding("A", "Equity", "{0}", "1", sector="Energy", name="A Fund"), holding("B", "Bonds", "{1}", "1")]),
], ids=["cash", "sector"])
def test_findings_a_cent_above_their_limit_pass(client, rule_id, rows):
    limit = {"cash_drag": 10, "concentration_sector": 35}[rule_id]
    csv = make_csv([row.format(f"{limit * 1000}.01", f"{(100 - limit) * 1000}.00") for row in rows])
    aid = upload(client, csv)
    assert rule_id in {f["rule_id"] for f in client.get(f"/analyses/{aid}").json()["flags"]}
    assert check(client, aid)["stop"] == ""


# --- Which numbers in a text are figures ---

_885_000 = ["$885,000", "$885,000.00", "$ 885,000", "US$885,000", "USD 885,000", "885,000 dollars", "885000 dollars", "885,000 US dollars",
            "885,000 USD", "885,000$", "$885k", "$885K", "885k", "$885 thousand", "885 thousand dollars", "$0.885 million", "$0.885M",
            "0.885 million dollars", "885,000", "885000", "885000.00", "-$885,000", "$-885,000", "885,000-dollar", "885,000  dollars"]


@pytest.mark.parametrize("written", _885_000)
def test_an_amount_is_read_however_it_is_typed(client, written):
    found, = figures(f"Your portfolio is worth {written}, as of today.")
    assert found.text == written.removeprefix("-").replace("  ", " ") and found.kind == "money"
    assert [value for value, _ in found.amounts] == [885000]


@pytest.mark.parametrize("written", ["25%", "25 %", "25 percent", "25 per cent", "25 pct", "25.0%", "25 percentage points", "25 percentage-point", "25-percent", "25  percent"])
def test_a_percentage_is_read_however_it_is_typed(written):
    found, = figures(f"Apple is {written} of it.")
    assert (found.text, found.kind, [value for value, _ in found.amounts]) == (written.replace("  ", " "), "percent", [25])


def test_points_between_thousands_are_read():
    assert [value for value, _ in figures("It is worth 1.000.000 dollars.")[0].amounts] == [1_000_000]


@pytest.mark.parametrize("written,both", [
    ("5–10%", [5, 10]), ("5-10%", [5, 10]), ("5 - 10%", [5, 10]), ("5 to 10 percent", [5, 10]), ("between 5 and 10 percent", [5, 10]),
    ("5 or 10 percent", [5, 10]), ("1.2–1.5 million", [1200000, 1500000]), ("50,000 to 60,000 dollars", [50000, 60000]),
])
def test_both_numbers_before_one_unit_are_read(written, both):
    assert [value for figure in figures(f"We discussed keeping {written} in cash.") for value, _ in figure.amounts] == both


@pytest.mark.parametrize("text", [
    "You own 9 holdings in 3 accounts.", "We met on December 31, 2026 at 10:30.", "The S&P 500 and the Russell 2000.", "Your 401k, 401(k) and 403b plans.",
    "3M Co and 7 other companies.", "Fund 3 - dollar amounts are rounded.", "It holds 1,200 shares, or 1,200-share lots.", "Form 1099 and account #104829.", "Goal date 2034-06-01.",
])
def test_other_numbers_are_not_figures(text):
    assert figures(text) == []


@pytest.mark.parametrize("text,expected", [
    ("Apple rose from 20% in 2025 to 22% now.", ["20%", "22%"]), ("At the end of 2026 and 25% of it.", ["25%"]),
    ("From $700,000 in 2025 to $850,000.", ["$700,000", "$850,000"]), ("As of December 31 – 22% is in Apple.", ["22%"]),
    ("In the S&P 500 and 22% in bonds.", ["22%"]),
    ("The goal for 2030 – 500,000 dollars.", ["500,000 dollars"]),
])
def test_a_date_or_a_name_is_not_the_first_of_two_figures(text, expected):
    assert [figure.text for figure in figures(text)] == expected


@pytest.mark.parametrize("written", ["twenty-five percent", "one hundred and twenty per cent", "eight hundred thousand dollars", "half a million dollars"])
def test_a_figure_in_words_has_to_be_confirmed(client, written):
    aid = upload(client, MARGARET_CSV)
    assert f"The check reads figures in digits only. Write “{written}” in digits, or confirm that you typed it." in check(
        client, aid, f"It is {written} of the total.")["stop"]
    assert check(client, aid, f"It is {written} of the total.", confirmed_figures=[written])["stop"] == ""


def test_long_texts_are_read_quickly():
    for text in ("one " * 1000, "1," * 2000, "9" * 4000, "$" * 4000, "5-" * 2000, "1 to " * 800):
        figures(text)  # Hangs if the pattern can backtrack without end.


# --- Where a figure may come from ---


@pytest.mark.parametrize("text", [
    "Your $850,000 portfolio", "850,000 dollars", "$850k", "$0.85 million", "Apple is 22%, 22.0% or 22 percent", "bonds and cash are 29% and 9%",
    "taxable accounts hold $536,500", "a gain of 33.5%",
    "Apple is up 356.1%", "BND is down 6.7%", "a loss of 7% at JOHNSON & JOHNSON.",  # Worked out by the Portfolio tab, not stored.
    "above our 20% setting",
])
def test_figures_that_the_app_shows_have_a_source(client, text):
    assert check(client, upload(client, MARGARET_CSV), text)["stop"] == ""


@pytest.mark.parametrize("text", [
    "$850,001", "$849,999.40", "$0.84 million", "$1 million", "$0.9 million", "22.1%", "24%", "$22", "$9 of the 9 holdings", "850,000%", "18–22%",
])
def test_figures_that_are_not_on_record_have_none(client, text):
    assert f"No source found for {figures(text)[0].text}." in check(client, upload(client, MARGARET_CSV), text)["stop"]


def test_a_number_of_shares_is_not_a_source_for_an_amount(client):
    aid = upload(client, make_csv([holding("AAA", "Equity", "500", "400").replace(",1,500,", ",1234,500,")]))
    assert "No source found for $1,234." in check(client, aid, "You own 1,234 shares worth $1,234.")["stop"]


def test_a_holding_in_two_accounts_is_known_as_the_screen_adds_it_up(client):
    rows = [holding("SPL", "Equity", "11000", "10000"), holding("SPL", "Equity", "6500", "10000", account="Roth IRA"),
            *(holding(f"F{i}", "Bonds", value, "1") for i, value in enumerate(["20000", "20100", "20200", "20300", "20400"]))]
    aid = upload(client, make_csv(rows))
    assert "SPL" not in {h["ticker"] for h in client.get(f"/analyses/{aid}").json()["summary"]["top_holdings"]}
    said = check(client, aid, "SPL is worth $17,500 in all, 14.8% of the portfolio, with a loss of $2,500 or 12.5%.")
    assert said["stop"] == ""


def test_two_share_classes_of_a_company_are_known_as_their_finding_adds_them_up(client):
    rows = [holding("GOOG", "Equity", "13000", "1", sector="Communication", issuer="Alphabet"),
            holding("GOOGL", "Equity", "11000", "1", sector="Technology", issuer="Alphabet"),
            holding("XOM", "Equity", "20000", "1"), holding("BND", "Bonds", "56000", "1")]
    aid = upload(client, make_csv(rows).replace("client_goal\n", "client_goal,issuer\n"))
    assert check(client, aid, "Alphabet is $24,000, or 24.0% of it.")["stop"] == ""


def test_a_gain_in_percent_needs_the_name_of_its_holding(client):
    aid = upload(client, MARGARET_CSV)
    assert "No source found for 356%." in check(client, aid, "Microsoft is up 356%.")["stop"]
    apple = report_draft(client, aid)["findings"][0]
    follow_ups = [{"finding_id": apple["finding_id"], "review_version": apple["review_version"], "client_text": "It is up 356%."}]
    assert check(client, aid, follow_ups=follow_ups)["stop"] == ""  # A follow-up stands under the name of its finding.


def test_most_wrong_percentages_are_stopped_in_a_large_file_too(client):
    rng = random.Random(7)
    aid = upload(client, make_csv([holding(f"H{i}", "Equity", value := rng.randrange(10**3, 10**5), round(value / rng.uniform(0.6, 2)),
                                           sector=f"Sector {i % 11}") for i in range(200)]))
    typed = preview(client, aid, " ".join(f"{pct}%" for pct in range(1, 101)))[1]["sources"]["check"]["typed"]
    assert len(typed) > 75


def test_figures_inside_the_files_own_names_have_a_source(client):
    csv = make_csv([holding("TRS", "Bonds", "1000", "1000", name="US Treasury 4.25% 2034", goal="Save $500,000 by 2030")])
    aid = upload(client, csv, "client 15% plan 20261231.csv")
    said = check(client, aid)  # The starting text names the file, and a finding names the holding.
    assert said["stop"] == ""
    assert check(client, aid, "The 4.25% Treasury serves the goal to save $500,000.")["stop"] == ""


@pytest.mark.parametrize("name", ["Half Dollar Coin Trust", "Fifty Percent Club", "5-10% Floater", "S&P 500 Index 100%", "Fund 25,000", "The 1% Company"])
def test_a_finding_may_repeat_a_name_with_a_figure_in_it(client, name):
    aid = upload(client, make_csv([holding("AAA", "Equity", "900", "1000", name=name), holding("BBB", "Bonds", "100", "100")]))
    said = check(client, aid, f"{name} is your largest holding.")
    assert said["stop"] == ""


def _household(client, aid: int) -> dict:
    household = client.post("/households", json=_profile(priorities="Keep $25,000 at hand.")).json()
    attached = {"household_id": household["id"], "expected_version": household["version"]}
    assert client.post(f"/analyses/{aid}/household", json=attached).status_code == 201
    return {"household_id": household["id"], "version": household["version"]}


def test_a_household_amount_is_a_source_only_where_the_report_shows_it(client):
    aid = upload(client, MARGARET_CSV)
    chosen, text = _household(client, aid), "The goal of $60,000 a year, the IRA of $300,000 and $25,000 at hand."
    assert "No source found for $60,000, $300,000 and $25,000." in check(client, aid, text)["stop"]
    said = check(client, aid, text, household={**chosen, "priorities": True, "goals": True, "accounts": True})
    assert said["stop"] == "" and "has a source in this analysis or the household details." in said["ok"]
    assert "No source found for $300,000." in check(client, aid, text, household={**chosen, "priorities": True, "goals": True})["stop"]


def test_follow_ups_are_read_too(client):
    aid = upload(client, MARGARET_CSV)
    finding = report_draft(client, aid)["findings"][0]
    follow_ups = [{"finding_id": finding["finding_id"], "review_version": finding["review_version"], "client_text": "Bring it down to 15%."}]
    _, shown = preview(client, aid, follow_ups=follow_ups)
    assert shown["sources"]["check"]["typed"] == [
        {"figure": "15%", "found_in": ["Follow-up for Apple Inc: “Bring it down to 15%.”"], "confirmed": False}]


def test_no_figure_of_the_report_escapes_the_check(client):
    """Every figure in the finished report is a total, a finding, a typed figure or a household amount."""
    aid = upload(client, MARGARET_CSV)
    chosen = _household(client, aid)
    draft, shown = preview(client, aid, "Apple is 22% of $850,000. The house is worth $885,000.", confirmed_figures=["$885,000"],
                           household={**chosen, "priorities": True, "goals": True, "accounts": True})
    report = approve(client, aid, draft, shown["preview_sha256"]).json()
    content, text = report["content"], report_files(client, report["id"])["markdown"].decode()
    accounted = [content["client_summary"], *(item["message"] for item in content["review_items"]), *content["data_notes"],
                 content["household"]["priorities"], *(f"${Decimal(row[key]):,.2f}" for part, key in (("goals", "amount"), ("accounts", "balance"))
                                                       for row in content["household"][part] if row[key])]
    portfolio = content["portfolio"]
    accounted += [f"${value:,.2f}" for value in (portfolio["total_market_value"], portfolio["total_unrealized_gain_loss"],
                                                 *(a["market_value"] for a in portfolio["asset_allocation"]))]
    accounted += [f"{a['weight_pct']}%" for a in portfolio["asset_allocation"]]
    signs = re.compile(r"\$[\d,.]*\d|\d[\d.]*%")
    assert sorted(signs.findall(text)) == sorted(signs.findall(" ".join(accounted)))


# --- Confirming a figure ---


def test_a_confirmed_figure_is_approved_and_stays_on_record(client):
    aid, text = upload(client, MARGARET_CSV), "Apple is 22% of it. The house is worth $885,000, after a rise of 4%."
    draft, shown = preview(client, aid, text)
    refused = approve(client, aid, draft, shown["preview_sha256"])
    assert refused.status_code == 422 and "No source found for $885,000 and 4%." in refused.json()["detail"]

    draft["confirmed_figures"] = ["$885,000", "4%"]
    before = shown
    shown, report = approve_report(client, aid, draft)
    assert shown["preview_sha256"] != before["preview_sha256"]
    assert report["sources"]["check"] == shown["sources"]["check"]
    assert [(t["figure"], t["confirmed"]) for t in report["sources"]["check"]["typed"]] == [("$885,000", True), ("4%", True)]
    assert "You confirmed $885,000 and 4%. Every other dollar and percent figure has a source in this analysis." in {
        line["text"] for line in report["sources"]["check"]["lines"]}
    with closing(sqlite3.connect(main.DB_PATH)) as conn:
        detail = json.loads(conn.execute("SELECT detail_json FROM audit_log WHERE event = 'client_report_approved'").fetchone()[0])
    assert detail["sources"]["check"] == report["sources"]["check"]
    # The client reads where the two figures come from, and nothing else about the check.
    for fmt, printed in as_text(report_files(client, report["id"])).items():
        assert "Your advisor added the figures $885,000 and 4%. They were not found in that file." in printed, fmt
        assert "You confirmed" not in printed and "match the uploaded file" not in printed, fmt


def test_every_figure_needs_its_own_confirmation(client):
    aid, text = upload(client, MARGARET_CSV), "The house is worth $885,000, after a rise of 4%."
    draft, shown = preview(client, aid, text, confirmed_figures=["$885,000", "$123,456"])
    assert "No source found for 4%." in " ".join(line["text"] for line in shown["sources"]["check"]["lines"])
    assert "$123,456" not in json.dumps(shown["sources"])  # Not in the report, so there is nothing to confirm.
    assert approve(client, aid, draft, shown["preview_sha256"]).status_code == 422


def test_an_approval_cannot_add_a_confirmation_the_preview_did_not_show(client):
    aid = upload(client, MARGARET_CSV)
    draft, shown = preview(client, aid, "It is worth $885,000.")
    draft["confirmed_figures"] = ["$885,000"]
    assert approve(client, aid, draft, shown["preview_sha256"]).status_code == 409


def test_a_confirmed_figure_cannot_hide_a_report_that_does_not_match(client):
    aid = upload(client, _THIRDS)
    change_saved(aid, "summary_json", _a_cent_too_much)
    client.post(f"/analyses/{aid}/brief")
    assert "does not match the uploaded file" in check(client, aid, "All fine.", confirmed_figures=["$30,000.01"])["stop"]


def test_the_sentence_of_a_figure_is_shown_with_it(client):
    text = ("First sentence, with $850,000. Then, after a very long introduction that nobody needs to read again in full detail here, the "
            "house is worth $885,000 and that is only one part of a sentence that goes on and on for quite a while.\nLast line with $885,000!")
    typed, = preview(client, upload(client, MARGARET_CSV), text)[1]["sources"]["check"]["typed"]
    assert typed["found_in"] == [
        "Summary: “…to read again in full detail here, the house is worth $885,000 and that is only one part of a sentence that goes on and…”",
        "Summary: “Last line with $885,000!”"]
