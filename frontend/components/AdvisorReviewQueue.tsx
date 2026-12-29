"use client";

import { useEffect, useState } from "react";

import { FindingReview, ReviewSaveError, ReviewStatus, getReviews, saveReview } from "@/lib/api";
import { describeEvidence, findingMeasure, formatDateTime, formatDay, formatPct, formatShare } from "@/lib/format";
import { useUnsaved } from "@/lib/unsaved";

import { Alert, DuePill, EmptyState, Loading, STATUS_LABELS, SeverityPill, StatusPill, ThresholdGauge } from "./ui";

const FILTERS = ["all", "open", "discussed", "follow_up", "resolved"] as const;

export default function AdvisorReviewQueue({
  analysisId,
  showGauges,
  onProgress,
}: {
  analysisId: number;
  /** For analyses saved before the engine recorded every check, which have no checks panel. */
  showGauges: boolean;
  onProgress?: (progress: { resolved: number; total: number }) => void;
}) {
  const [items, setItems] = useState<FindingReview[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");

  useEffect(() => {
    let active = true;
    getReviews(analysisId)
      .then((data) => {
        if (!active) return;
        setItems(data);
        setError(null);
      })
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [analysisId, attempt]);

  useEffect(() => {
    if (items) onProgress?.({ resolved: items.filter((i) => i.status === "resolved").length, total: items.length });
  }, [items, onProgress]);

  const count = (value: (typeof FILTERS)[number]) => items?.filter((i) => value === "all" || i.status === value).length ?? 0;
  return (
    <section className="panel" aria-label="Advisor review queue">
      <h2 className="panel-title">Findings to review</h2>
      <p className="mt-1 max-w-prose text-sm text-muted">
        Notes stay internal. They are never sent to AI, and a client report includes only text you write or copy into it.
      </p>
      {error && (
        <div className="mt-4">
          <Alert action={<button className="btn-secondary" onClick={() => setAttempt((a) => a + 1)}>Retry loading reviews</button>}>{error}</Alert>
        </div>
      )}
      {!items && !error && <Loading>Loading review decisions…</Loading>}
      {items?.length === 0 && (
        <div className="mt-4">
          <EmptyState title="No findings for this portfolio">
            No review threshold was exceeded, so there are no decisions to track. The brief and client report are still available.
          </EmptyState>
        </div>
      )}
      {items && items.length > 0 && (
        <>
          <div role="group" aria-label="Filter by review status" className="mt-4 flex flex-wrap gap-1">
            {FILTERS.map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={filter === value}
                onClick={() => setFilter(value)}
                className={`rounded-md px-3 py-1.5 text-sm font-medium ${filter === value ? "bg-accent-soft text-accent-text" : "text-muted hover:bg-sunken"}`}
              >
                {value === "all" ? "All" : STATUS_LABELS[value]} <span className="font-normal">{count(value)}</span>
              </button>
            ))}
          </div>
          {count(filter) === 0 && <p role="status" className="py-6 text-sm text-muted">No findings with this status.</p>}
          <div className="mt-2 divide-y divide-line">
            {items.map((item) => (
              // Hidden rather than removed: a filter change must not discard a draft note.
              <div key={item.finding_id} hidden={filter !== "all" && item.status !== filter}>
                <FindingCard
                  analysisId={analysisId}
                  item={item}
                  showGauge={showGauges}
                  onSaved={(updated) => setItems((current) => current!.map((i) => (i.finding_id === updated.finding_id ? updated : i)))}
                />
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

function FindingCard({ analysisId, item, showGauge, onSaved }: { analysisId: number; item: FindingReview; showGauge: boolean; onSaved: (item: FindingReview) => void }) {
  const [status, setStatus] = useState(item.status);
  const [note, setNote] = useState(item.note);
  const [dueDate, setDueDate] = useState(item.due_date ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [savedMessage, setSavedMessage] = useState("");
  // A date belongs to the Follow-up status only; it is kept in the field while switching.
  const due = status === "follow_up" && dueDate ? dueDate : null;
  const dirty = status !== item.status || note !== item.note || due !== item.due_date;
  const missingNote = status === "resolved" && !note.trim();
  const blocked = saving || !dirty || conflict || missingNote;
  const prefix = `review-${item.finding_id}`;
  const measure = showGauge ? findingMeasure(item.flag) : null;
  useUnsaved(prefix, "review notes", dirty);

  async function save() {
    if (blocked) return;
    setSaving(true);
    setError(null);
    setSavedMessage("");
    try {
      const saved = await saveReview(analysisId, item.finding_id, { status, note, expected_version: item.version, due_date: due });
      onSaved({
        ...item,
        ...saved,
        history:
          saved.version === item.version
            ? item.history
            : [
                {
                  finding_id: item.finding_id,
                  status: saved.status,
                  note: saved.note,
                  version: saved.version,
                  created_at: saved.updated_at!,
                  due_date: saved.due_date,
                },
                ...item.history,
              ],
      });
      setNote(saved.note);
      setStatus(saved.status);
      setDueDate(saved.due_date ?? "");
      setSavedMessage("Review saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save review.");
      setConflict(e instanceof ReviewSaveError && e.statusCode === 409);
    } finally {
      setSaving(false);
    }
  }

  async function reload() {
    setSaving(true);
    try {
      const latest = (await getReviews(analysisId)).find((i) => i.finding_id === item.finding_id);
      if (!latest) throw new Error("Finding no longer available.");
      onSaved(latest);
      setNote(latest.note);
      setStatus(latest.status);
      setDueDate(latest.due_date ?? "");
      setConflict(false);
      setError(null);
      setSavedMessage("Latest saved review loaded.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Reload failed.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <article className="min-w-0 py-6" aria-labelledby={`${prefix}-title`}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={`${prefix}-title`} className="mr-1 font-semibold">{item.flag.title}</h3>
        <SeverityPill severity={item.flag.severity} />
        <StatusPill status={item.status} />
        {item.due_date && item.status === "follow_up" && <DuePill day={item.due_date} />}
      </div>
      {measure && (
        <div className="mt-3 grid grid-cols-[1fr_auto] items-center gap-4">
          <ThresholdGauge measured={measure.measured} limit={measure.limit} exceeded />
          <span className="text-sm font-medium tabular-nums">
            {formatShare(measure.measured, measure.limit)} <span className="ml-1 font-normal text-muted">limit {formatPct(measure.limit, 0)}</span>
          </span>
        </div>
      )}
      <p className="mt-2 max-w-prose text-sm leading-relaxed text-muted">{item.flag.message}</p>
      <details className="mt-2 text-sm">
        <summary className="w-fit font-medium text-accent-text">Evidence and threshold</summary>
        <div className="mt-2 rounded-md bg-sunken p-4">
          <dl className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
            {describeEvidence(item.flag.evidence).map((row) => (
              <div key={row.key} className="flex justify-between gap-4 border-b border-line pb-1.5">
                <dt className="text-muted">{row.label}</dt>
                <dd className="text-right font-medium tabular-nums">{row.value}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-3 break-words text-muted">
            Rule <code className="font-mono text-xs text-ink">{item.flag.rule_id}</code>: {item.flag.threshold}
          </p>
        </div>
      </details>
      <div className="mt-4 grid gap-4 sm:grid-cols-[11rem_1fr]">
        <div className="space-y-3">
          <div>
            <label htmlFor={`${prefix}-status`} className="text-sm font-medium">Review status</label>
            <select
              id={`${prefix}-status`}
              value={status}
              disabled={saving}
              onChange={(e) => {
                setStatus(e.target.value as ReviewStatus);
                setSavedMessage("");
              }}
              className="field mt-1"
            >
              {Object.entries(STATUS_LABELS).map(([value, label]) => (
                <option value={value} key={value}>{label}</option>
              ))}
            </select>
          </div>
          {status === "follow_up" && (
            <div>
              <label htmlFor={`${prefix}-due`} className="text-sm font-medium">Follow up by</label>
              <input
                id={`${prefix}-due`}
                type="date"
                min="2000-01-01"
                max="2100-12-31"
                value={dueDate}
                disabled={saving}
                onChange={(e) => {
                  setDueDate(e.target.value);
                  setSavedMessage("");
                }}
                className="field mt-1"
              />
            </div>
          )}
        </div>
        <div>
          <label htmlFor={`${prefix}-note`} className="text-sm font-medium">Advisor note</label>
          <textarea
            id={`${prefix}-note`}
            aria-describedby={`${prefix}-help`}
            value={note}
            disabled={saving}
            maxLength={4000}
            rows={3}
            onChange={(e) => {
              setNote(e.target.value);
              setSavedMessage("");
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                save();
              }
            }}
            placeholder="What was discussed, the decision, or the next step"
            className="field mt-1 resize-y"
          />
          <p id={`${prefix}-help`} className={`mt-1 text-xs ${missingNote ? "text-high" : "text-faint"}`}>
            {missingNote ? "Add a decision note to resolve this finding." : note.length > 3500 ? `${note.length}/4,000 characters` : "Ctrl or ⌘ + Enter saves."}
          </p>
        </div>
      </div>
      {error && (
        <div className="mt-3">
          <Alert action={conflict && <button className="btn-secondary" disabled={saving} onClick={reload}>Discard draft and load latest review</button>}>{error}</Alert>
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <button type="button" onClick={save} disabled={blocked} className="btn-primary">{saving ? "Saving…" : "Save review"}</button>
        <span role="status" className="text-sm text-muted">
          {dirty ? "Unsaved changes" : savedMessage || (item.updated_at ? `Saved ${formatDateTime(item.updated_at)}` : "Not reviewed yet")}
        </span>
      </div>
      {item.history.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="w-fit font-medium text-accent-text">Decision history ({item.history.length})</summary>
          <ol className="mt-3 space-y-4 border-l-2 border-line pl-4">
            {item.history.map((event) => (
              <li key={event.version}>
                <p className="text-muted">
                  <span className="font-medium text-ink">{STATUS_LABELS[event.status]}</span> · revision {event.version} · {formatDateTime(event.created_at)}
                  {event.due_date && ` · due ${formatDay(event.due_date)}`}
                </p>
                <p className="mt-0.5 max-w-prose whitespace-pre-wrap break-words">{event.note || "No note recorded."}</p>
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  );
}
