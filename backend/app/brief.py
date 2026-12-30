"""Client Portfolio Review Brief generation.

Phase 2 ships a deterministic generator: every sentence is templated from
the stored analysis record (summary, flags, evidence, audit metadata) and
nothing else. No findings are invented and no new recommendations are added.

Pluggable design: `GENERATORS` maps a generator name to a callable taking
the stored analysis record and returning the sections dict. Phase 3B adds
the optional llm-v1 generator (see llm_brief.py), which drafts narrative
language only, is grounded on the same record, passes through the same
compliance guard, and falls back to deterministic-v1 on any failure.
Deterministic remains the default; no external API keys are required.
"""

from datetime import datetime, timezone

from . import compliance, risk
from .classification import FUND, NOT_BROKEN_DOWN, OUTSIDE, UNCLASSIFIED
from .ingestion import TO_CONFIRM
from .limits import pct_text
from .review_settings import ReviewSettings, used_by
from .wording import holding_name, listed, quoted, written_day

DEFAULT_GENERATOR = "deterministic-v1"

BRIEF_DISCLAIMER = (
    "Prepared for advisor review using synthetic data and deterministic rules only. "
    "Every review item in this brief maps to a rule ID and evidence from the uploaded "
    "file. This document is advisor-support material and is not tax, legal, or "
    "investment advice."
)

SECTION_ORDER = [
    "executive_summary",
    "portfolio_snapshot",
    "key_review_items",
    "advisor_talking_points",
    "client_discussion_questions",
    "follow_up_items",
    "evidence_table",
    "data_assumptions",
    "compliance_disclaimer",
]

SECTION_TITLES = {
    "executive_summary": "Executive Summary",
    "portfolio_snapshot": "Portfolio Snapshot",
    "key_review_items": "Key Review Items",
    "advisor_talking_points": "Advisor Talking Points",
    "client_discussion_questions": "Client Discussion Questions",
    "follow_up_items": "Follow-Up Items",
    "evidence_table": "Evidence Table",
    "data_assumptions": "Data Assumptions",
    "compliance_disclaimer": "Compliance Disclaimer",
}


def _money(value: float) -> str:
    # Sign before the currency symbol; a value that rounds to zero is never "-$0.00".
    amount = round(float(value), 2)
    return f"-${-amount:,.2f}" if amount < 0 else f"${abs(amount):,.2f}"


def _when(iso: str) -> str:
    """Readable UTC timestamp for documents; the stored record keeps full precision."""
    try:
        moment = datetime.fromisoformat(iso).astimezone(timezone.utc)
    except ValueError:
        return iso
    return f"{written_day(moment)} at {moment:%H:%M} UTC"


def _above(evidence: dict) -> str:
    return "above" if evidence.get("above_by") is None else f"{_money(evidence['above_by'])} above"


def _talking_point(flag: dict, settings: ReviewSettings) -> str:
    ev = flag["evidence"]
    rule_id = flag["rule_id"]
    if rule_id == "concentration_single_holding":
        return (
            f"Review position sizing for {holding_name(ev)}, which represents "
            f"{ev['weight_pct']}% of portfolio value, {_above(ev)} the "
            f"{pct_text(settings.single_company_max_pct)} review threshold."
        )
    if rule_id == "concentration_sector":
        return (
            f"Evaluate diversification across sectors: {ev['sector']} represents "
            f"{ev['weight_pct']}% of portfolio value, {_above(ev)} the "
            f"{pct_text(settings.sector_max_pct)} review threshold."
        )
    if rule_id == "cash_drag":
        return (
            f"Discuss whether the cash allocation of {ev['weight_pct']}% "
            f"({_money(ev['cash_market_value'])}) aligns with the client's goals and timeline."
        )
    if rule_id == "risk_tolerance_mismatch":
        return (
            f"Review whether the {ev['equity_weight_pct']}% equity allocation remains consistent "
            f"with the client's stated {ev['risk_tolerance']} risk tolerance."
        )
    if rule_id == "tax_review_taxable_loss":
        return (
            f"Consider a tax-related review of {ev['security_name']} ({ev['ticker']}) in the "
            f"{ev['account_type']} account, which shows an unrealized loss of "
            f"{_money(abs(ev['unrealized_gain_loss']))}."
        )
    if rule_id == "classification_needed":
        labels = list(dict.fromkeys([*ev.get("asset_classes", []), *ev.get("sectors", [])]))
        return (
            f"Confirm what {listed(ev['tickers'])} contain{'s' if len(ev['tickers']) == 1 else ''}. The file's "
            f"label{'' if len(labels) == 1 else 's'} {listed(quoted(labels))} "
            f"{'leaves' if len(labels) == 1 else 'leave'} a check undecided: {listed(ev['undecided_checks'])}."
        )
    if rule_id == risk.CONFLICT:
        told = f", and the household profile gives {ev['household_answer']}" if "household_answer" in ev else ""
        return f"Confirm the client's risk answer. The file gives {listed(ev['file_answers'])}{told}."
    return f"Review the item flagged by rule {rule_id}."


