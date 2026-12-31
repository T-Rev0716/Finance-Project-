"""End-to-end analysis pipeline: ingest -> summarize -> rules -> persist."""

from pathlib import Path

from . import ENGINE_VERSION, analytics, db, rules, tieout
from .ingestion import load_portfolio
from .review_settings import REVIEW_SETTINGS, ReviewSettings

DISCLAIMER = (
    "Prepared for advisor review using synthetic data and deterministic rules only. "
    "Every finding traces to the uploaded file. This is an advisor-support tool and "
    "does not provide investment, tax, or legal advice."
)


def analyze_csv(csv_bytes: bytes, source_name: str, db_path: Path | str,
                settings: ReviewSettings = REVIEW_SETTINGS) -> dict:
    """Run the full pipeline on raw CSV bytes and persist the result, with the settings it used."""
    portfolio = load_portfolio(csv_bytes, source_name=source_name)
    summary = analytics.build_summary(portfolio)
    summary["review_settings"] = settings.to_dict()
    summary["rule_checks"] = rules.run_checks(portfolio, settings)
    summary["file_totals"] = tieout.file_totals(csv_bytes)  # The file is not kept. A client report is compared with this.
    flags = [f.to_dict() for f in rules.run_rules(portfolio, settings)]

    sha = db.file_sha256(csv_bytes)
    analysis_id = db.save_analysis(
        db_path,
        source_name=source_name,
        file_sha256_hex=sha,
        risk_tolerance=portfolio.risk_tolerance,
        client_goal=portfolio.client_goal,
        summary=summary,
        flags=flags,
        warnings=portfolio.warnings,
    )

    analysis = db.get_analysis(db_path, analysis_id)
    return {
        "analysis_id": analysis_id,
        "engine_version": ENGINE_VERSION,
        "source_name": source_name,
        "file_sha256": sha,
        "client_profile": {
            "risk_tolerance": analysis["risk_tolerance"],
            "client_goal": analysis["client_goal"],
        },
        "summary": analysis["summary"],
        "flags": analysis["flags"],
        "warnings": analysis["warnings"],
        "disclaimer": DISCLAIMER,
    }
