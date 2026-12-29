"""One record holds the four limits. Every page, brief and report reads the ones its analysis was made with."""
import json
import re
import sys
from contextlib import closing

import pytest

from app import db, main, service
from app.brief import brief_to_html, brief_to_markdown
from app.review_settings import BEFORE_THEY_WERE_STORED, REVIEW_SETTINGS, ReviewSettings
from tests.conftest import BACKEND_DIR, REPO_ROOT, SAMPLES_DIR, api_client, save_old_analysis

OTHER = ReviewSettings(single_company_max_pct=15, sector_max_pct=30, cash_max_pct=5, conservative_equity_max_pct=50)
ORIGINAL = {"single_company_max_pct": 20.0, "sector_max_pct": 35.0, "cash_max_pct": 10.0, "conservative_equity_max_pct": 60.0}
RULE_SETTING = {
    "concentration_single_holding": "single_company_max_pct", "concentration_sector": "sector_max_pct",
    "cash_drag": "cash_max_pct", "risk_tolerance_mismatch": "conservative_equity_max_pct",
}

# Between the original settings and the other ones: 17% in one company, 32% in one sector, 7% cash, 55% stocks.
# backend/scripts/verify_workspace.py uses the same file to check the pages.
BETWEEN = (BACKEND_DIR / "tests" / "data" / "between_settings.csv").read_text(encoding="utf-8")
# As a limit is written anywhere: 20%, 20.0% or 20.00%. None of the shares above rounds to one of these.
OLD_NUMBER = re.compile(r"(?<![\d.,$])(?:20|35|10|60)(?:\.0+)?\s?%")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "settings.db")
    return api_client()


def analyze(csv: str, settings: ReviewSettings = REVIEW_SETTINGS) -> int:
    return service.analyze_csv(csv.encode(), "between.csv", main.DB_PATH, settings)["analysis_id"]


def approve(client, aid: int) -> dict[str, str]:
    """An approved client report, as text."""
    draft = client.get(f"/analyses/{aid}/reports/draft").json()
    body = {"brief_id": draft["brief_id"], "client_summary": draft["client_summary"], "follow_ups": []}
    preview = client.post(f"/analyses/{aid}/reports/preview", json=body)
    assert preview.status_code == 200, preview.text
    report = client.post(f"/analyses/{aid}/reports", json={"draft": body, "preview_sha256": preview.json()["preview_sha256"]})
    assert report.status_code == 201, report.text
    return {fmt: client.get(f"/reports/{report.json()['id']}/{fmt}").text for fmt in ("markdown", "html")}


def everything_written(client, aid: int) -> dict[str, str]:
    """All the text the app gives out for one analysis, by where it appears."""
    brief = client.get(f"/analyses/{aid}/brief").json()
    current = {a["name"]: str(a["weight_pct"]) for a in client.get(f"/analyses/{aid}").json()["summary"]["asset_allocation"]}
    compare = client.post(f"/analyses/{aid}/comparisons/preview", json={
        "targets": [{"asset_class": name, "target_pct": pct} for name, pct in current.items()]})
    assert compare.status_code == 200, compare.text
    return {
        "analysis": client.get(f"/analyses/{aid}").text,
        "review": client.get(f"/analyses/{aid}/reviews").text,
        "compare": compare.text,
        "brief": json.dumps(brief, ensure_ascii=False),
        "brief markdown": brief_to_markdown(brief),
        "brief html": brief_to_html(brief).split("</style>")[1],
        **{f"report {fmt}": text.split("</style>")[-1] for fmt, text in approve(client, aid).items()},
    }


def limits_in(record: dict) -> dict:
    return {RULE_SETTING[c["rule_id"]]: c["threshold_pct"] for c in record["summary"]["rule_checks"] if "threshold_pct" in c}


def test_the_settings_are_the_reviewed_ones():
    assert REVIEW_SETTINGS.to_dict() == ORIGINAL


def test_a_portfolio_between_the_two_sets_is_quiet_with_one_and_raises_all_four_with_the_other(client):
    assert client.get(f"/analyses/{analyze(BETWEEN)}").json()["flags"] == []
    record = client.get(f"/analyses/{analyze(BETWEEN, OTHER)}").json()
    assert {f["rule_id"] for f in record["flags"]} == set(RULE_SETTING)
    assert record["summary"]["review_settings"] == OTHER.to_dict() == limits_in(record)


def test_no_page_brief_or_report_shows_an_old_number(client):
    """The acceptance test for the settings: all four changed, and nothing still states a former one."""
    written = everything_written(client, analyze(BETWEEN, OTHER))
    assert {where: found for where, text in written.items() if (found := OLD_NUMBER.findall(text))} == {}
    for where in ("brief", "brief markdown", "brief html", "report markdown", "report html"):
        assert ("Review settings: one company above 15.0%, one sector above 30.0%, cash above 5.0%, and stocks above "
                "50.0% for a Conservative answer.") in written[where], where
    thresholds = {t["rule_id"]: t["threshold_pct"] for t in json.loads(written["compare"])["thresholds"]}
    assert thresholds == {"cash_drag": "5.00", "risk_tolerance_mismatch": "50.00"}


