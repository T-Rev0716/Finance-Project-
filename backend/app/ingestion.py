"""CSV ingestion and validation for synthetic portfolio files.

A portfolio CSV must contain one row per holding with these columns:
ticker, security_name, asset_class, sector, shares, market_value,
cost_basis, account_type, risk_tolerance, client_goal.
Two more are optional. security_type says whether a security is one company or a fund. issuer
names the company behind it, so that two share classes of one company are added together.
Any other column is not read, and a note lists it.

Only synthetic sample data is supported in Phase 1 — no brokerage
connections and no real client data.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from io import StringIO

import pandas as pd

from .account_types import IN_FILES, RETIREMENT, account_type
from .classification import (
    CASH, COMPANY, FUND, SECURITY_TYPES, SINGLE, exposure, is_share, security_type, tidy_label, type_from_name,
)
from .limits import to_cents
from .wording import counted, listed, quoted, usual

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

OPTIONAL_COLUMNS = ["security_type", "issuer"]
COLUMNS = [*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS]
TEXT_COLUMNS = ["ticker", "security_name", "asset_class", "sector", "account_type", "risk_tolerance", "client_goal"]
MONEY_COLUMNS = ["market_value", "cost_basis"]
NUMERIC_COLUMNS = ["shares", *MONEY_COLUMNS]

# 60000, 60,000.00 or 6e4. A comma has to group three digits: 60,00 is refused, not read as 6,000.
_NUMBER = re.compile(r"[+-]?(\d{1,3}(,\d{3})+(\.\d*)?|\d+\.?\d*|\.\d+)(e[+-]?\d{1,3})?", re.ASCII | re.IGNORECASE)
MAX_AMOUNT = 10**13  # Dollars. Whole cents up to here are exact in every number the app stores or shows.
ROWS_LISTED = COLUMNS_LISTED = CELLS_LISTED = 10
CELL_SHOWN = 40  # Characters of the file's own text in a message about it.

# Cells that say there is no value, as spreadsheets and people write it.
_NO_VALUE = ("#N/A", "#N/A N/A", "#NA", "<NA>", "N/A", "NA", "NULL", "NaN", "None", "n/a", "nan", "null")

# Said of a security whose issuer is not known. It is not the name of one.
_NO_ISSUER = frozenset(("", "unknown", "various", "multiple", "other", "none", "na", "n a", "not applicable"))

RISK_ANSWERS = ("Conservative", "Moderate", "Aggressive")
TO_CONFIRM = "To be confirmed"  # Stands in for the risk answer while the sources disagree. See risk.py.
GOALS_NAMED = 5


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


def _short(text: str) -> str:
    return text if len(text) <= CELL_SHOWN else f"{text[:CELL_SHOWN - 1].rstrip()}…"


def _as_text(data: bytes) -> tuple[str, bool]:
    """The file as text, and whether its special characters are assumed: Excel saves a plain CSV as Windows text."""
    if b"\0" not in data:
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                return data.decode(encoding), encoding == "cp1252"
            except UnicodeDecodeError:
                continue
    raise IngestionError(["This is not a CSV text file. Save it from the spreadsheet as “CSV UTF-8” and choose that file."])


def _read_table(source) -> pd.DataFrame:
    """The file as text, under its own column names."""
    try:
        # As text: the default would turn amounts into binary fractions before they reach us. With every word as it is
        # written: pandas would read the ticker NA as an empty cell. And with the header as a row like any other: pandas
        # would rename a column that appears twice, and shift every column by one when the rows are longer than the header.
        table = pd.read_csv(source, skip_blank_lines=True, dtype=str, header=None, keep_default_na=False)
    except Exception as exc:  # noqa: BLE001 - surface parse failures uniformly
        longer = re.search(r"Expected (\d+) fields in line (\d+), saw (\d+)", str(exc))
        raise IngestionError([
            f"Row {longer[2]} has {longer[3]} values for {longer[1]} columns. A value with a comma in it needs quotation "
            'marks, as in "60,000".' if longer else f"Could not parse CSV: {exc}"]) from exc
    table.columns = ["" if pd.isna(name) else str(name).strip() for name in table.iloc[0]]
    return table.iloc[1:].reset_index(drop=True)


def _not_read(table: pd.DataFrame) -> list[str]:
    """The columns this review does not know, as the file writes them. An empty one without a name is no column."""
    unknown = [(name, table.iloc[:, i]) for i, name in enumerate(table.columns) if name.lower() not in COLUMNS]
    names = [quoted([_short(name)])[0] if name else "one without a name" for name, cells in unknown
             if name or cells.fillna("").ne("").any()]
    return list(dict.fromkeys(names))


def _without_no_values(df: pd.DataFrame) -> pd.DataFrame:
    """Cells that say N/A, NA or None as empty ones. NA is also a ticker, unless it stands for several securities."""
    empty, na = df.isin(_NO_VALUE), df["ticker"].eq("NA")
    if df.loc[na, "security_name"].str.strip().str.casefold().nunique() == 1:
        empty["ticker"] &= ~na
    return df.mask(empty)


def _number(value, column: str) -> Decimal | None:
    """A number exactly as it is written in the file, or None. An amount of money may have a dollar sign."""
    text = "" if pd.isna(value) else str(value).strip()
    if column in MONEY_COLUMNS:
        text = re.sub(r"^([+-]?)\$\s*", r"\1", text)
    return Decimal(text.replace(",", "")) if _NUMBER.fullmatch(text) else None


def _not_a_number(value, column: str) -> str:
    if pd.isna(value) or not str(value).strip():
        return f"'{column}' is missing."
    example = "60000 or $60,000.00" if column in MONEY_COLUMNS else "120 or 1,250.5"
    return f"'{column}' is '{_short(str(value).strip())}', not a number such as {example}."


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


def _issuer_key(written) -> str:
    """The same for "Alphabet Inc." and "alphabet inc", and empty when no issuer is named."""
    key = "" if pd.isna(written) else " ".join(re.findall(r"[^\W_]+", str(written).casefold()))
    return "" if key in _NO_ISSUER else key


def _issuers(df: pd.DataFrame) -> pd.Series:
    """The issuer of every row's security, or None. Given on one row, it settles every row of the ticker."""
    keys = df["issuer"].map(_issuer_key)
    named = [(key, " ".join(str(text).split())) for key, text in zip(keys, df["issuer"]) if key]
    of_ticker, spelling = {ticker: key for ticker, key in zip(df["ticker"], keys) if key}, usual(named)
    return pd.Series([spelling.get(of_ticker.get(ticker)) for ticker in df["ticker"]], index=df.index, dtype=object)


