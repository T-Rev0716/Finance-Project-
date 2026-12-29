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
from .classification import (
    CASH, COMPANY, EQUITY, FUND, NOT_BROKEN_DOWN, SECTORS, TREASURY, UNCLASSIFIED, bounds, could_be, exposure, is_share, sector_of,
    type_from_name,
)
from .ingestion import Portfolio
from .limits import Measured, dollars, exceeds, pct_text, percent, share_text, shown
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


def _cents(rows) -> int:
    return int(rows["market_value_cents"].sum())


def _asset_class(portfolio: Portfolio, wanted: str, limit: float) -> Measured:
    """One asset class beside its limit. It is a range when a label in the file leaves it open."""
    df = portfolio.holdings
    low, high = bounds(zip(df["asset_class"], df["market_value_cents"]), wanted)
    return Measured(int(low), int(high), _cents(df), limit)


def _largest_first(rows, column: str) -> list[tuple]:
    """The rows of each group, by amount and then by name, so the order of the file never matters."""
    return sorted(((str(name), group) for name, group in rows.groupby(column)), key=lambda g: (-_cents(g[1]), g[0]))


def _companies(portfolio: Portfolio):
    """What the company check covers, largest first, and the funds it leaves out.

    A single bond or a private stake counts too: it depends on one issuer. Cash and US Treasury
    securities do not.
    """
    df = portfolio.holdings
    held = df[df["asset_class"].map(exposure) != CASH]
    return _largest_first(held[~held["security_type"].isin([FUND, TREASURY])], "ticker"), held[held["security_type"] == FUND]


def _sectors(portfolio: Portfolio):
    """What the sector check covers, largest first, then the rows no label breaks down and the rows it cannot read."""
    df = portfolio.holdings
    df = df.assign(counted_as=[sector_of(label, held) for label, held in zip(df["sector"], df["asset_class"])])
    return (_largest_first(df[df["counted_as"].isin(SECTORS)], "counted_as"),
            df[df["counted_as"] == NOT_BROKEN_DOWN], df[df["counted_as"] == UNCLASSIFIED])


def _sector_name(name: str, rows) -> str:
    """The file's own label when there is only one."""
    labels = rows["sector"].unique()
    return str(labels[0]) if len(labels) == 1 else name


def _tickers(rows) -> list[str]:
    return sorted(rows["ticker"].unique().tolist())


def _not_broken_down(rows) -> str:
    noun = "fund" if (rows["security_type"] == FUND).all() else "holding"
    return f"a {noun}" if len(_tickers(rows)) == 1 else f"{noun}s"


def _one(rows) -> str:
    return "company" if rows["security_type"].iloc[0] == COMPANY else "holding"


def _weight(share: Measured) -> dict:
    """Evidence shared by the weight rules. above_by appears when rounding hides the excess."""
    return {"portfolio_total": dollars(share.whole), "weight_pct": share.pct,
            **({} if share.above_by is None else {"above_by": share.above_by})}


def rule_single_holding_concentration(portfolio: Portfolio) -> list[Flag]:
    """Any one company above 20% of total portfolio value. A fund holds many, so it is left out."""
    total, flags = _cents(portfolio.holdings), []
    for ticker, rows in _companies(portfolio)[0]:
        value, row = _cents(rows), rows.iloc[0]
        share = Measured(value, value, total, SINGLE_HOLDING_MAX_PCT)
        if not share.exceeded:
            break
        name, asset_class = str(row["security_name"]), str(row["asset_class"])
        shares = is_share(asset_class) and type_from_name(name, asset_class) is None
        flags.append(
            Flag(
                rule_id="concentration_single_holding",
                severity="high",
                title=f"Concentration review: {ticker}",
                message=(
                    f"{name} ({ticker}) is {share.share} of the portfolio{' in directly held shares' if shares else ''}, "
                    f"{share.above} the {share.limit} review threshold for one {_one(rows)}. "
                    "This may indicate concentration risk; consider reviewing position sizing with the client."
                ),
                threshold=f"single company or issuer > {pct_text(SINGLE_HOLDING_MAX_PCT)} of portfolio",
                evidence={
                    "ticker": ticker,
                    "security_name": name,
                    "security_type": row["security_type"],
                    "type_source": row["type_source"],
                    "market_value": dollars(value),
                    **_weight(share),
                },
            )
        )
    return flags


