'use client';

import AppShell from '@/components/AppShell';
import { cloneElement, isValidElement, useCallback, useEffect, useId, useState } from 'react';
import type { ReactElement, ReactNode } from 'react';
import { formatDateTime, formatDay, formatMoney } from '@/lib/format';
import { useUnsaved } from '@/lib/unsaved';
import { ACCOUNT_TYPES, Account, CASH_FLOW_KINDS, CashFlow, Household, HouseholdError, HouseholdListItem, HouseholdVersion, Profile, demoProfile, emptyProfile, householdRequest } from '@/lib/households';

const input = 'field mt-1';
const secondary = 'btn-secondary';
const primary = 'btn-primary';
const money = (value: string | null) => value === null ? 'Not established' : formatMoney(Number(value));

/** What the withdrawals do to the monthly balance. They are said beside it and never inside it. */
function withdrawalText({ cash_flow_complete, monthly_net, monthly_withdrawals, monthly_after_withdrawals }: Household['summary']): string {
  if (!cash_flow_complete) return 'Complete the inventory to calculate';
  if (!monthly_withdrawals) return 'Based on the completed inventory';
  const drawn = `Withdrawals of ${money(monthly_withdrawals)} a month`, left = Number(monthly_after_withdrawals);
  if (Number(monthly_net) >= 0) return `${drawn} are not included.`;
  if (left < 0) return `${drawn} leave ${formatMoney(-left)} of this shortfall uncovered.`;
  return left > 0 ? `${drawn} cover this shortfall and leave ${formatMoney(left)}.` : `${drawn} cover this shortfall.`;
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  const id = useId();
  return <div className="min-w-0"><label htmlFor={id} className="block text-sm font-medium text-ink">{label}</label>{isValidElement(children) ? cloneElement(children as ReactElement<{ id?: string }>, { id }) : children}</div>;
}
function Section({ title, detail, children }: { title: string; detail: string; children: ReactNode }) {
  return <section className="panel"><h2 className="panel-title">{title}</h2><p className="mb-5 mt-1 text-sm text-muted">{detail}</p>{children}</section>;
}
function Remove({ onClick, name }: { onClick: () => void; name: string }) {
  return <button type="button" onClick={onClick} className="text-sm text-high underline underline-offset-4" aria-label={`Remove ${name}`}>Remove</button>;
}

