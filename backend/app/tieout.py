"""The report check, run before a client report is approved.

An approved report can never be edited, so two questions are settled first.

1. Does the report match the uploaded file? The app does not keep the file. So file_totals() adds it
   up a second time at upload, without pandas, and the analysis stores the result.
2. Where does each dollar and percent figure come from? One that the advisor typed has to be in the
   analysis, in the household details the report shows, or confirmed by the advisor.

It shows that a figure is on record. It cannot show that the figure stands beside the right holding,
or that the file is complete.
"""
import csv
import io
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from .classification import tidy_label
from .client_wording import for_client
from .ingestion import as_text
from .limits import exceeds, pct_text, percent, to_cents
from .review_settings import used_by
from .wording import counted, listed, quoted

# What a line of the check says, in the order they are shown. Only STOP refuses the approval.
STOP, UNKNOWN, NOTE, OK = "stop", "unknown", "note", "ok"
_ORDER = (STOP, UNKNOWN, NOTE, OK)

MONEY, PERCENT, WORDS = "money", "percent", "words"
FIGURES_LISTED = 6


# --- The uploaded file, added up a second time ---

csv.field_size_limit(2**31 - 1)  # pandas reads a cell of any length, so this reader must too.


def _cents(written: str) -> int:
    """An amount from the file, rounded to whole cents before anything is added, as the analysis does."""
    return int(Decimal(re.sub(r"[$,\s]", "", written)).quantize(Decimal("0.01"), ROUND_HALF_UP) * 100)


def file_totals(csv_bytes: bytes) -> dict:
    """The totals of a file that ingestion has accepted, read again with Python's own CSV reader."""
    text, _ = as_text(csv_bytes)
    header, *rows = (row for row in csv.reader(io.StringIO(text, newline="")) if any(cell.strip() for cell in row))
    names = [name.strip().lower() for name in header]
    asset_class, value, cost = (names.index(column) for column in ("asset_class", "market_value", "cost_basis"))
    classes: Counter[str] = Counter()
    for row in rows:
        classes[tidy_label(row[asset_class])] += _cents(row[value])
    return {"rows": len(rows), "market_value_cents": sum(classes.values()),
            "cost_basis_cents": sum(_cents(row[cost]) for row in rows), "asset_class_cents": dict(classes)}


# --- Reading the figures in a text ---

_SCALES = {"k": 3, "thousand": 3, "m": 6, "mm": 6, "mn": 6, "million": 6, "b": 9, "bn": 9, "billion": 9, "trillion": 12}
_NOT_AMOUNTS = {"401k", "403b", "457b", "3m"}  # Retirement plans and a company.
_IN_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
             "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion half "
             "quarter").replace(" ", "|")
_PERCENT_UNIT = r"%|per\s?cent(?:age[\s-]+points?)?\b|pct\b"

_FIGURE = re.compile(rf"""
    (?<!\d)(?<!\d[.,])                                                  # never from the middle of a number
    (?P<dollar>(?-i:US\s?)?\$\s?-?\s?|(?-i:USD)\s?)?
    (?P<number>\d+(?:[.,]\d+)*|\.\d+)
    (?:(?P<letter>k|mm|mn|m|bn|b)\b|(?:-|\s{{0,3}})(?P<word>thousand|million|billion|trillion)\b)?
    (?:(?:-|\s{{0,3}})(?:(?P<percent>{_PERCENT_UNIT})|(?P<dollars>(?:US\s?)?dollars?\b|USD\b|\$(?!\s?\d))))?
    |
    \b(?:{_IN_WORDS})(?:[\s-]+(?:and[\s-]+)?(?:a[\s-]+)?(?:{_IN_WORDS}))*[\s-]+(?:(?P<percent_in_words>{_PERCENT_UNIT})|dollars?\b)
""", re.IGNORECASE | re.VERBOSE)

# Numbers without a unit that are read as amounts: 885,000 and 885000 and, copied from a file, 950.00.
_AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{5,}(?:\.\d+)?|\d{3,}\.\d\d")


@dataclass(frozen=True)
class Figure:
    """A dollar or percent figure in a text."""

    text: str  # As it is written.
    kind: str
    amounts: tuple[tuple[Decimal, Decimal], ...]  # Each with its rounding: one, two in 5-10%, none in “five percent”.
    start: int
    end: int


