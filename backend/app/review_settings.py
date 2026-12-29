"""The review settings: the four limits an amount is compared with.

AdvisorLens chose them to prompt a conversation. They are not rules of finance. Each analysis
stores the settings it was made with, and every page, brief and report reads them from there. So a
new number here applies to new analyses only.

Two places cannot read them from an analysis and repeat them: frontend/lib/review-settings.ts, for
the landing page, and the table in README.md. tests/test_review_settings.py fails if one differs.
"""
from dataclasses import asdict, dataclass

from .limits import pct_text


@dataclass(frozen=True)
class ReviewSettings:
    """In percent of total portfolio value. Only a share above the number raises a finding."""

    single_company_max_pct: float
    sector_max_pct: float
    cash_max_pct: float
    conservative_equity_max_pct: float

    def to_dict(self) -> dict:
        return asdict(self)

    def in_words(self) -> str:
        return (f"one company above {pct_text(self.single_company_max_pct)}, one sector above "
                f"{pct_text(self.sector_max_pct)}, cash above {pct_text(self.cash_max_pct)}, and stocks above "
                f"{pct_text(self.conservative_equity_max_pct)} for a Conservative answer")


REVIEW_SETTINGS = ReviewSettings(
    single_company_max_pct=20.0,
    sector_max_pct=35.0,
    cash_max_pct=10.0,
    conservative_equity_max_pct=60.0,
)

# Analyses made by engine 0.2.0 or older do not store their settings. They all used these numbers,
# so these must never change, whatever REVIEW_SETTINGS becomes.
BEFORE_THEY_WERE_STORED = ReviewSettings(20.0, 35.0, 10.0, 60.0)


def used_by(summary: dict) -> ReviewSettings:
    """The settings an analysis was made with. db.py fills them in for older records."""
    return ReviewSettings(**summary["review_settings"])
