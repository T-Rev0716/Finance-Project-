"""Compare moves no money until the advisor does: a class left alone keeps its exact dollars."""
import random
from decimal import Decimal
from fractions import Fraction

import pytest

from app import main
from tests.conftest import SAMPLES_DIR, api_client, make_csv

SAMPLES = sorted(path.name for path in SAMPLES_DIR.glob("*.csv"))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "compare.db")
    return api_client()


def upload(client, amounts: dict[str, str]) -> int:
    csv = make_csv([f"T{i},Fund {i},{name},Mixed,1,{amount},1,Taxable,Conservative,Growth"
                    for i, (name, amount) in enumerate(amounts.items())])
    response = client.post("/analyze/upload", files={"file": ("x.csv", csv, "text/csv")})
    assert response.status_code == 200, response.text
    return response.json()["analysis_id"]


def starting_targets(client, aid: int, scope: str = "all") -> list[dict]:
    """What the page opens with: shares with two decimals that add up to 100, by largest remainder."""
    cents: dict[str, int] = {}
    for h in client.get(f"/analyses/{aid}").json()["summary"]["holdings"]:
        if scope in ("all", h["account_type"]):
            cents[h["asset_class"]] = cents.get(h["asset_class"], 0) + round(h["market_value"] * 100)
    exact = {name: Fraction(value * 10_000, sum(cents.values())) for name, value in cents.items()}
    shown = {name: int(share) for name, share in exact.items()}
    for name in sorted(exact, key=lambda n: shown[n] - exact[n])[:10_000 - sum(shown.values())]:
        shown[name] += 1
    return [{"asset_class": name, "target_pct": str(Decimal(n) / 100), "kept": True} for name, n in shown.items()]


def change(targets: list[dict], **pcts) -> list[dict]:
    """The same targets after the advisor typed other numbers in some of the boxes."""
    pcts = {name.replace("_", " "): pct for name, pct in pcts.items()}
    edited = [{"asset_class": name, "target_pct": pct} for name, pct in pcts.items()]
    return [t for t in targets if t["asset_class"] not in pcts] + edited


def compare(client, aid: int, targets: list[dict], scope: str = "all") -> dict:
    response = client.post(f"/analyses/{aid}/comparisons/preview", json={"scope": scope, "targets": targets})
    assert response.status_code == 200, response.text
    return response.json()


def differences(result: dict) -> dict[str, str]:
    return {r["asset_class"]: r["difference_value"] for r in result["rows"]}


def test_every_view_of_every_sample_opens_with_nothing_moved(client):
    """The acceptance test: 13 views, and an untouched page stores $0."""
    views = 0
    for sample in SAMPLES:
        aid = client.post(f"/analyze/sample/{sample}").json()["analysis_id"]
        scopes = compare(client, aid, starting_targets(client, aid))["available_scopes"]
        for scope in ["all", *scopes]:
            views += 1
            targets = starting_targets(client, aid, scope)
            saved = client.post(f"/analyses/{aid}/comparisons", json={"name": "Untouched", "scope": scope, "targets": targets})
            assert saved.status_code == 201, saved.text
            for result in (compare(client, aid, targets, scope), saved.json()["result"]):
                assert result["reallocated_value"] == "0.00", (sample, scope)
                assert set(differences(result).values()) == {"0.00"}
                assert [r["target_pct"] for r in result["rows"]] == [r["current_pct"] for r in result["rows"]]
    assert views == 13


def test_rounding_leftovers_go_to_the_largest_class_that_changed(client):
    # 71,200 / 12,000 / 6,800 of 90,000 is 79.11 / 13.33 / 7.56. Equity stays, so the other two share 18,800.
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    result = compare(client, aid, change(starting_targets(client, aid), Fixed_Income="10.89", Cash="10"))
    assert differences(result) == {"Equity": "0.00", "Fixed Income": "-2200.00", "Cash": "2200.00"}
    assert {r["asset_class"]: r["target_value"] for r in result["rows"]} == {
        "Equity": "71200.00", "Fixed Income": "9800.00", "Cash": "9000.00"}  # 10.89% alone would be 9,801.
    assert result["reallocated_value"] == "2200.00"