def _kind(m: re.Match) -> str | None:
    """MONEY, PERCENT, or None for a number that is neither: 9 holdings, 2026, a 401k."""
    if m["number"] is None:
        return PERCENT if m["percent_in_words"] else MONEY
    if m["percent"]:
        return PERCENT
    if m["dollar"] or m["dollars"]:
        return MONEY
    if m["letter"]:
        return None if m["letter"].lower() == "b" or m[0].lower() in _NOT_AMOUNTS else MONEY
    if m["word"]:
        return MONEY
    text, end = m.string, m.end()
    part_of_a_word = re.match(r"[\w#]", text[m.start() - 1:m.start()]) or re.match(r"\w", text[end:end + 1])
    of_shares = re.match(r"[\s-]?(?:shares?|units?)\b", text[end:end + 8], re.IGNORECASE)
    return MONEY if _AMOUNT.fullmatch(m["number"]) and not part_of_a_word and not of_shares else None


def _value(number: str) -> Decimal:
    """885,000.50 as it is meant. Two points can only separate thousands: 1.000.000."""
    return Decimal(number.replace(",", "").replace(".", "" if number.count(".") > 1 else "."))


def _shares_unit(first: re.Match | None, second: re.Match) -> bool:
    """True for the 5 in "5-10%", "5 to 10 percent" and "5 and 10 percent". Not for a year, or a day before a dash."""
    if first is None or second["number"] is None or second["dollar"]:
        return False
    between = first.string[first.end():second.start()].strip().lower()
    return (between in ("-", "–", "—", "to", "and", "or") and not re.fullmatch(r"(?:19|20)\d\d", first["number"])
            and _value(first["number"]) < _value(second["number"]))


def _amount(number: str, scale: int, kind: str) -> tuple[Decimal, Decimal]:
    """The amount, and how far one on record may be from it: "22%" can stand for 21.5 to 22.5.

    "$1 million" stands for 0.95 to 1.05 million only, or it would cover a portfolio of $850,000.
    """
    written = _value(number)
    value, rounding = written.scaleb(scale), Decimal(5).scaleb(written.as_tuple().exponent - 1 + scale)
    return value, min(rounding, value / 20) if kind == MONEY else rounding


def figures(text: str) -> list[Figure]:
    """Every dollar and percent figure in a text, with or without its sign."""
    found, plain = [], None
    for m in _FIGURE.finditer(text):
        kind = _kind(m)
        if kind is None:
            plain = m
            continue
        parts = [plain, m] if _shares_unit(plain, m) else [m]
        scale = _SCALES.get((m["letter"] or m["word"] or "").lower(), 0)
        start = parts[0].start()
        found.append(Figure(" ".join(text[start:m.end()].split()), kind,
                            tuple(_amount(p["number"], scale, kind) for p in parts if p["number"]), start, m.end()))
        plain = None
    return found


# --- Figures on record ---


def _words(text: str) -> list[str]:
    return [word.strip(".") for word in re.findall(r"[\w.]+", text)]


def _named(holdings: list[dict], text: str) -> set[str]:
    """The tickers of the holdings a text names, by the ticker or by the first word of the name."""
    words = set(_words(text))
    folded = {word.casefold() for word in words}
    return {held["ticker"] for held in holdings if held["ticker"] in words
            or folded.intersection(_words(held["security_name"].casefold().removeprefix("the "))[:1])}


def _sums(holdings: list[dict], named: set[str]) -> Iterator[dict]:
    """What the Portfolio tab works out from the holdings: a security or an account type added up, and gains in percent.

    A holding's gain in percent counts only where the text names the holding. In a large file some
    gain lies near almost any whole percentage, and every wrong one would pass.
    """
    groups = defaultdict(list)
    for index, held in enumerate(holdings):
        for group in (("row", index), ("ticker", held["ticker"]), ("account type", held["account_type"])):
            groups[group].append(held)
    for (kind, _), rows in groups.items():
        value, cost, gain, weight = (float(sum(Decimal(str(row[key])) for row in rows))
                                     for key in ("market_value", "cost_basis", "unrealized_gain_loss", "weight_pct"))
        yield {"market_value": value, "cost_basis": cost, "gain": gain, "weight_pct": weight}
        if cost and (kind == "account type" or rows[0]["ticker"] in named):
            yield {"gain_pct": percent(gain, cost)}


def _on_record(*records) -> dict[str, list]:
    """Every amount and percentage in the records, smallest first, with those inside their names and notes.

    A whole number there is a count, so "$9" does not match 9 holdings. WORDS lists the figures that
    a name or a note writes in words.
    """
    found: dict[str, set] = {MONEY: set(), PERCENT: set(), WORDS: set()}
    texts = set()

    def read(node, key: str = "") -> None:
        if isinstance(node, dict):
            for name, value in node.items():
                read(value, name)
        elif isinstance(node, list):
            for value in node:
                read(value, key)
        elif isinstance(node, float):
            found[PERCENT if key.endswith("pct") else MONEY].add(abs(Decimal(str(node))))
        elif isinstance(node, str) and key in ("amount", "balance"):  # A household's money is stored as text.
            found[MONEY].add(Decimal(node))
        elif isinstance(node, str):
            texts.add(node)

    read(list(records))
    for text in texts:
        for figure in figures(text):
            if figure.amounts:
                found[figure.kind].update(value for value, _ in figure.amounts)
            else:
                found[WORDS].add(figure.text.casefold())
    return {kind: sorted(values) for kind, values in found.items()}


