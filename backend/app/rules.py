"""Deterministic portfolio review rules.

Each rule returns zero or more Flags. Every flag carries:
- rule_id and the exact threshold that was applied (see review_settings.py),
- evidence: the uploaded-data values that triggered it,
- client: the same finding in words for the client (see client_wording.py),
so every finding traces back to the CSV and a deterministic rule.

A message states what the file shows and what to confirm. It does not say what the number means
for the client, because a percentage cannot show that. The compliance guard checks every text.
"""

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, asdict

from . import client_wording, compliance
from .classification import (
    CASH, COMPANY, EQUITY, FUND, NOT_BROKEN_DOWN, SECTORS, TREASURY, UNCLASSIFIED, bounds, could_be, exposure, is_share, sector_of,
    type_from_name,
)
from .ingestion import Portfolio
from .limits import Measured, dollars, exceeds, pct_text, percent, share_text, shown
from .review_settings import REVIEW_SETTINGS, ReviewSettings
from .wording import holding_name, listed, quoted, usual, with_article


@dataclass
class Flag:
    rule_id: str
    severity: str  # "high" | "medium" | "info"
    title: str
    message: str
    threshold: str
    evidence: dict = field(default_factory=dict)
    client: dict = field(init=False)

    def __post_init__(self):
        self.client = client_wording.write(self.rule_id, self.evidence)

    def to_dict(self) -> dict:
        return asdict(self)


def _cents(rows) -> int:
    return int(rows["market_value_cents"].sum())


def _by_class(portfolio: Portfolio) -> list[tuple[str, int]]:
    """The cents under each asset class label."""
    amounts = portfolio.holdings.groupby("asset_class")["market_value_cents"].sum()
    return [(str(label), int(cents)) for label, cents in amounts.items()]


def _asset_class(by_class: Iterable[tuple[str, int]], wanted: str, limit: float) -> Measured:
    """One asset class beside its limit. It is a range when a label in the file leaves it open."""
    by_class = list(by_class)
    return Measured(*bounds(by_class, wanted), sum(cents for _, cents in by_class), limit)


def equity_share(by_class: Iterable[tuple[str, int]], settings: ReviewSettings) -> Measured:
    """Stocks beside the limit used for a Conservative answer."""
    return _asset_class(by_class, EQUITY, settings.conservative_equity_max_pct)


def _largest_first(rows, column: str) -> list[tuple]:
    """The rows of each group, by amount and then by name, so the order of the file never matters."""
    return sorted(((str(name), group) for name, group in rows.groupby(column)), key=lambda g: (-_cents(g[1]), g[0]))


def _companies(portfolio: Portfolio):
    """What the company check covers, largest first, and the funds it leaves out.

    A single bond or a private stake counts too: it depends on one issuer. Cash and US Treasury
    securities do not. Securities with the same issuer in the file count as one.
    """
    df = portfolio.holdings
    held = df[df["asset_class"].map(exposure) != CASH]
    counted = held[~held["security_type"].isin([FUND, TREASURY])]
    together = [f"issuer {issuer}" if issuer else f"ticker {ticker}" for issuer, ticker in zip(counted["issuer"], counted["ticker"])]
    groups = [rows for _, rows in counted.assign(together=together).groupby("together")]
    return sorted(groups, key=lambda rows: (-_cents(rows), _tickers(rows))), held[held["security_type"] == FUND]


def _identity(rows) -> dict:
    """The evidence that names one security, or several of the same issuer."""
    tickers, names = _tickers(rows), usual(zip(rows["ticker"], rows["security_name"]))
    if len(tickers) > 1:
        return {"issuer": rows["issuer"].iloc[0], "tickers": tickers}
    return {"ticker": tickers[0], "security_name": names[tickers[0]]}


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
    """What the rows are together. Shares make it a company, whatever else of it is held."""
    if (rows["security_type"] == COMPANY).any():
        return "company"
    return "holding" if len(_tickers(rows)) == 1 else "issuer"


