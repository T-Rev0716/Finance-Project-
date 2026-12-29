"""The client's risk answer: the file's, the household's, and the one the advisor confirmed.

The rows of a file can disagree, and so can the file and the household profile attached to it. The
app never picks between two answers. Until the advisor confirms one, every page says it is open and
the one check that depends on it, equity for a Conservative client, stays undecided.

Nothing here is stored. in_force() works it out each time an analysis is read, from the file's
answers, the attached household snapshot and the advisor's latest review of the conflict. So every
page tells the same story, and the stored analysis is never rewritten.
"""
import hashlib
import json
from datetime import date

from . import rules
from .ingestion import RISK_ANSWERS, TO_CONFIRM
from .limits import Measured, shown, to_cents
from .review_settings import used_by
from .wording import counted, listed, written_day

CONFLICT, MISMATCH, LABEL = "risk_answer_conflict", "risk_tolerance_mismatch", "classification_needed"

# For a client's own document. They reveal neither the answers nor where each one comes from.
CLIENT_TITLE = "Risk answer to confirm"
CLIENT_SENTENCE = ("We have more than one answer on record about how you feel about risk. "
                   "We would like to confirm which one applies.")

_FIRST_ROW_ONLY = "Multiple risk_tolerance values"  # Before engine 0.3.0 a file kept only its first row's answer.


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


def _stored_ids(analysis: dict) -> list[str]:
    # The index distinguishes even identical findings. Stored findings never change, so neither do these.
    return [_digest([analysis["id"], index, flag]) for index, flag in enumerate(analysis["flags"])]


def _worked_out(analysis_id: int, flag: dict) -> dict:
    """A finding that is not stored. Its identity does not depend on its wording, which can change."""
    return {"finding_id": _digest([analysis_id, flag["rule_id"]]), "flag": flag, "in_force": True, "set_aside": None}


def conflict_id(analysis_id: int) -> str:
    return _digest([analysis_id, CONFLICT])


def household_answer(written: str | None) -> str | None:
    """The answer in a household profile, which writes it in lower case, or None when it is unknown."""
    answer = (written or "").title()
    return answer if answer in RISK_ANSWERS else None


def file_answers(state: dict) -> list[str]:
    """Conservative (8 rows), Moderate (1 row)."""
    if not state["file_complete"]:
        return [f"{state['file'][0]['answer']} (first row)", "at least one other answer that was not recorded"]
    return [f"{a['answer']} ({counted(a['rows'], 'row')})" if a["rows"] else a["answer"] for a in state["file"]]


def is_disputed(stored: str, household: str | None, warnings_json: str) -> bool:
    """Whether the sources disagree, from the stored columns alone. For lists."""
    return (stored == TO_CONFIRM or household_answer(household) not in (None, stored)
            or _FIRST_ROW_ONLY in warnings_json)


def in_force(analysis: dict, household: dict | None, review: dict | None) -> dict:
    """The stored analysis as it stands today.

    household is the attached snapshot, review the latest one of the conflict. Adds risk, with what
    each source says, and findings: all of them, with their ids and whether they count now.
    """
    summary, profile = analysis["summary"], household["profile"] if household else {}
    file = summary.get("risk_answers") or [{"answer": analysis["risk_tolerance"], "rows": None}]
    complete = not any(w.startswith(_FIRST_ROW_ONLY) for w in analysis["warnings"])
    told = household_answer(profile.get("risk_tolerance"))
    given = {a["answer"] for a in file} | {told}
    possible = [answer for answer in RISK_ANSWERS if answer in given or not complete]
    disputed = len(possible) > 1
    confirmed = review["risk_answer"] if disputed and review and review["status"] == "resolved" else None
    state = {
        "possible": [confirmed] if confirmed else possible,
        "file": file,
        "file_complete": complete,
        "household": household and {
            "answer": told, "name": profile["name"], "version": household["version"],
            "as_of": profile["as_of"], "capacity_notes": profile.get("risk_capacity_notes", "")},
        "confirmed_at": review["updated_at"] if confirmed else None,
    }
    findings = [{"finding_id": finding_id, "flag": flag, "in_force": True, "set_aside": None}
                for finding_id, flag in zip(_stored_ids(analysis), analysis["flags"])]
    if disputed:
        summary, findings = _apply(analysis["id"], summary, findings, state, possible, confirmed)
    return {
        **analysis,
        "risk_tolerance": TO_CONFIRM if disputed and not confirmed else state["possible"][0],
        "summary": summary,
        "warnings": [w for w in analysis["warnings"] if not w.startswith(_FIRST_ROW_ONLY)],
        "flags": [f["flag"] for f in findings if f["in_force"]],
        "risk": state,
        "findings": findings,
    }