_DISCUSSION_QUESTIONS = {
    "concentration_single_holding": (
        "How comfortable are you with the portion of the portfolio held in a single position?"
    ),
    "concentration_sector": (
        "How do you feel about the portfolio's current level of exposure to a single sector?"
    ),
    "cash_drag": "Do you have near-term cash needs or planned expenses we should account for?",
    "risk_tolerance_mismatch": (
        "Has anything changed in your circumstances that we should reflect in your risk profile?"
    ),
    "tax_review_taxable_loss": (
        "Would you like to include your tax professional in a review of the taxable account positions?"
    ),
    "classification_needed": (
        "Do you have a recent statement or fund document that shows what these holdings invest in?"
    ),
    risk.CONFLICT: (
        "When you think about risk today, which describes you most closely: conservative, moderate or aggressive?"
    ),
}

_FOLLOW_UPS = {
    "concentration_single_holding": "Schedule a position-sizing review for each concentrated holding.",
    "concentration_sector": "Prepare a sector diversification comparison for the next meeting.",
    "cash_drag": "Confirm the client's target cash reserve and timeline.",
    "risk_tolerance_mismatch": "Revisit and re-document the client's risk tolerance questionnaire.",
    "tax_review_taxable_loss": (
        "Encourage review with a qualified tax professional before any tax-related decisions "
        "are considered."
    ),
    "classification_needed": (
        "Confirm the unclear labels with the custodian or the fund documents, correct the file and analyze it again."
    ),
    risk.CONFLICT: "Record which risk answer applies, and why, before preparing a client report.",
}

# How a finding's severity is written: as a review priority, which says when to look at it, not how bad it is.
PRIORITY = {"high": "High priority", "medium": "Medium priority", "info": "For information"}


def _reading_notes(summary: dict) -> list[str]:
    """How the checks read the file's own words. Older records do not say."""
    read = [(a["name"], a["counted_as"]) for a in summary["asset_allocation"] if a.get("counted_as", a["name"]) != a["name"]]
    counted: dict[str, list[str]] = {}
    for name, kind in read:
        counted.setdefault(kind, []).append(name)
    notes = [f"The checks count the file's label{'' if len(names) == 1 else 's'} {listed(quoted(names), 10)} as {kind.lower()}."
             for kind, names in counted.items() if kind != UNCLASSIFIED]
    if unknown := counted.get(UNCLASSIFIED):
        notes.append(f"The file's label{'' if len(unknown) == 1 else 's'} {listed(quoted(unknown), 10)} "
                     f"{'does' if len(unknown) == 1 else 'do'} not settle the asset class. The checks give a range instead of zero.")
    held = summary.get("holdings", [])
    if funds := sorted({h["ticker"] for h in held if h.get("type_source") == "name" and h["security_type"] == FUND}):
        notes.append(f"Read as funds from the security name, so left out of the single-company check: {listed(funds, 10)}.")
    if assumed := sorted({h["ticker"] for h in held if h.get("type_source") == "assumed"}):
        notes.append(f"The file gives no security type for {listed(assumed, 10)}, so "
                     f"{'it is' if len(assumed) == 1 else 'each is'} read as one holding, not a fund.")
    sectors = [(s["name"], s.get("counted_as")) for s in summary["sector_allocation"]]
    if skipped := [name for name, kind in sectors if kind in (NOT_BROKEN_DOWN, OUTSIDE)]:
        notes.append(f"The sector check covers recognized sectors, so it does not measure {listed(quoted(skipped), 10, 'or')}.")
    if unknown := [name for name, kind in sectors if kind == UNCLASSIFIED]:
        notes.append(f"{listed(quoted(unknown), 10)} {'is not a sector' if len(unknown) == 1 else 'are not sectors'} this review "
                     "recognizes. The sector check gives a range instead of zero.")
    return notes