def _known(figure: Figure, record: dict[str, list]) -> bool:
    if not figure.amounts:
        return figure.text.casefold() in record[WORDS]
    values = record[figure.kind]

    def matches(amount: Decimal, rounding: Decimal) -> bool:
        nearest = bisect_left(values, amount - rounding)
        return nearest < len(values) and values[nearest] <= amount + rounding

    return all(matches(*amount) for amount in figure.amounts)


# --- The check ---


def _line(state: str, text: str) -> dict:
    return {"state": state, "text": text}


def _usd(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def _follows(weight_pct: float, part: float, whole: float) -> bool:
    """Whether a printed percentage is the share of the printed dollars, to its last decimal."""
    return abs(to_cents(weight_pct)[0] - to_cents(percent(part, whole))[0]) <= 1


def _against_file(printed: dict, stored: dict | None) -> dict:
    """The totals the report prints beside those of the uploaded file."""
    if stored is None:
        return _line(UNKNOWN, "This analysis was saved without the exact totals of its file, so the totals in this report cannot be "
                              "compared with the uploaded file. Analyze the file again to compare them.")
    total, cost = stored["market_value_cents"], stored["cost_basis_cents"]
    classes = {a["name"]: to_cents(a["market_value"])[0] for a in printed["asset_allocation"]}
    in_report = {"the total value": to_cents(printed["total_market_value"])[0],
                 "the gain or loss": to_cents(printed["total_unrealized_gain_loss"])[0], **classes}
    in_file = {"the total value": total, "the gain or loss": total - cost, **stored["asset_class_cents"]}
    wrong = [f"{name} is {_usd(in_report.get(name, 0))} instead of {_usd(in_file.get(name, 0))}"
             for name in {**in_file, **in_report} if in_report.get(name) != in_file.get(name)]
    if printed["holdings_count"] != stored["rows"]:
        wrong.append(f"it counts {counted(printed['holdings_count'], 'holding')} instead of {stored['rows']}")
    if wrong:
        return _line(STOP, f"The report does not match the uploaded file: {listed(wrong, len(wrong))}. Analyze the file again.")
    return _line(OK, f"Total value, gain and loss, {len(classes)} asset class{'' if len(classes) == 1 else 'es'} and "
                     f"{counted(stored['rows'], 'holding')} match the uploaded file: {_usd(total)}.")


def _adds_up(printed: dict) -> Iterator[dict]:
    """The table of asset classes, beside the total above it."""
    total, rows = printed["total_market_value"], printed["asset_allocation"]
    added, total_cents = sum(to_cents(a["market_value"])[0] for a in rows), to_cents(total)[0]
    if added != total_cents:
        yield _line(STOP, f"The asset classes add up to {_usd(added)}, but the total value is {_usd(total_cents)}. Analyze the file again.")
        return
    if wrong := [a["name"] for a in rows if not _follows(a["weight_pct"], a["market_value"], total)]:
        yield _line(STOP, f"The weight of {listed(wrong, FIGURES_LISTED)} does not follow from the dollar amounts. Analyze the file again.")
    elif (weights := sum(Decimal(str(a["weight_pct"])) for a in rows)) != 100:
        yield _line(NOTE, f"The weights add up to {weights:.2f}% because each one is rounded. The dollar amounts add up exactly.")


# The limit of each finding that has one, and the evidence that is compared with it.
_LIMITS = {
    "concentration_single_holding": ("single_company_max_pct", "market_value", "weight_pct"),
    "concentration_sector": ("sector_max_pct", "market_value", "weight_pct"),
    "cash_drag": ("cash_max_pct", "cash_market_value", "weight_pct"),
    "risk_tolerance_mismatch": ("conservative_equity_max_pct", "equity_market_value", "equity_weight_pct"),
}


def _findings(shown: list[dict], settings, total: float) -> Iterator[dict]:
    """Each finding the client reads has to follow from its own dollars and from the total the report prints."""
    for flag in shown:
        evidence, problem = flag["evidence"], None
        if flag["rule_id"] in _LIMITS:
            setting, amount, weight = _LIMITS[flag["rule_id"]]
            limit, part = getattr(settings, setting), evidence[amount]
            share = f"{_usd(to_cents(part)[0])} of {_usd(to_cents(total)[0])}"
            if not exceeds(part, total, limit):
                problem = f"says more than {pct_text(limit)}, but {share} is not"
            elif not _follows(evidence[weight], part, total):
                problem = f"says {pct_text(evidence[weight])}, but {share} is {pct_text(percent(part, total))}"
        record = _on_record(evidence)
        if problem is None and (wrong := [f.text for f in figures(for_client(flag)["message"]) if not _known(f, record)]):
            problem = f"tells the client {listed(wrong, FIGURES_LISTED)}, which its evidence does not show"
        if problem:
            yield _line(STOP, f"“{flag['title']}” {problem}. Untick it, or analyze the file again.")


def _around(text: str, figure: Figure) -> str:
    """The sentence a figure stands in, cut to a readable length."""
    breaks = [0, *(m.end() for m in re.finditer(r"(?<=[.!?])\s+|\n+", text)), len(text)]
    before = text[max(b for b in breaks if b <= figure.start):figure.start]
    after = text[figure.end:min(b for b in breaks if b >= figure.end)]
    if len(before) > 60:
        before = f"…{before[-60:].partition(' ')[2]}"
    if len(after) > 60:
        after = f"{after[:60].rpartition(' ')[0]}…"
    return " ".join(f"{before}{text[figure.start:figure.end]}{after}".split())


def _without_source(texts: list[tuple[str, str]], record: dict[str, list]) -> list[tuple[Figure, list[str]]]:
    """The figures the advisor typed that are not on record, each with the sentences it stands in."""
    found: dict[str, tuple[Figure, list[str]]] = {}
    for where, text in texts:
        for figure in figures(text):
            if not _known(figure, record):
                found.setdefault(figure.text, (figure, []))[1].append(f"{where}: “{_around(text, figure)}”")
    return [(figure, list(dict.fromkeys(sentences))) for figure, sentences in found.values()]


def _sources(missing: list[Figure], confirmed: list[str], where: str) -> Iterator[dict]:
    """Whether every figure has a source, and what to do about those without one."""
    in_digits, in_words = ([f.text for f in missing if bool(f.amounts) == digits] for digits in (True, False))
    if in_digits:
        it = "it" if len(in_digits) == 1 else "them"
        yield _line(STOP, f"No source found for {listed(in_digits, FIGURES_LISTED)}. Correct {it}, remove {it}, or confirm that you typed {it}.")
    if in_words:
        yield _line(STOP, f"The check reads figures in digits only. Write {listed(quoted(in_words), FIGURES_LISTED)} in digits, or confirm "
                          f"that you typed {'it' if len(in_words) == 1 else 'them'}.")
    if not missing:
        yield _line(OK, (f"You confirmed {listed(confirmed, FIGURES_LISTED)}. Every other" if confirmed else "Every")
                    + f" dollar and percent figure has a source in {where}.")


def check(content: dict, analysis: dict, shown: list[dict], confirmed: Iterable[str] = ()) -> dict:
    """What the advisor reads above the approve button.

    content is the report, shown the findings in it, and confirmed the figures the advisor vouches
    for. typed lists every typed figure without a source, so that the screen can offer to confirm it.
    """
    summary, printed, household, confirmed = analysis["summary"], content["portfolio"], content["household"], set(confirmed)
    texts = [("Summary", content["client_summary"]),
             *((f"Follow-up for {f['title']}", f["client_text"]) for f in content["follow_ups"])]
    holdings = summary.get("holdings", [])
    named = _named(holdings, " ".join(text for pair in texts for text in pair))
    record = _on_record(summary, [flag["evidence"] for flag in analysis["flags"]], list(_sums(holdings, named)),
                        analysis["source_name"], analysis["client_goal"], household)
    typed = _without_source(texts, record)
    against_file = _against_file(printed, summary.get("file_totals"))
    lines = [
        against_file,
        *([] if against_file["state"] == STOP else _adds_up(printed)),
        *_findings(shown, used_by(summary), printed["total_market_value"]),
        *_sources([figure for figure, _ in typed if figure.text not in confirmed],
                  [figure.text for figure, _ in typed if figure.text in confirmed],
                  "this analysis or the household details" if household else "this analysis"),
    ]
    return {"lines": sorted(lines, key=lambda line: _ORDER.index(line["state"])),
            "typed": [{"figure": figure.text, "found_in": sentences, "confirmed": figure.text in confirmed}
                      for figure, sentences in typed]}


def problems(result: dict) -> list[str]:
    """The lines that refuse the approval."""
    return [line["text"] for line in result["lines"] if line["state"] == STOP]
