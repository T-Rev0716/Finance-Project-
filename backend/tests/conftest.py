import os
import sys
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

REPO_ROOT = BACKEND_DIR.parent
SAMPLES_DIR = REPO_ROOT / "data" / "samples"

# Explicit test-only credentials, set before the app is imported. Never used outside tests.
TEST_BACKEND_SECRET = "test-backend-secret-0123456789abcdefghijklmnop"
TEST_PASSWORD = "test-demo-password"
TEST_SESSION_ID = "test-session-0123456789abcdef"

# The suite must not depend on the shell it runs in: drop inherited AdvisorLens settings
# (database path, LLM provider, secrets) so only what the tests set below applies. The
# Chromium location is a property of the machine, not of the app, so it is kept.
for _name in [n for n in os.environ if n.startswith("ADVISORLENS_") and n != "ADVISORLENS_CHROMIUM_PATH"]:
    del os.environ[_name]

from app import security  # noqa: E402

os.environ["ADVISORLENS_ENV"] = "test"
os.environ["ADVISORLENS_BACKEND_SECRET"] = TEST_BACKEND_SECRET
os.environ["ADVISORLENS_DEMO_PASSWORD_HASH"] = security.hash_password(TEST_PASSWORD, n=2**12)

TEST_SESSION_ISSUED_AT = time.time()

AUTH_HEADERS = {
    security.SECRET_HEADER: TEST_BACKEND_SECRET,
    security.SESSION_HEADER: TEST_SESSION_ID,
    security.ISSUED_HEADER: str(TEST_SESSION_ISSUED_AT),
}


def api_client():
    """A client that calls the API the way the Next.js server does."""
    from fastapi.testclient import TestClient

    from app import main

    return TestClient(main.app, headers=AUTH_HEADERS)



def save_old_analysis(db_path, source_name: str, *, with_brief: bool = False) -> int:
    """Insert an analysis exactly as engine 0.2.0 stored it (recorded with that version's code)."""
    import json
    from unittest import mock

    from app import db

    records = json.loads((BACKEND_DIR / "tests" / "data" / "saved_by_engine_0_2_0.json").read_text())
    record = next(r for r in records if r["source_name"] == source_name)
    with mock.patch.object(db, "ENGINE_VERSION", record["engine_version"]):
        analysis_id = db.save_analysis(
            db_path, file_sha256_hex=record["file_sha256"],
            **{k: record[k] for k in ("source_name", "risk_tolerance", "client_goal", "summary", "flags", "warnings")})
    if with_brief:
        db.save_brief(db_path, analysis_id, {**record["brief"], "analysis_id": analysis_id})
    return analysis_id


HEADER = (
    "ticker,security_name,asset_class,sector,shares,market_value,"
    "cost_basis,account_type,risk_tolerance,client_goal"
)


def make_csv(rows: list[str]) -> str:
    """Build a portfolio CSV from raw holding rows (header added automatically)."""
    return "\n".join([HEADER, *rows]) + "\n"


@pytest.fixture
def samples_dir() -> Path:
    return SAMPLES_DIR


@pytest.fixture
def simple_csv() -> str:
    """A small balanced portfolio (total 100,000) that triggers no flags."""
    return make_csv(
        [
            "VTI,Vanguard Total Stock Market ETF,Equity,Diversified,60,18000.00,15000.00,Taxable,Moderate,Growth",
            "VXUS,Vanguard Total Intl Stock ETF,Equity,Diversified International,300,18000.00,17000.00,Taxable,Moderate,Growth",
            "SCHD,Schwab US Dividend Equity ETF,Equity,Dividend Equity,650,18000.00,14000.00,Roth IRA,Moderate,Growth",
            "BND,Vanguard Total Bond Market ETF,Fixed Income,Bond,275,20000.00,21000.00,Traditional IRA,Moderate,Growth",
            "VCIT,Vanguard Interm-Term Corp Bond ETF,Fixed Income,Corporate Bond,220,18000.00,18000.00,Traditional IRA,Moderate,Growth",
            "SPAXX,Fidelity Government Money Market Fund,Cash,Cash,8000,8000.00,8000.00,Taxable,Moderate,Growth",
        ]
    )