def _risk_and_goals(analysis: dict) -> str:
    goals = "goals are" if len(analysis["summary"].get("client_goals", [])) > 1 else "goal is"
    goals, answer = f"the stated {goals} {analysis['client_goal']}.", analysis["risk_tolerance"]
    if answer == TO_CONFIRM:
        return f"The client's risk tolerance is still to be confirmed. {goals[0].upper()}{goals[1:]}"
    if confirmed_at := analysis["risk"]["confirmed_at"]:
        day = written_day(datetime.fromisoformat(confirmed_at))
        return f"The client's risk tolerance is {answer}, confirmed by the advisor on {day}, and {goals}"
    return f"The client's stated risk tolerance is {answer} and {goals}"


def _risk_note(analysis: dict) -> str | None:
    """Said only when the sources disagreed."""
    state = analysis["risk"]
    if analysis["risk_tolerance"] == TO_CONFIRM:
        now = "The client's risk tolerance is not confirmed, so this document leaves it open."
    elif state["confirmed_at"]:
        now = (f"The advisor confirmed the risk tolerance {analysis['risk_tolerance']} on "
               f"{written_day(datetime.fromisoformat(state['confirmed_at']))}.")
    else:
        return None
    return f"{now} The file itself gives {listed(risk.file_answers(state))}."


def is_current(brief: dict, analysis: dict) -> bool:
    """False once the client's risk answer has changed. Nothing else about an analysis can."""
    sections, note = brief["sections"], _risk_note(analysis)
    written = [item["message"] for item in sections["key_review_items"] if item["rule_id"] == risk.CONFLICT]
    return (sections["portfolio_snapshot"]["risk_tolerance"] == analysis["risk_tolerance"]
            and (note is None or note in sections["data_assumptions"])
            and written == [flag["message"] for flag in analysis["flags"] if flag["rule_id"] == risk.CONFLICT])