def rule_sector_concentration(portfolio: Portfolio) -> list[Flag]:
    """Any recognised sector above 35% of total portfolio value."""
    total, flags = _cents(portfolio.holdings), []
    sectors, broad, unknown = _sectors(portfolio)
    for name, rows in sectors:
        value, sector, labels = _cents(rows), _sector_name(name, rows), sorted(rows["sector"].unique().tolist())
        share = Measured(value, value + _cents(unknown), total, SECTOR_MAX_PCT)
        if not share.exceeded:
            break
        further = (f"A further {share_text(_cents(broad), total)} is in {_not_broken_down(broad)} this file does not break down. "
                   if _cents(broad) else "")
        flags.append(
            Flag(
                rule_id="concentration_sector",
                severity="medium",
                title=f"Sector concentration review: {sector}",
                message=(
                    f"Reported {sector} holdings are {share.share} of the portfolio, {share.above} the {share.limit} "
                    f"review threshold. {further}This may indicate sector concentration; consider evaluating "
                    "diversification across sectors."
                ),
                threshold=f"recognized sector > {pct_text(SECTOR_MAX_PCT)} of portfolio",
                evidence={
                    "sector": sector,
                    **({"sector_labels": labels} if len(labels) > 1 else {}),
                    "market_value": dollars(value),
                    **_weight(share),
                    "tickers": _tickers(rows),
                    **({"not_broken_down_pct": percent(_cents(broad), total), "not_broken_down": _tickers(broad)}
                       if _cents(broad) else {}),
                },
            )
        )
    return flags


def rule_cash_drag(portfolio: Portfolio) -> list[Flag]:
    """Cash above 10% of total portfolio value."""
    cash = _asset_class(portfolio, CASH, CASH_DRAG_MIN_PCT)
    if not cash.exceeded:
        return []
    return [
        Flag(
            rule_id="cash_drag",
            severity="medium",
            title="Cash allocation review",
            message=(
                f"Cash represents {cash.share} of the portfolio, {cash.above} the {cash.limit} review threshold. "
                "This may indicate cash drag; consider reviewing whether the cash level aligns with the client's "
                "goals and timeline."
            ),
            threshold=f"cash > {cash.limit} of portfolio",
            evidence={
                "cash_market_value": dollars(cash.low),
                **_weight(cash),
            },
        )
    ]


