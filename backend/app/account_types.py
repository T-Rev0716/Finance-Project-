"""The account types of uploaded files and household profiles: one list, one spelling.

The type in a file decides whether the tax check covers a holding, so a file has to name one that
settles it. A household profile may also say Other or Unknown. The household page has the same list
(frontend/lib/households.ts), and a test keeps the two in step.
"""
import re

TAXABLE = ("Taxable", "Individual", "Joint", "Savings")
RETIREMENT = ("Traditional IRA", "Rollover IRA", "Roth IRA", "401(k)", "403(b)")
IN_FILES = TAXABLE + RETIREMENT
IN_HOUSEHOLDS = (*IN_FILES, "Other", "Unknown")


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


_BY_KEY = {_key(name): name for name in IN_FILES}


def account_type(written: str) -> str | None:
    """The listed spelling: 401k and 401 (K) are both 401(k). None when the type is not on the list."""
    return _BY_KEY.get(_key(written))