def test_an_untouched_page_never_changes_a_verdict(client):
    """10.004% is above 10% although the page can only show 10.00%."""
    aid = upload(client, {"Equity": "59996.00", "Fixed Income": "30000.00", "Cash": "10004.00"})
    for threshold in compare(client, aid, starting_targets(client, aid))["thresholds"]:
        assert threshold["current_exceeds"] == threshold["target_exceeds"]
        assert threshold["current_pct"] == threshold["target_pct"]
        assert threshold.get("current_above_by") == threshold.get("target_above_by")
    cash = compare(client, aid, starting_targets(client, aid))["thresholds"][0]
    assert (cash["target_exceeds"], cash["target_pct"], cash["target_above_by"]) == (True, "10.00", "4.00")


def test_a_typed_target_is_judged_by_what_was_typed(client):
    """Cash is the largest class changed here, so it takes the leftover dollars. 10% is still within 10%."""
    aid = upload(client, {"Equity": "79996.00", "Fixed Income": "15004.00", "Cash": "5000.00"})
    start = starting_targets(client, aid)
    result = compare(client, aid, change(start, Fixed_Income="10", Cash="10"))
    assert {r["asset_class"]: r["target_value"] for r in result["rows"]} == {
        "Equity": "79996.00", "Fixed Income": "10000.00", "Cash": "10004.00"}
    assert (result["thresholds"][0]["target_exceeds"], result["thresholds"][0]["target_pct"]) == (False, "10.00")
    assert compare(client, aid, change(start, Fixed_Income="9.99", Cash="10.01"))["thresholds"][0]["target_exceeds"] is True


def test_a_class_can_only_be_kept_at_its_share_today(client):
    aid = upload(client, {"Equity": "60000", "Cash": "40000"})
    rows = [{"asset_class": "Equity", "target_pct": "50", "kept": True}, {"asset_class": "Cash", "target_pct": "50"}]
    response = client.post(f"/analyses/{aid}/comparisons/preview", json={"targets": rows})
    assert response.status_code == 422 and "Equity is marked as kept" in response.json()["detail"]


def test_a_comparison_saved_before_classes_could_be_kept_still_reads(client):
    """Its input has no such mark. The page works it out again from the numbers."""
    aid = client.post("/analyze/sample/growth_concentrated.csv").json()["analysis_id"]
    plain = [{k: v for k, v in t.items() if k != "kept"} for t in starting_targets(client, aid)]
    assert compare(client, aid, plain)["reallocated_value"] == "4.00"  # As it was: only the numbers count.


def test_no_dollar_appears_or_disappears(client):
    """Random files and edits: changes net to exactly zero, kept classes stay, typed shares are respected."""
    rng = random.Random(8)
    names = ["Equity", "Fixed Income", "Cash", "Real Assets", "Other", "Commodities"]
    for _ in range(60):
        held = rng.sample(names, rng.randint(2, 6))
        scale = rng.choice([1, 1_000, 1_000_000])
        aid = upload(client, {name: f"{rng.uniform(0.01, 100) * scale:.2f}" for name in held})
        start = starting_targets(client, aid)
        left, right = rng.sample(start, 2)
        moved = Decimal(rng.randint(0, int(Decimal(left["target_pct"]) * 100))) / 100
        edits = {left["asset_class"]: str(Decimal(left["target_pct"]) - moved),
                 right["asset_class"]: str(Decimal(right["target_pct"]) + moved)} if moved else {}
        result = compare(client, aid, change(start, **edits))
        total = Decimal(result["scope_value"])
        by_name = {r["asset_class"]: r for r in result["rows"]}
        assert sum(Decimal(r["difference_value"]) for r in result["rows"]) == 0
        assert sum(Decimal(r["target_value"]) for r in result["rows"]) == total
        assert all(by_name[n]["difference_value"] == "0.00" for n in held if n not in edits)
        largest = max(edits, key=lambda n: Decimal(edits[n]), default=None)
        for name, pct in edits.items():
            off = abs(Decimal(by_name[name]["target_value"]) - total * Decimal(pct) / 100)
            assert off <= (total * len(held) / 10_000 + 1 if name == largest else Decimal("0.005"))


def test_a_leftover_never_makes_a_target_negative(client):
    """The two kept classes leave 20 cents, and 0.01% is $10. Both small classes together must fit in what is left."""
    aid = upload(client, {"Equity": "49999.90", "Fixed Income": "49999.90", "Gold": "0.10", "Other": "0.10"})
    kept = [{"asset_class": name, "target_pct": "49.99", "kept": True} for name in ("Equity", "Fixed Income")]
    result = compare(client, aid, change(kept, Gold="0.01", Other="0.01"))
    assert {r["asset_class"]: r["target_value"] for r in result["rows"]} == {
        "Equity": "49999.90", "Fixed Income": "49999.90", "Gold": "0.00", "Other": "0.20"}
