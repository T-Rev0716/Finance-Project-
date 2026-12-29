"""Two answers about risk: the app says so, and the advisor decides which one applies."""
import json
import sqlite3
from contextlib import closing

import pytest

from app import compliance, db, main, risk
from app.brief import brief_to_html, brief_to_markdown, generate_brief
from app.llm_brief import build_input_packet
from tests.conftest import HEADER, SAMPLES_DIR, api_client, make_csv, save_old_analysis

SAMPLE = SAMPLES_DIR / "conservative_mismatch.csv"  # Nine rows, all Conservative, 70% stocks.
CONFLICT, MISMATCH, LABEL = "risk_answer_conflict", "risk_tolerance_mismatch", "classification_needed"
TO_CONFIRM = "To be confirmed"
NOTE = "The client confirmed this by phone."


def two_answers(position: int = 0, answers: tuple[str, str] = ("Conservative", "Moderate"), rows: int = 9) -> str:
    """The sample with its Exxon row saying something else, and that row moved to a given position."""
    header, *lines = SAMPLE.read_text().strip().splitlines()
    lines = [line.replace("Conservative", answers[1 if line.startswith("XOM") else 0]) for line in lines]
    odd = next(line for line in lines if line.startswith("XOM"))
    lines.remove(odd)
    lines.insert(position, odd)
    return "\n".join([header, *lines[:rows]]) + "\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "risk.db")
    with api_client() as c:
        yield c


