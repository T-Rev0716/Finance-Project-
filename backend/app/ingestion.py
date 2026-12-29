"""CSV ingestion and validation for synthetic portfolio files.

A portfolio CSV must contain one row per holding with these columns:
ticker, security_name, asset_class, sector, shares, market_value,
cost_basis, account_type, risk_tolerance, client_goal.
An optional security_type column says whether a security is one company or a fund.

Only synthetic sample data is supported in Phase 1 — no brokerage
connections and no real client data.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO, StringIO

import pandas as pd

from .classification import (
    CASH, COMPANY, FUND, SECURITY_TYPES, SINGLE, exposure, is_share, security_type, tidy_label, type_from_name,
)
from .limits import to_cents
from .wording import counted, listed, usual

REQUIRED_COLUMNS = [
    "ticker",
    "security_name",
    "asset_class",
    "sector",
    "shares",
    "market_value",
    "cost_basis",
    "account_type",
    "risk_tolerance",
    "client_goal",
]

OPTIONAL_COLUMNS = ["security_type"]
MONEY_COLUMNS = ["market_value", "cost_basis"]
NUMERIC_COLUMNS = ["shares", *MONEY_COLUMNS]

_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d{1,3})?", re.ASCII | re.IGNORECASE)
MAX_AMOUNT = 10**13  # Dollars. Whole cents up to here are exact in every number the app stores or shows.
ROWS_LISTED = 10

RISK_ANSWERS = ("Conservative", "Moderate", "Aggressive")
TO_CONFIRM = "To be confirmed"  # Stands in for the risk answer while the sources disagree. See risk.py.
GOALS_NAMED = 5

TAXABLE_ACCOUNT_TYPES = {"Taxable", "Individual", "Joint"}
RETIREMENT_ACCOUNT_TYPES = {"Traditional IRA", "Roth IRA", "401k", "403b", "Rollover IRA"}
VALID_ACCOUNT_TYPES = TAXABLE_ACCOUNT_TYPES | RETIREMENT_ACCOUNT_TYPES

# Canonical capitalization for a few values whose title-case form is wrong.
_ACCOUNT_TYPE_CANONICAL = {
    "traditional ira": "Traditional IRA",
    "roth ira": "Roth IRA",
    "rollover ira": "Rollover IRA",
    "401k": "401k",
    "401(k)": "401k",
    "403b": "403b",
    "403(b)": "403b",
}


class IngestionError(ValueError):
    """Raised when a portfolio CSV fails validation."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass
class Portfolio:
    """Validated portfolio data plus the client profile derived from it."""

    holdings: pd.DataFrame
    risk_tolerance: str  # The file's answer, or TO_CONFIRM when its rows disagree.
    risk_answers: list[dict]  # Every answer in the file, with its number of rows.
    client_goal: str
    client_goals: list[dict]
    source_name: str = "uploaded.csv"
    warnings: list[str] = field(default_factory=list)


def _normalize_account_type(value: str) -> str:
    return _ACCOUNT_TYPE_CANONICAL.get(value.strip().lower(), value.strip().title())


def _number(value) -> Decimal | None:
    """A number exactly as it is written in the file, or None."""
    text = "" if pd.isna(value) else str(value).strip()
    return Decimal(text) if _NUMBER.fullmatch(text) else None


def _security_types(df: pd.DataFrame) -> pd.DataFrame:
    """The type of every row's security, and where that comes from: file, name or assumed.

    A type given on one row settles every row of the ticker. Cash needs none.
    """
    read = {}
    for ticker, rows in df.groupby("ticker"):
        given, asset_class = [kind for kind in rows["security_type"] if kind], rows["asset_class"].iloc[0]
        named = {type_from_name(name, asset_class) for name in rows["security_name"]} - {None}
        if given:
            read[ticker] = (given[0], "file")
        elif exposure(asset_class) == CASH:
            read[ticker] = (None, None)
        elif named:
            read[ticker] = (FUND if FUND in named else named.pop(), "name")
        else:
            read[ticker] = (COMPANY if is_share(asset_class) else SINGLE, "assumed")
    pairs = [read[ticker] for ticker in df["ticker"]]
    return df.assign(security_type=pd.Series([kind for kind, _ in pairs], index=df.index, dtype=object),
                     type_source=pd.Series([source for _, source in pairs], index=df.index, dtype=object))


def _client_goals(written: pd.Series) -> list[dict]:
    """Every goal in the file, the most common first. Capitals do not make a second goal."""
    keys = written.str.casefold()
    spelling, rows = usual(zip(keys, written)), keys.value_counts()
    return [{"goal": spelling[key], "rows": int(rows[key])} for key in sorted(spelling, key=lambda k: (-rows[k], k))]


def _row_list(rows: list[int]) -> str:
    return f"file row{'s' if len(rows) > 1 else ''} {listed(rows, ROWS_LISTED)}"


