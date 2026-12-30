"""SQLite persistence for analysis results and audit records.

- analyses: one row per completed analysis (summary + flags as JSON), never rewritten.
- audit_log: append-only events tied to an analysis, so every result can
  be traced back to its source file (by SHA-256) and engine version.

get_analysis() and list_analyses() return an analysis as it stands today: which findings count can
depend on the client's risk answer, and the advisor may have to confirm that first (see risk.py).
"""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import ENGINE_VERSION, risk
from .review_settings import BEFORE_THEY_WERE_STORED

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "advisorlens.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    source_name TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    risk_tolerance TEXT NOT NULL,
    client_goal TEXT NOT NULL,
    total_market_value REAL NOT NULL,
    flag_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER REFERENCES analyses(id),
    event TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS finding_reviews (
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    finding_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open','discussed','follow_up','resolved')),
    note TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (analysis_id, finding_id)
);
CREATE TABLE IF NOT EXISTS review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    finding_id TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (analysis_id, finding_id, version)
);
CREATE TABLE IF NOT EXISTS review_due_dates (
    analysis_id INTEGER NOT NULL,
    finding_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    due_date TEXT NOT NULL,
    PRIMARY KEY (analysis_id, finding_id, version),
    FOREIGN KEY (analysis_id, finding_id, version) REFERENCES review_events(analysis_id, finding_id, version)
);
CREATE TABLE IF NOT EXISTS review_risk_answers (
    analysis_id INTEGER NOT NULL,
    finding_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    risk_answer TEXT NOT NULL CHECK(risk_answer IN ('Conservative', 'Moderate', 'Aggressive')),
    PRIMARY KEY (analysis_id, finding_id, version),
    FOREIGN KEY (analysis_id, finding_id, version) REFERENCES review_events(analysis_id, finding_id, version)
);
CREATE TABLE IF NOT EXISTS allocation_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    name TEXT NOT NULL,
    input_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS allocation_comparisons_by_analysis ON allocation_comparisons (analysis_id);