def upload(client, csv: str, name: str = "client.csv") -> int:
    response = client.post("/analyze/upload", files={"file": (name, csv.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    return response.json()["analysis_id"]


def attach(client, aid: int, answer: str = "conservative", notes: str = "PRIVATE-NOTE cannot absorb a loss.") -> dict:
    household = client.post("/households", json={
        "name": "The Millers", "as_of": "2026-12-01", "risk_tolerance": answer, "risk_capacity_notes": notes}).json()
    response = client.post(f"/analyses/{aid}/household", json={
        "household_id": household["id"], "expected_version": household["version"]})
    assert response.status_code == 201, response.text
    return household


def analysis(client, aid: int) -> dict:
    return client.get(f"/analyses/{aid}").json()


def equity_check(client, aid: int) -> dict:
    return next(c for c in analysis(client, aid)["summary"]["rule_checks"] if c["rule_id"] == MISMATCH)


def items(client, aid: int) -> dict:
    """The findings on Review by rule."""
    return {i["flag"]["rule_id"]: i for i in client.get(f"/analyses/{aid}/reviews").json()["items"]}


def review(client, aid: int, rule_id: str = CONFLICT, **fields):
    item = items(client, aid)[rule_id]
    return client.put(f"/analyses/{aid}/reviews/{item['finding_id']}", json={
        "status": "open", "note": NOTE, "expected_version": item["version"], **fields})


def confirm(client, aid: int, answer: str) -> dict:
    response = review(client, aid, status="resolved", risk_answer=answer)
    assert response.status_code == 200, response.text
    return response.json()


def rule_ids(client, aid: int) -> list[str]:
    return [f["rule_id"] for f in analysis(client, aid)["flags"]]


def brief_text(client, aid: int) -> str:
    return client.get(f"/analyses/{aid}/brief/markdown").text


def report_preview(client, aid: int):
    draft = client.get(f"/analyses/{aid}/reports/draft").json()
    if draft["brief_id"] is None:
        client.get(f"/analyses/{aid}/brief")
        draft = client.get(f"/analyses/{aid}/reports/draft").json()
    return client.post(f"/analyses/{aid}/reports/preview", json={
        "brief_id": draft["brief_id"], "client_summary": "A summary."})


# --- One file, two answers ---


def test_the_order_of_the_rows_never_changes_a_result(client):
    def result(csv):
        record = analysis(client, upload(client, csv))
        record["summary"].pop("holdings")  # Listed in the file's own order.
        return {k: record[k] for k in ("risk_tolerance", "client_goal", "summary", "flags", "warnings", "risk")}

    first = result(two_answers(0))
    for position in range(1, 9):
        assert result(two_answers(position)) == first


def test_two_answers_leave_the_equity_check_open(client):
    aid = upload(client, two_answers())
    record = analysis(client, aid)
    assert record["risk_tolerance"] == TO_CONFIRM
    assert record["risk"] == {
        "possible": ["Conservative", "Moderate"],
        "file": [{"answer": "Conservative", "rows": 8}, {"answer": "Moderate", "rows": 1}],
        "file_complete": True, "household": None, "confirmed_at": None}
    assert record["warnings"] == []
    assert equity_check(client, aid) == {
        "rule_id": MISMATCH, "name": "Equity for a Conservative profile", "status": "undetermined", "subject": "Equity",
        "measured_pct": 70.0, "threshold_pct": 60.0, "waiting_on": "risk_answer",
        "note": "This threshold is only for a Conservative answer, which is still to be confirmed."}

    assert rule_ids(client, aid) == [CONFLICT, "tax_review_taxable_loss"]
    flag = record["flags"][0]
    assert flag["severity"] == "high"
    assert flag["title"] == "Risk answer to confirm: Conservative or Moderate"
    assert flag["message"] == (
        "This file gives two risk answers: Conservative (8 rows) and Moderate (1 row). The equity check has not been "
        "decided: stocks are 70.0% of the portfolio, above the 60.0% review threshold used for a Conservative answer. "
        "Confirm which answer applies.")
    assert flag["evidence"]["file_answers"] == ["Conservative (8 rows)", "Moderate (1 row)"]
    assert flag["evidence"]["equity_weight_pct"] == 70.0


@pytest.mark.parametrize("csv, status, severity, says", [
    # Neither answer is Conservative, so the check does not apply whichever is right.
    (two_answers(answers=("Moderate", "Aggressive")), "not_applicable", "medium",
     "No check depends on which one applies, but the brief and a client report cannot state a risk tolerance until it is confirmed."),
    # Conservative is possible, but the stocks are within its limit.
    (make_csv(["AAA,Alpha,Equity,Energy,1,15000,15000,Taxable,Conservative,Growth",
               "BBB,Beta,Equity,Materials,1,15000,15000,Taxable,Moderate,Growth",
               "CCC,Bond ETF,Fixed Income,Bond,1,70000,70000,Taxable,Moderate,Growth"]), "within", "medium",
     "Stocks are 30.0% of the portfolio, within the 60.0% review threshold used for a Conservative answer, "
     "but the brief and a client report cannot state a risk tolerance until it is confirmed."),
    # A label leaves the amount open as well.
    (make_csv(["AAA,Alpha,Equity,Energy,1,50000,50000,Taxable,Conservative,Growth",
               "BBB,Beta,Mystery Units,Materials,1,20000,20000,Taxable,Moderate,Growth",
               "CCC,Bond ETF,Fixed Income,Bond,1,30000,30000,Taxable,Moderate,Growth"]), "undetermined", "high",
     "The equity check has not been decided: stocks are 50.0% to 70.0% of the portfolio, "
     "against the 60.0% review threshold used for a Conservative answer."),
])
def test_what_the_conflict_changes_is_said_exactly(client, csv, status, severity, says):
    aid = upload(client, csv)
    assert equity_check(client, aid)["status"] == status
    flag = next(f for f in analysis(client, aid)["flags"] if f["rule_id"] == CONFLICT)
    assert flag["severity"] == severity
    assert says in flag["message"]
    assert flag["message"].endswith("Confirm which answer applies.")


def test_three_answers_are_all_named(client):
    csv = make_csv([f"T{i},Fund {i},Fixed Income,Bond,1,1000,1000,Taxable,{answer},Growth"
                    for i, answer in enumerate(["Aggressive", "Moderate", "Moderate", "Conservative"])])
    flag = analysis(client, upload(client, csv))["flags"][0]
    assert flag["title"] == "Risk answer to confirm: Conservative, Moderate or Aggressive"
    assert ("This file gives three risk answers: Conservative (1 row), Moderate (2 rows) and Aggressive (1 row)."
            in flag["message"])


def test_one_answer_raises_nothing(client):
    aid = upload(client, SAMPLE.read_text())
    assert rule_ids(client, aid) == [MISMATCH, "tax_review_taxable_loss"]
    record = analysis(client, aid)
    assert record["risk_tolerance"] == "Conservative" and record["risk"]["possible"] == ["Conservative"]
    assert equity_check(client, aid)["status"] == "exceeded"


# --- The file and the household ---


def test_a_household_that_disagrees_with_the_file_is_a_conflict(client):
    """A client who cannot absorb a loss, attached to an all-stock file marked Aggressive."""
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,60000,60000,Roth IRA,Aggressive,Growth",
                    "VTI,Total Market ETF,Equity,Diversified,1,40000,40000,Roth IRA,Aggressive,Growth"])
    aid = upload(client, csv)
    assert CONFLICT not in rule_ids(client, aid)
    attach(client, aid)
    record = analysis(client, aid)
    assert record["risk_tolerance"] == TO_CONFIRM
    assert record["risk"]["household"] == {
        "answer": "Conservative", "name": "The Millers", "version": 1, "as_of": "2026-12-01",
        "capacity_notes": "PRIVATE-NOTE cannot absorb a loss."}
    flag = next(f for f in record["flags"] if f["rule_id"] == CONFLICT)
    assert flag["message"] == (
        "The file says Aggressive, but the household profile (version 1, as of December 1, 2026) says Conservative. "
        "The equity check has not been decided: stocks are 100.0% of the portfolio, above the 60.0% review threshold "
        "used for a Conservative answer. Confirm which answer applies.")
    assert equity_check(client, aid)["status"] == "undetermined"
    assert "PRIVATE-NOTE" not in json.dumps(record["flags"])


def test_both_sources_are_named_when_the_file_also_disagrees_with_itself(client):
    aid = upload(client, two_answers())
    attach(client, aid, "aggressive")
    record = analysis(client, aid)
    assert record["risk"]["possible"] == ["Conservative", "Moderate", "Aggressive"]
    assert ("This file gives two risk answers: Conservative (8 rows) and Moderate (1 row). The household profile "
            "(version 1, as of December 1, 2026) says Aggressive.") in record["flags"][0]["message"]


@pytest.mark.parametrize("answer", ["conservative", "unknown"])
def test_a_household_that_agrees_or_does_not_know_changes_nothing(client, answer):
    aid = upload(client, SAMPLE.read_text())
    before, brief = analysis(client, aid), client.get(f"/analyses/{aid}/brief").json()
    attach(client, aid, answer)
    after = analysis(client, aid)
    for key in ("flags", "summary", "risk_tolerance", "warnings"):
        assert after[key] == before[key]
    assert after["risk"]["household"]["answer"] == (None if answer == "unknown" else "Conservative")
    assert client.get(f"/analyses/{aid}/brief").json() == brief


def test_the_stored_analysis_is_never_rewritten(client):
    aid = upload(client, SAMPLE.read_text())

    def stored():
        with closing(sqlite3.connect(main.DB_PATH)) as conn:
            return conn.execute("SELECT * FROM analyses WHERE id = ?", (aid,)).fetchone()

    before = stored()
    attach(client, aid, "aggressive")
    confirm(client, aid, "Aggressive")
    assert stored() == before


# --- The advisor decides ---


def test_confirming_conservative_decides_the_check_and_raises_the_finding(client):
    aid = upload(client, two_answers())
    saved = confirm(client, aid, "Conservative")
    assert (saved["status"], saved["risk_answer"], saved["version"]) == ("resolved", "Conservative", 1)
    record = analysis(client, aid)
    assert record["risk_tolerance"] == "Conservative"
    assert record["risk"]["possible"] == ["Conservative"] and record["risk"]["confirmed_at"]
    assert rule_ids(client, aid) == [MISMATCH, "tax_review_taxable_loss"]

    # The same findings and checks as in a file that says Conservative on every row.
    plain = analysis(client, upload(client, SAMPLE.read_text()))
    assert record["flags"] == plain["flags"]
    assert record["summary"]["rule_checks"] == plain["summary"]["rule_checks"]


def test_confirming_another_answer_settles_the_check_without_a_finding(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Moderate")
    assert analysis(client, aid)["risk_tolerance"] == "Moderate"
    assert rule_ids(client, aid) == ["tax_review_taxable_loss"]
    assert equity_check(client, aid)["status"] == "not_applicable"
    # The conflict stays on Review as a resolved finding, with the decision.
    item = items(client, aid)[CONFLICT]
    assert (item["flag"]["title"], item["flag"]["severity"]) == ("Risk answer confirmed: Moderate", "high")
    assert item["flag"]["message"].endswith("The advisor confirmed Moderate, and every page now uses it.")
    assert (item["status"], item["risk_answer"], item["note"]) == ("resolved", "Moderate", NOTE)
    assert item["history"][0]["risk_answer"] == "Moderate"


def test_an_answer_that_neither_source_gives_can_be_confirmed(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Aggressive")
    assert analysis(client, aid)["risk_tolerance"] == "Aggressive"


def test_reopening_the_conflict_opens_the_check_again(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Conservative")
    assert review(client, aid, status="follow_up", due_date="2027-01-05", note="Ask at the January meeting.").status_code == 200
    assert analysis(client, aid)["risk_tolerance"] == TO_CONFIRM
    assert equity_check(client, aid)["status"] == "undetermined"
    assert CONFLICT in rule_ids(client, aid) and MISMATCH not in rule_ids(client, aid)
    assert [e["risk_answer"] for e in items(client, aid)[CONFLICT]["history"]] == [None, "Conservative"]
    work = client.get("/worklist").json()["items"]
    assert [(w["title"], w["due_date"]) for w in work] == [("Risk answer to confirm: Conservative or Moderate", "2027-01-05")]


@pytest.mark.parametrize("fields", [
    {"status": "resolved"},                                             # Resolved means an answer was chosen.
    {"status": "resolved", "risk_answer": "Conservative", "note": ""},  # As for every finding, with a reason.
    {"status": "discussed", "risk_answer": "Conservative"},
    {"status": "resolved", "risk_answer": "Balanced"},
])
def test_a_conflict_is_resolved_with_an_answer_and_a_reason(client, fields):
    aid = upload(client, two_answers())
    assert review(client, aid, **fields).status_code == 422
    assert items(client, aid)[CONFLICT]["version"] == 0


def test_only_the_conflict_takes_a_risk_answer(client):
    aid = upload(client, two_answers())
    response = review(client, aid, "tax_review_taxable_loss", status="resolved", risk_answer="Moderate")
    assert response.status_code == 422 and "risk answer" in response.json()["detail"]


def test_a_stale_or_repeated_confirmation_is_handled_like_any_review(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Conservative")
    assert confirm(client, aid, "Conservative")["version"] == 1  # Unchanged: no new revision.
    assert review(client, aid, status="resolved", risk_answer="Moderate", expected_version=0).status_code == 409
    assert confirm(client, aid, "Moderate")["version"] == 2


def test_confirmed_answers_cannot_be_edited_or_deleted(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Conservative")
    with closing(sqlite3.connect(main.DB_PATH)) as conn:
        for statement in ("UPDATE review_risk_answers SET risk_answer = 'Moderate'", "DELETE FROM review_risk_answers"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement)


# --- A household attached after the decision ---


def test_a_later_household_that_disagrees_reopens_the_decision(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Moderate")
    attach(client, aid, "conservative")
    item = items(client, aid)[CONFLICT]
    assert (item["status"], item["version"], item["risk_answer"]) == ("open", 2, None)
    assert item["note"] == "Reopened when the household profile was attached. It says Conservative."
    assert [e["status"] for e in item["history"]] == ["open", "resolved"]
    assert analysis(client, aid)["risk_tolerance"] == TO_CONFIRM
    assert "risk_answer_reopened" in [e["event"] for e in analysis(client, aid)["audit_log"]]
    confirm(client, aid, "Moderate")  # The advisor has now seen both answers, so the decision stands.
    assert analysis(client, aid)["risk_tolerance"] == "Moderate"


@pytest.mark.parametrize("answer", ["moderate", "unknown"])
def test_a_later_household_that_does_not_disagree_leaves_the_decision(client, answer):
    aid = upload(client, two_answers())
    confirm(client, aid, "Moderate")
    attach(client, aid, answer)
    item = items(client, aid)[CONFLICT]
    assert (item["status"], item["version"]) == ("resolved", 1)


# --- Work already done on the equity finding ---


def test_notes_on_the_equity_finding_survive_a_conflict(client):
    aid = upload(client, SAMPLE.read_text())
    assert review(client, aid, MISMATCH, status="follow_up", due_date="2027-01-05", note="Ask about income.").status_code == 200
    before = items(client, aid)[MISMATCH]
    assert before["set_aside"] is None
    attach(client, aid, "moderate")

    assert MISMATCH not in rule_ids(client, aid)  # Not a finding of the brief or a report while it is open.
    kept = items(client, aid)[MISMATCH]
    assert kept["set_aside"] == "Set aside until the risk answer is confirmed. It applies only to a Conservative answer."
    assert kept == {**before, "in_force": False, "set_aside": kept["set_aside"]}  # Notes, date and history stay.
    assert "Risk tolerance alignment review" in [w["title"] for w in client.get("/worklist").json()["items"]]

    confirm(client, aid, "Moderate")
    assert items(client, aid)[MISMATCH]["set_aside"] == "Moderate was confirmed, so this finding does not apply."
    assert review(client, aid, MISMATCH, status="resolved", note="No longer needed.").status_code == 200
    confirm(client, aid, "Conservative")
    assert items(client, aid)[MISMATCH]["set_aside"] is None
    assert MISMATCH in rule_ids(client, aid)


def test_an_equity_finding_nobody_worked_on_is_simply_not_listed(client):
    aid = upload(client, SAMPLE.read_text())
    attach(client, aid, "moderate")
    assert set(items(client, aid)) == {CONFLICT, "tax_review_taxable_loss"}


def test_a_note_on_the_raised_finding_is_kept_when_the_answer_changes_back(client):
    aid = upload(client, two_answers())
    confirm(client, aid, "Conservative")
    assert review(client, aid, MISMATCH, status="discussed", note="Talked it through.").status_code == 200
    confirm(client, aid, "Moderate")
    confirm(client, aid, "Conservative")
    assert items(client, aid)[MISMATCH]["note"] == "Talked it through."


def test_a_label_can_still_leave_the_check_open_after_conservative_is_confirmed(client):
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,50000,50000,Roth IRA,Moderate,Growth",
                    "BBB,Beta Trust,Mystery Units,Bond,1,20000,20000,Roth IRA,Moderate,Growth",
                    "CCC,Savings,Cash,Cash,1,30000,30000,Roth IRA,Moderate,Growth"])
    aid = upload(client, csv)
    assert LABEL not in rule_ids(client, aid)  # Cash is above its limit whatever the label means.
    attach(client, aid, "conservative")
    confirm(client, aid, "Conservative")
    check = equity_check(client, aid)
    assert (check["status"], check["measured_pct"], check["highest_pct"]) == ("undetermined", 50.0, 70.0)
    assert "waiting_on" not in check
    label = next(f for f in analysis(client, aid)["flags"] if f["rule_id"] == LABEL)
    assert "whether a threshold is exceeded: equity is 50.0% to 70.0% against 60.0%." in label["message"]
    confirm(client, aid, "Moderate")
    assert LABEL not in rule_ids(client, aid)


def test_a_label_finding_names_only_the_checks_that_still_apply(client):
    """The label leaves both the cash and the equity check open, and one of them stops applying."""
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,50000,50000,Roth IRA,Conservative,Growth",
                    "BBB,Beta Trust,Mystery Units,Bond,1,20000,20000,Roth IRA,Moderate,Growth",
                    "CCC,Bond ETF,Fixed Income,Bond,1,30000,30000,Roth IRA,Moderate,Growth"])
    aid = upload(client, csv)
    before = items(client, aid)[LABEL]
    assert before["flag"]["evidence"]["undecided_checks"] == ["Cash allocation", "Equity for a Conservative profile"]
    assert review(client, aid, LABEL, status="discussed", note="Asked the custodian.").status_code == 200
    confirm(client, aid, "Moderate")
    after = items(client, aid)[LABEL]
    assert after["flag"]["evidence"]["undecided_checks"] == ["Cash allocation"]
    assert "equity" not in after["flag"]["message"]
    assert (after["finding_id"], after["note"], after["in_force"]) == (before["finding_id"], "Asked the custodian.", True)


def test_a_label_finding_that_no_check_needs_is_set_aside(client):
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,50000,50000,Roth IRA,Conservative,Growth",
                    "BBB,Beta Trust,Mystery Units,Bond,1,20000,20000,Roth IRA,Moderate,Growth",
                    "CCC,Savings,Cash,Cash,1,30000,30000,Roth IRA,Moderate,Growth"])
    aid = upload(client, csv)
    assert items(client, aid)[LABEL]["flag"]["evidence"]["undecided_checks"] == ["Equity for a Conservative profile"]
    assert review(client, aid, LABEL, status="discussed", note="Asked the custodian.").status_code == 200
    confirm(client, aid, "Moderate")
    assert LABEL not in rule_ids(client, aid)
    assert items(client, aid)[LABEL]["set_aside"] == "Moderate was confirmed, so this finding does not apply."


# --- Every page tells the same story ---


def test_the_brief_carries_an_open_conflict_and_states_no_answer(client):
    aid = upload(client, two_answers())
    brief = client.get(f"/analyses/{aid}/brief").json()["sections"]
    assert brief["portfolio_snapshot"]["risk_tolerance"] == TO_CONFIRM
    assert "The client's risk tolerance is still to be confirmed" in brief["executive_summary"][1]
    assert brief["key_review_items"][0]["title"] == "Risk answer to confirm: Conservative or Moderate"
    assert brief["evidence_table"][0]["rule_id"] == CONFLICT
    assert any("Confirm the client's risk answer" in point for point in brief["advisor_talking_points"])
    assert any("The file itself gives Conservative (8 rows) and Moderate (1 row)." in n for n in brief["data_assumptions"])
    for text in (brief_text(client, aid), client.get(f"/analyses/{aid}/brief/html").text):
        assert "To be confirmed" in text
        assert "stated risk tolerance is" not in text


def test_a_stored_brief_is_replaced_when_the_risk_answer_changes(client):
    aid = upload(client, SAMPLE.read_text())
    assert "stated risk tolerance is Conservative" in brief_text(client, aid)
    attach(client, aid, "moderate")
    text = brief_text(client, aid)
    assert "says Moderate" in text and "still to be confirmed" in text
    confirm(client, aid, "Moderate")
    text = brief_text(client, aid)
    assert "The client's risk tolerance is Moderate, confirmed by the advisor on" in text
    assert "Risk answer to confirm" not in text and "still to be confirmed" not in text
    assert "PRIVATE-NOTE" not in text and NOTE not in text
    count = [e["event"] for e in analysis(client, aid)["audit_log"]].count("brief_generated")
    client.get(f"/analyses/{aid}/brief")
    assert [e["event"] for e in analysis(client, aid)["audit_log"]].count("brief_generated") == count == 3


def test_a_client_report_cannot_state_an_answer_that_is_open(client):
    aid = upload(client, two_answers())
    preview = report_preview(client, aid).json()
    assert preview["content"]["portfolio"]["risk_tolerance"] == TO_CONFIRM
    assert "Stated risk tolerance: To be confirmed" in preview["html"]
    item = preview["content"]["review_items"][0]
    assert item["message"] == ("We have more than one answer on record about how you feel about risk. "
                               "We would like to confirm which one applies.")


def test_a_client_report_does_not_reveal_the_households_answer(client):
    aid = upload(client, SAMPLE.read_text())
    attach(client, aid, "aggressive")
    html = report_preview(client, aid).json()["html"]
    assert "To be confirmed" in html
    for private in ("Aggressive", "household profile", "The Millers", "PRIVATE-NOTE"):
        assert private not in html


def test_a_report_drafted_before_the_answer_changed_is_refused(client):
    aid = upload(client, two_answers())
    client.get(f"/analyses/{aid}/brief")
    brief_id = client.get(f"/analyses/{aid}/reports/draft").json()["brief_id"]
    confirm(client, aid, "Conservative")
    stale = client.post(f"/analyses/{aid}/reports/preview", json={"brief_id": brief_id, "client_summary": "A summary."})
    assert stale.status_code == 409 and "risk answer" in stale.json()["detail"]
    assert client.get(f"/analyses/{aid}/reports/draft").json()["brief_id"] is None  # The screen then writes a new brief.
    assert report_preview(client, aid).json()["content"]["portfolio"]["risk_tolerance"] == "Conservative"


def test_only_findings_in_force_are_offered_for_a_report(client):
    aid = upload(client, SAMPLE.read_text())
    review(client, aid, MISMATCH, status="discussed")
    attach(client, aid, "moderate")
    offered = client.get(f"/analyses/{aid}/reports/draft").json()["reviews"]
    assert "Risk tolerance alignment review" not in [r["title"] for r in offered]


@pytest.mark.parametrize("answer, label", [
    (None, "Equity, if Conservative applies"), ("Conservative", "Equity (Conservative profile)"), ("Moderate", None)])
def test_compare_follows_the_risk_answer(client, answer, label):
    aid = upload(client, two_answers())
    if answer:
        confirm(client, aid, answer)
    result = client.post(f"/analyses/{aid}/comparisons/preview", json={"targets": [
        {"asset_class": "Equity", "target_pct": "55"}, {"asset_class": "Fixed Income", "target_pct": "37"},
        {"asset_class": "Cash", "target_pct": "8"}]}).json()
    equity = [t for t in result["thresholds"] if t["rule_id"] == MISMATCH]
    assert [t["label"] for t in equity] == ([label] if label else [])
    if equity:
        assert (equity[0]["current_exceeds"], equity[0]["target_exceeds"]) == (True, False)


def test_history_counts_what_review_lists(client):
    def row(aid):
        return next(a for a in client.get("/analyses").json()["analyses"] if a["id"] == aid)

    def agree(aid):
        listed, shown = client.get(f"/analyses/{aid}/reviews").json()["items"], row(aid)
        assert shown["risk_tolerance"] == analysis(client, aid)["risk_tolerance"]
        assert shown["flag_count"] == len(listed)
        assert shown["resolved_count"] == sum(i["status"] == "resolved" for i in listed)
        return shown["resolved_count"], shown["flag_count"]

    aid = upload(client, two_answers())
    assert agree(aid) == (0, 2)
    confirm(client, aid, "Conservative")
    assert agree(aid) == (1, 3)
    review(client, aid, MISMATCH, status="resolved")
    assert agree(aid) == (2, 3)
    confirm(client, aid, "Moderate")
    assert agree(aid) == (2, 3)

    other = upload(client, SAMPLE.read_text())
    assert agree(other) == (0, 2)
    attach(client, other, "aggressive")
    assert agree(other) == (0, 2)


# --- The language model ---


def test_the_model_never_sees_the_household_or_words_the_conflict(client, monkeypatch):
    aid = upload(client, SAMPLE.read_text())
    attach(client, aid, "aggressive")
    record = db.get_analysis(main.DB_PATH, aid)
    packet = build_input_packet(record)
    assert packet["risk_tolerance"] == TO_CONFIRM
    for private in ("Aggressive", "household", "PRIVATE-NOTE", "The Millers"):
        assert private not in json.dumps(packet)
    assert CONFLICT not in [f["rule_id"] for f in packet["flags"]]

    monkeypatch.setenv("ADVISORLENS_LLM_PROVIDER", "mock")
    brief = generate_brief(record, generator="llm-v1")
    assert brief["generator"] == "llm-v1", brief["generator_metadata"]
    own = generate_brief(record)["sections"]
    sections = brief["sections"]
    assert sections["key_review_items"][0] == own["key_review_items"][0]  # The app's own sentence.
    assert [i["rule_id"] for i in sections["key_review_items"]] == [f["rule_id"] for f in record["flags"]]
    for section in ("advisor_talking_points", "client_discussion_questions", "follow_up_items"):
        assert own[section][0] in sections[section]


# --- Analyses saved by earlier versions ---


def test_an_old_analysis_with_two_answers_counts_as_open(client):
    aid = save_old_analysis(main.DB_PATH, "two_answers.csv", with_brief=True)
    record = analysis(client, aid)
    assert record["risk_tolerance"] == TO_CONFIRM
    assert not record["risk"]["file_complete"]
    assert not any("risk_tolerance" in w for w in record["warnings"])
    flag = record["flags"][0]
    assert flag["title"] == "Risk answer to confirm"
    assert flag["message"].startswith(
        "This file gives more than one risk answer. The version that analyzed it kept only the first row's: Moderate.")
    assert "To be confirmed" in brief_text(client, aid)  # Its stored brief stated Moderate.
    confirm(client, aid, "Moderate")
    assert analysis(client, aid)["risk_tolerance"] == "Moderate"


def test_a_record_older_than_the_rule_outcomes_still_works(client):
    aid = save_old_analysis(main.DB_PATH, "two_answers.csv")
    with closing(sqlite3.connect(main.DB_PATH)) as conn, conn:
        conn.execute("UPDATE analyses SET summary_json = json_remove(summary_json, '$.rule_checks') WHERE id = ?", (aid,))
    assert "rule_checks" not in analysis(client, aid)["summary"]
    assert rule_ids(client, aid)[0] == CONFLICT
    confirm(client, aid, "Conservative")
    assert analysis(client, aid)["risk_tolerance"] == "Conservative"
    assert "Conservative, confirmed by the advisor" in brief_text(client, aid)


def test_an_old_analysis_with_one_answer_is_unchanged(client):
    aid = save_old_analysis(main.DB_PATH, "margaret_retiree_tech_heavy.csv", with_brief=True)
    record = analysis(client, aid)
    assert record["risk_tolerance"] == "Conservative" and MISMATCH in rule_ids(client, aid)
    assert client.get(f"/analyses/{aid}/brief").json()["engine_version"] == "0.2.0"  # The stored one.
    attach(client, aid, "moderate")
    assert MISMATCH not in rule_ids(client, aid) and CONFLICT in rule_ids(client, aid)
    confirm(client, aid, "Conservative")
    assert MISMATCH in rule_ids(client, aid)


# --- Other fields that used to follow the first row ---


def _rows(order, *fields) -> str:
    return "\n".join([HEADER, *(fields[i] for i in order)]) + "\n"


def test_every_goal_is_kept_in_a_fixed_order(client):
    rows = ["AAA,Alpha,Equity,Energy,1,1000,1000,Roth IRA,Moderate,Income",
            "BBB,Beta,Equity,Energy,1,1000,1000,Roth IRA,Moderate,Growth",
            "CCC,Gamma,Equity,Energy,1,1000,1000,Roth IRA,Moderate,growth",
            "DDD,Delta,Equity,Energy,1,1000,1000,Roth IRA,Moderate,Growth"]
    records = [analysis(client, upload(client, _rows(order, *rows))) for order in ([0, 1, 2, 3], [3, 2, 1, 0], [2, 0, 3, 1])]
    assert {r["client_goal"] for r in records} == {"Growth and Income"}
    assert records[0]["summary"]["client_goals"] == [{"goal": "Growth", "rows": 3}, {"goal": "Income", "rows": 1}]
    assert records[0]["warnings"] == records[1]["warnings"] == [
        "The file gives 2 client goals: Growth (3 rows) and Income (1 row). No check depends on the goal."]
    assert "the stated goals are Growth and Income" in brief_text(client, records[0]["id"])


def test_one_goal_in_two_spellings_is_one_goal(client):
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,1000,1000,Roth IRA,Moderate,growth",
                    "BBB,Beta,Equity,Energy,1,1000,1000,Roth IRA,Moderate,Growth"])
    record = analysis(client, upload(client, csv))
    assert (record["client_goal"], record["warnings"]) == ("Growth", [])


