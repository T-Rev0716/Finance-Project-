import io
import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import compliance, db, main, service
from tests.conftest import api_client, approve_report, report_draft, save_old_analysis


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "api-test.db")
    return api_client()


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_list_samples(client):
    response = client.get("/samples")
    assert response.status_code == 200
    assert response.json()["samples"] == [
        "conservative_mismatch.csv",
        "growth_concentrated.csv",
        "margaret_retiree_tech_heavy.csv",
        "retiree_cash_drag.csv",
    ]


def test_a_sample_can_be_matched_with_its_earlier_analyses(client):
    """By fingerprint, because an edited copy may carry a sample's name."""
    offered = client.get("/samples").json()
    assert set(offered["sha256"]) == set(offered["samples"])
    for name in offered["samples"]:
        client.post(f"/analyze/sample/{name}")
    saved = client.get("/analyses").json()["analyses"]
    assert {a["source_name"]: a["file_sha256"] for a in saved} == offered["sha256"]


def _decide(client, aid):
    finding = client.get(f"/analyses/{aid}/reviews").json()["items"][0]
    return client.put(f"/analyses/{aid}/reviews/{finding['finding_id']}", json={
        "status": "open", "note": "Ask about it.", "expected_version": finding["version"]})


def _attach(client, aid):
    household = client.post("/households", json={"name": "Fictional household", "as_of": "2026-12-01"}).json()
    return client.post(f"/analyses/{aid}/household", json={"household_id": household["id"], "expected_version": 1})


def _compare(client, aid):
    targets = [{"asset_class": name, "target_pct": pct} for name, pct in (("Equity", "50"), ("Fixed Income", "50"), ("Cash", "0"))]
    return client.post(f"/analyses/{aid}/comparisons", json={"name": "Example", "scope": "all", "rationale": "", "targets": targets})


def _report(client, aid):
    client.get(f"/analyses/{aid}/brief")
    approve_report(client, aid, report_draft(client, aid))


