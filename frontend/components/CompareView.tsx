"use client";

import { useEffect, useMemo, useState } from "react";

import { Holding } from "@/lib/api";
import {
  ComparisonResult,
  SavedComparison,
  Target,
  TargetRow,
  currentAsTargets,
  fromHundredths,
  listComparisons,
  previewComparison,
  saveComparison,
  tidyLabel,
  toHundredths,
} from "@/lib/comparisons";
import { formatDateTime, formatLimit, formatMoney, signedMoney } from "@/lib/format";
import { useUnsaved } from "@/lib/unsaved";

import { Alert } from "./ui";

const WHOLE_FILE = "all";

function classesIn(holdings: Holding[], scope: string) {
  const values = new Map<string, number>();
  for (const h of holdings) {
    if (scope !== WHOLE_FILE && h.account_type !== scope) continue;
    const name = tidyLabel(h.asset_class); // Older analyses hold other spellings than saved comparisons.
    values.set(name, (values.get(name) ?? 0) + h.market_value);
  }
  return [...values].map(([asset_class, value]) => ({ asset_class, value })).sort((a, b) => b.value - a.value);
}

/** The editor as text. Numbers and words apart: a reset leaves the words, and either can be unsaved. */
const contents = (scope: string, targets: TargetRow[], ...words: string[]) => ({
  numbers: JSON.stringify([scope, targets]),
  words: JSON.stringify(words),
});

