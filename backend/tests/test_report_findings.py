"""A client report shows the findings that the advisor ticks, in the app's own words for a client."""
import json
import re
from html import unescape

import pytest

from app import compliance, db, llm, main
from app.ingestion import load_portfolio
from app.llm_brief import build_input_packet
from app.rules import equity_mismatch, equity_share, run_rules
from app.review_settings import REVIEW_SETTINGS
from tests.conftest import (
    SAMPLES_DIR, api_client, approve_report, as_text, make_csv, report_draft, report_files, save_old_analysis,
)
from tests.test_reports import _profile

MARGARET, RETIREE, GROWTH = "margaret_retiree_tech_heavy.csv", "retiree_cash_drag.csv", "growth_concentrated.csv"
SAMPLES = sorted(path.name for path in SAMPLES_DIR.glob("*.csv"))
COMPANY, SECTOR, CASH = "concentration_single_holding", "concentration_sector", "cash_drag"
STOCKS, LOSS, LABEL = "risk_tolerance_mismatch", "tax_review_taxable_loss", "classification_needed"

# "ETF" leaves both the cash and the equity check open. Equity and Private Equity are 55% together.
LABELS = make_csv([
    "AAA,Alpha Fund,US Stocks,Diversified,1,41000,41000,Taxable,Conservative,Income",
    "PPP,Private Partners Fund,Private Equity,Diversified,1,14000,14000,Taxable,Conservative,Income",
    "VTI,Broad Market Fund,ETF,Diversified,1,15000,15000,Taxable,Conservative,Income",
    "BND,Bond Fund,Fixed Income,Bond,1,22000,22000,Taxable,Conservative,Income",
    "CCC,Cash Fund,Money Market,Cash,1,8000,8000,Taxable,Conservative,Income",
])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "findings.db")
    return api_client()


def start(client, *, sample: str | None = None, csv: str | None = None) -> int:
    response = (client.post(f"/analyze/sample/{sample}") if sample else
                client.post("/analyze/upload", files={"file": ("portfolio.csv", csv, "text/csv")}))
    aid = response.json()["analysis_id"]
    assert client.get(f"/analyses/{aid}/brief").status_code == 200
    return aid


def flags(client, aid: int) -> dict[str, dict]:
    return {f["rule_id"]: f for f in client.get(f"/analyses/{aid}").json()["flags"]}


def review(client, aid: int, rule_id: str, **update) -> str:
    item = next(i for i in client.get(f"/analyses/{aid}/reviews").json()["items"] if i["flag"]["rule_id"] == rule_id)
    saved = client.put(f"/analyses/{aid}/reviews/{item['finding_id']}", json={"expected_version": item["version"], **update})
    assert saved.status_code == 200, saved.text
    return item["finding_id"]


def preview(client, aid: int, draft: dict):
    return client.post(f"/analyses/{aid}/reports/preview", json=draft)


# --- The advisor chooses ---


def test_a_finding_left_out_is_missing_from_every_format(client):
    """The acceptance test for the tick boxes."""
    aid = start(client, sample=MARGARET)
    _, report = approve_report(client, aid, report_draft(client, aid, leave_out=(SECTOR,)))
    for fmt, text in as_text(report_files(client, report["id"])).items():
        assert "Technology" not in text and "40.0%" not in text, fmt
        for shown in ("One company, Apple Inc, makes up 22.0% of the portfolio.", "Stocks make up 62.0%", "$9,500.00 less"):
            assert shown in text, fmt
    assert [(f["title"], f["included"]) for f in report["sources"]["findings"]] == [
        ("Concentration review: AAPL", True), ("Risk tolerance alignment review", True),
        ("Sector concentration review: Technology", False), ("Tax-related review consideration: BND", True)]


