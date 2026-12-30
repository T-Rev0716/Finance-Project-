"""Names in a client's file ("Best Buy", "Guaranteed Income") are quoted, not written, by the app.

They must never stop an analysis, brief or client report, and they must never open a gap in
the ban on direct-advice wording in text that the advisor or a language model writes.
"""
import json

import pytest

from app import compliance, db, llm, main
from app.brief import FALLBACK_GENERATOR, generate_brief
from app.service import analyze_csv
from tests.conftest import api_client, approve_report, make_csv, report_draft

BEST_BUY = "BBY,Best Buy Co Inc,Equity,Consumer Cyclical"


def _file(first_row: str, goal: str = "Growth") -> str:
    """One row under test beside plain holdings that stay inside every limit (total 100,000)."""
    value = float(first_row.split(",")[5])
    rest = 100_000 - value
    return make_csv([
        first_row,
        *[f"{ticker},{name},{asset_class},{sector},10,{rest / 6:.2f},1,Taxable,Moderate,{goal}"
          for ticker, name, asset_class, sector in [
              ("AAA", "Alpha Foods", "Equity", "Consumer Staples"),
              ("CCC", "Cedar Energy", "Equity", "Energy"),
              ("DDD", "Delta Health", "Equity", "Healthcare"),
              ("EEE", "Echo Power", "Equity", "Utilities"),
              ("FFF", "First Bond Fund", "Fixed Income", "Bond"),
              ("GGG", "Gamma Corporate Bond Fund", "Fixed Income", "Corporate Bond")]],
    ])


# Each of these files stopped the analysis, the brief or the client report before the fix.
FILES = {
    "over the single-holding limit": (_file(f"{BEST_BUY},1,25000,20000,Taxable,Moderate,Growth"), "portfolio.csv"),
    "at a loss in a taxable account": (_file(f"{BEST_BUY},1,2000,3000,Taxable,Moderate,Growth"), "portfolio.csv"),
    "among the top holdings": (_file(f"{BEST_BUY},1,18000,15000,Taxable,Moderate,Growth"), "portfolio.csv"),
    "in a small holding that no finding mentions": (
        _file("BUY,Alpha Research,Guaranteed Bond,Guaranteed,1,9000,8000,Taxable,Moderate,Growth"), "portfolio.csv"),
    "guaranteed account": (
        _file("GIA,Guaranteed Interest Account,Fixed Income,Insurance,1,18000,18000,Traditional IRA,Moderate,Growth"),
        "portfolio.csv"),
    "goal": (_file("AAPL,Apple Inc,Equity,Technology,1,9000,8000,Taxable,Moderate,Guaranteed Income",
                   goal="Guaranteed Income"), "portfolio.csv"),
    "file name": (_file("AAPL,Apple Inc,Equity,Technology,1,9000,8000,Taxable,Moderate,Growth"),
                  "guaranteed income.csv"),
    "every text column": (
        _file("BUY,Risk-Free Sell Fund,Best Investment,Guaranteed,1,50000,60000,Taxable,Moderate,Buy a house",
              goal="Buy a house"), "buy or sell.csv"),
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "names.db")
    with api_client() as c:
        yield c


def _upload(client, csv: str, name: str = "portfolio.csv") -> int:
    response = client.post("/analyze/upload", files={"file": (name, csv, "text/csv")})
    assert response.status_code == 200, response.text
    return response.json()["analysis_id"]


def _draft(client, aid: int, summary: str | None = None, follow_up: str | None = None) -> dict:
    draft = report_draft(client, aid)
    if summary:
        draft["client_summary"] = summary
    if follow_up:
        first = draft["findings"][0]
        draft["follow_ups"] = [{"finding_id": first["finding_id"], "review_version": first["review_version"],
                                "client_text": follow_up}]
    return draft


@pytest.mark.parametrize("csv,name", FILES.values(), ids=FILES.keys())
def test_file_gives_an_analysis_a_brief_and_a_client_report(client, csv, name):
    aid = _upload(client, csv, name)
    assert client.get(f"/analyses/{aid}/brief").status_code == 200
    for export in ("markdown", "html"):
        assert client.get(f"/analyses/{aid}/brief/{export}").status_code == 200
    approve_report(client, aid, _draft(client, aid))


def test_the_name_still_appears_in_full(client):
    aid = _upload(client, FILES["over the single-holding limit"][0])
    assert "Best Buy Co Inc (BBY)" in client.get(f"/analyses/{aid}/brief/markdown").text


@pytest.mark.parametrize("text,found", [
    ("Your Best Buy shares are a quarter of the portfolio.", []),
    ("Best Buy Co., Inc. is one company.", []),
    ("BEST BUY is one company.", []),
    ("This is the best buy for you.", ["buy"]),
    ("Best buy of the year.", ["buy"]),
    ("Buy Best Buy.", ["Buy"]),
    ("Sell Best Buy and keep the rest.", ["Sell"]),
    ("Best Buy is guaranteed to recover.", ["guaranteed"]),
])
def test_typed_text_may_name_a_holding_but_not_give_advice(client, text, found):
    assert compliance.find_violations(text, compliance.Names(proper=["Best Buy Co Inc"])) == found
    aid = _upload(client, FILES["over the single-holding limit"][0])
    client.get(f"/analyses/{aid}/brief")
    for draft in (_draft(client, aid, summary=text), _draft(client, aid, follow_up=text)):
        response = client.post(f"/analyses/{aid}/reports/preview", json=draft)
        assert response.status_code == (422 if found else 200), response.text


