"""What a finding says to the client.

rules.py writes the sentence for the advisor: the share, the review threshold and what to confirm.
This module writes the client's from the same evidence, in plain words and without the threshold.
Both are stored with the finding, and a language model never sees or changes this one.

Findings stored before engine 0.3.0 have no text for a client. A report writes it from their
evidence, so it says "holding" where the older evidence does not say whether it is a company.
"""
from .classification import COMPANY
from .limits import one_decimal
from .wording import holding_name, listed


def _share(evidence: dict, prefix: str = "") -> str:
    """One decimal, because the sentence mentions no limit."""
    at_least = "at least " if f"{prefix}highest_pct" in evidence else ""
    return f"{at_least}{one_decimal(evidence[f'{prefix}weight_pct'])}%"


def _company(ev: dict) -> tuple[str, str]:
    company, name = ev.get("security_type") == COMPANY, ev.get("issuer") or ev["security_name"]
    if "issuer" not in ev:
        start = f"One {'company' if company else 'holding'}, {name}, makes up"
    elif company:
        start = f"One company, {holding_name(ev)}, makes up"
    else:
        start = f"Holdings issued by {holding_name(ev)} make up"
    return name, f"{start} {_share(ev)} of the portfolio. We would like to talk through how much depends on it."


def _sector(ev: dict) -> tuple[str, str]:
    sector = ev["sector"]
    inside_funds = f" Any {sector} holdings inside broader funds are not included." if "not_broken_down" in ev else ""
    return sector, f"{sector} holdings make up {_share(ev)} of the portfolio.{inside_funds}"


def _cash(ev: dict) -> tuple[str, str]:
    return "Cash", (f"Cash is {_share(ev)} of the portfolio. We would like to confirm what it is set aside for and "
                    "when you expect to need it.")


def _stocks(ev: dict) -> tuple[str, str]:
    return "Stocks", (f"Stocks make up {_share(ev, 'equity_')} of the portfolio. We would like to check that this still "
                      "fits how you answered the risk questions.")


def _loss(ev: dict) -> tuple[str, str]:
    name = ev["security_name"]
    return name, (f"{name}, in your {ev['account_type']} account, is worth ${abs(ev['unrealized_gain_loss']):,.2f} less "
                  "than its cost basis. You may want to include your tax professional when we discuss it.")


def _label(ev: dict) -> tuple[str, str]:
    tickers = ev["tickers"]
    kind = "kind of investment {} is" if len(tickers) == 1 else "kinds of investment {} are"
    return "Holdings to confirm", (f"The portfolio file does not say clearly what {kind.format(listed(tickers))}. "
                                   "We would like to confirm it.")


def _risk_answer(_ev: dict) -> tuple[str, str]:
    """Neither the answers nor where each one comes from: one of them may be the household's."""
    return "Risk answer to confirm", ("We have more than one answer on record about how you feel about risk. "
                                      "We would like to confirm which one applies.")


_WRITERS = {
    "concentration_single_holding": _company,
    "concentration_sector": _sector,
    "cash_drag": _cash,
    "risk_tolerance_mismatch": _stocks,
    "tax_review_taxable_loss": _loss,
    "classification_needed": _label,
    "risk_answer_conflict": _risk_answer,
}


def write(rule_id: str, evidence: dict) -> dict:
    title, message = _WRITERS[rule_id](evidence)
    return {"title": title, "message": message}


def for_client(flag: dict) -> dict:
    """The text stored with a finding, or written now for one that was stored without it."""
    return flag.get("client") or write(flag["rule_id"], flag["evidence"])