CREATE TABLE IF NOT EXISTS households (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version INTEGER NOT NULL,
    profile_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS household_versions (
    household_id INTEGER NOT NULL REFERENCES households(id),
    version INTEGER NOT NULL,
    profile_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (household_id, version)
);
CREATE TABLE IF NOT EXISTS analysis_households (
    analysis_id INTEGER PRIMARY KEY REFERENCES analyses(id),
    household_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    linked_at TEXT NOT NULL,
    FOREIGN KEY (household_id, version) REFERENCES household_versions(household_id, version)
);
CREATE TABLE IF NOT EXISTS briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    created_at TEXT NOT NULL,
    generator TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    brief_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approved_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id INTEGER NOT NULL REFERENCES analyses(id),
    brief_id INTEGER NOT NULL REFERENCES briefs(id),
    household_id INTEGER,
    household_version INTEGER,
    content_json TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    approved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approved_report_files (
    report_id INTEGER NOT NULL REFERENCES approved_reports(id),
    format TEXT NOT NULL CHECK(format IN ('markdown', 'html', 'pdf')),
    body BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY (report_id, format)
);
CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_key TEXT NOT NULL,
    succeeded INTEGER NOT NULL CHECK(succeeded IN (0, 1)),
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS login_attempts_by_time ON login_attempts (created_at);
CREATE TABLE IF NOT EXISTS revoked_sessions (
    session_key TEXT PRIMARY KEY,
    expires_at REAL NOT NULL,
    revoked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS session_epoch (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    not_before REAL NOT NULL,
    reason TEXT NOT NULL,
    set_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS review_risk_answers_no_update BEFORE UPDATE ON review_risk_answers
BEGIN SELECT RAISE(ABORT, 'Confirmed risk answers are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS review_risk_answers_no_delete BEFORE DELETE ON review_risk_answers
BEGIN SELECT RAISE(ABORT, 'Confirmed risk answers are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS allocation_comparisons_no_update BEFORE UPDATE ON allocation_comparisons
BEGIN SELECT RAISE(ABORT, 'Saved comparisons are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS allocation_comparisons_no_delete BEFORE DELETE ON allocation_comparisons
BEGIN SELECT RAISE(ABORT, 'Saved comparisons are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS approved_reports_no_update BEFORE UPDATE ON approved_reports
BEGIN SELECT RAISE(ABORT, 'Approved reports are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS approved_reports_no_delete BEFORE DELETE ON approved_reports
BEGIN SELECT RAISE(ABORT, 'Approved reports are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS approved_report_files_no_update BEFORE UPDATE ON approved_report_files
BEGIN SELECT RAISE(ABORT, 'Approved report files are immutable.'); END;
CREATE TRIGGER IF NOT EXISTS approved_report_files_no_delete BEFORE DELETE ON approved_report_files
BEGIN SELECT RAISE(ABORT, 'Approved report files are immutable.'); END;
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_analysis(
    db_path: Path | str,
    *,
    source_name: str,
    file_sha256_hex: str,
    risk_tolerance: str,
    client_goal: str,
    summary: dict,
    flags: list[dict],
    warnings: list[str],
) -> int:
    with closing(_connect(db_path)) as conn, conn:
        cur = conn.execute(
            """
            INSERT INTO analyses (
                created_at, source_name, file_sha256, engine_version,
                risk_tolerance, client_goal, total_market_value, flag_count,
                summary_json, flags_json, warnings_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _now(),
                source_name,
                file_sha256_hex,
                ENGINE_VERSION,
                risk_tolerance,
                client_goal,
                summary["total_market_value"],
                len(flags),
                json.dumps(summary),
                json.dumps(flags),
                json.dumps(warnings),
            ),
        )
        analysis_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (
                analysis_id,
                "analysis_completed",
                json.dumps(
                    {
                        "source_name": source_name,
                        "file_sha256": file_sha256_hex,
                        "engine_version": ENGINE_VERSION,
                        "flag_count": len(flags),
                        "rule_ids": sorted({f["rule_id"] for f in flags}),
                    }
                ),
                _now(),
            ),
        )
    return analysis_id


def log_event(db_path: Path | str, analysis_id: int | None, event: str, detail: dict) -> None:
    with closing(_connect(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (analysis_id, event, json.dumps(detail), _now()),
        )


def save_brief(db_path: Path | str, analysis_id: int, brief: dict) -> int:
    with closing(_connect(db_path)) as conn, conn:
        cur = conn.execute(
            """
            INSERT INTO briefs (analysis_id, created_at, generator, engine_version, brief_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (analysis_id, _now(), brief["generator"], ENGINE_VERSION, json.dumps(brief)),
        )
        brief_id = int(cur.lastrowid)
        metadata = brief.get("generator_metadata") or {}
        conn.execute(
            "INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)",
            (
                analysis_id,
                "brief_generated",
                json.dumps(
                    {
                        "brief_id": brief_id,
                        "generator": brief["generator"],
                        # Records both LLM successes and fallbacks. Never
                        # includes prompts or secrets — prompt version only.
                        "requested_generator": metadata.get("requested_generator"),
                        "provider": metadata.get("provider"),
                        "model": metadata.get("model"),
                        "prompt_version": metadata.get("prompt_version"),
                        "validation_status": metadata.get("validation_status"),
                        "fallback_reason": metadata.get("fallback_reason"),
                    }
                ),
                _now(),
            ),
        )
    return brief_id


def get_latest_brief(db_path: Path | str, analysis_id: int) -> dict | None:
    with closing(_connect(db_path)) as conn, conn:
        row = conn.execute(
            "SELECT brief_json FROM briefs WHERE analysis_id = ? ORDER BY id DESC LIMIT 1",
            (analysis_id,),
        ).fetchone()
    return json.loads(row["brief_json"]) if row else None


def get_latest_brief_record(db_path: Path | str, analysis_id: int) -> tuple[int, dict] | None:
    """Latest brief with its row id, so a report can cite the exact brief it used."""
    with closing(_connect(db_path)) as conn, conn:
        row = conn.execute(
            "SELECT id, brief_json FROM briefs WHERE analysis_id = ? ORDER BY id DESC LIMIT 1",
            (analysis_id,),
        ).fetchone()
    return (int(row["id"]), json.loads(row["brief_json"])) if row else None


def list_analyses(db_path: Path | str, limit: int = 20) -> list[dict]:
    with closing(_connect(db_path)) as conn, conn:
        rows = [dict(r) for r in conn.execute(
            """
            SELECT a.id, a.created_at, a.source_name, a.file_sha256, a.engine_version,
                   a.risk_tolerance, a.client_goal, a.total_market_value, a.flag_count,
                   EXISTS(SELECT 1 FROM briefs b WHERE b.analysis_id = a.id) AS has_brief,
                   EXISTS(SELECT 1 FROM audit_log l WHERE l.analysis_id = a.id
                     AND l.event NOT IN ('analysis_completed', 'brief_generated')) AS has_saved_work,
                   (SELECT COUNT(*) FROM finding_reviews r
                     WHERE r.analysis_id = a.id AND r.status = 'resolved') AS resolved_count,
                   (SELECT COUNT(*) FROM finding_reviews r
                     WHERE r.analysis_id = a.id AND r.status IN ('discussed', 'follow_up')) AS in_progress_count,
                   json_extract(v.profile_json, '$.name') AS household_name,
                   json_extract(v.profile_json, '$.risk_tolerance') AS household_answer,
                   a.warnings_json
            FROM analyses a
            LEFT JOIN analysis_households h ON h.analysis_id = a.id
            LEFT JOIN household_versions v ON v.household_id = h.household_id AND v.version = h.version
            ORDER BY a.id DESC LIMIT ?
            """,
            (limit,),
        )]
        for row in rows:
            row["has_brief"], row["has_saved_work"] = bool(row["has_brief"]), bool(row["has_saved_work"])
            if risk.is_disputed(row["risk_tolerance"], row.pop("household_answer"), row.pop("warnings_json")):
                analysis = _in_force(conn, row["id"])
                row["risk_tolerance"] = analysis["risk_tolerance"]
                row["flag_count"] = len(listed_findings(conn, analysis))
    return rows


def _in_force(conn: sqlite3.Connection, analysis_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM analyses WHERE id = ?", (analysis_id,)).fetchone()
    if row is None:
        return None
    analysis = dict(row)
    for key in ("summary", "flags", "warnings"):
        analysis[key] = json.loads(analysis.pop(f"{key}_json"))
    analysis["summary"].setdefault("review_settings", BEFORE_THEY_WERE_STORED.to_dict())
    household = conn.execute(
        """SELECT h.household_id, h.version, h.linked_at, v.profile_json FROM analysis_households h
           JOIN household_versions v ON v.household_id = h.household_id AND v.version = h.version
           WHERE h.analysis_id = ?""", (analysis_id,)).fetchone()
    review = conn.execute(
        """SELECT r.status, r.updated_at, a.risk_answer FROM finding_reviews r
           LEFT JOIN review_risk_answers a USING (analysis_id, finding_id, version)
           WHERE r.analysis_id = ? AND r.finding_id = ?""", (analysis_id, risk.conflict_id(analysis_id))).fetchone()
    return risk.in_force(
        analysis,
        household and {"version": household["version"], "profile": json.loads(household["profile_json"])},
        review and dict(review),
    )


def listed_findings(conn: sqlite3.Connection, analysis: dict) -> list[dict]:
    """What Review lists: every finding that counts now, and any other one with saved work on it."""
    worked_on = {r["finding_id"] for r in conn.execute(
        "SELECT finding_id FROM finding_reviews WHERE analysis_id = ?", (analysis["id"],))}
    return [f for f in analysis["findings"] if f["in_force"] or f["finding_id"] in worked_on]


def get_analysis(db_path: Path | str, analysis_id: int) -> dict | None:
    with closing(_connect(db_path)) as conn, conn:
        conn.execute("BEGIN")
        result = _in_force(conn, analysis_id)
        if result is None:
            return None
        audit = conn.execute(
            "SELECT event, detail_json, created_at FROM audit_log WHERE analysis_id = ? ORDER BY id",
            (analysis_id,),
        ).fetchall()
    result["audit_log"] = [
        {"event": a["event"], "detail": json.loads(a["detail_json"]), "created_at": a["created_at"]}
        for a in audit
    ]
    return result
