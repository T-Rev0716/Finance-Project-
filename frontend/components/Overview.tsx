"use client";

import { useEffect, useState } from "react";

import { SavedAnalysis, WorklistItem, getWorklist, listAnalyses } from "@/lib/api";
import { dueState } from "@/lib/format";
import { portfolioTitle } from "@/lib/samples";

import { AnalysisTable } from "./HistoryView";
import StartReview from "./StartReview";
import { Alert, DuePill, EmptyState, Loading, StatusPill } from "./ui";

const RECENT = 5;

export default function Overview({ onOpen, onHistory }: { onOpen: (id: number, tab?: string) => void; onHistory: () => void }) {
  const [work, setWork] = useState<WorklistItem[] | null>(null);
  const [analyses, setAnalyses] = useState<SavedAnalysis[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    Promise.all([getWorklist(), listAnalyses()])
      .then(([items, list]) => {
        if (!active) return;
        setWork(items);
        setAnalyses(list);
        setError(null);
      })
      .catch((e) => active && setError(e instanceof Error ? e.message : "The overview could not be loaded."));
    return () => {
      active = false;
    };
  }, [attempt]);

  const overdue = work?.filter((i) => i.due_date && dueState(i.due_date) === "overdue").length ?? 0;
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight">Portfolio reviews</h1>
      <StartReview onOpen={(id) => onOpen(id)} analyses={analyses ?? (error ? [] : null)} />
      {error && <Alert action={<button className="btn-secondary" onClick={() => setAttempt((a) => a + 1)}>Try again</button>}>{error}</Alert>}
      <section className="panel" aria-label="Follow-ups">
        <h2 className="panel-title">
          Follow-ups in progress
          {work && work.length > 0 && <span className="ml-2 font-normal text-muted">{work.length}</span>}
          {overdue > 0 && <span className="ml-2 text-sm font-medium text-high">{overdue} overdue</span>}
        </h2>
        {!work && !error && <Loading>Loading follow-ups…</Loading>}
        {work?.length === 0 && (
          <div className="mt-3">
            <EmptyState title="Nothing in progress">
              Mark a finding as Discussed or Follow-up during a review and it appears here, with the soonest date first.
            </EmptyState>
          </div>
        )}
        {work && work.length > 0 && (
          <ul className="mt-2 divide-y divide-line">
            {work.map((item) => (
              <li key={`${item.analysis_id}-${item.finding_id}`}>
                <button
                  type="button"
                  onClick={() => onOpen(item.analysis_id, "review")}
                  className="grid w-full gap-x-6 gap-y-1 rounded-md px-2 py-3 text-left hover:bg-sunken sm:-mx-2 sm:w-[calc(100%+1rem)] md:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)_11rem] md:items-center"
                >
                  <span className="min-w-0">
                    <span className="block text-sm font-medium">{item.title}</span>
                    <span className="block truncate text-sm text-muted">
                      {item.household_name ?? portfolioTitle(item.source_name)} · analysis #{item.analysis_id}
                    </span>
                  </span>
                  <span className="line-clamp-2 min-w-0 text-sm text-muted">{item.note || "No note recorded."}</span>
                  <span className="flex flex-wrap gap-1.5 md:justify-end">
                    {item.due_date ? <DuePill day={item.due_date} /> : <StatusPill status={item.status} />}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
      {analyses && analyses.length > 0 && (
        <section className="panel" aria-label="Recent analyses">
          <div className="flex items-center justify-between gap-3">
            <h2 className="panel-title">Recent analyses</h2>
            {analyses.length > RECENT && <button type="button" className="btn-quiet" onClick={onHistory}>View all {analyses.length}{analyses.length === 100 ? "+" : ""}</button>}
          </div>
          <AnalysisTable analyses={analyses.slice(0, RECENT)} onOpen={onOpen} />
        </section>
      )}
    </div>
  );
}