def load_portfolio(source, source_name: str = "uploaded.csv") -> Portfolio:
    """Parse and validate a portfolio CSV from a path, bytes, or file object."""
    if isinstance(source, bytes):
        source = BytesIO(source)
    elif isinstance(source, str) and "\n" in source:
        source = StringIO(source)

    try:
        # As text: the default would turn amounts into binary fractions before they reach us.
        df = pd.read_csv(source, skip_blank_lines=True, dtype=str)
    except Exception as exc:  # noqa: BLE001 - surface parse failures uniformly
        raise IngestionError([f"Could not parse CSV: {exc}"]) from exc

    df.columns = [str(c).strip().lower() for c in df.columns]

    errors: list[str] = []
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise IngestionError([f"Missing required column(s): {', '.join(missing)}"])

    df = df.reindex(columns=[*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS]).copy()
    if df.empty:
        raise IngestionError(["CSV contains no holdings rows."])

    for col in ["ticker", "security_name", "asset_class", "sector", "account_type", "risk_tolerance", "client_goal"]:
        missing_text = df[col].isna()
        df[col] = df[col].astype("string").fillna("").str.strip()
        for idx in df.index[missing_text | df[col].eq("")].tolist():
            errors.append(f"Row {idx + 2}: '{col}' is empty.")

    numbers = {col: [_number(value) for value in df[col]] for col in NUMERIC_COLUMNS}
    for col, values in numbers.items():
        for row, value in enumerate(values, start=2):
            if value is None:
                errors.append(f"Row {row}: '{col}' must be a finite number (no missing values or infinity).")
            elif value > MAX_AMOUNT:
                errors.append(f"Row {row}: '{col}' is above the largest number supported ({MAX_AMOUNT:,}).")

    if not errors:
        for col, values in numbers.items():
            errors += [f"Row {row}: '{col}' must not be negative." for row, value in enumerate(values, 2) if value < 0]

    df["ticker"] = df["ticker"].str.upper()

    df["asset_class"] = df["asset_class"].map(tidy_label)
    df["risk_tolerance"] = df["risk_tolerance"].str.title()
    df["account_type"] = df["account_type"].map(_normalize_account_type)

    for idx in df.index[~df["risk_tolerance"].isin(RISK_ANSWERS)].tolist():
        errors.append(
            f"Row {idx + 2}: risk_tolerance '{df.at[idx, 'risk_tolerance']}' is not one of "
            f"{sorted(RISK_ANSWERS)}."
        )
    for idx in df.index[~df["account_type"].isin(VALID_ACCOUNT_TYPES)].tolist():
        errors.append(
            f"Row {idx + 2}: account_type '{df.at[idx, 'account_type']}' is not one of "
            f"{sorted(VALID_ACCOUNT_TYPES)}."
        )

    written = ["" if pd.isna(text) else str(text).strip() for text in df["security_type"]]
    df["security_type"] = [security_type(text) or "" for text in written]
    for row, (text, kind) in enumerate(zip(written, df["security_type"]), start=2):
        if text and not kind:
            errors.append(f"Row {row}: security_type '{text}' is not one of {', '.join(SECURITY_TYPES[:-1])} or "
                          f"{SECURITY_TYPES[-1]}. Leave it blank to have the type read from the name.")

    # A ticker is the security identity in this single-currency demo. Ambiguous
    # classifications must be corrected, not silently split or assigned first.
    for ticker, rows in df.groupby("ticker", sort=False):
        for column in ["asset_class", "sector"]:
            if rows[column].str.casefold().nunique() > 1:
                errors.append(f"Ticker '{ticker}' has conflicting {column} values.")
        if len(set(rows["security_type"]) - {""}) > 1:
            errors.append(f"Ticker '{ticker}' has conflicting security_type values.")

    if errors:
        raise IngestionError(errors)
    df = _security_types(df)

    # Equivalent sector spellings should not split an allocation or rule.
    sectors = df["sector"].str.casefold()
    df["sector"] = sectors.map(usual(zip(sectors, df["sector"])))

    # Every later calculation uses the *_cents columns. The dollar columns hold the same amounts.
    df["shares"] = [float(value) for value in numbers["shares"]]
    rounded_rows: set[int] = set()
    for col in MONEY_COLUMNS:
        parsed = [to_cents(value) for value in numbers[col]]
        if sum(cents for cents, _ in parsed) > MAX_AMOUNT * 100:
            raise IngestionError([f"The {col} total is above the largest amount supported (${MAX_AMOUNT:,})."])
        rounded_rows |= {row for row, (_, rounded) in enumerate(parsed, start=2) if rounded}
        df[f"{col}_cents"] = [cents for cents, _ in parsed]
        df[col] = df[f"{col}_cents"] / 100

    if df["market_value_cents"].sum() <= 0:
        raise IngestionError(["Total market value must be greater than zero."])

    df["unrealized_gain_loss_cents"] = df["market_value_cents"] - df["cost_basis_cents"]
    df["unrealized_gain_loss"] = df["unrealized_gain_loss_cents"] / 100
    df["is_retirement_account"] = df["account_type"].isin(RETIREMENT_ACCOUNT_TYPES)

    warnings: list[str] = []
    if rounded_rows:
        warnings.append(
            f"Amounts with fractions of a cent were rounded to the nearest cent ({_row_list(sorted(rounded_rows))})."
        )
    given = df["risk_tolerance"].value_counts()
    risk_answers = [{"answer": answer, "rows": int(given[answer])} for answer in RISK_ANSWERS if answer in given]
    goals = _client_goals(df["client_goal"])
    if len(goals) > 1:
        named = listed((f"{g['goal']} ({counted(g['rows'], 'row')})" for g in goals), GOALS_NAMED)
        warnings.append(f"The file gives {len(goals)} client goals: {named}. No check depends on the goal.")

    return Portfolio(
        holdings=df,
        risk_tolerance=risk_answers[0]["answer"] if len(risk_answers) == 1 else TO_CONFIRM,
        risk_answers=risk_answers,
        client_goal=listed((g["goal"] for g in goals), GOALS_NAMED),
        client_goals=goals,
        source_name=source_name,
        warnings=warnings,
    )
