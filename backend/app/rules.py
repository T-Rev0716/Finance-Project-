"""Deterministic portfolio review rules.

Each rule returns zero or more Flags. Every flag carries:
- rule_id and the exact threshold that was applied,
- evidence: the uploaded-data values that triggered it,
so every finding traces back to the CSV and a deterministic rule.

All messages use advisor-support language (review, evaluate, consider,
may indicate) and are checked by the compliance guard before returning.
"""

from dataclasses import dataclass, field, asdict

from . import compliance
from .classification import CASH, EQUITY, UNCLASSIFIED, bounds, could_be, exposure
from .ingestion import Portfolio
from .limits import above, dollars, exceeds, hidden_excess, outcome, percent
from .wording import listed, quoted

# Thresholds, in percent of total portfolio market value.
SINGLE_HOLDING_MAX_PCT = 20.0
SECTOR_MAX_PCT = 35.0
CASH_DRAG_MIN_PCT = 10.0
CONSERVATIVE_EQUITY_MAX_PCT = 60.0


@dataclass
class Flag:
    rule_id: str
    severity: str  # "high" | "medium" | "info"
    title: str
    message: str
    threshold: str
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _total(portfolio: Portfolio) -> int:
    return int(portfolio.holdings["market_value_cents"].sum())


def _class_cents(portfolio: Portfolio, wanted: str) -> tuple[int, int]:
    """Lowest and highest cents that can belong to one asset class. They differ when a label leaves it open."""
    df = portfolio.holdings
    low, high = bounds(zip(df["asset_class"], df["market_value_cents"]), wanted)
    return int(low), int(high)


def _non_cash(portfolio: Portfolio):
    """Holdings under the concentration limits. Only a label that surely means cash is exempt."""
    df = portfolio.holdings
    return df[df["asset_class"].map(exposure) != CASH]


def _non_cash_cents(portfolio: Portfolio, column: str) -> dict[str, int]:
    """Cents per ticker or sector, largest first and then by name."""
    groups = _non_cash(portfolio).groupby(column)["market_value_cents"].sum()
    return {str(name): int(cents) for name, cents in sorted(groups.items(), key=lambda item: (-item[1], item[0]))}


def _at_least(low: int, high: int) -> str:
    return "at least " if high > low else ""


def _weight(value: int, total: int, limit: float) -> dict:
    """Evidence shared by the weight rules. above_by appears when rounding hides the excess."""
    hidden = hidden_excess(value, total, limit)
    return {"portfolio_total": dollars(total), "weight_pct": percent(value, total),
            **({} if hidden is None else {"above_by": hidden})}


def rule_single_holding_concentration(portfolio: Portfolio) -> list[Flag]:
    """Any single non-cash holding above 20% of total portfolio value."""
    df = portfolio.holdings
    total, limit = _total(portfolio), SINGLE_HOLDING_MAX_PCT

    flags = []
    for ticker, value in _non_cash_cents(portfolio, "ticker").items():
        if exceeds(value, total, limit):
            name = str(df.loc[df["ticker"] == ticker, "security_name"].iloc[0])
            weight = _weight(value, total, limit)
            flags.append(
                Flag(
                    rule_id="concentration_single_holding",
                    severity="high",
                    title=f"Concentration review: {ticker}",
                    message=(
                        f"{name} ({ticker}) represents {weight['weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the "
                        f"{limit}% single-holding review threshold. This may "
                        "indicate concentration risk; consider reviewing position sizing with the client."
                    ),
                    threshold=f"single holding > {limit}% of portfolio",
                    evidence={
                        "ticker": ticker,
                        "security_name": name,
                        "market_value": dollars(value),
                        **weight,
                    },
                )
            )
    return flags


def rule_sector_concentration(portfolio: Portfolio) -> list[Flag]:
    """Any non-cash sector above 35% of total portfolio value."""
    df = _non_cash(portfolio)
    total, limit = _total(portfolio), SECTOR_MAX_PCT

    flags = []
    for sector, value in _non_cash_cents(portfolio, "sector").items():
        if exceeds(value, total, limit):
            weight = _weight(value, total, limit)
            flags.append(
                Flag(
                    rule_id="concentration_sector",
                    severity="medium",
                    title=f"Sector concentration review: {sector}",
                    message=(
                        f"The {sector} sector represents {weight['weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the "
                        f"{limit}% sector review threshold. This may indicate sector "
                        "concentration; consider evaluating diversification across sectors."
                    ),
                    threshold=f"sector > {limit}% of portfolio",
                    evidence={
                        "sector": sector,
                        "market_value": dollars(value),
                        **weight,
                        "tickers": sorted(df.loc[df["sector"] == sector, "ticker"].unique().tolist()),
                    },
                )
            )
    return flags


