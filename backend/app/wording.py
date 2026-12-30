"""The file's own words inside sentences."""
from collections import Counter
from collections.abc import Iterable
from datetime import date


def listed(items: Iterable, shown: int = 3, last: str = "and") -> str:
    """A, B and C. A longer list is cut short: A, B, C and 4 more."""
    items = [str(item) for item in items]
    if len(items) > shown:
        items = [*items[:shown], f"{len(items) - shown} more"]
    return f"{', '.join(items[:-1])} {last} {items[-1]}" if len(items) > 1 else "".join(items)


def counted(number: int, noun: str) -> str:
    """1 row, 8 rows."""
    return f"{number} {noun}{'' if number == 1 else 's'}"


def holding_name(evidence: dict) -> str:
    """Apple Inc (AAPL), or Alphabet (GOOG and GOOGL) for several securities of one issuer."""
    if "issuer" in evidence:
        return f"{evidence['issuer']} ({listed(evidence['tickers'])})"
    return f"{evidence['security_name']} ({evidence['ticker']})"


def with_article(noun: str) -> str:
    """a Taxable, an Individual."""
    return f"{'an' if noun[:1].lower() in 'aeiou' else 'a'} {noun}"


def written_day(day: date) -> str:
    """December 1, 2026."""
    return f"{day:%B} {day.day}, {day.year}"


def usual(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    """The most frequent spelling for each key, and between equals the first by alphabet.

    Never the first row's: the order of a file's rows must not decide anything.
    """
    best: dict[str, tuple[int, str]] = {}
    for (key, spelling), times in Counter(pairs).items():
        best[key] = min(best.get(key, (0, "")), (-times, spelling))
    return {key: spelling for key, (_, spelling) in best.items()}


def quoted(labels: Iterable[str]) -> list[str]:
    """Labels from the file, marked as the file's own words."""
    return [f"“{label}”" for label in labels]
