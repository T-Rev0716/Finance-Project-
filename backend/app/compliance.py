"""Compliance language guard.

AdvisorLens is an advisor-support tool, not a robo-advisor. Output must
never contain direct-advice language. This module is used both by tests
and as a runtime guard on every generated flag.

The ban covers words the app, the advisor or a language model chose. Names that come from the
uploaded file are only quoted: a client may own Best Buy, or have the goal "Guaranteed Income".
Callers pass those names, and they are set aside before the wording around them is checked.
"""

import re
from collections.abc import Iterable
from functools import cached_property

BANNED_PHRASES = [
    r"\bbuy\b",
    r"\bsell\b",
    r"\bguaranteed?\b",
    r"\brisk[- ]free\b",
    r"\bbest investment\b",
    r"\bwill outperform\b",
]

# Extra phrases blocked only in LLM-drafted narrative. The deterministic
# templates are already tested never to use these, so the global list stays
# unchanged; model output gets the stricter scan. Word boundaries keep
# harmless substrings safe (\bhold\b does not match holdings/holder/holds).
LLM_EXTRA_BANNED_PHRASES = [
    r"\bshould invest\b",
    r"\btax[- ]loss harvesting\b",
    r"\bharvest(?:ing|ed)? losses\b",
    r"\bexecute trades?\b",
    r"\brebalance now\b",
    r"\bmake changes to taxable positions\b",
    r"\bhold\b",
]

_BANNED_RE = re.compile("|".join(BANNED_PHRASES), re.IGNORECASE)
_LLM_BANNED_RE = re.compile("|".join(BANNED_PHRASES + LLM_EXTRA_BANNED_PHRASES), re.IGNORECASE)

# Stands in for a name. It is not a word character, so it cannot form or complete a phrase.
_PLACEHOLDER = "\ufffc"

# Endings that people leave off when they write a security's name.
_LEGAL_ENDINGS = frozenset(
    "inc incorporated corp corporation co company companies ltd limited plc llc lp llp sa nv ag se ab "
    "com common stock shares shs ord ordinary class cl a b c new adr ads".split()
)


class ComplianceError(RuntimeError):
    """Raised when generated text violates the language policy."""


def _spellings(name: str) -> list[str]:
    """The full name, then without its legal ending: Best Buy Co Inc, Best Buy Co, Best Buy."""
    words = name.split()
    spellings = [" ".join(words)]
    while len(words) > 1 and words[-1].strip(".,&()").casefold() in _LEGAL_ENDINGS | {""}:
        words.pop()
        spellings.append(" ".join(words).rstrip(",&( "))
    return spellings


def _needs_care(name: str) -> bool:
    """True for a name that contains a banned word and something else. "Buy" alone names nothing."""
    return bool(_LLM_BANNED_RE.search(name)) and bool(re.search(r"\w", _LLM_BANNED_RE.sub("", name)))


def _written_like_a_name(text: str) -> bool:
    """Each banned word inside the name starts with a capital: Best Buy, but not the best buy."""
    return all(m.group(0)[0].isupper() for m in _LLM_BANNED_RE.finditer(text))


class Names:
    """Names from the uploaded file, to be set aside before a text is checked.

    exact: what the app quotes, spelled as in the file (tickers, sectors, the goal, the file name).
    proper: names that people and models write themselves, in full or without the legal ending.
    They count only when capitalized like a name, and never when they are just a banned word.
    """

    def __init__(self, exact: Iterable[str] = (), proper: Iterable[str] = ()):
        self._exact = frozenset(exact)
        self._proper = frozenset(proper)

    # Only names that contain a banned word matter, which is almost always none of them. Longest
    # first, so "Best Buy Co Inc" goes before a shorter name inside it.
    @cached_property
    def _quoted(self) -> list[str]:
        return sorted((n for n in self._exact if _LLM_BANNED_RE.search(n)), key=len, reverse=True)

    @cached_property
    def _spelled(self) -> list[tuple[str, re.Pattern]]:
        spellings = {s for name in self._proper for s in _spellings(name) if _needs_care(s)}
        return [(s, re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, s.split())) + r"(?!\w)", re.IGNORECASE))
                for s in sorted(spellings, key=len, reverse=True)]

    def set_aside(self, text: str) -> str:
        """The text as its author wrote it, with a placeholder where each name was."""
        if text in self._exact:
            return _PLACEHOLDER
        for name in self._quoted:
            if name in text:
                text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", _PLACEHOLDER, text)
        if not _LLM_BANNED_RE.search(text):
            return text
        for _, pattern in self._spelled:
            text = pattern.sub(
                lambda m: _PLACEHOLDER if _written_like_a_name(m.group(0)) else m.group(0), text)
        return text

    def written_in_lower_case(self, text: str) -> list[str]:
        """Names the text contains without their capitals, in their shortest spelling."""
        text = self.set_aside(text)
        found = [spelling for spelling, pattern in self._spelled if pattern.search(text)]
        shortest = [s for s in found if not any(other != s and s.startswith(other) for other in found)]
        return [s if _written_like_a_name(s) else s.title() for s in shortest]


