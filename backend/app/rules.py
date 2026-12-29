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
from .ingestion import Portfolio
from .limits import above, dollars, exceeds, hidden_excess, percent

# Thresholds, in percent of total portfolio market value.
SINGLE_HOLDING_MAX_PCT = 20.0
SECTOR_MAX_PCT = 35.0
CASH_DRAG_MIN_PCT = 10.0
CONSERVATIVE_EQUITY_MAX_PCT = 60.0

CASH_ASSET_CLASS = "Cash"
EQUITY_ASSET_CLASS = "Equity"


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


def _class_cents(portfolio: Portfolio, asset_class: str) -> int:
    df = portfolio.holdings
    return int(df.loc[df["asset_class"] == asset_class, "market_value_cents"].sum())


def _non_cash_cents(portfolio: Portfolio, column: str) -> dict[str, int]:
    """Cents per ticker or sector, largest first and then by name. Cash is exempt from both limits."""
    df = portfolio.holdings
    groups = df[df["asset_class"] != CASH_ASSET_CLASS].groupby(column)["market_value_cents"].sum()
    return {str(name): int(cents) for name, cents in sorted(groups.items(), key=lambda item: (-item[1], item[0]))}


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
    df = portfolio.holdings
    total, limit = _total(portfolio), SECTOR_MAX_PCT

    flags = []
    for sector, value in _non_cash_cents(portfolio, "sector").items():
        if exceeds(value, total, limit):
            in_sector = (df["sector"] == sector) & (df["asset_class"] != CASH_ASSET_CLASS)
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
                        "tickers": sorted(df.loc[in_sector, "ticker"].unique().tolist()),
                    },
                )
            )
    return flags


def rule_cash_drag(portfolio: Portfolio) -> list[Flag]:
    """Cash above 10% of total portfolio value."""
    total, limit = _total(portfolio), CASH_DRAG_MIN_PCT
    cash = _class_cents(portfolio, CASH_ASSET_CLASS)
    if not exceeds(cash, total, limit):
        return []
    weight = _weight(cash, total, limit)
    return [
        Flag(
            rule_id="cash_drag",
            severity="medium",
            title="Cash allocation review",
            message=(
                f"Cash represents {weight['weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the "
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
    equity = _class_cents(portfolio, EQUITY_ASSET_CLASS)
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
                f"{weight['equity_weight_pct']}% of the portfolio, {above(weight.get('above_by'))} the {limit}% "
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


ALL_RULES = [
    rule_single_holding_concentration,
    rule_sector_concentration,
    rule_cash_drag,
    rule_risk_tolerance_mismatch,
    rule_taxable_unrealized_loss,
]


def _weight_check(rule_id: str, name: str, subject: str | None, value: int, total: int, limit: float) -> dict:
    hidden = hidden_excess(value, total, limit)
    return {
        "rule_id": rule_id,
        "name": name,
        "status": "exceeded" if exceeds(value, total, limit) else "within",
        "subject": subject,
        "measured_pct": percent(value, total),
        "threshold_pct": limit,
        **({} if hidden is None else {"above_by": hidden}),
    }


def run_checks(portfolio: Portfolio) -> list[dict]:
    """The outcome of every rule, including the ones that did not raise a finding.

    A finding list alone cannot distinguish "checked and within the threshold" from
    "never checked". Statuses: exceeded | within | not_applicable (weight rules), and
    noted | clear for the taxable-loss observation, which has no percentage threshold.
    above_by (dollars) is present when the rounded weight looks equal to the threshold.
    """
    df = portfolio.holdings
    total = _total(portfolio)

    def largest(column: str) -> tuple[str | None, int]:
        return next(iter(_non_cash_cents(portfolio, column).items()), (None, 0))

    equity = _weight_check("risk_tolerance_mismatch", "Equity for a Conservative profile", "Equity",
                           _class_cents(portfolio, EQUITY_ASSET_CLASS), total, CONSERVATIVE_EQUITY_MAX_PCT)
    if portfolio.risk_tolerance != "Conservative":
        equity = {k: v for k, v in equity.items() if k != "above_by"} | {"status": "not_applicable"}
    losses = df.loc[(~df["is_retirement_account"]) & (df["unrealized_gain_loss_cents"] < 0), "unrealized_gain_loss_cents"]
    return [
        _weight_check("concentration_single_holding", "Largest single holding",
                      *largest("ticker"), total, SINGLE_HOLDING_MAX_PCT),
        _weight_check("concentration_sector", "Largest sector", *largest("sector"), total, SECTOR_MAX_PCT),
        _weight_check("cash_drag", "Cash allocation", "Cash",
                      _class_cents(portfolio, CASH_ASSET_CLASS), total, CASH_DRAG_MIN_PCT),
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