@pytest.mark.parametrize("save", [_decide, _attach, _compare, _report])
def test_the_list_says_whether_anything_was_saved_on_an_analysis(client, save):
    """The start page offers the earlier analysis that holds the advisor's work, not an untouched one."""
    worked_on, untouched = (client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"] for _ in range(2))
    client.get(f"/analyses/{untouched}/brief")  # Reading the brief saves nothing of the advisor's.
    response = save(client, worked_on)
    assert response is None or response.status_code in (200, 201), response.text
    saved = {a["id"]: a["has_saved_work"] for a in client.get("/analyses").json()["analyses"]}
    assert saved == {worked_on: True, untouched: False}


@pytest.mark.parametrize("stored", [False, True], ids=["new brief", "brief stored before"])
def test_a_brief_names_the_engine_that_made_the_analysis(client, monkeypatch, stored):
    """The header used to name the engine that wrote the brief, and the text the right one."""
    aid = save_old_analysis(main.DB_PATH, "margaret_retiree_tech_heavy.csv")
    for module in (db, service, main):
        monkeypatch.setattr(module, "ENGINE_VERSION", "9.9.9")
    if stored:
        brief = {**main.generate_brief(db.get_analysis(main.DB_PATH, aid)), "engine_version": "9.9.9"}
        db.save_brief(main.DB_PATH, aid, brief)
    assert client.get(f"/analyses/{aid}/brief").json()["engine_version"] == "0.2.0"
    for form in ("markdown", "html"):
        text = client.get(f"/analyses/{aid}/brief/{form}").text
        assert "0.2.0" in text and "9.9.9" not in text
    with closing(sqlite3.connect(main.DB_PATH)) as conn:
        [(writer, text)] = conn.execute("SELECT engine_version, brief_json FROM briefs").fetchall()
    assert writer == "9.9.9" and json.loads(text)["engine_version"] == ("9.9.9" if stored else "0.2.0")


def test_analyze_sample_end_to_end(client):
    response = client.post("/analyze/sample/growth_concentrated.csv")
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_market_value"] == 90000.0
    assert {f["rule_id"] for f in body["flags"]} == {
        "concentration_single_holding",
        "concentration_sector",
        "tax_review_taxable_loss",
    }
    assert body["disclaimer"]

    # The analysis was persisted and is retrievable.
    listed = client.get("/analyses").json()["analyses"]
    assert len(listed) == 1
    detail = client.get(f"/analyses/{body['analysis_id']}").json()
    assert detail["source_name"] == "growth_concentrated.csv"
    assert len(detail["audit_log"]) >= 1


def test_analyze_unknown_sample_404(client):
    assert client.post("/analyze/sample/nope.csv").status_code == 404


def test_analyze_sample_rejects_path_traversal(client):
    assert client.post("/analyze/sample/..%2Fsecrets.csv").status_code in (400, 404)


def test_upload_endpoint(client, simple_csv):
    response = client.post(
        "/analyze/upload",
        files={"file": ("my_portfolio.csv", simple_csv.encode(), "text/csv")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["source_name"] == "my_portfolio.csv"
    assert body["flags"] == []


def test_upload_invalid_csv_is_422_and_audited(client):
    response = client.post(
        "/analyze/upload",
        files={"file": ("bad.csv", b"ticker,shares\nVTI,10\n", "text/csv")},
    )
    assert response.status_code == 422
    assert "Missing required column" in response.json()["detail"]["errors"][0]


def test_missing_analysis_404(client):
    assert client.get("/analyses/12345").status_code == 404


def test_brief_endpoint_generates_and_caches(client):
    analysis_id = client.post("/analyze/sample/conservative_mismatch.csv").json()["analysis_id"]

    first = client.get(f"/analyses/{analysis_id}/brief")
    assert first.status_code == 200
    body = first.json()
    assert body["analysis_id"] == analysis_id
    assert list(body["sections"].keys())[0] == "executive_summary"

    # Second GET returns the stored brief (same generated_at), POST regenerates.
    second = client.get(f"/analyses/{analysis_id}/brief").json()
    assert second["generated_at"] == body["generated_at"]
    regenerated = client.post(f"/analyses/{analysis_id}/brief").json()
    assert regenerated["sections"] == body["sections"]

    # Brief generation is recorded in the audit log.
    detail = client.get(f"/analyses/{analysis_id}").json()
    events = [e["event"] for e in detail["audit_log"]]
    assert events.count("brief_generated") >= 2


def test_brief_markdown_export(client):
    analysis_id = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    response = client.get(f"/analyses/{analysis_id}/brief/markdown")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "attachment" in response.headers["content-disposition"]
    assert response.text.startswith("# Client Portfolio Review Brief")
    assert "## Compliance Disclaimer" in response.text


def test_brief_html_export(client):
    analysis_id = client.post("/analyze/sample/retiree_cash_drag.csv").json()["analysis_id"]
    response = client.get(f"/analyses/{analysis_id}/brief/html")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text.startswith("<!DOCTYPE html>")
    assert "<h2>Evidence Table</h2>" in response.text


def _pdf_text(response) -> str:
    reader = PdfReader(io.BytesIO(response.content))
    return "\n".join(page.extract_text() for page in reader.pages)


def test_brief_pdf_export(client):
    analysis_id = client.post("/analyze/sample/conservative_mismatch.csv").json()["analysis_id"]
    response = client.get(f"/analyses/{analysis_id}/brief/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "attachment" in response.headers["content-disposition"]
    assert f"analysis-{analysis_id}.pdf" in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF")


def test_brief_pdf_export_auto_generates_missing_brief(client):
    """Exports must auto-generate (and persist) a brief if one doesn't exist yet."""
    analysis_id = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    before = client.get("/analyses").json()["analyses"][0]
    assert before["has_brief"] is False

    response = client.get(f"/analyses/{analysis_id}/brief/pdf")
    assert response.status_code == 200

    after = client.get("/analyses").json()["analyses"][0]
    assert after["has_brief"] is True


def test_brief_pdf_export_contains_report_metadata(client):
    analysis_id = client.post("/analyze/sample/conservative_mismatch.csv").json()["analysis_id"]
    text = _pdf_text(client.get(f"/analyses/{analysis_id}/brief/pdf"))

    assert "Client Portfolio Review Brief" in text
    assert "Analysis ID" in text
    assert str(analysis_id) in text
    assert "conservative_mismatch.csv" in text
    assert "Engine version" in text
    assert "deterministic-v1" in text
    assert "Compliance Disclaimer" in text
    assert "not tax, legal, or investment advice" in text
    assert "risk_tolerance_mismatch" in text
    assert "tax_review_taxable_loss" in text
    assert "Evidence Table" in text


def test_brief_pdf_export_no_banned_phrases(client):
    analysis_id = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    text = _pdf_text(client.get(f"/analyses/{analysis_id}/brief/pdf"))
    assert compliance.find_violations(text) == []


def test_brief_endpoints_404_for_missing_analysis(client):
    assert client.get("/analyses/999/brief").status_code == 404
    assert client.post("/analyses/999/brief").status_code == 404
    assert client.get("/analyses/999/brief/markdown").status_code == 404
    assert client.get("/analyses/999/brief/html").status_code == 404
    assert client.get("/analyses/999/brief/pdf").status_code == 404


def test_list_analyses_reflects_brief_generation(client):
    analysis_id = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]

    before = client.get("/analyses").json()["analyses"][0]
    assert before["has_brief"] is False

    client.get(f"/analyses/{analysis_id}/brief")

    after = client.get("/analyses").json()["analyses"][0]
    assert after["has_brief"] is True
