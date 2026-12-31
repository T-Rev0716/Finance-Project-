"use client";

import { useEffect, useRef, useState } from "react";

import { getBrief } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import {
  ApprovedReport,
  DraftDefaults,
  DraftReview,
  ReportDraft,
  ReportError,
  ReportFormat,
  ReportSources,
  approveReport,
  getDraftDefaults,
  listReports,
  previewReport,
  reportFileUrl,
} from "@/lib/reports";
import { newerVersion } from "@/lib/households";
import { useUnsaved } from "@/lib/unsaved";

import ReportCheck from "./ReportCheck";
import { STATUS_LABELS } from "./ui";

const FORMATS: { format: ReportFormat; label: string }[] = [
  { format: "markdown", label: "Markdown" },
  { format: "html", label: "HTML" },
  { format: "pdf", label: "PDF" },
];
const PRIMARY = "btn-primary";
const SECONDARY = "btn-secondary";
const TEXTAREA = "field mt-1";

interface HouseholdChoice {
  enabled: boolean;
  priorities: boolean;
  goals: boolean;
  accounts: boolean;
}
const NO_HOUSEHOLD: HouseholdChoice = { enabled: false, priorities: false, goals: false, accounts: false };

export default function ClientReportBuilder({
  analysisId,
  sourcesToken,
}: {
  analysisId: number;
  /** Goes up when a source of the report changes elsewhere: a review is saved or a household attached. */
  sourcesToken: number;
}) {
  const [defaults, setDefaults] = useState<DraftDefaults | null>(null);
  const [summary, setSummary] = useState("");
  // Only the ticks the advisor changed. The others follow the review: a finding resolved meanwhile turns off.
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [followUps, setFollowUps] = useState<Record<string, string>>({});
  const [household, setHousehold] = useState<HouseholdChoice>(NO_HOUSEHOLD);
  const [preview, setPreview] = useState<{ sha: string; html: string; sources: ReportSources; draft: ReportDraft } | null>(null);
  // Ticks in the report check, until the preview with them has loaded. From then on the preview holds them.
  const [confirming, setConfirming] = useState<string[] | null>(null);
  const [reports, setReports] = useState<ApprovedReport[]>([]);
  const [busy, setBusy] = useState(false);
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [message, setMessage] = useState("");
  // Bumped on every draft or source change; a preview response is only accepted for the
  // revision it was requested for, so a slow response can't revive an outdated draft.
  const draftRevision = useRef(0);
  const latestPreview = useRef(0);
  const [edited, setEdited] = useState(false);
  useUnsaved(`report-${analysisId}`, "client report draft", edited);

  useEffect(() => {
    let active = true;
    listReports(analysisId)
      .then((list) => active && setReports(list))
      .catch(() => active && setError("Unable to load approved reports."));
    return () => {
      active = false;
    };
  }, [analysisId]);

  function fail(e: unknown) {
    setError(e instanceof Error ? e.message : "Something went wrong.");
    setStale(e instanceof ReportError && e.status === 409);
  }

  // Any edit after a preview invalidates it, so approval can only send what was shown.
  function edit<T>(setter: (value: T) => void) {
    return (value: T) => {
      draftRevision.current += 1;
      setter(value);
      setEdited(true);
      setPreview(null);
      setMessage("");
    };
  }
  const editSummary = edit(setSummary);
  const editChoices = edit(setChoices);
  const editFollowUps = edit(setFollowUps);
  const editHousehold = edit(setHousehold);

  async function loadDefaults(keepDraft: boolean) {
    draftRevision.current += 1;
    setBusy(true);
    setError(null);
    setStale(false);
    setPreview(null);
    try {
      let next = await getDraftDefaults(analysisId);
      if (next.brief_id === null) {
        await getBrief(analysisId);
        next = await getDraftDefaults(analysisId);
      }
      if (keepDraft) {
        // Keep the advisor's wording and choices; drop those for findings that no longer apply.
        const ids = new Set(next.reviews.map((r) => r.finding_id));
        const stillListed = <T,>(current: Record<string, T>) => Object.fromEntries(Object.entries(current).filter(([id]) => ids.has(id)));
        setChoices(stillListed);
        setFollowUps(stillListed);
        const sameSnapshot =
          next.household !== null &&
          defaults?.household?.household_id === next.household.household_id &&
          defaults?.household?.version === next.household.version;
        if (!sameSnapshot) setHousehold(NO_HOUSEHOLD);
        setMessage(
          next.household && !sameSnapshot
            ? "Latest sources loaded. A household snapshot is now available; it stays excluded unless you select it."
            : "Latest sources loaded. Preview the report again before approving.",
        );
      } else {
        setSummary(next.client_summary);
        setChoices({});
        setFollowUps({});
        setHousehold(NO_HOUSEHOLD);
      }
      setDefaults(next);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  const included = (review: DraftReview) => choices[review.finding_id] ?? review.include;

  function currentDraft(): ReportDraft | null {
    if (!defaults || defaults.brief_id === null) return null;
    return {
      brief_id: defaults.brief_id,
      client_summary: summary,
      findings: defaults.reviews.map((r) => ({ finding_id: r.finding_id, review_version: r.version, include: included(r) })),
      follow_ups: defaults.reviews
        .filter((r) => r.finding_id in followUps)
        .map((r) => ({ finding_id: r.finding_id, review_version: r.version, client_text: followUps[r.finding_id] })),
      household:
        household.enabled && defaults.household
          ? {
              household_id: defaults.household.household_id,
              version: defaults.household.version,
              priorities: household.priorities,
              goals: household.goals,
              accounts: household.accounts,
            }
          : null,
    };
  }

  const draft = currentDraft();
  const incomplete = !draft || !summary.trim() || Object.values(followUps).some((text) => !text.trim());

  async function runPreview(draft: ReportDraft) {
    const revision = draftRevision.current;
    const request = ++latestPreview.current;
    const isLatest = () => request === latestPreview.current;
    setBusy(true);
    setError(null);
    setStale(false);
    setMessage("");
    try {
      const result = await previewReport(analysisId, draft);
      if (!isLatest()) return;
      if (revision !== draftRevision.current) {
        setMessage("The draft changed while the preview was loading. Preview again to review the current draft.");
        return;
      }
      setPreview({ sha: result.preview_sha256, html: result.html, sources: result.sources, draft });
    } catch (e) {
      if (isLatest() && revision === draftRevision.current) fail(e);
    } finally {
      if (isLatest()) {
        setConfirming(null);
        setBusy(false);
      }
    }
  }

  // A confirmation belongs to the previewed text, so an edit, which clears the preview, clears it too.
  const confirmed = confirming ?? preview?.draft.confirmed_figures ?? [];
  const stopped = preview?.sources.check?.lines.some((line) => line.state === "stop") ?? false;

  function confirmFigure(figure: string, vouched: boolean) {
    if (!preview) return;
    const others = confirmed.filter((f) => f !== figure);
    const next = vouched ? [...others, figure] : others;
    setConfirming(next);
    runPreview({ ...preview.draft, confirmed_figures: next });
  }

  async function approve() {
    if (!preview) return;
    setBusy(true);
    setApproving(true);
    setError(null);
    try {
      const report = await approveReport(analysisId, preview.draft, preview.sha);
      setReports((current) => [report, ...current]);
      setEdited(false);
      setPreview(null);
      setMessage(`Approved report #${report.id} saved. Its downloads will not change.`);
    } catch (e) {
      setPreview(null);
      fail(e);
    } finally {
      setApproving(false);
      setBusy(false);
    }
  }

  // Context attached elsewhere refreshes sources without discarding the advisor's wording.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: refresh on external trigger token
    if (sourcesToken > 0 && defaults) loadDefaults(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourcesToken]);

  return (
    <section className="panel" aria-label="Client report">
      <h2 className="panel-title">Client report</h2>
      <p className="mt-2 max-w-3xl text-sm text-muted">
        Choose what the client sees. Findings you untick, internal notes and household details stay out. Approval
        saves exactly the previewed report, and an approved report cannot be edited afterwards.
      </p>

      {!defaults && (
        <button className={`${PRIMARY} mt-4`} disabled={busy} onClick={() => loadDefaults(false)}>
          {busy ? "Preparing…" : "Prepare client report"}
        </button>
      )}

      {defaults && (
        <fieldset disabled={approving} aria-label="Report draft" className="mt-5 min-w-0 space-y-6">
          <div>
            <label htmlFor={`report-summary-${analysisId}`} className="text-sm font-medium">
              Client-facing summary
            </label>
            <textarea
              id={`report-summary-${analysisId}`}
              className={TEXTAREA}
              rows={4}
              maxLength={4000}
              value={summary}
              onChange={(e) => editSummary(e.target.value)}
            />
          </div>

          <fieldset>
            <legend className="text-sm font-medium">Findings the client sees</legend>
            <p className="mt-1 max-w-prose text-sm text-muted">
              {defaults.reviews.length === 0
                ? "This analysis has no findings."
                : "Resolved findings start unticked. The client reads the sentence shown here, not the one written for you or an AI draft."}
            </p>
            <ul className="mt-3 space-y-3">
              {defaults.reviews.map((review) => {
                const followUp = review.finding_id in followUps;
                const textId = `report-followup-${review.finding_id}`;
                const messageId = `report-finding-${review.finding_id}`;
                return (
                  <li key={review.finding_id} className="rounded-md border border-line p-3">
                    <label className="flex items-start gap-2 text-sm">
                      <input
                        type="checkbox"
                        className="mt-1"
                        aria-describedby={messageId}
                        checked={included(review)}
                        onChange={(e) => editChoices({ ...choices, [review.finding_id]: e.target.checked })}
                      />
                      <span className="min-w-0 break-words">
                        <span className="font-medium">{review.title}</span>{" "}
                        <span className="text-muted">· {STATUS_LABELS[review.status]}</span>
                      </span>
                    </label>
                    <p id={messageId} className={`mt-1 max-w-prose break-words pl-[21px] text-sm ${included(review) ? "" : "text-muted"}`}>
                      {included(review) ? "The client reads: " : "Left out: "}
                      {review.client_message}
                    </p>
                    <label className="mt-2 flex items-start gap-2 pl-[21px] text-sm">
                      <input
                        type="checkbox"
                        className="mt-1"
                        aria-label={`Add a follow-up for ${review.title}`}
                        checked={followUp}
                        onChange={(e) => {
                          const next = { ...followUps };
                          if (e.target.checked) next[review.finding_id] = "";
                          else delete next[review.finding_id];
                          editFollowUps(next);
                        }}
                      />
                      Add a follow-up
                    </label>
                    {followUp && (
                      <div className="mt-2 pl-[21px]">
                        <label htmlFor={textId} className="text-sm">
                          Client-facing text for {review.title}
                        </label>
                        <textarea
                          id={textId}
                          className={TEXTAREA}
                          rows={2}
                          maxLength={1000}
                          value={followUps[review.finding_id]}
                          onChange={(e) => editFollowUps({ ...followUps, [review.finding_id]: e.target.value })}
                        />
                        {review.internal_note && (
                          <div className="mt-2 rounded bg-sunken p-2 text-xs text-muted">
                            <p>
                              Internal note (not included): <span className="whitespace-pre-wrap">{review.internal_note}</span>
                            </p>
                            <button
                              type="button"
                              className="mt-1 text-xs font-medium underline"
                              onClick={() => editFollowUps({ ...followUps, [review.finding_id]: review.internal_note })}
                            >
                              Copy internal note into client text
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </fieldset>

          <fieldset>
            <legend className="text-sm font-medium">Household context</legend>
            {!defaults.household && (
              <p className="mt-2 text-sm text-muted">
                No household snapshot is attached to this analysis, so none can be included.
              </p>
            )}
            {defaults.household && (
              <div className="mt-2 space-y-2 text-sm">
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={household.enabled}
                    onChange={(e) => editHousehold({ ...NO_HOUSEHOLD, enabled: e.target.checked })}
                  />
                  Include {defaults.household.name} (version {defaults.household.version})
                </label>
                {newerVersion(defaults.household) && <p className="pl-6 text-medium">{newerVersion(defaults.household)}</p>}
                {household.enabled && (
                  <div className="space-y-2 pl-6">
                    {(
                      [
                        ["priorities", "Priorities"],
                        ["goals", `Goals (${defaults.household.goal_count})`],
                        ["accounts", `Account inventory (${defaults.household.account_count}), listed separately and not reconciled with the analyzed portfolio`],
                      ] as const
                    ).map(([key, label]) => (
                      <label key={key} className="flex items-start gap-2">
                        <input
                          type="checkbox"
                          className="mt-1"
                          checked={household[key]}
                          onChange={(e) => editHousehold({ ...household, [key]: e.target.checked })}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                )}
              </div>
            )}
          </fieldset>

          <div className="flex flex-wrap items-center gap-3">
            <button className={PRIMARY} disabled={busy || incomplete} onClick={() => draft && runPreview(draft)}>
              {busy && !preview ? "Working…" : "Preview report"}
            </button>
            <button className={SECONDARY} disabled={busy} onClick={() => loadDefaults(true)}>
              Refresh sources
            </button>
            {incomplete && (
              <span className="text-xs text-muted">Add a summary and client-facing text for each follow-up.</span>
            )}
          </div>
        </fieldset>
      )}

      {error && (
        <div role="alert" className="mt-4 rounded-md border border-transparent bg-high-soft p-3 text-sm text-high">
          {error}
          {stale && (
            <button className={`${SECONDARY} ml-3`} disabled={busy} onClick={() => loadDefaults(true)}>
              Reload latest sources
            </button>
          )}
        </div>
      )}
      <p role="status" className="mt-3 text-sm text-good">{message}</p>

      {preview && (
        <div className="mt-4 rounded-md border border-line-strong bg-medium-soft p-3">
          <p className="text-sm text-medium">
            Review this preview. Approving saves exactly this content and its sources; editing the draft clears the
            preview.
          </p>
          <iframe
            title="Client report preview"
            srcDoc={preview.html}
            sandbox=""
            className="mt-3 h-[640px] w-full rounded border border-line-strong bg-surface"
          />
          <LeftOut sources={preview.sources} followUps={preview.draft.follow_ups.map((f) => f.finding_id)} />
          {preview.sources.check && (
            <ReportCheck check={preview.sources.check} confirmed={confirmed} disabled={approving} onConfirm={confirmFigure} />
          )}
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button className={PRIMARY} disabled={busy || stopped} onClick={approve}>
              {approving ? "Approving…" : "Approve and save report"}
            </button>
            {stopped && <span className="text-sm text-medium">Settle what stops the approval first.</span>}
          </div>
        </div>
      )}

      {reports.length > 0 && (
        <div className="mt-6">
          <h3 className="text-sm font-semibold">Approved reports</h3>
          <ul className="mt-2 divide-y rounded-md border">
            {reports.map((report) => (
              <li key={report.id} className="flex flex-wrap items-center justify-between gap-3 p-3 text-sm">
                <span>
                  Report #{report.id} · approved {formatDateTime(report.approved_at)}
                  <span className="ml-2 font-mono text-xs text-faint">{report.content_sha256.slice(0, 12)}</span>
                  {report.sources.findings?.some((f) => !f.included) && (
                    <span className="block text-muted">
                      Left out: {report.sources.findings.filter((f) => !f.included).map((f) => f.title).join(", ")}
                    </span>
                  )}
                  {report.sources.check?.typed.some((t) => t.confirmed) && (
                    <span className="block text-muted">
                      Confirmed by you: {report.sources.check.typed.filter((t) => t.confirmed).map((t) => t.figure).join(", ")}
                    </span>
                  )}
                </span>
                <span className="flex gap-2">
                  {FORMATS.map(({ format, label }) => (
                    <a
                      key={format}
                      href={reportFileUrl(report.id, format)}
                      download
                      className={SECONDARY}
                      aria-label={`Download report ${report.id} as ${label}`}
                    >
                      {label}
                    </a>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** What the client will not learn from this report, beside the button that approves it. */
function LeftOut({ sources, followUps }: { sources: ReportSources; followUps: string[] }) {
  const findings = sources.findings ?? [];
  const leftOut = findings.filter((f) => !f.included);
  return (
    <div role="group" aria-label="Findings left out" className="mt-3 text-sm">
      <p className="font-medium">
        {findings.length === 0
          ? "This analysis has no findings."
          : leftOut.length === 0
            ? `Nothing is left out. The report shows ${findings.length === 1 ? "the only finding" : `all ${findings.length} findings`}.`
            : `Left out of this report (${leftOut.length} of ${findings.length}):`}
      </p>
      {leftOut.length > 0 && (
        <ul className="mt-1 list-disc space-y-1 pl-5">
          {leftOut.map((f) => (
            <li key={f.finding_id} className="break-words">
              {f.title} · {STATUS_LABELS[f.status]}
              {followUps.includes(f.finding_id) && ". Its follow-up is in the report."}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