def _deterministic_brief(analysis: dict) -> dict:
    summary = analysis["summary"]
    flags = analysis["flags"]

    by_severity: dict[str, int] = {}
    for flag in flags:
        by_severity[flag["severity"]] = by_severity.get(flag["severity"], 0) + 1
    severity_text = ", ".join(
        f"{by_severity[sev]} {label.lower()}" for sev, label in PRIORITY.items() if sev in by_severity
    )
    items = "review item" if len(flags) == 1 else "review items"

    gain = summary["total_unrealized_gain_loss"]
    executive_summary = [
        (
            f"This brief was prepared for advisor review of portfolio file "
            f"'{analysis['source_name']}' (analysis #{analysis['id']}, engine "
            f"v{analysis['engine_version']}). Total portfolio value is "
            f"{_money(summary['total_market_value'])} across {summary['holdings_count']} holdings, "
            f"with an unrealized {'gain' if gain >= 0 else 'loss'} of {_money(abs(gain))}."
        ),
        _risk_and_goals(analysis),
        (
            f"Deterministic review rules identified {len(flags)} {items} ({severity_text}). "
            "Each item maps to a rule ID and evidence in the Evidence Table."
            if flags
            else "No deterministic review thresholds were exceeded for this portfolio."
        ),
    ]

    portfolio_snapshot = {
        "total_market_value": summary["total_market_value"],
        "total_cost_basis": summary["total_cost_basis"],
        "total_unrealized_gain_loss": summary["total_unrealized_gain_loss"],
        "holdings_count": summary["holdings_count"],
        "risk_tolerance": analysis["risk_tolerance"],
        "client_goal": analysis["client_goal"],
        "asset_allocation": summary["asset_allocation"],
        "sector_allocation": summary["sector_allocation"],
        "top_holdings": summary["top_holdings"],
    }

    key_review_items = [
        {
            "rule_id": f["rule_id"],
            "severity": f["severity"],
            "title": f["title"],
            "message": f["message"],
        }
        for f in flags
    ]

    fired_rule_ids = []
    for f in flags:
        if f["rule_id"] not in fired_rule_ids:
            fired_rule_ids.append(f["rule_id"])

    settings = used_by(summary)
    talking_points = [_talking_point(f, settings) for f in flags] or [
        "Review the portfolio snapshot with the client and confirm it still reflects their goals."
    ]

    questions = [_DISCUSSION_QUESTIONS[rid] for rid in fired_rule_ids if rid in _DISCUSSION_QUESTIONS]
    questions.append("Have your goals or time horizon changed since our last review?")

    follow_ups = [_FOLLOW_UPS[rid] for rid in fired_rule_ids if rid in _FOLLOW_UPS]
    follow_ups.append("Document today's discussion and any decisions in the client file.")

    evidence_table = [
        {
            "rule_id": f["rule_id"],
            "severity": f["severity"],
            "threshold": f["threshold"],
            "evidence": f["evidence"],
        }
        for f in flags
    ]

    data_assumptions = [
        "Synthetic sample data only; no real client data, brokerage connections, or market data feeds.",
        f"All figures come solely from the uploaded file (SHA-256 {analysis['file_sha256']}).",
        f"Analysis was computed on {_when(analysis['created_at'])} with engine v{analysis['engine_version']}.",
        "Percentages are computed against total portfolio market value as reported in the file.",
        *([note] if (note := _risk_note(analysis)) else []),
        *_reading_notes(summary),
        f"Review settings: {settings.in_words()}. AdvisorLens chose them to prompt a conversation. They are not "
        "rules of finance.",
        "Tax review considerations are limited to taxable accounts; retirement accounts are "
        "excluded by a compliance guardrail.",
    ]

    return {
        "executive_summary": executive_summary,
        "portfolio_snapshot": portfolio_snapshot,
        "key_review_items": key_review_items,
        "advisor_talking_points": talking_points,
        "client_discussion_questions": questions,
        "follow_up_items": follow_ups,
        "evidence_table": evidence_table,
        "data_assumptions": data_assumptions,
        "compliance_disclaimer": BRIEF_DISCLAIMER,
    }


def _llm_generator(analysis: dict) -> dict:
    """llm-v1: LLM-drafted narrative grounded in the stored analysis record.

    Lazy imports keep module dependencies one-directional (llm_brief imports
    the deterministic generator from this module).
    """
    from . import llm, llm_brief

    provider = llm.get_provider(llm.LLMConfig.from_env())
    return llm_brief.generate_llm_sections(analysis, provider)


GENERATORS = {
    "deterministic-v1": _deterministic_brief,
    "llm-v1": _llm_generator,
}

FALLBACK_GENERATOR = "deterministic-fallback-after-llm-failure"


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk_strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk_strings(v)


def resolve_generator(requested: str | None = None) -> str:
    """Deterministic stays the default. llm-v1 runs only when explicitly
    requested per call or via ADVISORLENS_BRIEF_GENERATOR — never merely
    because LLM credentials happen to be configured."""
    import os

    if requested:
        return requested
    env = os.environ.get("ADVISORLENS_BRIEF_GENERATOR", "").strip()
    if env:
        return env
    return DEFAULT_GENERATOR