export default function HouseholdsPage() {
  const [list, setList] = useState<HouseholdListItem[]>([]);
  const [saved, setSaved] = useState<Household | null>(null);
  const [draft, setDraft] = useState<Profile>(emptyProfile);
  const [baseline, setBaseline] = useState(() => JSON.stringify(emptyProfile()));
  const [versions, setVersions] = useState<HouseholdVersion[]>([]);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const dirty = JSON.stringify(draft) !== baseline;
  const refreshList = useCallback(async () => {
    const response = await householdRequest<{ households: HouseholdListItem[] }>('/households');
    setList(response.households);
  }, []);
  useEffect(() => {
    let active = true;
    householdRequest<{ households: HouseholdListItem[] }>('/households')
      .then(result => { if (active) setList(result.households); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, []);
  useUnsaved('household', 'household profile', dirty);

  function accept(record: Household) {
    setSaved(record); setDraft(record.profile); setBaseline(JSON.stringify(record.profile)); setConflict(false); setVersions([]);
  }
  const canLeave = () => !dirty || window.confirm('Discard your unsaved household changes?');
  async function open(id: number) {
    if (!canLeave()) return;
    setBusy(true); setError(''); setStatus('');
    try { accept(await householdRequest<Household>(`/households/${id}`)); }
    catch (e) { setError(e instanceof Error ? e.message : 'Unable to load household.'); }
    finally { setBusy(false); }
  }
  function startNew(example = false) {
    if (!canLeave()) return;
    const blank = emptyProfile(); setSaved(null); setVersions([]); setBaseline(JSON.stringify(blank));
    setDraft(example ? demoProfile() : blank); setStatus(''); setError(''); setConflict(false);
  }
  async function save() {
    setBusy(true); setError(''); setStatus('');
    try {
      const record = await householdRequest<Household>(saved ? `/households/${saved.id}` : '/households', saved ? 'PUT' : 'POST', saved ? { profile: draft, expected_version: saved.version } : draft);
      accept(record); setStatus(`Household saved · version ${record.version}.`);
      setList(previous => [{ id: record.id, name: record.profile.name, version: record.version }, ...previous.filter(h => h.id !== record.id)]);
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to save household.'); setConflict(e instanceof HouseholdError && e.status === 409); }
    finally { setBusy(false); }
  }
  function change<K extends keyof Profile>(key: K, value: Profile[K]) { setDraft(p => ({ ...p, [key]: value })); setStatus(''); }
  function editRow<K extends 'members' | 'goals' | 'accounts' | 'cash_flows'>(key: K, id: string, patch: Partial<Profile[K][number]>) {
    setDraft(p => ({ ...p, [key]: p[key].map(row => row.id === id ? { ...row, ...patch } : row), ...(key === 'cash_flows' ? { cash_flow_complete: false } : {}) })); setStatus('');
  }
  function removeRow(key: 'members' | 'goals' | 'accounts' | 'cash_flows', id: string) {
    if (key === 'members' && draft.accounts.some(a => a.owner_ids.includes(id))) { setError('Update account ownership before removing this member.'); return; }
    setDraft(p => ({ ...p, [key]: p[key].filter(row => row.id !== id), ...(key === 'cash_flows' ? { cash_flow_complete: false } : {}) })); setStatus('');
  }
  const summary = saved?.summary;
  return <AppShell active="households">
      <div className="mb-6"><h1 className="text-2xl font-semibold tracking-tight">Households</h1><p className="mt-1 max-w-prose text-sm text-muted">The goals, ownership and cash flow behind a portfolio, in USD.</p></div>
      <div className="grid items-start gap-6 lg:grid-cols-[240px_minmax(0,1fr)]">
        <aside className="rounded-lg border border-line bg-surface p-4"><h2 className="mb-3 panel-title">Saved households</h2>
          <div className="space-y-2">{list.map(h => <button key={h.id} type="button" disabled={busy} onClick={() => open(h.id)} className={`block w-full break-words rounded-lg p-3 text-left text-sm ${saved?.id === h.id ? 'bg-accent-soft font-semibold text-accent-text' : 'hover:bg-sunken'}`}>{h.name}<span className="mt-1 block text-xs font-normal text-muted">Version {h.version}</span></button>)}</div>
          {!list.length && <p className="mb-4 text-sm text-muted">No saved households yet.</p>}
          <div className="mt-4 grid gap-2 border-t border-line pt-4"><button type="button" className={secondary} disabled={busy} onClick={() => startNew()}>New household</button><button type="button" className={secondary} disabled={busy} onClick={() => startNew(true)}>Use fictional example</button><button type="button" className="text-xs text-muted underline" disabled={busy} onClick={() => refreshList().catch(e => setError(e.message))}>Refresh list</button></div>
        </aside>
        <div className="min-w-0 space-y-5">
          {summary && <section aria-label="Saved household summary" className="rounded-lg bg-shell p-5 text-white sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-sm font-medium text-teal-100/80">Saved snapshot · version {saved.version}</h2>{dirty && <span className="rounded-full bg-medium-soft px-3 py-1 text-xs text-medium">Unsaved changes below</span>}</div>
            <div className="mt-5 grid gap-6 sm:grid-cols-3"><div><p className="text-xs text-teal-100/80">Known account balances</p><p className="mt-2 text-2xl font-semibold">{saved.profile.accounts.length ? money(summary.known_account_total) : 'Not entered'}</p><p className="mt-1 text-xs text-teal-100/70">{summary.account_total_complete ? 'All listed balances entered' : 'Incomplete account inventory'}</p></div>
              <div><p className="text-xs text-teal-100/80">Monthly income minus spending</p><p className="mt-2 text-2xl font-semibold">{money(summary.monthly_net)}</p><p className="mt-1 text-xs text-teal-100/70">{withdrawalText(summary)}</p></div>
              <div><p className="text-xs text-teal-100/80">Questions to resolve</p><p className="mt-2 text-2xl font-semibold">{summary.missing_information.length}</p><p className="mt-1 text-xs text-teal-100/70">{summary.estimated_items} estimated inputs</p></div></div>
            {summary.mixed_valuation_dates && <p className="mt-4 text-sm text-amber-200">Balances use different valuation dates; this is not a same-date portfolio total.</p>}
            <details className="mt-5 border-t border-white/15 pt-4"><summary className="cursor-pointer text-sm">Preparation checklist & annual cash flow</summary><ul className="mt-3 list-inside list-disc space-y-2 text-sm text-teal-100/80">{summary.missing_information.map((item, index) => <li key={index}>{item}</li>)}</ul>
              <dl className="mt-4 grid grid-cols-2 gap-3 text-sm"><div><dt className="text-teal-100/70">Known annual income</dt><dd>{money(summary.annual_known.income)}</dd></div><div><dt className="text-teal-100/70">Known annual expenses</dt><dd>{money(summary.annual_known_expenses)}</dd></div><div><dt className="text-teal-100/70">Annual irregular expenses</dt><dd>{money(summary.annual_known.irregular)}</dd></div><div><dt className="text-teal-100/70">Annual income minus spending</dt><dd>{money(summary.annual_net)}</dd></div>{Number(summary.annual_known.withdrawal) > 0 && <><div><dt className="text-teal-100/70">Known annual withdrawals</dt><dd>{money(summary.annual_known.withdrawal)}</dd></div><div><dt className="text-teal-100/70">After withdrawals</dt><dd>{money(summary.annual_after_withdrawals)}</dd></div></>}</dl>
            </details>
          </section>}
          <form onSubmit={e => { e.preventDefault(); save(); }} className="space-y-5">
          <fieldset disabled={busy} className="min-w-0 space-y-5">
          <Section title="Household context" detail="Record what matters to the client. Blank amounts remain unknown; enter 0 only when zero is confirmed.">
            <div className="grid gap-4 sm:grid-cols-2"><Field label="Household name"><input className={input} required maxLength={120} value={draft.name} onChange={e => change('name', e.target.value)} /></Field><Field label="Profile as of"><input className={input} required type="date" value={draft.as_of} onChange={e => change('as_of', e.target.value)} /></Field></div>
            <div className="mt-4"><Field label="Priorities and values"><textarea className={input} maxLength={2000} rows={2} value={draft.priorities} onChange={e => change('priorities', e.target.value)} placeholder="What does a good outcome look like for this household?" /></Field></div>
            <div className="mt-4 grid gap-4 sm:grid-cols-2"><Field label="Discussed risk tolerance"><select className={input} value={draft.risk_tolerance} onChange={e => change('risk_tolerance', e.target.value as Profile['risk_tolerance'])}>{['unknown','conservative','moderate','aggressive'].map(v => <option key={v} value={v}>{v}</option>)}</select></Field><Field label="Capacity for loss — advisor notes"><textarea className={input} rows={2} maxLength={2000} value={draft.risk_capacity_notes} onChange={e => change('risk_capacity_notes', e.target.value)} placeholder="Liquidity needs, time horizon and ability to withstand loss" /></Field></div>
          </Section>
          <Section title="People & retirement timing" detail="Account ownership refers to these members. Dates are planning inputs, not retirement projections.">
            <div className="space-y-4">{draft.members.map((m, i) => <div key={m.id} className="grid items-end gap-3 rounded-lg bg-sunken p-4 sm:grid-cols-[1fr_1fr_auto]"><Field label={`Member ${i+1} name`}><input className={input} required maxLength={120} value={m.name} onChange={e => editRow('members', m.id, { name: e.target.value })} /></Field><Field label={`Member ${i+1} retirement date`}><input className={input} type="date" value={m.retirement_date ?? ''} onChange={e => editRow('members', m.id, { retirement_date: e.target.value || null })} /></Field><Remove name={`member ${i+1}`} onClick={() => removeRow('members', m.id)} /></div>)}</div>
            <button type="button" className={`${secondary} mt-4`} onClick={() => change('members', [...draft.members, { id: crypto.randomUUID(), name: '', retirement_date: null }])}>Add member</button>
          </Section>
          <Section title="Goals & priorities" detail="Capture a target and deadline where known. Goals do not automatically change portfolio rules or spending totals.">
            <div className="space-y-4">{draft.goals.map((g, i) => <div key={g.id} className="rounded-lg border border-line p-4"><div className="grid gap-3 sm:grid-cols-2"><Field label={`Goal ${i+1} name`}><input className={input} required maxLength={120} value={g.name} onChange={e => editRow('goals',g.id,{name:e.target.value})} /></Field><Field label={`Goal ${i+1} priority`}><select className={input} value={g.priority} onChange={e => editRow('goals',g.id,{priority:e.target.value as typeof g.priority})}>{['essential','important','aspirational'].map(v=><option key={v}>{v}</option>)}</select></Field><Field label={`Goal ${i+1} target amount (USD)`}><input className={input} type="number" min="0" max="1000000000000" step="0.01" placeholder="Unknown" value={g.amount ?? ''} onChange={e => editRow('goals',g.id,{amount:e.target.value || null})} /></Field><Field label={`Goal ${i+1} target date`}><input className={input} type="date" value={g.target_date ?? ''} onChange={e => editRow('goals',g.id,{target_date:e.target.value || null})} /></Field></div><div className="mt-3"><Remove name={`goal ${i+1}`} onClick={() => removeRow('goals',g.id)} /></div></div>)}</div>
            <button type="button" className={`${secondary} mt-4`} onClick={() => change('goals',[...draft.goals,{id:crypto.randomUUID(),name:'',priority:'important',target_date:null,amount:null}])}>Add goal</button>
          </Section>
          <Section title="Accounts & ownership" detail="Manual account inventory. These balances are separate from uploaded holdings and do not constitute net worth. Joint accounts are counted once.">
            <div className="space-y-4">{draft.accounts.map((a,i) => <div key={a.id} className="rounded-lg border border-line p-4"><div className="grid gap-3 sm:grid-cols-2"><Field label={`Account ${i+1} name`}><input className={input} required maxLength={120} value={a.name} onChange={e=>editRow('accounts',a.id,{name:e.target.value})} /></Field><Field label={`Account ${i+1} type`}><select className={input} value={a.account_type} onChange={e=>editRow('accounts',a.id,{account_type:e.target.value as Account['account_type']})}>{ACCOUNT_TYPES.map(v=><option key={v}>{v}</option>)}</select></Field><Field label={`Account ${i+1} balance (USD)`}><input className={input} type="number" min="0" max="1000000000000" step="0.01" placeholder="Unknown" value={a.balance ?? ''} onChange={e=>editRow('accounts',a.id,{balance:e.target.value || null})} /></Field><Field label={`Account ${i+1} valuation date`}><input className={input} type="date" required={a.balance!==null} value={a.as_of ?? ''} onChange={e=>editRow('accounts',a.id,{as_of:e.target.value || null})} /></Field><Field label={`Account ${i+1} evidence`}><select className={input} value={a.evidence} onChange={e=>editRow('accounts',a.id,{evidence:e.target.value as Account['evidence']})}><option value="estimated">Estimated</option><option value="confirmed">Confirmed by advisor</option></select></Field><fieldset><legend className="text-sm font-medium text-ink">Account {i+1} owners</legend><div className="mt-2 flex flex-wrap gap-3">{draft.members.map(m=><label key={m.id} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={a.owner_ids.includes(m.id)} onChange={e=>editRow('accounts',a.id,{owner_ids:e.target.checked ? [...a.owner_ids,m.id] : a.owner_ids.filter(id=>id!==m.id)})} />{m.name || 'Unnamed member'}</label>)}</div></fieldset></div><div className="mt-3"><Remove name={`account ${i+1}`} onClick={()=>removeRow('accounts',a.id)} /></div></div>)}</div>
            <button type="button" disabled={!draft.members.length} className={`${secondary} mt-4`} onClick={()=>change('accounts',[...draft.accounts,{id:crypto.randomUUID(),name:'',owner_ids:[],account_type:'Unknown',balance:null,as_of:null,evidence:'estimated'}])}>Add account</button>{!draft.members.length && <p className="mt-2 text-xs text-muted">Add a member first to assign account ownership.</p>}
          </Section>
          <Section title="Cash flow & irregular expenses" detail="Use take-home income and cash spending consistently. Money taken from savings or investments is a withdrawal, not income, so that a shortfall stays visible. Annual amounts are spread across 12 months. Include tax payments not already deducted from income; avoid counting them twice. This is a current budget, not a retirement forecast.">
            <div className="space-y-4">{draft.cash_flows.map((c,i)=><div key={c.id} className="rounded-lg border border-line p-4"><div className="grid gap-3 sm:grid-cols-2"><Field label={`Cash flow ${i+1} name`}><input className={input} required maxLength={120} value={c.name} onChange={e=>editRow('cash_flows',c.id,{name:e.target.value})} /></Field><Field label={`Cash flow ${i+1} category`}><select className={input} value={c.kind} onChange={e=>editRow('cash_flows',c.id,{kind:e.target.value as CashFlow['kind']})}>{Object.entries(CASH_FLOW_KINDS).map(([kind,label])=><option key={kind} value={kind}>{label}</option>)}</select></Field><Field label={`Cash flow ${i+1} amount (USD)`}><input className={input} type="number" min="0" max="1000000000000" step="0.01" placeholder="Unknown" value={c.amount ?? ''} onChange={e=>editRow('cash_flows',c.id,{amount:e.target.value || null})} /></Field><Field label={`Cash flow ${i+1} frequency`}><select className={input} value={c.frequency} onChange={e=>editRow('cash_flows',c.id,{frequency:e.target.value as CashFlow['frequency']})}><option value="monthly">Monthly</option><option value="annual">Annual</option></select></Field><Field label={`Cash flow ${i+1} evidence`}><select className={input} value={c.evidence} onChange={e=>editRow('cash_flows',c.id,{evidence:e.target.value as CashFlow['evidence']})}><option value="estimated">Estimated</option><option value="confirmed">Confirmed by advisor</option></select></Field></div><div className="mt-3"><Remove name={`cash flow ${i+1}`} onClick={()=>removeRow('cash_flows',c.id)} /></div></div>)}</div>
            <button type="button" className={`${secondary} mt-4`} onClick={()=>setDraft(p=>({...p,cash_flow_complete:false,cash_flows:[...p.cash_flows,{id:crypto.randomUUID(),name:'',kind:'essential',amount:null,frequency:'monthly',evidence:'estimated'}]}))}>Add cash flow</button>
            <label className="mt-5 flex items-start gap-3 rounded-lg bg-accent-soft p-4 text-sm text-accent-text"><input type="checkbox" className="mt-1" checked={draft.cash_flow_complete} disabled={!draft.cash_flows.length || draft.cash_flows.some(c=>c.amount===null)} onChange={e=>change('cash_flow_complete',e.target.checked)} /><span>I have reviewed the income and spending inventory for completeness.<span className="mt-1 block text-xs text-accent-text">Required to show a balance. Editing a cash-flow row resets this check. Estimates can remain, but missing amounts cannot.</span></span></label>
          </Section>
          </fieldset>
          <div className="sticky bottom-3 rounded-lg border border-line bg-surface p-4 shadow-lg">
            {error && <p role="alert" className="mb-3 break-words rounded-lg bg-high-soft p-3 text-sm text-high">{error}</p>}
            {conflict && saved && <button type="button" className={`${secondary} mb-3`} onClick={()=>open(saved.id)}>Discard draft and load latest household</button>}
            <div className="flex flex-wrap items-center justify-between gap-3"><p role="status" className="text-sm text-muted">{busy ? 'Working…' : status || (dirty ? 'Unsaved changes' : saved ? `Saved version ${saved.version}` : 'Create a household to begin')}</p><button className={primary} type="submit" disabled={busy || (!dirty && !!saved)}>Save household</button></div>
          </div>
          </form>
          {saved && <section className="rounded-lg border border-line bg-surface p-5"><div className="flex flex-wrap items-center justify-between gap-3"><h2 className="font-semibold">Profile history</h2><button type="button" className={secondary} disabled={busy} onClick={async()=>{setBusy(true);try{setVersions((await householdRequest<{versions:HouseholdVersion[]}>(`/households/${saved.id}/versions`)).versions);}catch(e){setError(e instanceof Error?e.message:'Unable to load history.');}finally{setBusy(false);}}}>Load saved versions</button></div>{versions.map(v=><details key={v.version} className="mt-4 border-t border-line pt-3"><summary className="cursor-pointer text-sm">Version {v.version} · {formatDateTime(v.created_at)}</summary><p className="mt-2 text-sm">{v.profile.name} · {v.profile.members.length} members · {v.profile.goals.length} goals · {v.profile.accounts.length} accounts</p><div className="mt-3 space-y-3 rounded-lg bg-sunken p-4 text-sm">
              <p>Profile as of {formatDay(v.profile.as_of)} · Risk tolerance: {v.profile.risk_tolerance}</p>
              <p>{v.profile.priorities || 'Priorities not recorded.'}</p><p>Capacity for loss: {v.profile.risk_capacity_notes || 'Not recorded'}</p>
              <ul className="space-y-2">{v.profile.members.map(m=><li key={m.id}>{m.name} · Retirement: {m.retirement_date || 'Unknown'}</li>)}</ul>
              <ul className="space-y-2">{v.profile.goals.map(g=><li key={g.id}>{g.name} · {g.priority} · {money(g.amount)} · {g.target_date || 'Timing unknown'}</li>)}</ul>
              <ul className="space-y-2">{v.profile.accounts.map(a=><li key={a.id}>{a.name} · {a.account_type} · {money(a.balance)} · {a.as_of || 'Date unknown'} · {a.evidence} · Owners: {a.owner_ids.map(id=>v.profile.members.find(m=>m.id===id)?.name).join(', ')}</li>)}</ul>
              <ul className="space-y-2">{v.profile.cash_flows.map(c=><li key={c.id}>{c.name} · {CASH_FLOW_KINDS[c.kind]} · {money(c.amount)} {c.frequency} · {c.evidence}</li>)}</ul>
              <p>Cash-flow inventory: {v.profile.cash_flow_complete ? 'Marked complete' : 'Incomplete'}</p>
            </div></details>)}</section>}
          <p className="px-1 text-xs leading-5 text-muted">Household details are never sent to AI, and a client report includes only what you select. Use fictional information only. Linking a saved profile to a portfolio analysis keeps that version. If its risk answer differs from the file&apos;s, the analysis asks you to confirm which one applies.</p>
        </div>
      </div>
  </AppShell>;
}
