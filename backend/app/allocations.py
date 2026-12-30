"""Current-versus-target allocation comparison for one analyzed file.

The advisor enters the targets; this module only does the arithmetic and records it.
It never proposes a target, selects a security, or estimates taxes, costs or returns.

- Exact arithmetic on whole cents, with the same functions the review rules use, so this page
  and Review cannot disagree about a limit. Shares are rounded (half up) only in the returned
  strings, and no limit is decided on a rounded value.
- Targets are percentages with at most two decimals that add up to exactly 100, and
  every asset class held in the chosen scope needs one: 0 must be entered, not implied.
- Two decimals cannot say exactly what is held today. So a class the advisor leaves alone is
  marked as kept and holds its exact dollars, and what rounding leaves over goes to the largest
  class that did change. No dollar appears or disappears.
- A saved comparison is immutable (database triggers). A revision is a new record.

Comparisons are internal working papers: they are not sent to an LLM and do not appear in
briefs or client reports.
"""
import json
from contextlib import closing
from decimal import Decimal
from fractions import Fraction
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import db
from .classification import CASH, EQUITY, bounds, tidy_label
from .limits import Measured, dollars, percent, to_cents
from .review_settings import used_by

WHOLE_FILE = "all"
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
    kept: bool = Field(default=False, strict=True)  # As it is today: target_pct is only its rounded share.


class ComparisonInput(_Model):
    scope: str = Field(default=WHOLE_FILE, min_length=1, max_length=40)
    targets: list[Target] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def complete_and_unique(self):
        for target in self.targets:
            target.asset_class = tidy_label(target.asset_class)  # Same spelling as in an uploaded file.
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


def _two_places(value) -> str:
    return f"{float(value):.2f}"


def _side(side: str, share: Measured) -> dict:
    """One side of a threshold. Exceeds is None, and a highest share is given, when a label leaves it open."""
    return {
        f"{side}_pct": _two_places(share.pct), f"{side}_exceeds": share.exceeded,
        **({} if share.highest_pct is None else {f"{side}_highest_pct": _two_places(share.highest_pct)}),
        **({} if share.above_by is None else {f"{side}_above_by": _two_places(share.above_by)}),
    }


def _threshold(rule_id: str, label: str, limit: float, wanted: str,
               current: dict[str, int], wished: dict[str, Fraction], total: int) -> dict:
    return {
        "rule_id": rule_id, "label": label, "threshold_pct": _two_places(limit),
        **_side("current", Measured(*bounds(current.items(), wanted), total, limit)),
        **_side("target", Measured(*bounds(wished.items(), wanted), total, limit)),
    }


def _in_whole_cents(wished: dict[str, Fraction], total: int, changed: list[str]) -> dict[str, int]:
    """The targets as money that adds up to the total. Rounding leftovers go to the largest class that changed."""
    cents = {name: to_cents(amount / 100)[0] for name, amount in wished.items()}
    left = total - sum(cents.values())
    for name in sorted(changed, key=lambda n: (-wished[n], n)):
        step = max(left, -cents[name])  # Never below zero.
        cents[name] += step
        left -= step
    return cents


def compute(analysis: dict, request: ComparisonInput) -> dict:
    holdings = analysis["summary"]["holdings"]
    accounts = sorted({h["account_type"] for h in holdings})
    if request.scope != WHOLE_FILE:
        if request.scope not in accounts:
            raise ComparisonInvalid(f"This file has no “{request.scope}” holdings.")
        holdings = [h for h in holdings if h["account_type"] == request.scope]

    current: dict[str, int] = {}  # Cents per asset class.
    for holding in holdings:
        name, (cents, _) = tidy_label(holding["asset_class"]), to_cents(holding["market_value"])
        current[name] = current.get(name, 0) + cents
    total = sum(current.values())
    if total <= 0:
        raise ComparisonInvalid("The selected holdings have no market value to compare.")

    targets = {t.asset_class: t for t in request.targets}
    missing = [name for name in current if name not in targets]
    if missing:
        raise ComparisonInvalid(
            f"Enter a target for every asset class held: {', '.join(sorted(missing))}. Use 0 if the target is none."
        )
    # In cents: exact for a kept class, otherwise the typed share. The limits below are decided on these.
    wished = {name: Fraction(t.target_pct) * total / 100 for name, t in targets.items()}
    for name in (name for name, t in targets.items() if t.kept):
        held = Fraction(current.get(name, 0))
        if abs(wished[name] - held) * 10_000 >= total:
            raise ComparisonInvalid(f"{name} is marked as kept, but {targets[name].target_pct}% is not its share today.")
        wished[name] = held
    target_cents = _in_whole_cents(wished, total, [name for name, t in targets.items() if not t.kept])

    rows, moved = [], 0
    for name in sorted(targets, key=lambda n: (-current.get(n, 0), n)):
        value, change = current.get(name, 0), target_cents[name] - current.get(name, 0)
        moved += abs(change)
        current_pct = _two_places(percent(value, total))
        rows.append({
            "asset_class": name, "held": name in current,
            "current_value": _two_places(dollars(value)), "current_pct": current_pct,
            "target_pct": current_pct if targets[name].kept else _two_places(targets[name].target_pct),
            "target_value": _two_places(dollars(target_cents[name])),
            "difference_pp": _two_places(percent(change, total)), "difference_value": _two_places(dollars(change)),
        })

    # The review settings are defined for the whole file, not for a single account type.
    thresholds, settings = [], used_by(analysis["summary"])
    if request.scope == WHOLE_FILE:
        thresholds.append(_threshold("cash_drag", "Cash", settings.cash_max_pct, CASH, current, wished, total))
        if "Conservative" in (possible := analysis["risk"]["possible"]):
            label = "Equity (Conservative profile)" if len(possible) == 1 else "Equity, if Conservative applies"
            thresholds.append(_threshold("risk_tolerance_mismatch", label, settings.conservative_equity_max_pct,
                                         EQUITY, current, wished, total))
    return {
        "analysis_id": analysis["id"], "scope": request.scope, "scope_value": _two_places(dollars(total)),
        "holdings_in_scope": len(holdings), "available_scopes": accounts, "rows": rows,
        # Each dollar leaving one class arrives in another, so half the absolute changes.
        "reallocated_value": _two_places(dollars(moved // 2)), "reallocated_pct": _two_places(percent(moved // 2, total)),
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
