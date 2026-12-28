"""Analysis-scoped advisor decisions, separate from immutable engine findings.

This local synthetic-data workflow is not an authentication/authorization layer.
"""
import hashlib
import json
from contextlib import closing
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import db

ReviewStatus = Literal['open', 'discussed', 'follow_up', 'resolved']


class ReviewUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    status: ReviewStatus
    note: str = Field(default='', max_length=4000)
    expected_version: int = Field(ge=0, strict=True)
    due_date: date | None = None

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


def finding_ids(analysis: dict) -> list[str]:
    # Original index distinguishes even identical rule/evidence rows. Stored
    # findings are immutable; identities are stable across reloads and restarts.
    return [hashlib.sha256(json.dumps(
        [analysis['id'], index, flag], sort_keys=True, separators=(',', ':')
    ).encode()).hexdigest()[:24] for index, flag in enumerate(analysis['flags'])]


def _analysis(db_path, analysis_id):
    analysis = db.get_analysis(db_path, analysis_id)
    if analysis is None:
        raise ReviewNotFound('Analysis not found.')
    return analysis


def get_reviews(db_path, analysis_id: int) -> dict:
    analysis = _analysis(db_path, analysis_id)
    with closing(db._connect(db_path)) as conn:
        conn.execute('BEGIN')
        states = {r['finding_id']: dict(r) for r in conn.execute(
            'SELECT r.*, d.due_date FROM finding_reviews r LEFT JOIN review_due_dates d '
            'USING (analysis_id, finding_id, version) WHERE r.analysis_id = ?', (analysis_id,))}
        events = [dict(r) for r in conn.execute(
            'SELECT e.finding_id, e.status, e.note, e.version, e.created_at, d.due_date FROM review_events e '
            'LEFT JOIN review_due_dates d USING (analysis_id, finding_id, version) '
            'WHERE e.analysis_id = ? ORDER BY e.id DESC', (analysis_id,))]
    items = []
    for finding_id, flag in zip(finding_ids(analysis), analysis['flags']):
        state = states.get(finding_id, {})
        items.append({
            'finding_id': finding_id, 'flag': flag,
            'status': state.get('status', 'open'), 'note': state.get('note', ''),
            'version': state.get('version', 0), 'updated_at': state.get('updated_at'),
            'due_date': state.get('due_date'),
            'history': [e for e in events if e['finding_id'] == finding_id],
        })
    return {'analysis_id': analysis_id, 'items': items}


def update_review(db_path, analysis_id: int, finding_id: str, update: ReviewUpdate) -> dict:
    analysis = _analysis(db_path, analysis_id)
    if finding_id not in finding_ids(analysis):
        raise ReviewNotFound('Finding does not belong to this analysis.')
    with closing(db._connect(db_path)) as conn, conn:
        # Serialize writers, then check the version inside the same transaction.
        conn.execute('BEGIN IMMEDIATE')
        current = conn.execute(
            'SELECT r.*, d.due_date FROM finding_reviews r LEFT JOIN review_due_dates d '
            'USING (analysis_id, finding_id, version) WHERE r.analysis_id = ? AND r.finding_id = ?',
            (analysis_id, finding_id)).fetchone()
        version = current['version'] if current else 0
        if version != update.expected_version:
            raise ReviewConflict('This finding was updated elsewhere. Reload its latest review before saving.')
        due_date = update.due_date.isoformat() if update.due_date else None
        if current and (current['status'], current['note'], current['due_date']) == (update.status, update.note, due_date):
            return dict(current)  # No fabricated duplicate audit event.
        version += 1
        now = db._now()
        conn.execute('''INSERT INTO finding_reviews
            (analysis_id, finding_id, status, note, version, updated_at) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(analysis_id, finding_id) DO UPDATE SET
            status=excluded.status, note=excluded.note, version=excluded.version,
            updated_at=excluded.updated_at''',
            (analysis_id, finding_id, update.status, update.note, version, now))
        conn.execute('''INSERT INTO review_events
            (analysis_id, finding_id, status, note, version, created_at) VALUES (?, ?, ?, ?, ?, ?)''',
            (analysis_id, finding_id, update.status, update.note, version, now))
        if due_date:
            conn.execute('INSERT INTO review_due_dates (analysis_id, finding_id, version, due_date) VALUES (?, ?, ?, ?)',
                         (analysis_id, finding_id, version, due_date))
        conn.execute('INSERT INTO audit_log (analysis_id, event, detail_json, created_at) VALUES (?, ?, ?, ?)',
            (analysis_id, 'finding_review_updated', json.dumps({
                'finding_id': finding_id, 'version': version, 'status': update.status,
                'previous_status': current['status'] if current else 'open',
            }), now))
    return {'finding_id': finding_id, 'status': update.status, 'note': update.note,
            'version': version, 'updated_at': now, 'due_date': due_date}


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
        flags = {}
        for analysis_id in {r['analysis_id'] for r in rows}:
            stored = conn.execute('SELECT flags_json FROM analyses WHERE id = ?', (analysis_id,)).fetchone()
            analysis = {'id': analysis_id, 'flags': json.loads(stored['flags_json'])}
            flags[analysis_id] = dict(zip(finding_ids(analysis), analysis['flags']))
    items = []
    for row in rows:
        flag = flags[row['analysis_id']].get(row['finding_id'])
        if flag:
            items.append({**row, 'title': flag['title'], 'severity': flag['severity']})
    return {'items': items}