def rule_cash_drag(portfolio: Portfolio) -> list[Flag]:
    """Cash above 10% of total portfolio value."""
    total, limit = _total(portfolio), CASH_DRAG_MIN_PCT
    cash, highest = _class_cents(portfolio, CASH)
    if not exceeds(cash, total, limit):
        return []
    weight = _weight(cash, total, limit)
    return [
        Flag(
            rule_id="cash_drag",
            severity="medium",
            title="Cash allocation review",
            message=(
                f"Cash represents {_at_least(cash, highest)}{weight['weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the "
                f"{limit}% review threshold. This may indicate cash drag; "
                "consider reviewing whether the cash level aligns with the client's goals and timeline."
            ),
            threshold=f"cash > {limit}% of portfolio",
            evidence={
                "cash_market_value": dollars(cash),
                **weight,
            },
        )
    ]


def rule_risk_tolerance_mismatch(portfolio: Portfolio) -> list[Flag]:
    """Conservative risk tolerance combined with a high equity allocation."""
    if portfolio.risk_tolerance != "Conservative":
        return []
    total, limit = _total(portfolio), CONSERVATIVE_EQUITY_MAX_PCT
    equity, highest = _class_cents(portfolio, EQUITY)
    if not exceeds(equity, total, limit):
        return []
    weight = _weight(equity, total, limit)
    weight["equity_weight_pct"] = weight.pop("weight_pct")
    return [
        Flag(
            rule_id="risk_tolerance_mismatch",
            severity="high",
            title="Risk tolerance alignment review",
            message=(
                f"The client's stated risk tolerance is Conservative, but equities represent "
                f"{_at_least(equity, highest)}{weight['equity_weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the {limit}% "
                "review threshold for conservative profiles. This may indicate a mismatch between the "
                "portfolio and the client's risk profile; consider discussing whether the allocation "
                "profile remains aligned with the client's stated risk tolerance."
            ),
            threshold=f"risk_tolerance == Conservative and equity > {limit}% of portfolio",
            evidence={
                "risk_tolerance": portfolio.risk_tolerance,
                "equity_market_value": dollars(equity),
                **weight,
            },
        )
    ]


def rule_taxable_unrealized_loss(portfolio: Portfolio) -> list[Flag]:
    """Unrealized losses held in taxable accounts only.

    Compliance guardrail: retirement accounts are explicitly excluded —
    realized losses inside tax-advantaged accounts are not deductible, so
    tax review language must never attach to them.
    """
    df = portfolio.holdings
    taxable_losses = df[(~df["is_retirement_account"]) & (df["unrealized_gain_loss_cents"] < 0)]

    flags = []
    for row in taxable_losses.itertuples():
        flags.append(
            Flag(
                rule_id="tax_review_taxable_loss",
                severity="info",
                title=f"Tax-related review consideration: {row.ticker}",
                message=(
                    f"{row.security_name} ({row.ticker}) in a {row.account_type} account shows an "
                    f"unrealized loss of ${abs(row.unrealized_gain_loss):,.2f}. This may indicate a "
                    "tax-related review consideration; consider evaluating it with the client and a "
                    "qualified tax professional. This is a data observation, not tax, legal, or "
                    "investment advice."
                ),
                threshold="account is taxable and market_value < cost_basis",
                evidence={
                    "ticker": row.ticker,
                    "security_name": row.security_name,
                    "account_type": row.account_type,
                    "is_retirement_account": bool(row.is_retirement_account),
                    "market_value": dollars(row.market_value_cents),
                    "cost_basis": dollars(row.cost_basis_cents),
                    "unrealized_gain_loss": dollars(row.unrealized_gain_loss_cents),
                },
            )
        )
    return flags


