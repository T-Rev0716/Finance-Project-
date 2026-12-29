"""What the file's own word for an asset class tells the checks.

The label stays on screen as written. The checks only ask what it can stand for: "Stocks" and
"Private Equity" are equity, "Money Market" is cash. A label that does not settle the question is
never counted as zero. could_be() lists every possibility, so a check can work out the lowest and
the highest amount and say "cannot tell" when the answer depends on it.
"""
import re
from collections.abc import Iterable

EQUITY, FIXED_INCOME, CASH, OTHER = "Equity", "Fixed Income", "Cash", "Other"
UNCLASSIFIED = "Unclassified"
_ANYTHING = frozenset({EQUITY, FIXED_INCOME, CASH, OTHER})

# Words that name an asset class. A certificate of deposit or a Treasury bill can be booked as either
# cash or fixed income.
_CASH_LIKE = "bill bills cd cds certificate certificates deposit deposits"
_NAMES = {kind: frozenset(words.split()) for kind, words in {
    EQUITY: "equity equities stock stocks cap venture adr adrs",
    FIXED_INCOME: f"fixed bond bonds debt credit treasury treasuries tips note notes loan loans mortgage mortgages munis {_CASH_LIKE}",
    CASH: f"cash money savings {_CASH_LIKE}",
    OTHER: "commodity commodities gold silver metals crypto cryptocurrency cryptocurrencies bitcoin digital",
}.items()}

# Words that may stand beside such a name without changing it. Any other word leaves doubt.
_PLAIN = frozenset(
    "a and in of the us usa domestic international intl foreign global world developed emerging market markets public private "
    "core total other fund funds etf etfs index asset assets class security securities investment investments".split())
_BESIDE = {kind: _PLAIN | frozenset(words.split()) for kind, words in {
    EQUITY: "common capital large mid small micro all growth value blend dividend income",
    FIXED_INCOME: "income government federal agency corporate municipal muni t high yield investment grade aggregate short "
                  "intermediate long term duration inflation protected backed bank senior floating rate",
    CASH: "equivalent equivalents sweep bank account t high yield government federal municipal prime treasury",
    OTHER: "precious",
}.items()}

# Words that rule out cash without settling the rest, such as funds that mix stocks and bonds.
_NOT_CASH = (_NAMES[EQUITY] | _NAMES[FIXED_INCOME] | _NAMES[OTHER]) - _NAMES[CASH] | frozenset(
    "real estate reit reits property infrastructure alternative alternatives hedge preferred convertible annuity annuities mlp "
    "mlps option options futures derivatives balanced mixed multi blended allocation target lifecycle lifestyle".split())

_ACRONYMS = frozenset("ADR CD ETF ETN EU MBS MLP REIT TIPS UK US USD".split())


def tidy_label(text: str) -> str:
    """One spelling per label whatever its capitals: "us equity" and "US EQUITY" are one class."""
    def word(match: re.Match) -> str:
        upper = match.group(0).upper()
        if upper in _ACRONYMS:
            return upper
        return f"{upper[:-1]}s" if upper.endswith("S") and upper[:-1] in _ACRONYMS else match.group(0).capitalize()

    return re.sub(r"[^\W\d_]+(?:'[^\W\d_]+)?", word, " ".join(text.split()))


def could_be(label: str) -> frozenset[str]:
    """Every asset class that the label can stand for."""
    words = set(re.findall(r"[^\W_]+", label.casefold().replace("u.s.", "us")))
    if {"money", "market"} <= words:
        words.discard("treasury")  # A Treasury money market fund is cash, not a bond.
    named = [kind for kind, names in _NAMES.items() if words & names]
    if named and words <= frozenset().union(*(_NAMES[kind] | _BESIDE[kind] for kind in named)):
        return frozenset(named)
    if CASH not in named and words & _NOT_CASH:
        return _ANYTHING - {CASH}
    return _ANYTHING


def exposure(label: str) -> str:
    """The one asset class that a label stands for, or Unclassified."""
    possible = could_be(label)
    return next(iter(possible)) if len(possible) == 1 else UNCLASSIFIED


def bounds(amounts: Iterable[tuple], wanted: str) -> tuple:
    """Lowest and highest amount that can belong to one asset class, given (label, amount) pairs."""
    low = high = 0
    for label, amount in amounts:
        possible = could_be(label)
        if wanted in possible:
            high += amount
            if len(possible) == 1:
                low += amount
    return low, high