def _weight(share: Measured, prefix: str = "") -> dict:
    """Evidence shared by the weight rules. highest_pct appears when a label in the file leaves an
    amount open, and above_by when rounding hides the excess."""
    return {"portfolio_total": dollars(share.whole), f"{prefix}weight_pct": share.pct,
            **({} if share.highest_pct is None else {f"{prefix}highest_pct": share.highest_pct}),
            **({} if share.above_by is None else {"above_by": share.above_by})}


def rule_single_holding_concentration(portfolio: Portfolio, settings: ReviewSettings) -> list[Flag]:
    """Any one company above its limit. A fund holds many, so it is left out."""
    total, flags = _cents(portfolio.holdings), []
    for rows in _companies(portfolio)[0]:
        value, identity = _cents(rows), _identity(rows)
        share = Measured(value, value, total, settings.single_company_max_pct)
        if not share.exceeded:
            break
        names = usual(zip(rows["ticker"], rows["security_name"]))
        shares = all(is_share(held) and type_from_name(names[ticker], held) is None
                     for ticker, held in zip(rows["ticker"], rows["asset_class"]))
        flags.append(
            Flag(
                rule_id="concentration_single_holding",
                severity="high",
                title=f"Concentration review: {identity.get('issuer') or identity['ticker']}",
                message=(
                    f"{holding_name(identity)} is {share.share} of the portfolio{' in directly held shares' if shares else ''}, "
                    f"{share.above} the {share.limit} review threshold for one {_one(rows)}."
                ),
                threshold=f"single company or issuer > {share.limit} of portfolio",
                evidence={
                    **identity,
                    "security_type": COMPANY if _one(rows) == "company" else rows["security_type"].iloc[0],
                    # The weakest source, when several securities count as one.
                    "type_source": max(rows["type_source"], key=("file", "name", "assumed").index),
                    "market_value": dollars(value),
                    **_weight(share),
                },
            )
        )
    return flags