@pytest.mark.parametrize("csv", [*((SAMPLES_DIR / name).read_text() for name in SAMPLES), LABELS], ids=[*SAMPLES, "labels"])
def test_any_finding_can_be_left_out_without_a_trace(client, csv):
    aid = start(client, csv=csv)
    found = flags(client, aid)
    assert found
    for left_out in found:
        text = unescape(preview(client, aid, report_draft(client, aid, leave_out=(left_out,))).json()["html"])
        assert {rule_id for rule_id, flag in found.items() if flag["client"]["message"] in text} == set(found) - {left_out}


def test_a_resolved_finding_starts_unticked_and_its_reason_stays_internal(client):
    aid = start(client, sample=RETIREE)
    review(client, aid, CASH, status="resolved", note="Kept on purpose for a new roof.")
    draft = report_draft(client, aid)
    assert [f["include"] for f in draft["findings"]] == [False]
    _, report = approve_report(client, aid, draft)
    for fmt, text in as_text(report_files(client, report["id"])).items():
        assert "set aside for" not in text and "roof" not in text, fmt
        assert "No findings are included in this report." in text, fmt
        assert "No review thresholds were exceeded" not in text, fmt  # One was.


def test_a_portfolio_without_findings_says_so(client, simple_csv):
    aid = start(client, csv=simple_csv)
    assert "No review thresholds were exceeded for this portfolio." in preview(client, aid, report_draft(client, aid)).json()["html"]


@pytest.mark.parametrize("status, ticked", [("open", True), ("discussed", True), ("follow_up", True), ("resolved", False)])
def test_only_resolved_findings_start_unticked(client, status, ticked):
    aid = start(client, sample=RETIREE)
    if status != "open":
        review(client, aid, CASH, status=status, note="Talked about it.")
    offered = client.get(f"/analyses/{aid}/reports/draft").json()["reviews"]
    assert [(r["include"], r["client_message"]) for r in offered] == [(ticked, flags(client, aid)[CASH]["client"]["message"])]


def test_every_finding_needs_a_choice(client):
    aid = start(client, sample=MARGARET)
    draft = report_draft(client, aid)
    first, *others = draft["findings"]
    missing = preview(client, aid, {**draft, "findings": others})
    assert missing.status_code == 409 and "“Concentration review: AAPL”" in missing.json()["detail"]
    assert preview(client, aid, {k: v for k, v in draft.items() if k != "findings"}).status_code == 422
    assert preview(client, aid, {**draft, "findings": [first, *draft["findings"]]}).status_code == 422
    assert preview(client, aid, {**draft, "findings": [*draft["findings"], {**first, "finding_id": "unknown"}]}).status_code == 404


def test_a_finding_reviewed_after_the_draft_must_be_looked_at_again(client):
    """Whether it is ticked or not: a finding resolved elsewhere must not reach the client by default."""
    aid = start(client, sample=MARGARET)
    draft = report_draft(client, aid, leave_out=(SECTOR,))
    digest = preview(client, aid, draft).json()["preview_sha256"]
    for rule_id in (COMPANY, SECTOR):
        review(client, aid, rule_id, status="resolved", note="Decided in another tab.")
        approval = client.post(f"/analyses/{aid}/reports", json={"draft": draft, "preview_sha256": digest})
        assert approval.status_code == 409 and "changed (now revision 1)" in approval.json()["detail"]
        draft = report_draft(client, aid, leave_out=(SECTOR,))
        digest = preview(client, aid, draft).json()["preview_sha256"]


def test_a_follow_up_can_be_written_for_a_finding_that_is_left_out(client):
    aid = start(client, sample=RETIREE)
    finding_id = review(client, aid, CASH, status="resolved", note="Kept on purpose.")
    draft = report_draft(client, aid, follow_ups=[
        {"finding_id": finding_id, "review_version": 1, "client_text": "We will move the roof money once the bill arrives."}])
    content = preview(client, aid, draft).json()["content"]
    assert content["review_items"] == []
    assert content["follow_ups"] == [{"title": "Cash", "status": "Resolved",
                                      "client_text": "We will move the roof money once the bill arrives."}]