def _apply(analysis_id: int, summary: dict, findings: list[dict], state: dict, given: list[str],
           confirmed: str | None) -> tuple[dict, list[dict]]:
    """The equity check, and every finding that depends on it, for the answers still possible."""
    by_class = [(a["name"], to_cents(a["market_value"])[0]) for a in summary["asset_allocation"]]
    equity = rules.equity_share(by_class, used_by(summary))
    check = rules.equity_check(equity, state["possible"])
    checks = [check if c["rule_id"] == MISMATCH else c for c in summary.get("rule_checks", [check])]
    if "rule_checks" in summary:  # Older records have none.
        summary = {**summary, "rule_checks": checks}
    stored = {f["flag"]["rule_id"]: f for f in findings}  # Each of the two below is raised at most once.

    mismatch = stored.get(MISMATCH)
    if mismatch is None and equity.exceeded:
        mismatch = _worked_out(analysis_id, rules.equity_mismatch(equity)[0].to_dict())
        findings.append(mismatch)
    if mismatch and state["possible"] != ["Conservative"]:
        mismatch.update(in_force=False, set_aside=_not_needed(confirmed) if confirmed else
                        "Set aside until the risk answer is confirmed. It applies only to a Conservative answer.")

    # Whether a label leaves a check undecided depends on which checks apply.
    holdings = [{**h, "market_value_cents": to_cents(h["market_value"])[0]} for h in summary["holdings"]]
    label, now = stored.get(LABEL), [flag.to_dict() for flag in rules.labels_to_confirm(holdings, checks)]
    if label and now:
        label["flag"] = now[0]
    elif label:
        label.update(in_force=False, set_aside=_not_needed(confirmed))
    else:
        findings += [_worked_out(analysis_id, flag) for flag in now]

    conflict = _worked_out(analysis_id, _conflict(state, given, confirmed, equity))
    conflict["in_force"] = not confirmed
    return summary, sorted([conflict, *findings], key=_position)


def _not_needed(confirmed: str) -> str:
    return f"{confirmed} was confirmed, so this finding does not apply."


def _position(finding: dict) -> tuple:
    """The order the rules use, with the conflict ahead of findings of the same severity."""
    severity, *rest = rules.position(finding["flag"])
    return (severity, finding["flag"]["rule_id"] != CONFLICT, *rest)


def _conflict(state: dict, given: list[str], confirmed: str | None, equity: Measured) -> dict:
    told, check = state["household"], rules.equity_check(equity, given)
    names = f": {listed(given, last='or')}" if state["file_complete"] else ""
    return {
        "rule_id": CONFLICT,
        "severity": "high" if check["status"] == "undetermined" else "medium",
        "title": f"Risk answer confirmed: {confirmed}" if confirmed else f"Risk answer to confirm{names}",
        "message": f"{_sources(state)} " + (
            f"The advisor confirmed {confirmed}, and every page now uses it." if confirmed
            else f"{_at_stake(equity, check)} Confirm which answer applies."),
        "threshold": "every source gives the same risk answer",
        "evidence": {
            "file_answers": file_answers(state),
            **({"household_answer": told["answer"], "household_as_of": told["as_of"]} if told and told["answer"] else {}),
            "equity_weight_pct": equity.pct,
            **({} if equity.highest_pct is None else {"equity_highest_pct": equity.highest_pct}),
        },
    }


def _sources(state: dict) -> str:
    file, told = state["file"], state["household"]
    household = ""
    if told and told["answer"]:
        as_of = written_day(date.fromisoformat(told["as_of"]))
        household = f"household profile (version {told['version']}, as of {as_of}) says {told['answer']}"
    if not state["file_complete"]:
        text = ("This file gives more than one risk answer. The version that analyzed it kept only the first row's: "
                f"{file[0]['answer']}.")
    elif len(file) == 1:
        return f"The file says {file[0]['answer']}, but the {household}."
    else:
        text = f"This file gives {'two' if len(file) == 2 else 'three'} risk answers: {listed(file_answers(state))}."
    return f"{text} The {household}." if household else text


def _at_stake(equity: Measured, check: dict) -> str:
    """What the open answer changes."""
    threshold = f"the {equity.limit} review threshold used for a Conservative answer"
    highest = "" if equity.highest_pct is None else shown(equity.highest_pct, equity.limit_pct)
    if check["status"] == "undetermined":
        stocks = (f"{equity.share} of the portfolio, {equity.above} {threshold}" if equity.exceeded else
                  f"{shown(equity.pct, equity.limit_pct)} to {highest} of the portfolio, against {threshold}")
        return f"The equity check has not been decided: stocks are {stocks}."
    return (f"Stocks are {f'at most {highest}' if highest else equity.share} of the portfolio, within {threshold}, "
            if check["status"] == "within" else "No check depends on which one applies, "
            ) + "but the brief and a client report cannot state a risk tolerance until it is confirmed."
