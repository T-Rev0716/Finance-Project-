"""Deterministic portfolio summary calculations.

Every number here is computed directly from the uploaded CSV, in whole cents: no market
data lookups, no estimates. Percentages are of total portfolio market value.
"""

import pandas as pd

from .classification import OUTSIDE, exposure, sector_of
from .ingestion import Portfolio
from .limits import dollars, percent
from .wording import usual

TOP_HOLDINGS_COUNT = 5


def _allocation_by(df: pd.DataFrame, column: str, total: int) -> list[dict]:
    """Largest first; equal amounts by name, so the order of the file's rows never matters."""
    amounts = df.groupby(column)["market_value_cents"].sum()
    return [
        {"name": str(name), "market_value": dollars(cents), "weight_pct": percent(cents, total)}
        for name, cents in sorted(amounts.items(), key=lambda item: (-item[1], item[0]))
    ]


def build_summary(portfolio: Portfolio) -> dict:
    """Compute total value, allocations, top holdings, and unrealized G/L."""
    df = portfolio.holdings
    total = int(df["market_value_cents"].sum())
    cost = int(df["cost_basis_cents"].sum())

    by_ticker = (
        df.groupby("ticker")
        .agg(value=("market_value_cents", "sum"),
             gain=("unrealized_gain_loss_cents", "sum"))
        .reset_index()
        .sort_values(["value", "ticker"], ascending=[False, True])
    )
    names, classes = (usual(zip(df["ticker"], df[column])) for column in ("security_name", "asset_class"))
    top_holdings = [
        {
            "ticker": row.ticker,
            "security_name": names[row.ticker],
            "asset_class": classes[row.ticker],
            "market_value": dollars(row.value),
            "weight_pct": percent(row.value, total),
            "unrealized_gain_loss": dollars(row.gain),
        }
        for row in by_ticker.head(TOP_HOLDINGS_COUNT).itertuples()
    ]

    holdings_detail = [
        {
            "ticker": row.ticker,
            "security_name": row.security_name,
            "asset_class": row.asset_class,
            "sector": row.sector,
            "security_type": row.security_type,
            "type_source": row.type_source,
            **({"issuer": row.issuer} if row.issuer else {}),
            "account_type": row.account_type,
            "market_value": dollars(row.market_value_cents),
            "weight_pct": percent(row.market_value_cents, total),
            "cost_basis": dollars(row.cost_basis_cents),
            "unrealized_gain_loss": dollars(row.unrealized_gain_loss_cents),
        }
        for row in df.itertuples()
    ]

    sectors = dict(sorted(((row.sector, sector_of(row.sector, row.asset_class)) for row in df.itertuples()),
                          key=lambda pair: pair[1] != OUTSIDE))  # A label's sector, unless all of it is bonds or cash.

    return {
        "total_market_value": dollars(total),
        "total_cost_basis": dollars(cost),
        "total_unrealized_gain_loss": dollars(total - cost),
        "total_unrealized_gain_loss_pct": percent(total - cost, cost) if cost > 0 else None,
        "holdings_count": int(len(df)),
        "risk_answers": portfolio.risk_answers,
        "client_goals": portfolio.client_goals,
        # The file's label, and what the checks count it as.
        "asset_allocation": [{**item, "counted_as": exposure(item["name"])}
                             for item in _allocation_by(df, "asset_class", total)],
        "sector_allocation": [{**item, "counted_as": sectors[item["name"]]} for item in _allocation_by(df, "sector", total)],
        "account_type_allocation": _allocation_by(df, "account_type", total),
        "top_holdings": top_holdings,
        "holdings": holdings_detail,
    }