def rule_classification_needed(portfolio: Portfolio) -> list[Flag]:
    """One finding for every label that leaves a check undecided."""
    waiting = [c for c in run_checks(portfolio) if c["status"] == "undetermined"]
    if not waiting:
        return []
    df = portfolio.holdings
    subjects = [c["subject"] for c in waiting]
    rows = df[df["asset_class"].map(lambda label: exposure(label) == UNCLASSIFIED and any(s in could_be(label) for s in subjects))]
    value, total = int(rows["market_value_cents"].sum()), _total(portfolio)
    labels, tickers = sorted(rows["asset_class"].unique()), sorted(rows["ticker"].unique())
    one = len(labels) == 1
    ranges = ", ".join(f"{c['subject'].lower()} is {c['measured_pct']}% to {c['highest_pct']}% against {c['threshold_pct']}%"
                       for c in waiting)
    return [
        Flag(
            rule_id="classification_needed",
            severity="medium",
            title=f"Label{'' if one else 's'} to confirm: {listed(labels)}",
            message=(
                f"The file's label{'' if one else 's'} {listed(quoted(labels))}, on ${dollars(value):,.2f} "
                f"({percent(value, total)}% of the portfolio), {'does' if one else 'do'} not say how much of it is "
                f"{' or '.join(s.lower() for s in subjects)}. The review cannot tell whether a threshold is exceeded: "
                f"{ranges}. Consider confirming what {listed(tickers)} contain{'s' if len(tickers) == 1 else ''}, then "
                "relabel or split the row and analyze the file again."
            ),
            threshold="a check whose outcome depends on a label in the file",
            evidence={
                "asset_classes": labels,
                "tickers": tickers,
                "unclassified_market_value": dollars(value),
                "portfolio_total": dollars(total),
                "undecided_checks": [c["name"] for c in waiting],
            },
        )
    ]


ALL_RULES = [
    rule_single_holding_concentration,
    rule_sector_concentration,
    rule_cash_drag,
    rule_risk_tolerance_mismatch,
    rule_taxable_unrealized_loss,
    rule_classification_needed,
]


_STATUS = {True: "exceeded", False: "within", None: "undetermined"}


def _weight_check(rule_id: str, name: str, subject: str | None, low: int, high: int, total: int, limit: float) -> dict:
    hidden = hidden_excess(low, total, limit)
    return {
        "rule_id": rule_id,
        "name": name,
        "status": _STATUS[outcome(low, high, total, limit)],
        "subject": subject,
        "measured_pct": percent(low, total),
        "threshold_pct": limit,
        **({} if high == low else {"highest_pct": percent(high, total)}),
        **({} if hidden is None else {"above_by": hidden}),
    }


def run_checks(portfolio: Portfolio) -> list[dict]:
    """The outcome of every rule, including the ones that did not raise a finding.

    A finding list alone cannot distinguish "checked and within the threshold" from
    "never checked". Statuses: exceeded | within | undetermined | not_applicable (weight
    rules), and noted | clear for the taxable-loss observation, which has no percentage
    threshold. When a label leaves an amount open, measured_pct is the lowest possible weight
    and highest_pct the highest. above_by (dollars) is present when the rounded weight looks
    equal to the threshold.
    """
    df = portfolio.holdings
    total = _total(portfolio)

    def largest(column: str) -> tuple[str | None, int, int]:
        subject, cents = next(iter(_non_cash_cents(portfolio, column).items()), (None, 0))
        return subject, cents, cents

    equity = _weight_check("risk_tolerance_mismatch", "Equity for a Conservative profile", EQUITY,
                           *_class_cents(portfolio, EQUITY), total, CONSERVATIVE_EQUITY_MAX_PCT)
    if portfolio.risk_tolerance != "Conservative":
        equity = {k: v for k, v in equity.items() if k != "above_by"} | {"status": "not_applicable"}
    losses = df.loc[(~df["is_retirement_account"]) & (df["unrealized_gain_loss_cents"] < 0), "unrealized_gain_loss_cents"]
    return [
        _weight_check("concentration_single_holding", "Largest single holding",
                      *largest("ticker"), total, SINGLE_HOLDING_MAX_PCT),
        _weight_check("concentration_sector", "Largest sector", *largest("sector"), total, SECTOR_MAX_PCT),
        _weight_check("cash_drag", "Cash allocation", CASH, *_class_cents(portfolio, CASH), total, CASH_DRAG_MIN_PCT),
        equity,
        {
            "rule_id": "tax_review_taxable_loss",
            "name": "Unrealized losses in taxable accounts",
            "status": "noted" if len(losses) else "clear",
            "subject": None,
            "count": int(len(losses)),
            "amount": dollars(losses.sum()),
        },
    ]


_SEVERITY_ORDER = {"high": 0, "medium": 1, "info": 2}


def run_rules(portfolio: Portfolio) -> list[Flag]:
    """Run every rule and enforce the compliance language guard on the output."""
    flags: list[Flag] = []
    for rule in ALL_RULES:
        flags.extend(rule(portfolio))
    flags.sort(key=lambda f: (_SEVERITY_ORDER.get(f.severity, 99), f.rule_id, f.title))
    compliance.assert_compliant_flags(flags)
    return flags
