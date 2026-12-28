"""Current-versus-target allocation comparison for one analyzed file.

The advisor enters the targets; this module only does the arithmetic and records it.
It never proposes a target, selects a security, or estimates taxes, costs or returns.

- Exact Decimal arithmetic on the holdings stored with the analysis. Values are rounded
  (half up) only in the returned strings, so rounding never feeds back into a result.
- Targets are percentages with at most two decimals that add up to exactly 100, and
  every asset class held in the chosen scope needs one: 0 must be entered, not implied.
- A saved comparison is immutable (database triggers). A revision is a new record.

Comparisons are internal working papers: they are not sent to an LLM and do not appear in
briefs or client reports.
"""
import json
from contextlib import closing
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import db, rules

WHOLE_FILE = "all"
CENT = Decimal("0.01")
HUNDRED = Decimal(100)

STATEMENT = (
    "Arithmetic on advisor-entered targets for discussion, not a recommendation. It covers only "
    "the holdings in the analyzed file and excludes taxes, transaction costs, account limits and "
    "market movement since the file was prepared."
)

Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2, allow_inf_nan=False)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Target(_Model):
    asset_class: str = Field(min_length=1, max_length=60)
    target_pct: Percent


class ComparisonInput(_Model):
    scope: str = Field(default=WHOLE_FILE, min_length=1, max_length=40)
    targets: list[Target] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def complete_and_unique(self):
        for target in self.targets:
            target.asset_class = target.asset_class.title()  # Same normalization as ingestion.
        names = [t.asset_class for t in self.targets]
        if len(names) != len(set(names)):
            raise ValueError("Enter each asset class once.")
        total = sum((t.target_pct for t in self.targets), Decimal(0))
        if total != HUNDRED:
            raise ValueError(f"Targets must add up to 100% (currently {total.normalize():f}%).")
        return self


class SavedComparison(ComparisonInput):
    name: str = Field(min_length=1, max_length=120)
    rationale: str = Field(default="", max_length=2000)
    constraints: str = Field(default="", max_length=2000)


class ComparisonNotFound(Exception):
    pass


class ComparisonInvalid(Exception):
    pass


def _text(value: Decimal) -> str:
    rounded = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return f"{abs(rounded) if rounded == 0 else rounded:f}"  # Never "-0.00".


def _threshold(rule_id: str, label: str, limit: float, current: Decimal, target: Decimal) -> dict:
    # Thresholds are fractions such as 0.60; str() keeps the decimal value the rule states.
    limit_pct = Decimal(str(limit)) * HUNDRED
    return {
        "rule_id": rule_id, "label": label, "threshold_pct": _text(limit_pct),
        "current_pct": _text(current), "target_pct": _text(target),
        "current_exceeds": current > limit_pct, "target_exceeds": target > limit_pct,
    }


