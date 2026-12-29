"""The one place where an amount is compared with a review limit.

Amounts become whole cents once, when a file is read. A share is compared by multiplying
(cash x 100 against total x 10), never by dividing, so "more than 10%" means exactly that:
a share at the limit is within it. Rounded percentages are for display only.
"""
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


def above(excess: float | None) -> str:
    """The words before "the 10.0% review threshold": above, or $0.01 above if rounding hides it."""
    return "above" if excess is None else f"${excess:,.2f} above"