def generate_brief(analysis: dict, generator: str | None = None) -> dict:
    """Build a brief from a stored analysis record and compliance-check every string.

    The llm-v1 path falls back safely to the deterministic sections on any
    provider, parsing, validation, or compliance failure; the resulting brief
    is marked deterministic-fallback-after-llm-failure with the reason kept
    in generator_metadata (no prompts or secrets are stored — prompt version
    only).
    """
    name = resolve_generator(generator)
    if name not in GENERATORS:
        raise KeyError(name)

    metadata: dict = {
        "requested_generator": name,
        "provider": None,
        "model": None,
        "prompt_version": None,
        "validation_status": "not_attempted",
        "fallback_reason": None,
    }

    if name == "llm-v1":
        from . import llm, llm_brief

        config = llm.LLMConfig.from_env()
        metadata.update(
            provider=config.provider,
            model=config.model,
            prompt_version=llm_brief.PROMPT_VERSION,
        )
        try:
            sections = GENERATORS[name](analysis)
            metadata["validation_status"] = "passed"
            final_name = "llm-v1"
        except (llm.LLMProviderError, llm_brief.LLMBriefError) as exc:
            sections = _deterministic_brief(analysis)
            metadata["validation_status"] = "failed"
            metadata["fallback_reason"] = str(exc)
            final_name = FALLBACK_GENERATOR
    else:
        sections = GENERATORS[name](analysis)
        final_name = name

    names = compliance.names_in_analysis(analysis)
    for text in _walk_strings(sections):
        compliance.assert_compliant_text(text, context="brief", names=names)
    return {
        "analysis_id": analysis["id"],
        "source_name": analysis["source_name"],
        "generator": final_name,
        "generator_metadata": metadata,
        "engine_version": analysis["engine_version"],  # The one that made the figures and findings.
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sections": sections,
    }


# --- Rendering -------------------------------------------------------------


def _meta_model_line(brief: dict) -> str | None:
    """Model/provider line for report headers; None for deterministic briefs
    and for records stored before generator_metadata existed."""
    metadata = brief.get("generator_metadata") or {}
    if not metadata.get("model"):
        return None
    provider = metadata.get("provider")
    return f"{metadata['model']} ({provider})" if provider else str(metadata["model"])


def _evidence_lines(evidence: dict) -> list[str]:
    return [f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in evidence.items()]


