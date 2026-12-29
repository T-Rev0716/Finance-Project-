"""Lists inside sentences."""
from collections.abc import Iterable


def listed(items: Iterable, shown: int = 3) -> str:
    """A, B and C. A longer list is cut short: A, B, C and 4 more."""
    items = [str(item) for item in items]
    if len(items) > shown:
        items = [*items[:shown], f"{len(items) - shown} more"]
    return f"{', '.join(items[:-1])} and {items[-1]}" if len(items) > 1 else "".join(items)


def quoted(labels: Iterable[str]) -> list[str]:
    """Labels from the file, marked as the file's own words."""
    return [f"“{label}”" for label in labels]