def test_the_search_for_old_numbers_finds_them(client):
    """The test above proves nothing if its pattern misses the way a limit is written."""
    written = everything_written(client, analyze(BETWEEN))
    for where in ("brief", "brief markdown", "brief html", "report markdown", "report html"):
        assert set(OLD_NUMBER.findall(written[where])) >= {"20.0%", "35.0%", "10.0%", "60.0%"}, where


@pytest.mark.parametrize("settings, limit", [(REVIEW_SETTINGS, "60.0%"), (OTHER, "50.0%")])
def test_a_finding_worked_out_later_uses_the_settings_of_its_analysis(client, settings, limit):
    """Confirming Conservative adds the equity finding when the analysis is read, long after it was made."""
    aid = analyze(BETWEEN.replace("Conservative", "Moderate", 1), settings)
    conflict = client.get(f"/analyses/{aid}/reviews").json()["items"][0]
    assert f"the {limit} review threshold used for a Conservative answer" in conflict["flag"]["message"]
    saved = client.put(f"/analyses/{aid}/reviews/{conflict['finding_id']}", json={
        "status": "resolved", "note": "Asked the client.", "risk_answer": "Conservative", "expected_version": 0})
    assert saved.status_code == 200, saved.text
    mismatch = [f for f in client.get(f"/analyses/{aid}").json()["flags"] if f["rule_id"] == "risk_tolerance_mismatch"]
    assert [limit in f["message"] and limit in f["threshold"] for f in mismatch] == ([] if limit == "60.0%" else [True])


def test_new_settings_leave_earlier_analyses_alone(client, monkeypatch):
    csv = (SAMPLES_DIR / "margaret_retiree_tech_heavy.csv").read_bytes().decode()
    aid = analyze(csv)
    old = save_old_analysis(main.DB_PATH, "margaret_retiree_tech_heavy.csv")

    def read(analysis_id):
        record = client.get(f"/analyses/{analysis_id}").json()
        return record["summary"], record["flags"], client.get(f"/analyses/{analysis_id}/brief").json()["sections"]

    before = [read(aid), read(old)]
    assert "Review settings: one company above 20.0%" in str(before[0][2]) and "above 20.0%" in str(before[1][2])
    changed = [module for name, module in list(sys.modules.items())
               if name.startswith("app.") and hasattr(module, "REVIEW_SETTINGS")]
    assert len(changed) >= 3  # The record itself, the rules and the service.
    for module in changed:
        monkeypatch.setattr(module, "REVIEW_SETTINGS", OTHER)
    with closing(db._connect(main.DB_PATH)) as conn, conn:  # Make the app write both briefs again.
        conn.execute("DELETE FROM briefs")
    assert [read(aid), read(old)] == before


def test_a_record_without_settings_gets_the_numbers_it_was_made_with(client):
    old = save_old_analysis(main.DB_PATH, "margaret_retiree_tech_heavy.csv")
    record = client.get(f"/analyses/{old}").json()
    assert record["summary"]["review_settings"] == ORIGINAL == BEFORE_THEY_WERE_STORED.to_dict() == limits_in(record)


def test_the_landing_page_uses_the_same_numbers():
    text = (REPO_ROOT / "frontend/lib/review-settings.ts").read_text(encoding="utf-8")
    assert {name: float(value) for name, value in re.findall(r"^  (\w+): ([\d.]+),$", text, re.MULTILINE)} == REVIEW_SETTINGS.to_dict()


def test_the_landing_page_shows_the_findings_of_its_sample():
    page = (REPO_ROOT / "frontend/app/page.tsx").read_text(encoding="utf-8")
    shown = page.split("const PREVIEW_ITEMS")[1].split("];")[0]
    from app.ingestion import load_portfolio
    from app.rules import run_rules
    flags = run_rules(load_portfolio((SAMPLES_DIR / "margaret_retiree_tech_heavy.csv").read_bytes()))
    assert re.findall(r'severity: "(\w+)",\s+title: "([^"]+)"', shown) == [(f.severity, f.title) for f in flags]
    for flag in flags:
        weight = flag.evidence.get("weight_pct", flag.evidence.get("equity_weight_pct"))
        assert weight is None or f"{weight:.1f}% " in shown


def test_the_readme_table_uses_the_same_numbers():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"^\| `(\w+)`[^|]*\|[^|]*\|\s*([\d.]+)%\s*\|", readme, re.MULTILINE))
    assert {RULE_SETTING[rule_id]: float(value) for rule_id, value in table.items()} == REVIEW_SETTINGS.to_dict()