# --- Two sentences for every check ---


@pytest.mark.parametrize("sample, rule_id, advisor, client_reads", [
    (RETIREE, CASH,
     "Cash is 18.0% of the portfolio, above the 10.0% review threshold. Confirm what it is for, when it will be needed "
     "and how easily it can be reached.",
     "Cash is 18.0% of the portfolio. We would like to confirm what it is set aside for and when you expect to need it."),
    (GROWTH, COMPANY,
     "NVIDIA Corp (NVDA) is 24.0% of the portfolio in directly held shares, above the 20.0% review threshold for one company.",
     "One company, NVIDIA Corp, makes up 24.0% of the portfolio. We would like to talk through how much depends on it."),
    (GROWTH, SECTOR,
     "Reported Technology holdings are 56.1% of the portfolio, above the 35.0% review threshold. A further 18.3% is in a "
     "fund this file does not break down.",
     "Technology holdings make up 56.1% of the portfolio. Any Technology holdings inside broader funds are not included."),
    (MARGARET, STOCKS,
     "Stocks are 62.0% of the portfolio, above the 60.0% review threshold used for a Conservative answer. This is a prompt "
     "to talk, not a suitability result.",
     "Stocks make up 62.0% of the portfolio. We would like to check that this still fits how you answered the risk questions."),
])
def test_the_advisor_and_the_client_read_different_sentences(client, sample, rule_id, advisor, client_reads):
    flag = flags(client, start(client, sample=sample))[rule_id]
    assert (flag["message"], flag["client"]["message"]) == (advisor, client_reads)


def test_the_clients_sentences_hold_no_threshold_jargon_or_new_number(client):
    """Every number in the client's sentence is in the advisor's too."""
    seen = set()
    for csv in [*((SAMPLES_DIR / name).read_text() for name in SAMPLES), LABELS]:
        for flag in run_rules(load_portfolio(csv)):
            seen.add(flag.rule_id)
            text = f"{flag.client['title']} {flag.client['message']}"
            assert not re.search(r"threshold|review|above|concentration|drag|mismatch|equit(y|ies)|suitab|may indicate|consider",
                                 text, re.IGNORECASE), text
            assert all(number in flag.message for number in re.findall(r"[$\d][\d,.]*\d%?", text)), text
    assert seen == {COMPANY, SECTOR, CASH, STOCKS, LOSS, LABEL}


def test_a_share_that_a_label_leaves_open_is_at_least_that_much():
    stocks = equity_share([("Equity", 7_000), ("ETF", 1_000), ("Fixed Income", 2_000)], REVIEW_SETTINGS)
    [flag] = equity_mismatch(stocks)
    assert flag.client["message"].startswith("Stocks make up at least 70.0% of the portfolio.")


def test_a_clients_sentence_is_checked_like_any_other():
    [flag] = run_rules(load_portfolio((SAMPLES_DIR / RETIREE).read_bytes()))
    compliance.assert_compliant_flags([flag])
    flag.client = {**flag.client, "message": "You should sell some of it."}
    with pytest.raises(compliance.ComplianceError, match="cash_drag.message for the client"):
        compliance.assert_compliant_flags([flag])


def test_findings_from_an_older_version_get_a_clients_sentence(client):
    """Their evidence does not say whether a holding is a company, so the sentence does not either."""
    aid = save_old_analysis(main.DB_PATH, MARGARET)
    assert client.get(f"/analyses/{aid}/brief").status_code == 200
    assert all("client" not in flag for flag in flags(client, aid).values())
    items = preview(client, aid, report_draft(client, aid)).json()["content"]["review_items"]
    assert [i["message"].split(". ")[0] for i in items] == [
        "One holding, Apple Inc, makes up 22.0% of the portfolio", "Stocks make up 62.0% of the portfolio",
        "Technology holdings make up 40.0% of the portfolio.",
        "Vanguard Total Bond Market ETF, in your Taxable account, is worth $9,500.00 less than its cost basis"]


