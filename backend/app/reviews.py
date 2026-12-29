"""Analysis-scoped advisor decisions, separate from immutable engine findings.

A conflict between two risk answers is reviewed like any finding. Resolving it means choosing the
answer that applies, and every page then uses that one (see risk.py).

This local synthetic-data workflow is not an authentication/authorization layer.
"""
import json
from contextlib import closing
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import db, risk

ReviewStatus = Literal['open', 'discussed', 'follow_up', 'resolved']
RiskAnswer = Literal['Conservative', 'Moderate', 'Aggressive']


class ReviewUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    status: ReviewStatus
    note: str = Field(default='', max_length=4000)
    expected_version: int = Field(ge=0, strict=True)
    due_date: date | None = None
    risk_answer: RiskAnswer | None = None

    @model_validator(mode='after')
    def resolution_needs_reason(self):
        if self.status == 'resolved' and not self.note:
            raise ValueError('Add a decision note before resolving a finding.')
        if self.due_date and self.status != 'follow_up':
            raise ValueError('A follow-up date applies only to items with the Follow-up status.')
        return self


class ReviewNotFound(Exception):
    pass


class ReviewConflict(Exception):
    pass


class ReviewInvalid(Exception):
    pass


# A review with what was saved beside it: a due date, or the risk answer that settled a conflict.
_REVIEW = '''SELECT r.*, d.due_date, a.risk_answer FROM finding_reviews r
    LEFT JOIN review_due_dates d USING (analysis_id, finding_id, version)
    LEFT JOIN review_risk_answers a USING (analysis_id, finding_id, version) WHERE r.analysis_id = ?'''


def _analysis(db_path, analysis_id):
    analysis = db.get_analysis(db_path, analysis_id)
    if analysis is None:
        raise ReviewNotFound('Analysis not found.')
    return analysis


def get_reviews(db_path, analysis_id: int) -> dict:
    analysis = _analysis(db_path, analysis_id)
    with closing(db._connect(db_path)) as conn:
        conn.execute('BEGIN')
        states = {r['finding_id']: dict(r) for r in conn.execute(_REVIEW, (analysis_id,))}
        events = [dict(r) for r in conn.execute(
            'SELECT e.finding_id, e.status, e.note, e.version, e.created_at, d.due_date, a.risk_answer FROM review_events e '
            'LEFT JOIN review_due_dates d USING (analysis_id, finding_id, version) '
            'LEFT JOIN review_risk_answers a USING (analysis_id, finding_id, version) '
            'WHERE e.analysis_id = ? ORDER BY e.id DESC', (analysis_id,))]
        findings = db.listed_findings(conn, analysis)
    items = []
    for finding in findings:
        state = states.get(finding['finding_id'], {})
        items.append({
            'finding_id': finding['finding_id'], 'flag': finding['flag'],
            'in_force': finding['in_force'], 'set_aside': finding['set_aside'],
            'status': state.get('status', 'open'), 'note': state.get('note', ''),
            'version': state.get('version', 0), 'updated_at': state.get('updated_at'),
            'due_date': state.get('due_date'), 'risk_answer': state.get('risk_answer'),
            'history': [e for e in events if e['finding_id'] == finding['finding_id']],
        })
    return {'analysis_id': analysis_id, 'items': items}


def update_review(db_path, analysis_id: int, finding_id: str, update: ReviewUpdate) -> dict:
    analysis = _analysis(db_path, analysis_id)
    finding = next((f for f in analysis['findings'] if f['finding_id'] == finding_id), None)
    if finding is None:
        raise ReviewNotFound('Finding does not belong to this analysis.')
    if finding['flag']['rule_id'] != risk.CONFLICT:
        if update.risk_answer:
            raise ReviewInvalid('Only a conflict between risk answers takes a risk answer.')
    elif update.status == 'resolved' and not update.risk_answer:
        raise ReviewInvalid('Choose the risk answer that applies before resolving this finding.')
    elif update.status != 'resolved' and update.risk_answer:
        raise ReviewInvalid('Set the status to Resolved to confirm a risk answer.')
    with closing(db._connect(db_path)) as conn, conn:
        # Serialize writers, then check the version inside the same transaction.
        conn.execute('BEGIN IMMEDIATE')
        current = conn.execute(f'{_REVIEW} AND r.finding_id = ?', (analysis_id, finding_id)).fetchone()
        if (current['version'] if current else 0) != update.expected_version:
            raise ReviewConflict('This finding was updated elsewhere. Reload its latest review before saving.')
        due_date = update.due_date.isoformat() if update.due_date else None
        if current and ((current['status'], current['note'], current['due_date'], current['risk_answer'])
                        == (update.status, update.note, due_date, update.risk_answer)):
            return dict(current)  # No fabricated duplicate audit event.
        return _save(conn, analysis_id, finding_id, current, update.status, update.note, due_date, update.risk_answer)


