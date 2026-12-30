"""What the file's own words tell the checks: asset class, company or fund, and sector.

The words stay on screen as written. The checks only ask what they can stand for: "Stocks" and
"Private Equity" are equity, "Money Market" is cash, "Semiconductors" belongs to a sector and
"Diversified" to none. A label that does not settle the question is never counted as zero:
a check works out the lowest and the highest amount and says "cannot tell" when it matters.
"""
import re
from collections.abc import Iterable
from functools import lru_cache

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


@lru_cache(maxsize=4096)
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


# --- One company, or a fund? ---

COMPANY, FUND, TREASURY = "Company", "Fund", "US Treasury"
SECURITY_TYPES = (COMPANY, FUND, TREASURY)  # What a file can say.
SINGLE = "Single holding"  # Neither a fund nor shares: one bond, one coin, a stake in a partnership.
_TYPE_WORDS = {word: kind for kind, words in {
    COMPANY: ("company", "single company", "stock", "common stock", "single stock", "equity", "adr"),
    FUND: ("fund", "etf", "mutual fund", "index fund", "money market fund", "closed end fund", "exchange traded fund"),
    TREASURY: ("us treasury", "treasury", "treasuries", "us treasuries"),
}.items() for word in words}


def security_type(written: str) -> str | None:
    """The type a security_type cell stands for, or None when the word is not known."""
    return _TYPE_WORDS.get(" ".join(re.findall(r"[^\W_]+", written.casefold())))


def type_from_name(name: str, asset_class: str) -> str | None:
    """Fund when the name says ETF or Fund. US Treasury when a holding that is not a stock says so."""
    if re.search(r"\betfs?\b|funds?\b", name, re.IGNORECASE):
        return FUND
    if exposure(asset_class) != EQUITY and re.search(
            r"\btreasur(y|ies|ys)\b|\bt-(bill|note|bond)s?\b", f"{asset_class} {name}", re.IGNORECASE):
        return TREASURY
    return None


def is_share(asset_class: str) -> bool:
    """True when the label means shares of a listed company, not a private or venture stake."""
    return exposure(asset_class) == EQUITY and not re.search(r"\b(private|venture)\b", asset_class, re.IGNORECASE)


# --- Sectors ---

# Broad labels, bonds and cash are not sectors, so they are not measured against the sector limit.
NOT_BROKEN_DOWN, OUTSIDE = "Not broken down", "Outside this check"

# The 11 sectors of the Global Industry Classification Standard, with other names and industries used for them.
_SECTOR_WORDS = {
    "Communication Services": "communication services, communications, communication, telecom, telecoms, telecommunications, "
                              "telecommunication services, media, media entertainment, entertainment, interactive media",
    "Consumer Discretionary": "consumer discretionary, consumer cyclical, consumer cyclicals, discretionary, retail, retailing, "
                              "autos, automobiles, automotive, apparel, hotels, restaurants, leisure, travel leisure, homebuilders",
    "Consumer Staples": "consumer staples, consumer defensive, consumer non cyclical, consumer noncyclical, staples, food, "
                        "beverages, food beverage, food beverages, food beverage tobacco, tobacco, household products",
    "Energy": "energy, oil, oil gas, natural gas, coal, energy equipment services",
    "Financials": "financials, financial, financial services, finance, banks, banking, insurance, capital markets",
    "Health Care": "health care, healthcare, health, biotech, biotechnology, pharma, pharmaceuticals, medical devices, "
                   "life sciences, health care equipment, healthcare equipment",
    "Industrials": "industrials, industrial, industrial goods, capital goods, aerospace, aerospace defense, defense, airlines, "
                   "transportation, machinery, construction",
    "Information Technology": "information technology, technology, tech, it, software, software services, semiconductors, "
                              "semiconductor, semis, hardware, technology hardware",
    "Materials": "materials, basic materials, chemicals, metals mining, mining, gold, gold miners, steel",
    "Real Estate": "real estate, reit, reits, property, real estate investment trust, real estate investment trusts",
    "Utilities": "utilities, utility, electric utilities, water utilities",
}
SECTORS = tuple(_SECTOR_WORDS)
_SECTOR_OF = {name: sector for sector, names in _SECTOR_WORDS.items() for name in names.split(", ")}
_BESIDE_SECTOR = frozenset("and the sector sectors industry industries stock stocks equity equities etf etfs fund funds index".split())
_BROAD = _BESIDE_SECTOR | frozenset(
    "diversified broad total market markets large mid small micro cap caps all multi multiple various mixed blend blended balanced "
    "core growth value dividend income international intl global world foreign emerging developed us usa domestic ex non s p 500 "
    "allocation target date asset assets esg europe european asia asian pacific latin america american".split())


@lru_cache(maxsize=4096)
def sector_of(label: str, asset_class: str) -> str:
    """The sector a holding counts towards, or why it counts towards none.

    NOT_BROKEN_DOWN: a label that spans sectors. OUTSIDE: bonds, cash and commodities.
    UNCLASSIFIED: a label that is not known, on a holding that may be a stock.
    """
    held, words = could_be(asset_class), re.findall(r"[^\W_]+", label.casefold())
    if held == {CASH}:
        return OUTSIDE
    sector = _SECTOR_OF.get(" ".join(w for w in words if w not in _BESIDE_SECTOR))
    if sector and not (held == {OTHER} and could_be(label) == {OTHER}):  # Gold bars are not a mining company.
        return sector
    if EQUITY not in held or EQUITY not in could_be(label):
        return OUTSIDE
    return NOT_BROKEN_DOWN if words and _BROAD.issuperset(words) else UNCLASSIFIED