def brief_to_markdown(brief: dict) -> str:
    s = brief["sections"]
    snap = s["portfolio_snapshot"]
    lines: list[str] = [
        "# Client Portfolio Review Brief",
        "",
        "| | |",
        "|---|---|",
        f"| **Analysis ID** | {brief['analysis_id']} |",
        f"| **Source file** | {brief['source_name']} |",
        f"| **Generated** | {_when(brief['generated_at'])} |",
        f"| **Engine version** | {brief['engine_version']} |",
        f"| **Generator** | {brief['generator']} |",
        *(
            [f"| **Model** | {_meta_model_line(brief)} |"]
            if _meta_model_line(brief)
            else []
        ),
        "",
        "---",
        "",
        f"## {SECTION_TITLES['executive_summary']}",
        "",
        *s["executive_summary"],
        "",
        f"## {SECTION_TITLES['portfolio_snapshot']}",
        "",
        f"- **Total market value:** {_money(snap['total_market_value'])}",
        f"- **Total cost basis:** {_money(snap['total_cost_basis'])}",
        f"- **Unrealized gain/loss:** {_money(snap['total_unrealized_gain_loss'])}",
        f"- **Holdings:** {snap['holdings_count']}",
        f"- **Risk tolerance:** {snap['risk_tolerance']} · **Goal:** {snap['client_goal']}",
        "",
        "### Asset allocation",
        "",
        "| Asset class | Value | Weight |",
        "|---|---:|---:|",
        *[
            f"| {a['name']} | {_money(a['market_value'])} | {a['weight_pct']}% |"
            for a in snap["asset_allocation"]
        ],
        "",
        "### Sector allocation",
        "",
        "| Sector | Value | Weight |",
        "|---|---:|---:|",
        *[
            f"| {a['name']} | {_money(a['market_value'])} | {a['weight_pct']}% |"
            for a in snap["sector_allocation"]
        ],
        "",
        "### Top holdings",
        "",
        "| Ticker | Name | Value | Weight | Unrealized G/L |",
        "|---|---|---:|---:|---:|",
        *[
            f"| {h['ticker']} | {h['security_name']} | {_money(h['market_value'])} | "
            f"{h['weight_pct']}% | {_money(h['unrealized_gain_loss'])} |"
            for h in snap["top_holdings"]
        ],
        "",
        "---",
        "",
        f"## {SECTION_TITLES['key_review_items']}",
        "",
    ]
    if s["key_review_items"]:
        for i, item in enumerate(s["key_review_items"]):
            if i > 0:
                lines.append("")
            lines += [
                f"### {item['title']}",
                "",
                f"*{PRIORITY[item['severity']]} · Rule: `{item['rule_id']}`*",
                "",
                item["message"],
            ]
        lines.append("")
    else:
        lines += ["No review thresholds were exceeded for this portfolio.", ""]

    lines.append("---")
    lines.append("")
    for key in ("advisor_talking_points", "client_discussion_questions", "follow_up_items"):
        lines += [f"## {SECTION_TITLES[key]}", ""]
        lines += [f"- {entry}" for entry in s[key]]
        lines += [""]

    lines += ["---", "", f"## {SECTION_TITLES['evidence_table']}", ""]
    if s["evidence_table"]:
        for row in s["evidence_table"]:
            lines += [
                f"**`{row['rule_id']}`** · {PRIORITY[row['severity']].lower()} · "
                f"threshold: {row['threshold']}",
                "",
            ]
            lines += [f"- {line}" for line in _evidence_lines(row["evidence"])]
            lines.append("")
    else:
        lines += ["No rules fired; there is no evidence to report.", ""]

    lines += ["---", "", f"## {SECTION_TITLES['data_assumptions']}", ""]
    lines += [f"- {entry}" for entry in s["data_assumptions"]]
    lines += [
        "",
        "---",
        "",
        f"## {SECTION_TITLES['compliance_disclaimer']}",
        "",
        s["compliance_disclaimer"],
        "",
    ]
    return "\n".join(lines)


