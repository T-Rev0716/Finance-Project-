import pytest

from app import compliance
from app.ingestion import load_portfolio
from app.rules import run_rules
from app.service import DISCLAIMER


def test_banned_phrases_detected():
    assert compliance.find_violations("You should buy this stock") == ["buy"]
    assert compliance.find_violations("Sell it now, it's guaranteed and risk-free") == [
        "Sell",
        "guaranteed",
        "risk-free",
    ]
    assert compliance.find_violations("This will outperform, it's the best investment") == [
        "will outperform",
        "best investment",
    ]


def test_advisor_support_language_passes():
    compliance.assert_compliant_text(
        "Consider reviewing this position; it may indicate concentration risk."
    )


def test_word_boundaries_do_not_false_positive():
    # 'sell' inside 'counselling', 'buy' inside 'buyback' must not match.
    assert compliance.find_violations("counselling about buyback programs") == []


def test_assert_raises_on_violation():
    with pytest.raises(compliance.ComplianceError):
        compliance.assert_compliant_text("buy more of this")


def test_all_sample_flag_output_is_compliant(samples_dir):
    for path in samples_dir.glob("*.csv"):
        for flag in run_rules(load_portfolio(path.read_bytes())):
            compliance.assert_compliant_text(flag.title)
            compliance.assert_compliant_text(flag.message)
            compliance.assert_compliant_text(flag.threshold)


def test_a_tax_note_on_a_retirement_account_is_refused(samples_dir):
    """The rule never writes one. This guard is the second lock."""
    flags = run_rules(load_portfolio((samples_dir / "margaret_retiree_tech_heavy.csv").read_bytes()))
    note = next(f for f in flags if f.rule_id == "tax_review_taxable_loss")
    compliance.assert_compliant_flags([note])
    note.evidence["is_retirement_account"] = True
    with pytest.raises(compliance.ComplianceError, match="retirement account"):
        compliance.assert_compliant_flags([note])


def test_disclaimer_is_compliant():
    compliance.assert_compliant_text(DISCLAIMER)