def test_a_language_model_never_writes_what_the_client_reads(client, monkeypatch):
    class Provider:
        name = "stub"

        def complete_json(self, system, user):
            return json.dumps({
                "executive_summary": ["The model wrote this summary."],
                "key_review_items": [{"rule_id": f["rule_id"], "narrative": "The model wrote this sentence."}
                                     for f in db.get_analysis(main.DB_PATH, 1)["flags"]],
                "advisor_talking_points": ["The model wrote this point."],
                "client_discussion_questions": ["Did the model write this question?"],
                "follow_up_items": ["The model wrote this follow-up."]})

    monkeypatch.setattr(llm, "get_provider", lambda config: Provider())
    monkeypatch.setenv("ADVISORLENS_BRIEF_GENERATOR", "llm-v1")
    aid = start(client, sample=MARGARET)
    brief = client.get(f"/analyses/{aid}/brief").json()
    assert brief["generator"] == "llm-v1" and "The model wrote" in json.dumps(brief["sections"])
    shown = preview(client, aid, report_draft(client, aid)).json()
    assert "the model" not in shown["html"].lower()
    assert [i["message"] for i in shown["content"]["review_items"]] == [f["client"]["message"] for f in flags(client, aid).values()]
    assert "We would like" not in json.dumps(build_input_packet(db.get_analysis(main.DB_PATH, aid)))


# --- What surrounds the findings ---


def test_the_findings_come_before_the_figures(client):
    """They must be in view when the preview opens."""
    aid = start(client, sample=MARGARET)
    _, report = approve_report(client, aid, report_draft(client, aid))
    for text in as_text(report_files(client, report["id"])).values():
        summary, points, figures = (text.index(h) for h in ("Summary", "Points to discuss", "Analyzed portfolio"))
        assert summary < points < figures
        assert not re.search(r"\[?(HIGH|MEDIUM|INFO)\b", text)


def test_the_summary_is_true_whatever_is_ticked(client):
    summary = client.get(f"/analyses/{start(client, sample=RETIREE)}/reports/draft").json()["client_summary"]
    assert summary == ("We reviewed the 8 holdings in the portfolio file retiree_cash_drag.csv, with a total value of "
                       "$400,000.00. This report summarizes that review.")


def test_the_notes_name_both_sources(client):
    aid = start(client, sample=RETIREE)
    typed = "Your advisor entered the household details. They are not in that file and were not checked against it."
    assert typed not in preview(client, aid, report_draft(client, aid)).json()["content"]["data_notes"]
    household = client.post("/households", json=_profile()).json()
    chosen = {"household_id": household["id"], "version": household["version"]}
    assert client.post(f"/analyses/{aid}/household", json={
        "household_id": household["id"], "expected_version": household["version"]}).status_code == 201
    notes = preview(client, aid, report_draft(client, aid, household={**chosen, "goals": True})).json()["content"]["data_notes"]
    assert typed in notes
    assert any(n.startswith("The portfolio figures come only from the file retiree_cash_drag.csv (SHA-256 ") for n in notes)


def test_the_notes_explain_a_label_only_beside_its_finding(client):
    csv = LABELS.replace(",41000,41000,", ",61000,61000,")  # Stocks are above the threshold whatever the ETF holds.
    aid = start(client, csv=csv)
    note = "Stocks: the holdings that the file labels “US Stocks” and “Private Equity”."
    assert note in preview(client, aid, report_draft(client, aid)).json()["content"]["data_notes"]
    left_out = preview(client, aid, report_draft(client, aid, leave_out=(STOCKS, LABEL))).json()
    assert not any("label" in n or "check" in n or "threshold" in n for n in left_out["content"]["data_notes"])
