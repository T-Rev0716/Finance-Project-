'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { HouseholdContext as Context, HouseholdListItem, householdRequest } from '@/lib/households';
import { formatDay } from '@/lib/format';

export default function HouseholdContext({ analysisId, sourceName, onAttached }: {
  analysisId: number;
  sourceName: string;
  onAttached?: () => void;
}) {
  const [context, setContext] = useState<Context | null>(null);
  const [households, setHouseholds] = useState<HouseholdListItem[]>([]);
  const [selected, setSelected] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(true);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([
      householdRequest<{ context: Context | null }>(`/analyses/${analysisId}/household`),
      householdRequest<{ households: HouseholdListItem[] }>('/households'),
    ])
      .then(([record, list]) => {
        if (active) { setContext(record.context); setHouseholds(list.households); setLoaded(true); }
      })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [analysisId]);

  const chosen = households.find(h => h.id === Number(selected));

  async function attach() {
    if (!chosen) return;
    setBusy(true); setError('');
    try {
      const result = await householdRequest<{ context: Context }>(`/analyses/${analysisId}/household`, 'POST', {
        household_id: chosen.id, expected_version: chosen.version,
      });
      setContext(result.context);
      setConfirming(false);
      onAttached?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to attach context.');
      setConfirming(false);
    } finally { setBusy(false); }
  }

  async function refresh() {
    try {
      const data = await householdRequest<{ households: HouseholdListItem[] }>('/households');
      setHouseholds(data.households); setError(''); setConfirming(false);
    } catch (e) { setError(e instanceof Error ? e.message : 'Refresh failed.'); }
  }

  return (
    <section className="panel" aria-label="Household context">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="panel-title">Household context</h2>
        <Link className="text-sm font-medium text-accent-text underline-offset-4 hover:underline" href="/households">Manage households</Link>
      </div>
      {busy && <p role="status" className="mt-3 text-sm">Loading household context…</p>}
      {error && <p role="alert" className="mt-3 text-sm text-high">{error}</p>}

      {context && (
        <div className="mt-3">
          <p className="font-medium">{context.profile.name} · version {context.version}</p>
          <p className="mt-1 text-sm text-muted">
            Profile as of {formatDay(context.profile.as_of)} · {context.profile.members.map(m => m.name).join(', ') || 'Members not entered'}
          </p>
          <p className="mt-2 text-sm">{context.profile.priorities || 'Priorities not yet recorded.'}</p>
          <details className="mt-3 text-sm">
            <summary className="cursor-pointer">Goals in this saved snapshot</summary>
            <ul className="mt-2 space-y-2">
              {context.profile.goals.map(g => <li key={g.id}>{g.name} · {g.priority} · {g.target_date ? formatDay(g.target_date) : 'Timing unknown'}</li>)}
            </ul>
          </details>
          <p className="mt-3 text-xs leading-5 text-muted">
            This context is fixed to the attached version. Later profile edits do not change it. Portfolio rules still use
            the original CSV inputs; household context only reaches a client report if you select it there.
          </p>
        </div>
      )}

      {!context && loaded && (
        <div className="mt-3">
          <p className="text-sm text-muted">
            Attach a saved household version for meeting context. The association is permanent; create a new analysis to
            use a different snapshot.
          </p>
          <div className="mt-3 space-y-3">
            <div className="min-w-0 text-sm font-medium">
              <label htmlFor={`household-choice-${analysisId}`}>Saved household</label>
              <select
                id={`household-choice-${analysisId}`}
                className="field mt-1"
                value={selected}
                onChange={e => { setSelected(e.target.value); setConfirming(false); }}
                disabled={busy || confirming}
              >
                <option value="">Select a household</option>
                {households.map(h => <option key={h.id} value={h.id}>{h.name} · v{h.version}</option>)}
              </select>
            </div>
            <button type="button" disabled={busy || !chosen || confirming} onClick={() => setConfirming(true)}
              className="btn-primary">
              Attach snapshot
            </button>
            <button type="button" disabled={busy} onClick={refresh} className="btn-quiet">
              Refresh households
            </button>
          </div>
          {confirming && chosen && (
            <div role="group" aria-label="Confirm household attachment" className="mt-4 rounded-md border border-line-strong bg-surface p-4 text-sm">
              <p className="font-medium">Permanently attach this household snapshot?</p>
              <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
                <dt className="text-muted">Household</dt><dd>{chosen.name}</dd>
                <dt className="text-muted">Saved version</dt><dd>{chosen.version}</dd>
                <dt className="text-muted">Analysis</dt><dd>#{analysisId} · {sourceName}</dd>
              </dl>
              <p className="mt-2 text-muted">
                This cannot be undone or changed later. Confirm that this analysis belongs to this household.
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button type="button" disabled={busy} onClick={attach} className="btn-primary">
                  Confirm permanent attachment
                </button>
                <button type="button" disabled={busy} onClick={() => setConfirming(false)} className="btn-secondary">
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