def _client_goals(written: pd.Series) -> list[dict]:
    """Every goal in the file, the most common first. Capitals do not make a second goal."""
    keys = written.str.casefold()
    spelling, rows = usual(zip(keys, written)), keys.value_counts()
    return [{"goal": spelling[key], "rows": int(rows[key])} for key in sorted(spelling, key=lambda k: (-rows[k], k))]


def _row_list(rows: list[int]) -> str:
    return f"file row{'s' if len(rows) > 1 else ''} {listed(rows, ROWS_LISTED)}"


def load_portfolio(source, source_name: str = "uploaded.csv") -> Portfolio:
    """Parse and validate a portfolio CSV from a path, bytes, or file object."""
    windows_text = False
    if isinstance(source, bytes):
        text, windows_text = _as_text(source)
        source = StringIO(text)
    elif isinstance(source, str) and "\n" in source:
        source = StringIO(source)

    table = _read_table(source)
    names = [name.lower() for name in table.columns]
    not_read = _not_read(table)

    errors: list[str] = []
    missing = [c for c in REQUIRED_COLUMNS if c not in names]
    if missing:
        raise IngestionError([f"Missing required column(s): {', '.join(missing)}"])
    if repeated := [c for c in COLUMNS if names.count(c) > 1]:
        raise IngestionError([f"The column '{c}' appears {names.count(c)} times. Keep one of them." for c in repeated])

    table.columns = names
    df = _without_no_values(table[[c for c in COLUMNS if c in names]].reindex(columns=COLUMNS))
    if df.empty:
        raise IngestionError(["CSV contains no holdings rows."])

    for col in TEXT_COLUMNS:
        missing_text = df[col].isna()
        df[col] = df[col].astype("string").fillna("").str.strip()
        for idx in df.index[missing_text | df[col].eq("")].tolist():
            errors.append(f"Row {idx + 2}: '{col}' is empty.")

    numbers = {col: [_number(value, col) for value in df[col]] for col in NUMERIC_COLUMNS}
    for col, values in numbers.items():
        for row, (value, written) in enumerate(zip(values, df[col]), start=2):
            if value is None:
                errors.append(f"Row {row}: {_not_a_number(written, col)}")
            elif value > MAX_AMOUNT:
                errors.append(f"Row {row}: '{col}' is above the largest number supported ({MAX_AMOUNT:,}).")

    if not errors:
        for col, values in numbers.items():
            errors += [f"Row {row}: '{col}' must not be negative." for row, value in enumerate(values, 2) if value < 0]

    df["ticker"] = df["ticker"].str.upper()

    df["asset_class"] = df["asset_class"].map(tidy_label)
    answers, accounts = df["risk_tolerance"].tolist(), df["account_type"].tolist()
    df["risk_tolerance"] = df["risk_tolerance"].str.title()
    df["account_type"] = [account_type(text) for text in accounts]
    for col, texts, choices in (("risk_tolerance", answers, RISK_ANSWERS), ("account_type", accounts, IN_FILES)):
        for row, (text, value) in enumerate(zip(texts, df[col]), start=2):
            if text and value not in choices:
                errors.append(f"Row {row}: {col} '{_short(text)}' is not one of {listed(choices, len(choices), 'or')}.")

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
        if len(set(rows["issuer"].map(_issuer_key)) - {""}) > 1:
            errors.append(f"Ticker '{ticker}' has conflicting issuer values.")

    if errors:
        raise IngestionError(errors)
    df = _security_types(df)
    df["issuer"] = _issuers(df)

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
    df["is_retirement_account"] = df["account_type"].isin(RETIREMENT)

    warnings: list[str] = []
    if not_read:
        warnings.append(f"This review does not read {'this column' if len(not_read) == 1 else 'these columns'} of the file: "
                        f"{listed(not_read, COLUMNS_LISTED)}.")
    special = dict.fromkeys(cell for col in (*TEXT_COLUMNS, "issuer") for cell in df[col] if cell and not cell.isascii())
    if windows_text and special:
        warnings.append(f"The file is not saved as UTF-8, so its special characters were read as Windows text: "
                        f"{listed(quoted(map(_short, special)), CELLS_LISTED)}. If one is wrong, save the file as “CSV UTF-8” "
                        "and analyze it again.")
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
