"""The one place where an amount is compared with a review limit.

Amounts become whole cents once, when a file is read. A share is compared by multiplying
(cash x 100 against total x 10), never by dividing, so "more than 10%" means exactly that:
a share at the limit is within it. Rounded percentages are for display only.
"""
from dataclasses import dataclass
from fractions import Fraction
from numbers import Integral


def _exact(value) -> Fraction:
    # int() first: NumPy integers would overflow silently. str() keeps a number as it is written.
    if isinstance(value, Integral):
        return Fraction(int(value))
    return Fraction(str(value)) if isinstance(value, float) else Fraction(value)


def _half_up(value: Fraction) -> int:
    """The nearest whole number, halves away from zero."""
    size = int(abs(value) + Fraction(1, 2))
    return -size if value < 0 else size


def to_cents(amount) -> tuple[int, bool]:
    """A dollar amount in whole cents, and whether rounding changed it."""
    exact = _exact(amount) * 100
    cents = _half_up(exact)
    return cents, cents != exact


def dollars(cents) -> float:
    """Cents, or an exact fraction of them, as dollars rounded to the cent."""
    return _half_up(_exact(cents)) / 100


def percent(part, whole) -> float:
    """Share of the whole for display: two decimals, halves away from zero."""
    return _half_up(_exact(part) * 10_000 / _exact(whole)) / 100


def exceeds(part, whole, limit_pct) -> bool:
    """True when part is strictly more than limit_pct percent of whole."""
    return _exact(part) * 100 > _exact(limit_pct) * _exact(whole)


def outcome(low, high, whole, limit_pct) -> bool | None:
    """True above the limit, False within it, None when it depends on what the file leaves open."""
    if exceeds(low, whole, limit_pct):
        return True
    return None if exceeds(high, whole, limit_pct) else False


def hidden_excess(part, whole, limit_pct) -> float | None:
    """Dollars above the limit when the rounded share looks exactly equal to it, else None.

    part and whole are in cents.
    """
    if not exceeds(part, whole, limit_pct) or percent(part, whole) != percent(limit_pct, 100):
        return None
    return max(dollars(_exact(part) - _exact(limit_pct) * _exact(whole) / 100), 0.01)


def pct_text(pct: float) -> str:
    """One decimal. A second one only where it says something: 20.0%, 12.25%."""
    return f"{pct:.1f}%" if round(pct, 1) == round(pct, 2) else f"{pct:.2f}%"


def one_decimal(pct: float) -> str:
    """As the browser writes it: 22.25 is 22.3. Python's own formatting says 22.2, and one page would show both."""
    return f"{_half_up(Fraction(pct) * 10) / 10:.1f}"


def shown(pct: float, limit_pct: float) -> str:
    """A share as text: one decimal, or two when one decimal would make it look equal to its limit."""
    return f"{pct:.2f}%" if pct != limit_pct and one_decimal(pct) == one_decimal(limit_pct) else f"{one_decimal(pct)}%"


def share_text(part, whole) -> str:
    """A share as text where no limit is involved. A small amount never reads as nothing."""
    pct = percent(part, whole)
    return "less than 0.1%" if part and pct < 0.05 else f"{one_decimal(pct)}%"


@dataclass(frozen=True)
class Measured:
    """A part of the portfolio beside its limit. low and high differ when the file leaves an amount open."""

    low: int
    high: int
    whole: int
    limit_pct: float

    @property
    def exceeded(self) -> bool | None:
        return outcome(self.low, self.high, self.whole, self.limit_pct)

    @property
    def pct(self) -> float:
        return percent(self.low, self.whole)

    @property
    def highest_pct(self) -> float | None:
        """Only when it differs from the lowest."""
        return percent(self.high, self.whole) if self.high > self.low else None

    @property
    def above_by(self) -> float | None:
        return hidden_excess(self.low, self.whole, self.limit_pct)

    @property
    def limit(self) -> str:
        return pct_text(self.limit_pct)

    @property
    def above(self) -> str:
        """The words before "the 10.0% review threshold": above, or $0.01 above if rounding hides it."""
        return "above" if self.above_by is None else f"${self.above_by:,.2f} above"

    @property
    def share(self) -> str:
        return ("at least " if self.high > self.low else "") + shown(self.pct, self.limit_pct)