def compute(analysis: dict, request: ComparisonInput) -> dict:
    holdings = analysis["summary"]["holdings"]
    accounts = sorted({h["account_type"] for h in holdings})
    if request.scope != WHOLE_FILE:
        if request.scope not in accounts:
            raise ComparisonInvalid(f"This file has no “{request.scope}” holdings.")
        holdings = [h for h in holdings if h["account_type"] == request.scope]

    current: dict[str, Decimal] = {}
    for holding in holdings:
        name = holding["asset_class"]
        current[name] = current.get(name, Decimal(0)) + Decimal(str(holding["market_value"]))
    total = sum(current.values(), Decimal(0))
    if total <= 0:
        raise ComparisonInvalid("The selected holdings have no market value to compare.")

    targets = {t.asset_class: t.target_pct for t in request.targets}
    missing = [name for name in current if name not in targets]
    if missing:
        raise ComparisonInvalid(
            f"Enter a target for every asset class held: {', '.join(sorted(missing))}. Use 0 if the target is none."
        )

    rows, moved = [], Decimal(0)
    for name in sorted(targets, key=lambda n: (-current.get(n, Decimal(0)), n)):
        value = current.get(name, Decimal(0))
        current_pct = value / total * HUNDRED
        target_value = total * targets[name] / HUNDRED
        change = target_value - value
        moved += abs(change)
        rows.append({
            "asset_class": name, "held": name in current,
            "current_value": _text(value), "current_pct": _text(current_pct),
            "target_pct": _text(targets[name]), "target_value": _text(target_value),
            "difference_pp": _text(targets[name] - current_pct), "difference_value": _text(change),
        })

    def pct(name: str) -> tuple[Decimal, Decimal]:
        return current.get(name, Decimal(0)) / total * HUNDRED, targets.get(name, Decimal(0))

    # The review thresholds are defined for the whole file, not for a single account type.
    thresholds = []
    if request.scope == WHOLE_FILE:
        thresholds.append(_threshold("cash_drag", "Cash", rules.CASH_DRAG_MIN_WEIGHT, *pct(rules.CASH_ASSET_CLASS)))
        if analysis["risk_tolerance"] == "Conservative":
            thresholds.append(_threshold("risk_tolerance_mismatch", "Equity (Conservative profile)",
                                         rules.CONSERVATIVE_EQUITY_MAX_WEIGHT, *pct(rules.EQUITY_ASSET_CLASS)))
    return {
        "analysis_id": analysis["id"], "scope": request.scope, "scope_value": _text(total),
        "holdings_in_scope": len(holdings), "available_scopes": accounts, "rows": rows,
        # Each dollar leaving one class arrives in another, so half the absolute changes.
        "reallocated_value": _text(moved / 2), "reallocated_pct": _text(moved / 2 / total * HUNDRED),
        "thresholds": thresholds, "statement": STATEMENT,
    }


def _analysis(db_path, analysis_id: int) -> dict:
    analysis = db.get_analysis(db_path, analysis_id)
    if analysis is None:
        raise ComparisonNotFound("Analysis not found.")
    return analysis


def _record(row) -> dict:
    return {"id": row["id"], "analysis_id": row["analysis_id"], "name": row["name"],
            "created_at": row["created_at"], "input": json.loads(row["input_json"]),
            "result": json.loads(row["result_json"])}


def save(db_path, analysis_id: int, request: SavedComparison) -> dict:
    result = compute(_analysis(db_path, analysis_id), request)
    now = db._now()
    with closing(db._connect(db_path)) as conn, conn:
        cur = conn.execute(
            "INSERT INTO allocation_comparisons (analysis_id, name, input_json, result_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (analysis_id, request.name, request.model_dump_json(), json.dumps(result), now))
        conn.execute(
            "INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (analysis_id, "allocation_comparison_saved",
             json.dumps({"comparison_id": cur.lastrowid, "scope": request.scope}), now))
        return _record(conn.execute("SELECT * FROM allocation_comparisons WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_saved(db_path, analysis_id: int) -> list[dict]:
    _analysis(db_path, analysis_id)
    with closing(db._connect(db_path)) as conn:
        return [_record(r) for r in conn.execute(
            "SELECT * FROM allocation_comparisons WHERE analysis_id = ? ORDER BY id DESC", (analysis_id,))]


def router(db_path_provider) -> APIRouter:
    api = APIRouter()

    def guard(action):
        try:
            return action()
        except ComparisonNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except ComparisonInvalid as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.post("/analyses/{analysis_id}/comparisons/preview")
    def preview(analysis_id: int, request: ComparisonInput):
        """Compute without saving, so the screen never re-implements the arithmetic."""
        return guard(lambda: compute(_analysis(db_path_provider(), analysis_id), request))

    @api.post("/analyses/{analysis_id}/comparisons", status_code=201)
    def create(analysis_id: int, request: SavedComparison):
        return guard(lambda: save(db_path_provider(), analysis_id, request))

    @api.get("/analyses/{analysis_id}/comparisons")
    def index(analysis_id: int):
        return guard(lambda: {"comparisons": list_saved(db_path_provider(), analysis_id)})

    return api