def test_the_usual_spelling_of_a_name_or_sector_wins_whatever_the_order(client):
    rows = ["AAA,alpha inc,Equity,energy,1,9000,9000,Roth IRA,Moderate,Growth",
            "AAA,Alpha Inc,Equity,Energy,1,9000,9000,Roth IRA,Moderate,Growth",
            "AAA,Alpha Inc,Equity,Energy,1,9000,9000,Traditional IRA,Moderate,Growth",
            "BBB,Bond ETF,Fixed Income,Bond,1,9000,9000,Roth IRA,Moderate,Growth"]
    for order in ([0, 1, 2, 3], [3, 2, 1, 0], [1, 0, 3, 2]):
        record = analysis(client, upload(client, _rows(order, *rows)))
        assert record["summary"]["top_holdings"][0]["security_name"] == "Alpha Inc"
        assert record["summary"]["sector_allocation"][0]["name"] == "Energy"
        assert "Alpha Inc (AAA) is 75.0%" in record["flags"][0]["message"]


def test_two_lots_with_the_same_loss_keep_one_order(client):
    """Their findings read the same. Only the evidence behind them differs."""
    lots = [f"AAA,Alpha,Equity,Energy,1,{value},{value + 100},Taxable,Moderate,Growth" for value in (2000, 1000, 3000)]
    found = [[f["evidence"]["market_value"] for f in analysis(client, upload(client, _rows(order, *lots)))["flags"]
              if f["rule_id"] == "tax_review_taxable_loss"] for order in ([0, 1, 2], [2, 1, 0], [1, 2, 0])]
    assert found == [[1000.0, 2000.0, 3000.0]] * 3


def test_goal_names_with_banned_words_are_still_quoted(client):
    csv = make_csv(["AAA,Alpha,Equity,Energy,1,1000,1000,Roth IRA,Moderate,Guaranteed Income",
                    "BBB,Beta,Equity,Energy,1,1000,1000,Roth IRA,Conservative,Buy a House"])
    aid = upload(client, csv)
    assert "Buy a House and Guaranteed Income" in brief_text(client, aid)


def test_the_conflict_wording_passes_the_language_guard(client):
    aid = upload(client, two_answers())
    attach(client, aid, "aggressive")
    brief = client.get(f"/analyses/{aid}/brief").json()
    for text in (brief_to_markdown(brief), brief_to_html(brief)):
        assert compliance.find_llm_violations(text) == []


def test_conflict_ids_do_not_depend_on_the_wording():
    assert risk.conflict_id(7) == risk.conflict_id(7) != risk.conflict_id(8)
    assert len(risk.conflict_id(7)) == 24 and int(risk.conflict_id(7), 16)

