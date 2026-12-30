"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { AnalysisResult, AuditEvent, FindingReview, GeneratorInfo, RISK_CONFLICT, fetchGeneratorInfo, getAnalysis } from "@/lib/api";
import { formatDateTime, formatMoney, formatPct, profileText, signedMoney } from "@/lib/format";
import { portfolioTitle } from "@/lib/samples";
import { confirmLeave } from "@/lib/unsaved";
import { TABS, Tab, readWorkspace, workspaceUrl } from "@/lib/workspace-url";

import AdvisorReviewQueue from "./AdvisorReviewQueue";
import AppShell from "./AppShell";
import BriefView from "./BriefView";
import ClientReportBuilder from "./ClientReportBuilder";
import CompareView from "./CompareView";
import HistoryView from "./HistoryView";
import HouseholdContext from "./HouseholdContext";
import Overview from "./Overview";
import PortfolioView from "./PortfolioView";
import RuleChecks from "./RuleChecks";
import { Alert, Loading } from "./ui";

/**
 * The URL is the only record of what is open, so refresh, Back and shared links all work.
 * An open analysis stays mounted (hidden) while browsing the overview or history, which
 * keeps draft notes and report text; opening a different analysis asks first.
 */
export default function Workspace() {
  const search = useSearchParams();
  const { analysis: id, tab, history } = readWorkspace(Object.fromEntries(search));
  const [result, setResult] = useState<AnalysisResult | null>(null);
  const [failure, setFailure] = useState<{ id: number; message: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [generatorInfo, setGeneratorInfo] = useState<GeneratorInfo | null>(null);
  const loadedId = result?.analysis_id ?? null;

  useEffect(() => {
    fetchGeneratorInfo().then(setGeneratorInfo).catch(() => setGeneratorInfo(null));
  }, []);

  useEffect(() => {
    if (id === null || id === loadedId) return;
    let active = true;
    getAnalysis(id)
      .then((next) => {
        if (!active) return;
        setResult(next);
        setFailure(null);
      })
      .catch((e) => active && setFailure({ id, message: e instanceof Error ? e.message : "The analysis could not be loaded." }));
    return () => {
      active = false;
    };
  }, [id, loadedId, attempt]);

  const go = useCallback((url: string) => {
    // Shallow: Next.js keeps useSearchParams in sync without another server round trip.
    window.history.pushState(null, "", url);
    window.scrollTo(0, 0);
  }, []);

  function open(next: number, nextTab?: string) {
    if (next !== loadedId && !confirmLeave()) return;
    go(workspaceUrl({ analysis: next, tab: TABS.find((t) => t.id === nextTab)?.id }));
  }

  const failed = failure !== null && failure.id === id;
  return (
    <AppShell active={id !== null ? null : history ? "history" : "overview"} keepsDrafts>
      {id === null && !history && <Overview onOpen={open} onHistory={() => go(workspaceUrl({ history: true }))} />}
      {id === null && history && <HistoryView onOpen={open} />}
      {id !== null && id !== loadedId && !failed && <Loading>Opening analysis #{id}…</Loading>}
      {failed && (
        <Alert
          action={
            <span className="flex gap-2">
              <button className="btn-secondary" onClick={() => { setFailure(null); setAttempt((a) => a + 1); }}>Try again</button>
              <button className="btn-secondary" onClick={() => go("/workspace")}>Go to overview</button>
            </span>
          }
        >
          {failure.message}
        </Alert>
      )}
      {result && (
        <div hidden={id !== loadedId}>
          <Analysis
            key={result.analysis_id}
            result={result}
            tab={tab}
            onTab={(next) => go(workspaceUrl({ analysis: result.analysis_id, tab: next }))}
            onReload={() => getAnalysis(result.analysis_id).then(setResult)}
            generatorInfo={generatorInfo}
          />
        </div>
      )}
    </AppShell>
  );
}

function Analysis({ result, tab, onTab, onReload, generatorInfo }: {
  result: AnalysisResult;
  tab: Tab;
  onTab: (tab: Tab) => void;
  onReload: () => Promise<void>;
  generatorInfo: GeneratorInfo | null;
}) {
  const { summary, flags } = result;
  const [revision, setRevision] = useState(0);
  const [reviewsSaved, setReviewsSaved] = useState(0);
  const [reloadFailed, setReloadFailed] = useState(false);
  const [progress, setProgress] = useState({ resolved: 0, total: flags.length });
  const tabs = useRef<Partial<Record<Tab, HTMLButtonElement | null>>>({});
  const remaining = progress.total - progress.resolved;

  // The risk answer, or a household that gives one, can change the checks and findings on every tab.
  async function riskAnswerChanged() {
    await onReload().then(() => setReloadFailed(false), () => setReloadFailed(true));
    setRevision((r) => r + 1);
  }

  function reviewSaved(review: FindingReview) {
    if (review.flag.rule_id === RISK_CONFLICT) riskAnswerChanged();
    else setReviewsSaved((n) => n + 1);
  }

  function onKeyDown(event: React.KeyboardEvent) {
    const index = TABS.findIndex((t) => t.id === tab);
    const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = TABS[(next + TABS.length) % TABS.length].id;
    onTab(target);
    tabs.current[target]?.focus();
  }

  const panel = (name: Tab) => ({ role: "tabpanel", id: `panel-${name}`, "aria-labelledby": `tab-${name}`, hidden: tab !== name, className: "pt-6" });
  return (
    <>
      <header>
        <h1 className="break-words text-2xl font-semibold tracking-tight">{portfolioTitle(result.source_name)}</h1>
        <p className="mt-1 text-sm text-muted">
          {profileText(result.client_profile.risk_tolerance)}, goal: {result.client_profile.client_goal}. Analyzed {formatDateTime(result.created_at)}.
        </p>
        {reloadFailed && (
          <div className="mt-4">
            <Alert action={<button className="btn-secondary" onClick={riskAnswerChanged}>Load the latest</button>}>
              Your change is saved, but parts of this page still show the earlier state.
            </Alert>
          </div>
        )}
        <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 border-y py-4 lg:grid-cols-4">
          <Figure label="Portfolio value" value={formatMoney(summary.total_market_value)} />
          <Figure
            label="Unrealized gain/loss"
            value={signedMoney(summary.total_unrealized_gain_loss)}
            note={summary.total_unrealized_gain_loss_pct === null ? undefined : `${summary.total_unrealized_gain_loss_pct > 0 ? "+" : ""}${formatPct(summary.total_unrealized_gain_loss_pct)} on cost`}
          />
          <Figure label="Holdings" value={String(summary.holdings_count)} note={`${summary.account_type_allocation.length} account type${summary.account_type_allocation.length === 1 ? "" : "s"}`} />
          <Figure label="Findings resolved" value={progress.total === 0 ? "None raised" : `${progress.resolved} of ${progress.total}`} />
        </dl>
        {result.warnings.length > 0 && (
          <ul className="mt-4 space-y-1 break-words rounded-md bg-medium-soft px-4 py-3 text-sm text-medium">
            {result.warnings.map((w) => <li key={w}>{w}</li>)}
          </ul>
        )}
      </header>
      <div className="sticky top-0 z-20 -mx-4 overflow-x-auto bg-canvas px-4 pt-3 sm:-mx-6 sm:px-6 print:hidden">
        <div role="tablist" aria-label="Analysis sections" onKeyDown={onKeyDown} className="flex min-w-max gap-1 border-b">
          {TABS.map((t) => (
            <button
              key={t.id}
              ref={(node) => { tabs.current[t.id] = node; }}
              type="button"
              role="tab"
              id={`tab-${t.id}`}
              aria-controls={`panel-${t.id}`}
              aria-selected={tab === t.id}
              tabIndex={tab === t.id ? 0 : -1}
              onClick={() => onTab(t.id)}
              className={`-mb-px border-b-2 px-3 py-2.5 text-sm font-medium focus-visible:-outline-offset-2 ${tab === t.id ? "border-accent text-ink" : "border-transparent text-muted hover:text-ink"}`}
            >
              {t.label}
              {t.id === "review" && remaining > 0 && <span className="ml-1.5 font-normal text-muted">{remaining}<span className="sr-only"> unresolved</span></span>}
            </button>
          ))}
        </div>
      </div>

      <div {...panel("review")}>
        <div className="space-y-6">
          {summary.rule_checks && <RuleChecks checks={summary.rule_checks} riskTolerance={result.client_profile.risk_tolerance} />}
          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
            <AdvisorReviewQueue result={result} revision={revision} onSaved={reviewSaved} onProgress={setProgress} />
            <div className="min-w-0 space-y-6">
              <HouseholdContext analysisId={result.analysis_id} sourceName={result.source_name} risk={result.risk} onAttached={riskAnswerChanged} />
              <RecordPanel result={result} currentEngine={generatorInfo?.engine_version ?? null} />
            </div>
          </div>
        </div>
      </div>
      <div {...panel("portfolio")}><PortfolioView summary={summary} flags={flags} /></div>
      <div {...panel("compare")}><CompareView analysisId={result.analysis_id} holdings={summary.holdings} revision={revision} /></div>
      <div {...panel("brief")}>
        <BriefView key={revision} analysisId={result.analysis_id} active={tab === "brief"} exists={result.audit_log.some((e) => e.event === "brief_generated")} generatorInfo={generatorInfo} />
      </div>
      <div {...panel("report")}><ClientReportBuilder analysisId={result.analysis_id} sourcesToken={revision + reviewsSaved} /></div>
    </>
  );
}

function Figure({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="mt-0.5 text-xl font-semibold tracking-tight sm:text-2xl">{value}{note && <span className="block text-sm font-normal tracking-normal text-muted sm:ml-2 sm:inline">{note}</span>}</dd>
    </div>
  );
}

const EVENTS: Record<string, string> = {
  analysis_completed: "Analysis completed",
  brief_generated: "Brief generated",
  finding_review_updated: "Finding review saved",
  household_context_attached: "Household attached",
  risk_answer_reopened: "Risk answer reopened",
  allocation_comparison_saved: "Comparison saved",
  client_report_approved: "Client report approved",
};

function eventText({ event, detail }: AuditEvent): string {
  if (detail.risk_answer) return `Risk answer confirmed: ${detail.risk_answer}`;
  return EVENTS[event] ?? event.replaceAll("_", " ");
}

/** Where the numbers came from, and what has happened to this analysis since. */
function RecordPanel({ result, currentEngine }: { result: AnalysisResult; currentEngine: string | null }) {
  const [latest, setLatest] = useState(result.audit_log);
  const events = latest.length > result.audit_log.length ? latest : result.audit_log;
  return (
    <section className="panel" aria-label="Analysis record">
      <h2 className="panel-title">Record</h2>
      <dl className="mt-3 space-y-2 text-sm">
        <div><dt className="text-muted">Source file</dt><dd className="break-all">{result.source_name}</dd></div>
        <div><dt className="text-muted">SHA-256 fingerprint</dt><dd className="break-all font-mono text-xs leading-5">{result.file_sha256}</dd></div>
        <div className="flex gap-8">
          <div><dt className="text-muted">Analysis</dt><dd>#{result.analysis_id}</dd></div>
          <div><dt className="text-muted">Engine</dt><dd>v{result.engine_version}</dd></div>
        </div>
      </dl>
      {currentEngine && currentEngine !== result.engine_version && (
        <p className="mt-3 rounded-md bg-medium-soft px-3 py-2 text-sm text-medium">
          The checks have changed since: the engine is now v{currentEngine}, and this analysis keeps the findings of v{result.engine_version}. To use the
          newer checks, analyze the file again.
        </p>
      )}
      <details
        className="mt-3 text-sm"
        onToggle={(e) => {
          if (e.currentTarget.open) getAnalysis(result.analysis_id).then((next) => setLatest(next.audit_log)).catch(() => {});
        }}
      >
        <summary className="w-fit font-medium text-accent-text">Audit trail</summary>
        <ol className="mt-2 max-h-72 space-y-2 overflow-y-auto">
          {[...events].reverse().map((e, i) => (
            <li key={i}>{eventText(e)}<span className="block text-xs text-muted">{formatDateTime(e.created_at)}</span></li>
          ))}
        </ol>
      </details>
    </section>
  );
}