/** Advisor-entered targets against the analyzed file. All arithmetic comes from the server. */
export default function CompareView({ analysisId, holdings, revision }: {
  analysisId: number;
  holdings: Holding[];
  /** Goes up when the risk answer changes, which decides whether the equity threshold applies. */
  revision: number;
}) {
  const accounts = useMemo(() => [...new Set(holdings.map((h) => h.account_type))].sort(), [holdings]);
  const [scope, setScope] = useState(WHOLE_FILE);
  const [targets, setTargets] = useState<TargetRow[]>(() => currentAsTargets(classesIn(holdings, WHOLE_FILE)));
  const [newClass, setNewClass] = useState("");
  const [name, setName] = useState("");
  const [rationale, setRationale] = useState("");
  const [constraints, setConstraints] = useState("");
  const [stored, setStored] = useState({ numbers: "", words: "" }); // The editor as last saved or loaded.
  const [preview, setPreview] = useState<{ key: string; result?: ComparisonResult; error?: string } | null>(null);
  const [saved, setSaved] = useState<SavedComparison[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("");

  // Where the page starts: the current shares. A target that still equals its share means no change.
  const start = new Map(currentAsTargets(classesIn(holdings, scope)).map((t) => [t.asset_class, toHundredths(t.target_pct)]));
  const parsed = targets.map((t) => toHundredths(t.target_pct));
  const kept = targets.map((t, i) => parsed[i] !== null && parsed[i] === start.get(t.asset_class));
  const valid = parsed.every((p) => p !== null);
  const sum = parsed.reduce<number>((total, p) => total + (p ?? 0), 0);
  const ready = valid && sum === 10000;
  const input = { scope, targets: targets.map((t, i): Target => ({ ...t, kept: kept[i] })) };
  const request = JSON.stringify(input);
  const key = `${revision} ${request}`;
  const editor = contents(scope, targets, name, rationale, constraints);
  const unsaved = (!kept.every(Boolean) && editor.numbers !== stored.numbers) || (!!`${name}${rationale}${constraints}`.trim() && editor.words !== stored.words);
  useUnsaved(`compare-${analysisId}`, "allocation comparison", unsaved);

  useEffect(() => {
    let active = true;
    listComparisons(analysisId)
      .then((list) => active && setSaved(list))
      .catch(() => active && setError("Saved comparisons could not be loaded. Reload the page to try again."));
    return () => {
      active = false;
    };
  }, [analysisId]);

  useEffect(() => {
    if (!ready) return;
    let active = true;
    const timer = setTimeout(() => {
      previewComparison(analysisId, JSON.parse(request))
        .then((result) => active && setPreview({ key, result }))
        .catch((e) => active && setPreview({ key, error: e instanceof Error ? e.message : "The comparison could not be calculated." }));
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [analysisId, key, request, ready]);

  function edit(action: () => void) {
    action();
    setMessage("");
  }
  function startFrom(next: string) {
    edit(() => {
      setScope(next);
      setTargets(currentAsTargets(classesIn(holdings, next)));
    });
  }
  function addClass() {
    const label = tidyLabel(newClass);
    if (!label || targets.some((t) => t.asset_class.toLowerCase() === label.toLowerCase())) return;
    edit(() => setTargets([...targets, { asset_class: label, target_pct: "0" }]));
    setNewClass("");
  }
  async function save() {
    setSaving(true);
    setError(null);
    try {
      const record = await saveComparison(analysisId, { ...input, name, rationale, constraints });
      setSaved((list) => [record, ...(list ?? [])]);
      setStored(editor);
      setMessage(`Saved “${record.name}”. Saved comparisons cannot be edited; change the targets and save again to add a revision.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The comparison could not be saved.");
    } finally {
      setSaving(false);
    }
  }
  function load(record: SavedComparison) {
    if (unsaved && !window.confirm("Replace the unsaved targets in the editor?")) return;
    const { scope, name, rationale, constraints } = record.input;
    const targets = record.input.targets.map((t) => ({ asset_class: t.asset_class, target_pct: fromHundredths(toHundredths(t.target_pct) ?? 0) }));
    setScope(scope);
    setTargets(targets);
    setName(name);
    setRationale(rationale);
    setConstraints(constraints);
    setStored(contents(scope, targets, name, rationale, constraints));
    setError(null);
    setMessage(`Loaded “${record.name}” into the editor.`);
  }

  // The previous result stays visible while an edit is incomplete, marked as not current.
  const result = preview?.result;
  const current = ready && preview?.key === key;
  const remaining = 10000 - sum;
  return (
    <div className="space-y-6">
      <div className="grid items-start gap-6 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <section className="panel" aria-label="Target allocation">
          <h2 className="panel-title">Target allocation</h2>
          <p className="mt-1 text-sm text-muted">Enter the targets you want to discuss. They start at the current allocation, and a class you leave alone keeps its exact dollars.</p>
          <div className="mt-4">
            <label htmlFor="compare-scope" className="text-sm font-medium">Compare against</label>
            <select id="compare-scope" className="field mt-1" value={scope} onChange={(e) => startFrom(e.target.value)}>
              <option value={WHOLE_FILE}>All holdings in the file</option>
              {accounts.length > 1 && accounts.map((a) => <option key={a} value={a}>{a} holdings only</option>)}
            </select>
          </div>
          <ul className="mt-4 space-y-2">
            {targets.map((t, i) => (
              <li key={t.asset_class} className="flex items-center gap-2">
                <label htmlFor={`target-${i}`} className="min-w-0 flex-1 text-sm">{t.asset_class}<span className="sr-only"> target percent</span></label>
                {!start.has(t.asset_class) && (
                  <button type="button" className="btn-quiet" onClick={() => edit(() => setTargets(targets.filter((_, n) => n !== i)))} aria-label={`Remove ${t.asset_class}`}>Remove</button>
                )}
                <input
                  id={`target-${i}`}
                  inputMode="decimal"
                  autoComplete="off"
                  aria-invalid={parsed[i] === null}
                  className={`field w-24 flex-none text-right tabular-nums ${parsed[i] === null ? "border-high" : ""}`}
                  value={t.target_pct}
                  onChange={(e) => edit(() => setTargets(targets.map((row, n) => (n === i ? { ...row, target_pct: e.target.value } : row))))}
                />
                <span className="text-sm text-muted">%</span>
              </li>
            ))}
          </ul>
          <p role="status" className={`mt-3 border-t pt-3 text-sm font-medium ${ready ? "text-good" : "text-medium"}`}>
            {!valid
              ? "Use numbers from 0 to 100 with up to two decimals."
              : ready
                ? "Total 100%"
                : `Total ${fromHundredths(sum)}%. ${remaining > 0 ? `${fromHundredths(remaining)}% left to assign.` : `${fromHundredths(-remaining)}% too much.`}`}
          </p>
          <div className="mt-3 flex items-end gap-2">
            <div className="min-w-0 flex-1">
              <label htmlFor="compare-new-class" className="text-sm font-medium">Add an asset class</label>
              <input id="compare-new-class" className="field mt-1" maxLength={60} value={newClass} onChange={(e) => setNewClass(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addClass(); } }} placeholder="Real Assets" />
            </div>
            <button type="button" className="btn-secondary min-h-[38px]" disabled={!newClass.trim()} onClick={addClass}>Add</button>
          </div>
          <button type="button" className="btn-quiet mt-3 -ml-2" onClick={() => startFrom(scope)}>Reset to current allocation</button>
        </section>

        <section className="panel" aria-label="Comparison result">
          <h2 className="panel-title">Current and target</h2>
          {ready && preview?.key === key && preview.error && <div className="mt-3"><Alert>{preview.error}</Alert></div>}
          {result ? (
            <div className={current ? "" : "opacity-50"} aria-busy={!current}>
              <ResultBody result={result} />
            </div>
          ) : (
            <p className="mt-3 text-sm text-muted">Assign exactly 100% to see the comparison.</p>
          )}
          {!ready && result && <p className="mt-3 text-sm text-medium">Showing the last complete targets. Assign exactly 100% to update.</p>}
          <div className="mt-6 grid gap-4 border-t pt-5 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label htmlFor="compare-name" className="text-sm font-medium">Name</label>
              <input id="compare-name" className="field mt-1" maxLength={120} value={name} onChange={(e) => edit(() => setName(e.target.value))} placeholder="Draft for the January meeting" />
            </div>
            <div>
              <label htmlFor="compare-rationale" className="text-sm font-medium">Rationale</label>
              <textarea id="compare-rationale" className="field mt-1" rows={3} maxLength={2000} value={rationale} onChange={(e) => edit(() => setRationale(e.target.value))} placeholder="Why these targets are worth discussing" />
            </div>
            <div>
              <label htmlFor="compare-constraints" className="text-sm font-medium">Constraints</label>
              <textarea id="compare-constraints" className="field mt-1" rows={3} maxLength={2000} value={constraints} onChange={(e) => edit(() => setConstraints(e.target.value))} placeholder="Tax, liquidity, or holdings to leave alone" />
            </div>
          </div>
          {error && <div className="mt-4"><Alert>{error}</Alert></div>}
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button type="button" className="btn-primary" disabled={saving || !current || !!preview?.error || !name.trim()} onClick={save}>{saving ? "Saving…" : "Save comparison"}</button>
            <span role="status" className="min-w-0 flex-1 text-sm text-muted">{message || "Saved comparisons are internal and stay out of briefs, reports and AI prompts."}</span>
          </div>
        </section>
      </div>

      {saved && saved.length > 0 && (
        <section className="panel" aria-label="Saved comparisons">
          <h2 className="panel-title">Saved comparisons</h2>
          <div className="mt-2 divide-y divide-line">
            {saved.map((record) => (
              <details key={record.id} className="py-3">
                <summary className="text-sm">
                  <span className="font-medium">{record.name}</span>
                  <span className="text-muted"> · {record.input.scope === WHOLE_FILE ? "all holdings" : record.input.scope} · {formatDateTime(record.created_at)}</span>
                </summary>
                <ResultBody result={record.result} />
                <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
                  <div><dt className="font-medium">Rationale</dt><dd className="mt-0.5 whitespace-pre-wrap break-words text-muted">{record.input.rationale || "Not recorded."}</dd></div>
                  <div><dt className="font-medium">Constraints</dt><dd className="mt-0.5 whitespace-pre-wrap break-words text-muted">{record.input.constraints || "Not recorded."}</dd></div>
                </dl>
                <button type="button" className="btn-secondary mt-4" onClick={() => load(record)}>Load into editor</button>
              </details>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function side(exceeds: boolean | null, when: string, pct: string, highest?: string, aboveBy?: string) {
  const verdict = exceeds === null ? `cannot tell ${when}` : `${exceeds ? "above" : "within"} it ${when}`;
  return `${verdict} (${pct}%${highest ? ` to ${highest}%` : ""}${aboveBy ? `, by ${formatMoney(Number(aboveBy), true)}` : ""})`;
}

function ResultBody({ result }: { result: ComparisonResult }) {
  const widest = Math.max(...result.rows.map((r) => Math.abs(Number(r.difference_pp))), 1);
  return (
    <>
      <p className="mt-3 text-sm">
        {Number(result.reallocated_value) === 0 ? (
          "The targets match the current allocation."
        ) : (
          <><span className="text-2xl font-semibold tracking-tight">{formatMoney(Number(result.reallocated_value))}</span><span className="ml-2 text-muted">sits in a different asset class at these targets, {result.reallocated_pct}% of {formatMoney(Number(result.scope_value))}</span></>
        )}
      </p>
      <div className="relative mt-4 overflow-x-auto">
        <table className="w-full text-sm tabular-nums">
          <thead>
            <tr className="border-b text-right text-xs text-muted">
              <th className="py-2 pr-2 sm:pr-4 text-left font-medium">Asset class</th>
              <th className="py-2 pr-2 sm:pr-4 font-medium">Current</th>
              <th className="py-2 pr-2 sm:pr-4 font-medium">Target</th>
              <th className="py-2 pr-2 sm:pr-4 font-medium">Difference</th>
              <th className="hidden w-40 py-2 sm:table-cell text-center font-medium"><span className="sr-only">Difference chart</span><span aria-hidden="true">Less · More</span></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {result.rows.map((r) => {
              const pp = Number(r.difference_pp);
              return (
                <tr key={r.asset_class} className="text-right">
                  <td className="py-2.5 pr-2 sm:pr-4 text-left font-medium">{r.asset_class}{!r.held && <span className="block text-xs font-normal text-muted">Not held today</span>}</td>
                  <td className="py-2.5 pr-2 sm:pr-4">{r.current_pct}%<span className="block text-muted">{formatMoney(Number(r.current_value))}</span></td>
                  <td className="py-2.5 pr-2 sm:pr-4">{r.target_pct}%<span className="block text-muted">{formatMoney(Number(r.target_value))}</span></td>
                  <td className="py-2.5 pr-2 sm:pr-4 font-medium">{pp > 0 ? "+" : ""}{r.difference_pp} pp<span className="block font-normal text-muted">{signedMoney(Number(r.difference_value))}</span></td>
                  <td className="hidden py-2.5 sm:table-cell">
                    <div aria-hidden="true" className="relative mx-auto h-3 w-36">
                      <span className="absolute -inset-y-2 left-1/2 border-l border-line-strong" />
                      <span
                        className={`absolute inset-y-0 ${pp < 0 ? "rounded-l-[4px]" : "rounded-r-[4px]"}`}
                        style={{
                          [pp < 0 ? "right" : "left"]: "50%",
                          width: `${(Math.abs(pp) / widest) * 50}%`,
                          background: pp < 0 ? "var(--series-2)" : "var(--series-1)",
                        }}
                      />
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {result.thresholds.length > 0 && (
        <ul className="mt-4 space-y-1 text-sm">
          {result.thresholds.map((t) => (
            <li key={t.rule_id}>
              <span className="font-medium">{t.label}</span>, {formatLimit(Number(t.threshold_pct))} review setting:{" "}
              {side(t.current_exceeds, "today", t.current_pct, t.current_highest_pct, t.current_above_by)},{" "}
              {side(t.target_exceeds, "at the target", t.target_pct, t.target_highest_pct, t.target_above_by)}.
              {(t.current_exceeds === null || t.target_exceeds === null) && " An asset class label leaves this open."}
            </li>
          ))}
        </ul>
      )}
      <p className="mt-4 text-xs leading-relaxed text-muted">{result.statement}</p>
    </>
  );
}
