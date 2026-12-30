"use client";

import { useEffect, useState } from "react";

import { SavedAnalysis, briefExportUrl, listAnalyses } from "@/lib/api";
import { formatDateTime, formatMoney } from "@/lib/format";
import { portfolioTitle } from "@/lib/samples";

import { Alert, EmptyState, Loading } from "./ui";

type Open = (id: number, tab?: string) => void;
type Filter = "all" | "unresolved" | "resolved";

const unresolved = (a: SavedAnalysis) => a.flag_count - a.resolved_count;

export default function HistoryView({ onOpen }: { onOpen: Open }) {
  const [analyses, setAnalyses] = useState<SavedAnalysis[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    let active = true;
    listAnalyses()
      .then((list) => {
        if (active) {
          setAnalyses(list);
          setError(null);
        }
      })
      .catch((e) => active && setError(e instanceof Error ? e.message : "Saved analyses could not be loaded."));
    return () => {
      active = false;
    };
  }, [attempt]);

  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = analyses?.filter((a) => {
    if (filter === "unresolved" && unresolved(a) === 0) return false;
    if (filter === "resolved" && unresolved(a) > 0) return false;
    const text = [`#${a.id}`, a.source_name, portfolioTitle(a.source_name), a.household_name, a.risk_tolerance, a.client_goal]
      .join(" ")
      .toLowerCase();
    return words.every((w) => text.includes(w));
  });

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold tracking-tight">Analysis history</h1>
      {error && <Alert action={<button className="btn-secondary" onClick={() => setAttempt((a) => a + 1)}>Try again</button>}>{error}</Alert>}
      {!analyses && !error && <Loading>Loading saved analyses…</Loading>}
      {analyses?.length === 0 && (
        <EmptyState title="No saved analyses yet">Every analysis you run is recorded here with its file fingerprint and audit trail.</EmptyState>
      )}
      {analyses && analyses.length > 0 && shown && (
        <section className="panel" aria-label="Saved analyses">
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-0 flex-1 basis-64">
              <label htmlFor="history-search" className="text-sm font-medium">Search</label>
              <input id="history-search" type="search" className="field mt-1" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="File, household, profile or goal" />
            </div>
            <div>
              <label htmlFor="history-filter" className="text-sm font-medium">Findings</label>
              <select id="history-filter" className="field mt-1" value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
                <option value="all">All analyses</option>
                <option value="unresolved">With unresolved findings</option>
                <option value="resolved">Nothing left to resolve</option>
              </select>
            </div>
          </div>
          <p role="status" className="mt-4 text-sm text-muted">
            {shown.length} of {analyses.length === 100 ? "the latest 100" : analyses.length} {analyses.length === 1 ? "analysis" : "analyses"}
          </p>
          {shown.length > 0 ? <AnalysisTable analyses={shown} onOpen={onOpen} /> : <p className="py-6 text-sm text-muted">No analysis matches. Clear the search or choose a different filter.</p>}
        </section>
      )}
    </div>
  );
}

export function AnalysisTable({ analyses, onOpen }: { analyses: SavedAnalysis[]; onOpen: Open }) {
  return (
    <div className="relative mt-2 overflow-x-auto">
      <table className="w-full text-sm md:min-w-[44rem]">
        <thead>
          <tr className="border-b text-left text-xs text-muted">
            <th className="py-2 pr-4 font-medium">Portfolio</th>
            <th className="hidden py-2 pr-4 font-medium md:table-cell">Profile</th>
            <th className="py-2 pr-4 text-right font-medium">Value</th>
            <th className="py-2 font-medium md:pr-4">Findings resolved</th>
            <th className="hidden py-2 pr-4 font-medium md:table-cell">Analyzed</th>
            <th className="hidden py-2 md:table-cell"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {analyses.map((a) => (
            <tr key={a.id}>
              <td className="py-3 pr-4">
                <button type="button" onClick={() => onOpen(a.id)} className="text-left font-medium text-accent-text underline-offset-4 hover:underline">
                  {portfolioTitle(a.source_name)}
                </button>
                <span className="block text-muted">#{a.id}{a.household_name ? ` · ${a.household_name}` : ""}</span>
              </td>
              <td className="hidden py-3 pr-4 text-muted md:table-cell">{a.risk_tolerance}<span className="block">{a.client_goal}</span></td>
              <td className="py-3 pr-4 text-right tabular-nums">{formatMoney(a.total_market_value)}</td>
              <td className="py-3 md:pr-4"><Progress analysis={a} /></td>
              <td className="hidden py-3 pr-4 text-muted md:table-cell">{formatDateTime(a.created_at)}</td>
              <td className="hidden py-3 md:table-cell">
                <div className="flex justify-end gap-1">
                  <button type="button" className="btn-secondary" onClick={() => onOpen(a.id, "brief")}>
                    {a.has_brief ? "View brief" : "Prepare brief"}
                  </button>
                  <a className="btn-quiet" href={briefExportUrl(a.id, "pdf")} aria-label={`Download brief PDF for analysis ${a.id}`}>PDF</a>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Progress({ analysis: a }: { analysis: SavedAnalysis }) {
  if (a.flag_count === 0) return <span className="text-muted">No findings</span>;
  return (
    <div className="w-24 md:w-32">
      <span className="tabular-nums">{a.resolved_count} of {a.flag_count}</span>
      <div aria-hidden="true" className="mt-1 flex h-1.5 gap-0.5">
        {Array.from({ length: a.flag_count }, (_, i) => (
          <span key={i} className="flex-1 rounded-full" style={{ background: i < a.resolved_count ? "var(--accent)" : i < a.resolved_count + a.in_progress_count ? "var(--series-2)" : "var(--line)" }} />
        ))}
      </div>
      {a.in_progress_count > 0 && <span className="text-xs text-muted">{a.in_progress_count} in progress</span>}
    </div>
  );
}