_NAME_COLUMNS = ("ticker", "security_name", "asset_class", "sector", "account_type", "issuer")


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = value.values()
    return [s for v in value for s in _strings(v)] if isinstance(value, Iterable) else []


def names_in_analysis(analysis: dict) -> Names:
    """Every name that a stored analysis, or a brief built from it, can quote."""
    summary = analysis["summary"]
    rows = [*summary.get("holdings", []), *summary["top_holdings"]]
    return Names(
        exact=[analysis["source_name"], *_goals(analysis), *_strings([f["evidence"] for f in analysis["flags"]]),
               *(row[column] for row in rows for column in _NAME_COLUMNS if row.get(column))],
        proper=[*_security_names(analysis), *_goals(analysis)],
    )


def names_for_written_text(analysis: dict, *, goal: bool = False) -> Names:
    """Names that an advisor or a language model may use: the client's holdings and the file.

    The goal is left out of text for a client, where "Guaranteed Income" would read as a promise.
    """
    file_name = analysis["source_name"]
    return Names(exact=[file_name] if "." in file_name else [],  # Without an ending it is ordinary words.
                 proper=[*_security_names(analysis), *(_goals(analysis) if goal else [])])


def _goals(analysis: dict) -> list[str]:
    """Each goal in the file, and the way the app writes them together."""
    return [analysis["client_goal"], *(g["goal"] for g in analysis["summary"].get("client_goals", []))]


def _security_names(analysis: dict) -> list[str]:
    summary = analysis["summary"]
    rows = summary.get("holdings") or summary["top_holdings"]
    return [row[column] for row in rows for column in ("security_name", "issuer") if row.get(column)]


def _find(pattern: re.Pattern, text: str, names: Names | None) -> list[str]:
    found = [m.group(0) for m in pattern.finditer(text)]
    if found and names is not None:
        found = [m.group(0) for m in pattern.finditer(names.set_aside(text))]
    return found


def find_violations(text: str, names: Names | None = None) -> list[str]:
    return _find(_BANNED_RE, text, names)


def find_llm_violations(text: str, names: Names | None = None) -> list[str]:
    """Stricter scan applied to LLM-drafted narrative before it is accepted."""
    return _find(_LLM_BANNED_RE, text, names)


def assert_compliant_text(text: str, context: str = "output", names: Names | None = None) -> None:
    violations = find_violations(text, names)
    if violations:
        raise ComplianceError(f"Banned phrase(s) {violations} found in {context}: {text!r}")


def assert_compliant_flags(flags: list) -> None:
    """Check every human-readable field of every flag before it leaves the engine.

    Every name that a flag quotes is in its own evidence.
    """
    for flag in flags:
        names = Names(exact=_strings(flag.evidence or {}))
        for reader, texts in (("advisor", vars(flag)), ("client", flag.client)):
            for field_name in ("title", "message"):
                assert_compliant_text(texts[field_name], f"{flag.rule_id}.{field_name} for the {reader}", names)
        if flag.rule_id.startswith("tax_") or "tax-loss" in flag.message.lower():
            evidence = flag.evidence or {}
            if evidence.get("account_type") not in (None,) and evidence.get("is_retirement_account"):
                raise ComplianceError(
                    f"Tax-loss language attached to a retirement account in {flag.rule_id}: {evidence}"
                )