def rule_risk_tolerance_mismatch(portfolio: Portfolio) -> list[Flag]:
    """Conservative risk tolerance combined with a high equity allocation."""
    if portfolio.risk_tolerance != "Conservative":
        return []
    equity = _asset_class(portfolio, EQUITY, CONSERVATIVE_EQUITY_MAX_PCT)
    if not equity.exceeded:
        return []
    weight = _weight(equity)
    weight["equity_weight_pct"] = weight.pop("weight_pct")
    return [
        Flag(
            rule_id="risk_tolerance_mismatch",
            severity="high",
            title="Risk tolerance alignment review",
            message=(
                f"The client's stated risk tolerance is Conservative, but equities represent {equity.share} of the "
                f"portfolio, {equity.above} the {equity.limit} review threshold for conservative profiles. This may "
                "indicate a mismatch between the portfolio and the client's risk profile; consider discussing whether "
                "the allocation profile remains aligned with the client's stated risk tolerance."
            ),
            threshold=f"risk_tolerance == Conservative and equity > {equity.limit} of portfolio",
            evidence={
                "risk_tolerance": portfolio.risk_tolerance,
                "equity_market_value": dollars(equity.low),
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


def _range(check: dict) -> str:
    limit = check["threshold_pct"]
    return f"{shown(check['measured_pct'], limit)} to {shown(check['highest_pct'], limit)} against {pct_text(limit)}"


_MEASURE = {"concentration_sector": "the largest sector", "cash_drag": "cash", "risk_tolerance_mismatch": "equity"}


def rule_classification_needed(portfolio: Portfolio) -> list[Flag]:
    """One finding for every label that leaves a check undecided."""
    waiting = {c["rule_id"]: c for c in run_checks(portfolio) if c["status"] == "undetermined"}
    if not waiting:
        return []
    df, total = portfolio.holdings, _cents(portfolio.holdings)
    subjects = [c["subject"] for rule_id, c in waiting.items() if rule_id != "concentration_sector"]
    unclear = df["asset_class"].map(lambda label: exposure(label) == UNCLASSIFIED and any(s in could_be(label) for s in subjects))
    by_class = df[unclear]
    by_sector = _sectors(portfolio)[2] if "concentration_sector" in waiting else df[:0]

    def about(rows, column: str, one: str, many: str) -> tuple[list[str], str]:
        labels = sorted(rows[column].unique().tolist())
        value = f"${dollars(_cents(rows)):,.2f} ({share_text(_cents(rows), total)} of the portfolio)"
        return labels, (f"The file's label{'' if len(labels) == 1 else 's'} {listed(quoted(labels))}, on {value}, "
                        f"{one if len(labels) == 1 else many}. " if labels else "")

    unsettled = f"not say how much of it is {' or '.join(s.lower() for s in subjects)}"
    classes, class_text = about(by_class, "asset_class", f"does {unsettled}", f"do {unsettled}")
    sectors, sector_text = about(by_sector, "sector", "is not a sector this review recognizes",
                                 "are not sectors this review recognizes")
    labels, rows = list(dict.fromkeys(classes + sectors)), df.loc[by_class.index.union(by_sector.index)]
    tickers = _tickers(rows)
    return [
        Flag(
            rule_id="classification_needed",
            severity="medium",
            title=f"Label{'' if len(labels) == 1 else 's'} to confirm: {listed(labels)}",
            message=(
                f"{class_text}{sector_text}The review cannot tell whether a threshold is exceeded: "
                f"{', '.join(f'{_MEASURE[rule_id]} is {_range(c)}' for rule_id, c in waiting.items())}. "
                f"Consider confirming what {listed(tickers)} contain{'s' if len(tickers) == 1 else ''}, then "
                "relabel or split the row and analyze the file again."
            ),
            threshold="a check whose outcome depends on a label in the file",
            evidence={
                **({"asset_classes": classes} if classes else {}),
                **({"sectors": sectors} if sectors else {}),
                "tickers": tickers,
                "unclassified_market_value": dollars(_cents(rows)),
                "portfolio_total": dollars(total),
                "undecided_checks": [c["name"] for c in waiting.values()],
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


def _weight_check(rule_id: str, name: str, subject: str | None, share: Measured, note: str = "") -> dict:
    return {
        "rule_id": rule_id,
        "name": name,
        "status": _STATUS[share.exceeded],
        "subject": subject,
        "measured_pct": share.pct,
        "threshold_pct": share.limit_pct,
        **({} if share.highest_pct is None else {"highest_pct": share.highest_pct}),
        **({} if share.above_by is None else {"above_by": share.above_by}),
        **({"note": note} if note else {}),
    }


def _company_check(portfolio: Portfolio) -> dict:
    total, (companies, funds) = _cents(portfolio.holdings), _companies(portfolio)
    subject, rows = companies[0] if companies else (None, portfolio.holdings[:0])
    notes = [f"{share_text(_cents(funds), total)} is in funds, which this check leaves out."] if _cents(funds) else []
    if assumed := [(ticker, _one(r)) for i, (ticker, r) in enumerate(companies) if r["type_source"].iloc[0] == "assumed"
                   and (i == 0 or exceeds(_cents(r), total, SINGLE_HOLDING_MAX_PCT))]:
        kind = "one company" if {one for _, one in assumed} == {"company"} else "a single holding"
        notes.append(f"The file does not give a type for {listed(ticker for ticker, _ in assumed)}, so "
                     f"{'it is' if len(assumed) == 1 else 'each is'} read as {kind}.")
    return _weight_check("concentration_single_holding", f"Largest single {_one(rows) if companies else 'company'}", subject,
                         Measured(_cents(rows), _cents(rows), total, SINGLE_HOLDING_MAX_PCT), " ".join(notes))


def _sector_check(portfolio: Portfolio) -> dict:
    total, (sectors, broad, unknown) = _cents(portfolio.holdings), _sectors(portfolio)
    name, rows = sectors[0] if sectors else (None, portfolio.holdings[:0])
    largest = _cents(rows)
    note = (f"{share_text(_cents(broad), total)} is in {_not_broken_down(broad)} this file does not break down by sector."
            if _cents(broad) else "")
    # Whatever the unknown labels stand for, no sector can be larger than the largest known one plus all of them.
    return _weight_check("concentration_sector", "Largest sector", name and _sector_name(name, rows),
                         Measured(largest, largest + _cents(unknown), total, SECTOR_MAX_PCT), note)


def run_checks(portfolio: Portfolio) -> list[dict]:
    """The outcome of every rule, including the ones that did not raise a finding.

    A finding list alone cannot distinguish "checked and within the threshold" from
    "never checked". Statuses: exceeded | within | undetermined | not_applicable (weight
    rules), and noted | clear for the taxable-loss observation, which has no percentage
    threshold. When a label leaves an amount open, measured_pct is the lowest possible weight
    and highest_pct the highest. above_by (dollars) is present when the rounded weight looks
    equal to the threshold. note says what a check leaves out or had to assume.
    """
    df = portfolio.holdings
    equity = _weight_check("risk_tolerance_mismatch", "Equity for a Conservative profile", EQUITY,
                           _asset_class(portfolio, EQUITY, CONSERVATIVE_EQUITY_MAX_PCT))
    if portfolio.risk_tolerance != "Conservative":
        equity = {k: v for k, v in equity.items() if k != "above_by"} | {"status": "not_applicable"}
    losses = df.loc[(~df["is_retirement_account"]) & (df["unrealized_gain_loss_cents"] < 0), "unrealized_gain_loss_cents"]
    return [
        _company_check(portfolio),
        _sector_check(portfolio),
        _weight_check("cash_drag", "Cash allocation", CASH, _asset_class(portfolio, CASH, CASH_DRAG_MIN_PCT)),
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