_HTML_STYLE = """
  :root { color-scheme: light; }
  body { font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; font-size: 15px; color: #1e293b;
         max-width: 820px; margin: 2.5rem auto; padding: 0 2rem 3rem; line-height: 1.55;
         overflow-wrap: anywhere; }  /* File names and fingerprints are longer than a phone is wide. */
  table { overflow-wrap: normal; }
  h1 { font-size: 1.9rem; line-height: 1.15; letter-spacing: -.02em; color: #0f172a; margin: 0 0 .3rem; }
  .report-meta { border-top: 3px solid #115e59; border-bottom: 1px solid #cbd5e1;
                 padding: .8rem 0; margin: 1rem 0 1.8rem; font-size: .8rem;
                 color: #475569; display: grid; grid-template-columns: auto 1fr;
                 column-gap: 1.2rem; row-gap: .2rem; }
  .report-meta dt { font-weight: 600; color: #0f172a; }
  .report-meta dd { margin: 0; }
  h2 { font-size: 1.15rem; margin-top: 2rem; margin-bottom: .7rem; color: #0f172a;
       border-bottom: 1px solid #cbd5e1; padding-bottom: .3rem; }
  h3 { font-size: .98rem; color: #0f172a; margin-top: 1.2rem; margin-bottom: .4rem; }
  p { margin: .5rem 0; }
  ul { margin: .5rem 0; padding-left: 1.2rem; }
  li { margin: .25rem 0; }
  table { border-collapse: collapse; width: 100%; margin: .5rem 0 1.2rem; font-size: .85rem; }
  th, td { border-bottom: 1px solid #e2e8f0; padding: .4rem .5rem; text-align: left;
           vertical-align: top; }
  th { border-bottom: 1px solid #94a3b8; color: #475569; font-weight: 600; }
  .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .bar { width: 38%; vertical-align: middle; }
  .bar span { display: block; height: 8px; border-radius: 0 3px 3px 0; background: #0f766e; }
  .evidence-item { border: 1px solid #e2e8f0; border-radius: 6px; padding: .6rem .8rem;
                    margin: 0 0 .7rem; }
  .evidence-item h4 { margin: 0 0 .3rem; font-size: .84rem; }
  .evidence-item ul { margin: .3rem 0 0; font-family: ui-monospace, Menlo, monospace;
                       font-size: .76rem; color: #475569; columns: 2; }
  .evidence-item li { margin: .1rem 0; break-inside: avoid; }
  .review-item { border-left: 3px solid #cbd5e1; padding: 0 0 0 .9rem; margin: 1rem 0; }
  .review-item h3 { margin-top: 0; }
  .review-item.sev-high { border-left-color: #9b2c2c; }
  .review-item.sev-medium { border-left-color: #975a16; }
  .review-item.sev-info { border-left-color: #2b6cb0; }
  .severity-label-high { color: #9b2c2c; font-weight: bold; }
  .severity-label-medium { color: #975a16; font-weight: bold; }
  .severity-label-info { color: #2b6cb0; font-weight: bold; }
  .disclaimer { border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 6px;
                padding: .8rem 1rem; font-size: .82rem; margin-top: .8rem; }
  code { background: #f1f5f9; padding: .1rem .3rem; border-radius: 3px; font-size: .82em; font-weight: 400; }
  @media screen and (max-width: 600px) {
    body { margin-top: 1.25rem; padding: 0 1rem 2rem; }
    table { font-size: .8rem; }
    th, td { padding: .4rem .3rem; }
    th.num { white-space: normal; }
    table.wide { display: block; overflow-x: auto; }  /* A phone scrolls the table, not the page. */
    .evidence-item ul { columns: 1; }
  }
  @media print {
    body { font-size: 13px; margin: 0; max-width: none; padding: 0; }
    @page { margin: 0.6in; }
    h2 { margin-top: 1.5rem; }
    h2, h3 { page-break-after: avoid; }
    h3, .evidence-item, .review-item, tr, .report-meta, .disclaimer {
      page-break-inside: avoid;
    }
    table { page-break-inside: auto; }
    table.short { page-break-inside: avoid; }
    thead { display: table-header-group; }
    a { color: inherit; text-decoration: none; }
  }
"""