@pytest.mark.parametrize("name,text", [
    ("Buy", "Buy more now."),                      # A name that is only the banned word.
    ("Buy Inc", "Buy more now."),                  # The same once its legal ending is dropped.
    ("Guaranteed", "Guaranteed returns."),
    ("Guaranteed Interest Account", "Guaranteed interest every year."),
    ("best buy co inc", "This is the best buy."),  # A file in lower case unlocks nothing.
])
def test_a_name_never_unlocks_advice(name, text):
    assert compliance.find_violations(text, compliance.Names(proper=[name]))


def test_client_goal_does_not_unlock_a_promise_in_typed_text(client):
    aid = _upload(client, FILES["goal"][0])
    client.get(f"/analyses/{aid}/brief")
    draft = _draft(client, aid, summary="This gives you Guaranteed Income for life.")
    assert client.post(f"/analyses/{aid}/reports/preview", json=draft).status_code == 422


def test_a_file_name_without_an_ending_is_ordinary_words(client):
    for name, status in (("guaranteed.csv", 200), ("guaranteed", 422)):
        aid = _upload(client, FILES["among the top holdings"][0], name)
        client.get(f"/analyses/{aid}/brief")
        draft = _draft(client, aid, summary=f"The figures come from {name}")
        assert client.post(f"/analyses/{aid}/reports/preview", json=draft).status_code == status


def test_rejected_text_says_how_to_write_a_holding(client):
    aid = _upload(client, FILES["over the single-holding limit"][0])
    client.get(f"/analyses/{aid}/brief")
    draft = _draft(client, aid, summary="Your best buy shares are a quarter of the portfolio.")
    detail = client.post(f"/analyses/{aid}/reports/preview", json=draft).json()["detail"]
    assert "Best Buy" in detail


def test_the_apps_own_sentences_are_still_checked():
    names = compliance.Names(exact=["Best Buy Co Inc", "BBY"])
    compliance.assert_compliant_text("Best Buy Co Inc (BBY) is 25% of the portfolio.", names=names)
    with pytest.raises(compliance.ComplianceError):
        compliance.assert_compliant_text("Consider whether to sell Best Buy Co Inc (BBY).", names=names)
    # A name counts as a whole word only.
    assert compliance.find_violations("Loan Guaranteed", compliance.Names(exact=["Loan Guarantee"])) == ["Guaranteed"]


def test_a_name_beside_the_apps_words_never_completes_a_banned_phrase(tmp_path):
    """A sector called "Risk" or a goal of "Free" must not form "risk free" with the text around it."""
    parts = ["Risk", "Free", "Best", "Investment", "Will", "Outperform", "Buy", "guaranteed", "tax-loss"]
    for a in parts:
        for b in parts:
            csv = make_csv([f"{a},{b},Equity,{a},1,60,90,Taxable,Conservative,{b}",
                            f"CCC,{a},Cash,{b},1,40,50,Taxable,Conservative,{b}"])
            stored = analyze_csv(csv.encode(), f"{a} {b}.csv", tmp_path / "names.db")
            generate_brief(db.get_analysis(tmp_path / "names.db", stored["analysis_id"]))


# --- Text drafted by a language model ---


class _Provider:
    def __init__(self, point: str):
        self.point = point

    def complete_json(self, system: str, user: str) -> str:
        packet = json.loads(user)
        return json.dumps({
            "executive_summary": [f"The stated goal is {packet['client_goal']} in {packet['source_name']}."],
            "key_review_items": [{"rule_id": f["rule_id"], "narrative": f["message"]} for f in packet["flags"]],
            "advisor_talking_points": [self.point],
            "client_discussion_questions": ["Has anything changed since the last review?"],
            "follow_up_items": ["Document the discussion."],
        })


def _generated_by(client, monkeypatch, csv, point, name="portfolio.csv") -> str:
    aid = _upload(client, csv, name)
    monkeypatch.setattr(llm, "get_provider", lambda config: _Provider(point))
    response = client.post(f"/analyses/{aid}/brief?generator=llm-v1")
    assert response.status_code == 200, response.text
    return response.json()["generator"]


def test_a_model_may_name_holdings_the_goal_and_the_file(client, monkeypatch):
    point = "Consider reviewing Best Buy with the client."
    assert _generated_by(client, monkeypatch, FILES["over the single-holding limit"][0], point) == "llm-v1"
    for case in ("goal", "file name"):
        assert _generated_by(client, monkeypatch, FILES[case][0], "Consider the goals.", FILES[case][1]) == "llm-v1"


@pytest.mark.parametrize("point", ["Consider whether to buy more Best Buy.", "Best Buy is the best buy here."])
def test_a_model_still_may_not_give_advice(client, monkeypatch, point):
    csv = FILES["over the single-holding limit"][0]
    assert _generated_by(client, monkeypatch, csv, point) == FALLBACK_GENERATOR