def rule_sector_concentration(portfolio: Portfolio, settings: ReviewSettings) -> list[Flag]:
    """Any recognized sector above its limit."""
    total, flags = _cents(portfolio.holdings), []
    sectors, broad, unknown = _sectors(portfolio)
    for name, rows in sectors:
        value, sector, labels = _cents(rows), _sector_name(name, rows), sorted(rows["sector"].unique().tolist())
        share = Measured(value, value + _cents(unknown), total, settings.sector_max_pct)
        if not share.exceeded:
            break
        further = (f" A further {share_text(_cents(broad), total)} is in {_not_broken_down(broad)} this file does not break down."
                   if _cents(broad) else "")
        flags.append(
            Flag(
                rule_id="concentration_sector",
                severity="medium",
                title=f"Sector concentration review: {sector}",
                message=(
                    f"Reported {sector} holdings are {share.share} of the portfolio, {share.above} the {share.limit} "
                    f"review threshold.{further}"
                ),
                threshold=f"recognized sector > {share.limit} of portfolio",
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


def rule_cash_drag(portfolio: Portfolio, settings: ReviewSettings) -> list[Flag]:
    """Cash above its limit."""
    cash = _asset_class(_by_class(portfolio), CASH, settings.cash_max_pct)
    if not cash.exceeded:
        return []
    return [
        Flag(
            rule_id="cash_drag",
            severity="medium",
            title="Cash allocation review",
            message=(
                f"Cash is {cash.share} of the portfolio, {cash.above} the {cash.limit} review threshold. "
                "Confirm what it is for, when it will be needed and how easily it can be reached."
            ),
            threshold=f"cash > {cash.limit} of portfolio",
            evidence={
                "cash_market_value": dollars(cash.low),
                **_weight(cash),
            },
        )
    ]


def rule_risk_tolerance_mismatch(portfolio: Portfolio, settings: ReviewSettings) -> list[Flag]:
    """Conservative risk tolerance combined with a high equity allocation.

    A file whose rows give several answers is settled by the advisor, not here. See risk.py.
    """
    if portfolio.risk_tolerance != "Conservative":
        return []
    return equity_mismatch(equity_share(_by_class(portfolio), settings))


def equity_mismatch(equity: Measured) -> list[Flag]:
    """The finding for a client whose risk answer is Conservative."""
    if not equity.exceeded:
        return []
    return [
        Flag(
            rule_id="risk_tolerance_mismatch",
            severity="high",
            title="Risk tolerance alignment review",
            message=(
                f"Stocks are {equity.share} of the portfolio, {equity.above} the {equity.limit} review threshold used "
                "for a Conservative answer. This is a prompt to talk, not a suitability result."
            ),
            threshold=f"risk_tolerance == Conservative and equity > {equity.limit} of portfolio",
            evidence={
                "risk_tolerance": "Conservative",
                "equity_market_value": dollars(equity.low),
                **_weight(equity, "equity_"),
            },
        )
    ]


def rule_taxable_unrealized_loss(portfolio: Portfolio, _settings: ReviewSettings) -> list[Flag]:
    """Unrealized losses held in taxable accounts only. This rule has no limit.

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
                    f"{row.security_name} ({row.ticker}) in {with_article(row.account_type)} account shows an "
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


def rule_classification_needed(portfolio: Portfolio, settings: ReviewSettings) -> list[Flag]:
    """One finding for every label that leaves a check undecided."""
    df = portfolio.holdings
    return labels_to_confirm(df[["ticker", "asset_class", "sector", "market_value_cents"]].to_dict("records"),
                             run_checks(portfolio, settings))


def labels_to_confirm(holdings: list[dict], checks: list[dict]) -> list[Flag]:
    # A check that waits only on the client's risk answer has no range.
    waiting = {c["rule_id"]: c for c in checks if c["status"] == "undetermined" and "highest_pct" in c}
    if not waiting:
        return []
    total = sum(h["market_value_cents"] for h in holdings)
    subjects = [c["subject"] for rule_id, c in waiting.items() if rule_id != "concentration_sector"]

    def unclear_class(h: dict) -> bool:
        return exposure(h["asset_class"]) == UNCLASSIFIED and any(s in could_be(h["asset_class"]) for s in subjects)

    def unclear_sector(h: dict) -> bool:
        return "concentration_sector" in waiting and sector_of(h["sector"], h["asset_class"]) == UNCLASSIFIED

    def about(rows: list[dict], column: str, one: str, many: str) -> tuple[list[str], str]:
        labels, cents = sorted({h[column] for h in rows}), sum(h["market_value_cents"] for h in rows)
        value = f"${dollars(cents):,.2f} ({share_text(cents, total)} of the portfolio)"
        return labels, (f"The file's label{'' if len(labels) == 1 else 's'} {listed(quoted(labels))}, on {value}, "
                        f"{one if len(labels) == 1 else many}. " if labels else "")

    unsettled = f"not say how much of it is {' or '.join(s.lower() for s in subjects)}"
    classes, class_text = about([h for h in holdings if unclear_class(h)], "asset_class",
                                f"does {unsettled}", f"do {unsettled}")
    sectors, sector_text = about([h for h in holdings if unclear_sector(h)], "sector",
                                 "is not a sector this review recognizes", "are not sectors this review recognizes")
    labels = list(dict.fromkeys(classes + sectors))
    rows = [h for h in holdings if unclear_class(h) or unclear_sector(h)]
    tickers = sorted({h["ticker"] for h in rows})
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
                "unclassified_market_value": dollars(sum(h["market_value_cents"] for h in rows)),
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


def _company_check(portfolio: Portfolio, limit: float) -> dict:
    total, (companies, funds) = _cents(portfolio.holdings), _companies(portfolio)
    rows, identity = (companies[0], _identity(companies[0])) if companies else (portfolio.holdings[:0], {})
    subject = holding_name(identity) if "issuer" in identity else identity.get("ticker")
    notes = [f"{share_text(_cents(funds), total)} is in funds, which this check leaves out."] if _cents(funds) else []
    concerned = [r for i, r in enumerate(companies) if i == 0 or exceeds(_cents(r), total, limit)]
    assumed = {ticker: kind for r in concerned
               for ticker, kind, source in sorted(zip(r["ticker"], r["security_type"], r["type_source"])) if source == "assumed"}
    if assumed:
        kind = "a company" if set(assumed.values()) == {COMPANY} else "a single holding"
        notes.append(f"The file does not give a type for {listed(assumed)}, so "
                     f"{'it is' if len(assumed) == 1 else 'each is'} read as {kind}, not a fund.")
    return _weight_check("concentration_single_holding", f"Largest single {_one(rows) if companies else 'company'}", subject,
                         Measured(_cents(rows), _cents(rows), total, limit), " ".join(notes))


def _sector_check(portfolio: Portfolio, limit: float) -> dict:
    total, (sectors, broad, unknown) = _cents(portfolio.holdings), _sectors(portfolio)
    name, rows = sectors[0] if sectors else (None, portfolio.holdings[:0])
    largest = _cents(rows)
    note = (f"{share_text(_cents(broad), total)} is in {_not_broken_down(broad)} this file does not break down by sector."
            if _cents(broad) else "")
    # Whatever the unknown labels stand for, no sector can be larger than the largest known one plus all of them.
    return _weight_check("concentration_sector", "Largest sector", name and _sector_name(name, rows),
                         Measured(largest, largest + _cents(unknown), total, limit), note)


def equity_check(equity: Measured, answers: Collection[str]) -> dict:
    """The equity check for a client whose risk answer is one of these. One answer means it is settled."""
    check = _weight_check("risk_tolerance_mismatch", "Equity for a Conservative profile", EQUITY, equity)
    if "Conservative" in answers and (len(answers) == 1 or check["status"] == "within"):
        return check
    check.pop("above_by", None)  # Nothing is above a limit that may not apply.
    if "Conservative" not in answers:
        return check | {"status": "not_applicable"}
    return check | {"status": "undetermined", "waiting_on": "risk_answer",
                    "note": "This threshold is only for a Conservative answer, which is still to be confirmed."}


def run_checks(portfolio: Portfolio, settings: ReviewSettings = REVIEW_SETTINGS) -> list[dict]:
    """The outcome of every rule, including the ones that did not raise a finding.

    A finding list alone cannot distinguish "checked and within the threshold" from
    "never checked". Statuses: exceeded | within | undetermined | not_applicable (weight
    rules), and noted | clear for the taxable-loss observation, which has no percentage
    threshold. When a label leaves an amount open, measured_pct is the lowest possible weight
    and highest_pct the highest. above_by (dollars) is present when the rounded weight looks
    equal to the threshold. note says what a check leaves out or had to assume. waiting_on is
    present when the outcome depends on which of several risk answers applies.
    """
    df, by_class = portfolio.holdings, _by_class(portfolio)
    losses = df.loc[(~df["is_retirement_account"]) & (df["unrealized_gain_loss_cents"] < 0), "unrealized_gain_loss_cents"]
    return [
        _company_check(portfolio, settings.single_company_max_pct),
        _sector_check(portfolio, settings.sector_max_pct),
        _weight_check("cash_drag", "Cash allocation", CASH, _asset_class(by_class, CASH, settings.cash_max_pct)),
        equity_check(equity_share(by_class, settings), [a["answer"] for a in portfolio.risk_answers]),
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


def position(flag: dict) -> tuple:
    """Where a finding stands in the list. Its evidence settles a tie, so the order of the rows never does."""
    return (_SEVERITY_ORDER.get(flag["severity"], 99), flag["rule_id"], flag["title"], flag["message"],
            json.dumps(flag["evidence"], sort_keys=True))


def run_rules(portfolio: Portfolio, settings: ReviewSettings = REVIEW_SETTINGS) -> list[Flag]:
    """Run every rule and enforce the compliance language guard on the output."""
    flags: list[Flag] = []
    for rule in ALL_RULES:
        flags.extend(rule(portfolio, settings))
    flags.sort(key=lambda f: position(vars(f)))
    compliance.assert_compliant_flags(flags)
    return flags