def _save(conn, analysis_id: int, finding_id: str, current, status: str, note: str, due_date: str | None = None,
          risk_answer: str | None = None, event: str = 'finding_review_updated') -> dict:
    version, now = (current['version'] if current else 0) + 1, db._now()
    conn.execute('''INSERT INTO finding_reviews
        (analysis_id, finding_id, status, note, version, updated_at) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(analysis_id, finding_id) DO UPDATE SET
        status=excluded.status, note=excluded.note, version=excluded.version,
        updated_at=excluded.updated_at''',
        (analysis_id, finding_id, status, note, version, now))
    conn.execute('''INSERT INTO review_events
        (analysis_id, finding_id, status, note, version, created_at) VALUES (?, ?, ?, ?, ?, ?)''',
        (analysis_id, finding_id, status, note, version, now))
    if due_date:
        conn.execute('INSERT INTO review_due_dates (analysis_id, finding_id, version, due_date) VALUES (?, ?, ?, ?)',
                     (analysis_id, finding_id, version, due_date))
    if risk_answer:
        conn.execute('INSERT INTO review_risk_answers (analysis_id, finding_id, version, risk_answer) VALUES (?, ?, ?, ?)',
                     (analysis_id, finding_id, version, risk_answer))
    conn.execute('INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)',
        (analysis_id, event, json.dumps({
            'finding_id': finding_id, 'version': version, 'status': status,
            'previous_status': current['status'] if current else 'open',
            **({'risk_answer': risk_answer} if risk_answer else {}),
        }), now))
    return {'finding_id': finding_id, 'status': status, 'note': note, 'version': version, 'updated_at': now,
            'due_date': due_date, 'risk_answer': risk_answer}


def household_attached(conn, analysis_id: int, profile: dict) -> None:
    """A confirmed answer was given without knowing this profile. If the two differ, it is open again."""
    answer, finding_id = risk.household_answer(profile["risk_tolerance"]), risk.conflict_id(analysis_id)
    current = conn.execute(f'{_REVIEW} AND r.finding_id = ?', (analysis_id, finding_id)).fetchone()
    if answer and current and current['risk_answer'] not in (None, answer):
        _save(conn, analysis_id, finding_id, current, 'open',
              f'Reopened when the household profile was attached. It says {answer}.', event='risk_answer_reopened')


def worklist(db_path, limit: int = 200) -> dict:
    """Findings an advisor has started but not resolved, across every analysis.

    Untouched findings are counted per analysis in the analysis list instead: listing
    them here would bury the follow-ups an advisor actually committed to. Dated items
    come first, soonest first; the client compares dates with its own local today.
    """
    with closing(db._connect(db_path)) as conn:
        conn.execute('BEGIN')
        rows = [dict(r) for r in conn.execute("""
            SELECT r.analysis_id, r.finding_id, r.status, r.note, r.version, r.updated_at, d.due_date,
                   a.source_name, json_extract(v.profile_json, '$.name') AS household_name
            FROM finding_reviews r
            JOIN analyses a ON a.id = r.analysis_id
            LEFT JOIN review_due_dates d USING (analysis_id, finding_id, version)
            LEFT JOIN analysis_households h ON h.analysis_id = r.analysis_id
            LEFT JOIN household_versions v ON v.household_id = h.household_id AND v.version = h.version
            WHERE r.status IN ('follow_up', 'discussed')
            ORDER BY d.due_date IS NULL, d.due_date, r.status = 'discussed', r.updated_at DESC
            LIMIT ?""", (limit,))]
        flags = {(analysis_id, f['finding_id']): f['flag'] for analysis_id in {r['analysis_id'] for r in rows}
                 for f in db._in_force(conn, analysis_id)['findings']}
    items = []
    for row in rows:
        flag = flags.get((row['analysis_id'], row['finding_id']))
        if flag:
            items.append({**row, 'title': flag['title'], 'severity': flag['severity']})
    return {'items': items}