def _esc(text) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _html_alloc_table(rows: list[dict], label: str) -> str:
    body = "".join(
        f"<tr><td>{_esc(r['name'])}</td><td class='num'>{_money(r['market_value'])}</td>"
        f"<td class='num'>{r['weight_pct']}%</td>"
        f"<td class='bar'><span style='width:{max(0.5, min(float(r['weight_pct']), 100)):.2f}%'></span></td></tr>"
        for r in rows
    )
    return (
        f"<h3>{_esc(label)}</h3><table class='short'>"
        "<thead><tr><th>Name</th><th class='num'>Value</th><th class='num'>Weight</th><th></th></tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )


def brief_to_html(brief: dict) -> str:
    s = brief["sections"]
    snap = s["portfolio_snapshot"]

    parts: list[str] = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>Client Portfolio Review Brief — {_esc(brief['source_name'])}</title>",
        f"<style>{_HTML_STYLE}</style></head><body>",
        "<h1>Client Portfolio Review Brief</h1>",
        "<dl class='report-meta'>",
        f"<dt>Analysis ID</dt><dd>{brief['analysis_id']}</dd>",
        f"<dt>Source file</dt><dd>{_esc(brief['source_name'])}</dd>",
        f"<dt>Generated</dt><dd>{_esc(_when(brief['generated_at']))}</dd>",
        f"<dt>Engine version</dt><dd>{_esc(brief['engine_version'])}</dd>",
        f"<dt>Generator</dt><dd>{_esc(brief['generator'])}</dd>",
        *(
            [f"<dt>Model</dt><dd>{_esc(_meta_model_line(brief))}</dd>"]
            if _meta_model_line(brief)
            else []
        ),
        "</dl>",
        f"<h2>{SECTION_TITLES['executive_summary']}</h2>",
        *[f"<p>{_esc(p)}</p>" for p in s["executive_summary"]],
        f"<h2>{SECTION_TITLES['portfolio_snapshot']}</h2>",
        "<ul>",
        f"<li>Total market value: {_money(snap['total_market_value'])}</li>",
        f"<li>Total cost basis: {_money(snap['total_cost_basis'])}</li>",
        f"<li>Unrealized gain/loss: {_money(snap['total_unrealized_gain_loss'])}</li>",
        f"<li>Holdings: {snap['holdings_count']}</li>",
        f"<li>Risk tolerance: {_esc(snap['risk_tolerance'])} · Goal: {_esc(snap['client_goal'])}</li>",
        "</ul>",
        _html_alloc_table(snap["asset_allocation"], "Asset allocation"),
        _html_alloc_table(snap["sector_allocation"], "Sector allocation"),
        "<h3>Top holdings</h3><table class='short wide'>"
        "<thead><tr><th>Ticker</th><th>Name</th><th class='num'>Value</th>"
        "<th class='num'>Weight</th><th class='num'>Unrealized G/L</th></tr></thead><tbody>",
        *[
            f"<tr><td>{_esc(h['ticker'])}</td><td>{_esc(h['security_name'])}</td>"
            f"<td class='num'>{_money(h['market_value'])}</td><td class='num'>{h['weight_pct']}%</td>"
            f"<td class='num'>{_money(h['unrealized_gain_loss'])}</td></tr>"
            for h in snap["top_holdings"]
        ],
        "</tbody></table>",
        f"<h2>{SECTION_TITLES['key_review_items']}</h2>",
    ]
    if s["key_review_items"]:
        for item in s["key_review_items"]:
            parts += [
                f"<div class='review-item sev-{_esc(item['severity'])}'>",
                f"<h3>{_esc(item['title'])} <span class='severity-label-{_esc(item['severity'])}'>"
                f"{PRIORITY[item['severity']]}</span> <code>{_esc(item['rule_id'])}</code></h3>",
                f"<p>{_esc(item['message'])}</p>",
                "</div>",
            ]
    else:
        parts.append("<p>No review thresholds were exceeded for this portfolio.</p>")

    for key in ("advisor_talking_points", "client_discussion_questions", "follow_up_items"):
        parts.append(f"<h2>{SECTION_TITLES[key]}</h2><ul>")
        parts += [f"<li>{_esc(entry)}</li>" for entry in s[key]]
        parts.append("</ul>")

    parts.append(f"<h2>{SECTION_TITLES['evidence_table']}</h2>")
    if s["evidence_table"]:
        for row in s["evidence_table"]:
            evidence_items = "".join(
                f"<li>{_esc(line)}</li>" for line in _evidence_lines(row["evidence"])
            )
            parts += [
                "<div class='evidence-item'>",
                f"<h4><code>{_esc(row['rule_id'])}</code> · {PRIORITY[row['severity']].lower()} · "
                f"threshold: {_esc(row['threshold'])}</h4>",
                f"<ul>{evidence_items}</ul>",
                "</div>",
            ]
    else:
        parts.append("<p>No rules fired; there is no evidence to report.</p>")

    parts.append(f"<h2>{SECTION_TITLES['data_assumptions']}</h2><ul>")
    parts += [f"<li>{_esc(entry)}</li>" for entry in s["data_assumptions"]]
    parts += [
        "</ul>",
        f"<h2>{SECTION_TITLES['compliance_disclaimer']}</h2>",
        f"<p class='disclaimer'>{_esc(s['compliance_disclaimer'])}</p>",
        "</body></html>",
    ]
    return "".join(parts)
