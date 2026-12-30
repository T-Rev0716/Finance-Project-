"use client";

import { useEffect, useState } from "react";

import {
  Brief,
  GeneratorInfo,
  briefExportUrl,
  getBrief,
  regenerateBrief,
} from "@/lib/api";
import { PRIORITY, describeEvidence, formatDateTime, formatMoney, profileText } from "@/lib/format";

import { PriorityPill } from "./ui";

const FALLBACK_GENERATOR = "deterministic-fallback-after-llm-failure";

export default function BriefView({
  analysisId,
  active,
  exists,
  generatorInfo,
}: {
  analysisId: number;
  /** Whether this tab is showing. */
  active: boolean;
  /** A saved brief opens by itself; creating the first one stays an explicit action. */
  exists: boolean;
  generatorInfo?: GeneratorInfo | null;
}) {
  const [brief, setBrief] = useState<Brief | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<Brief>) {
    setLoading(true);
    setError(null);
    try {
      setBrief(await action());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Brief generation failed.");
    } finally {
      setLoading(false);
    }
  }

  function load() {
    return run(() => getBrief(analysisId));
  }

  function generateWithLlm() {
    return run(() => regenerateBrief(analysisId, "llm-v1"));
  }

  const openSaved = active && exists && !brief && !loading && !error;
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: load once the tab is shown
    if (openSaved) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openSaved]);

  return (
    <section className="panel print:border-0 print:p-0" aria-label="Meeting brief">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="panel-title">
          Client Portfolio Review Brief
        </h2>
        <div className="flex flex-wrap gap-2 print:hidden">
          {!brief && (
            <button
              onClick={load}
              disabled={loading}
              className="btn-primary"
            >
              {loading ? "Generating…" : "Prepare brief"}
            </button>
          )}
          {generatorInfo?.llm_configured &&
            (!brief || brief.generator === "deterministic-v1") && (
              <button
                onClick={generateWithLlm}
                disabled={loading}
                className="btn-secondary"
              >
                {brief ? "Regenerate with LLM" : "Generate with LLM"}
              </button>
            )}
          {brief && (
            <>
              <a
                href={briefExportUrl(analysisId, "markdown")}
                className="btn-secondary"
              >
                Export Markdown
              </a>
              <a
                href={briefExportUrl(analysisId, "html")}
                target="_blank"
                rel="noreferrer"
                className="btn-secondary"
              >
                Export HTML
              </a>
              <a
                href={briefExportUrl(analysisId, "pdf")}
                className="btn-secondary"
              >
                Export PDF
              </a>
            </>
          )}
        </div>
      </div>

      {error && (
        <p className="mt-3 rounded-md border border-transparent bg-high-soft p-3 text-sm text-high">
          {error}
        </p>
      )}

      {!brief && !error && (
        <p className="mt-3 text-sm text-muted">
          Generates an advisor-presentable brief grounded in this analysis&apos;s data and rule
          evidence. Nothing is invented; every review item maps to a rule ID.{" "}
          {generatorInfo?.llm_configured ? (
            <span>
              Deterministic generation is the default; an LLM language generator
              {generatorInfo.llm_model ? ` (${generatorInfo.llm_model})` : ""} is available and
              falls back to deterministic output if its draft fails validation.
            </span>
          ) : (
            <span>Deterministic generator active — no LLM is configured.</span>
          )}
        </p>
      )}

      {brief && <BriefBody brief={brief} />}
    </section>
  );
}

function BriefBody({ brief }: { brief: Brief }) {
  const s = brief.sections;
  const model = brief.generator_metadata?.model;
  return (
    <div className="mt-6 grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_15rem] print:block">
      <dl className="grid h-fit grid-cols-2 gap-4 text-sm lg:sticky lg:top-20 lg:order-last lg:grid-cols-1 lg:border-l lg:pl-6">
        <Detail label="Source file">{brief.source_name}</Detail>
        <Detail label="Prepared">{formatDateTime(brief.generated_at)}</Detail>
        <Detail label="Analysis">#{brief.analysis_id}, engine v{brief.engine_version}</Detail>
        <Detail label="Written by">
          {brief.generator === "llm-v1" ? `AI draft, validated${model ? ` (${model})` : ""}` : "Rules and templates, no AI"}
        </Detail>
      </dl>
      {/* The file's fingerprint is one word of 64 characters, wider than a phone. */}
      <div className="max-w-3xl space-y-8 break-words text-[15px] leading-relaxed">
      {brief.generator === FALLBACK_GENERATOR && (
        <p className="rounded-md border border-line bg-sunken px-3 py-2 text-xs text-muted">
          Generated with rule-based fallback because the LLM draft was unavailable or failed
          validation.
        </p>
      )}

      <Section title="Executive Summary">
        {s.executive_summary.map((p) => (
          <p key={p} className="mb-2 text-ink">
            {p}
          </p>
        ))}
      </Section>

      <Section title="Portfolio Snapshot">
        <p className="text-ink">
          Total value {formatMoney(s.portfolio_snapshot.total_market_value)} · cost basis{" "}
          {formatMoney(s.portfolio_snapshot.total_cost_basis)} · unrealized G/L{" "}
          {formatMoney(s.portfolio_snapshot.total_unrealized_gain_loss)} ·{" "}
          {s.portfolio_snapshot.holdings_count} holdings · {profileText(s.portfolio_snapshot.risk_tolerance)},
          goal: {s.portfolio_snapshot.client_goal}. Full allocations and top holdings are on the Portfolio
          tab and in the exported brief.
        </p>
      </Section>

      <Section title="Key Review Items">
        {s.key_review_items.length === 0 ? (
          <p className="text-muted">No review thresholds were exceeded for this portfolio.</p>
        ) : (
          <ul className="space-y-5">
            {s.key_review_items.map((item, i) => (
              <li key={`${item.rule_id}-${i}`}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{item.title}</span>
                  <PriorityPill severity={item.severity} />
                  <code className="font-mono text-xs text-muted">{item.rule_id}</code>
                </div>
                <p className="mt-1 text-muted">{item.message}</p>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <BulletSection title="Advisor Talking Points" items={s.advisor_talking_points} />
      <BulletSection title="Client Discussion Questions" items={s.client_discussion_questions} />
      <BulletSection title="Follow-Up Items" items={s.follow_up_items} />

      <Section title="Evidence Table">
        {s.evidence_table.length === 0 ? (
          <p className="text-muted">No rules fired; there is no evidence to report.</p>
        ) : (
          <ul className="space-y-3">
            {s.evidence_table.map((row, i) => (
              <li key={`${row.rule_id}-${i}`} className="rounded-md border p-3">
                <p className="text-xs text-muted">
                  <code className="rounded bg-sunken px-1 font-mono">{row.rule_id}</code>{" "}
                  · {PRIORITY[row.severity].toLowerCase()} · threshold: {row.threshold}
                </p>
                <dl className="mt-2 grid gap-x-8 gap-y-1 text-sm sm:grid-cols-2">
                  {describeEvidence(row.evidence).map((e) => (
                    <div key={e.key} className="flex justify-between gap-4">
                      <dt className="text-muted">{e.label}</dt>
                      <dd className="text-right tabular-nums">{e.value}</dd>
                    </div>
                  ))}
                </dl>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <BulletSection title="Data Assumptions" items={s.data_assumptions} />

      <Section title="Compliance Disclaimer">
        <p className="rounded-md border border-line bg-sunken p-3 text-xs text-muted">
          {s.compliance_disclaimer}
        </p>
      </Section>
      </div>
    </div>
  );
}

function Detail({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-muted">{label}</dt>
      <dd className="break-words">{children}</dd>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="mb-2 text-base font-semibold text-ink">{title}</h3>
      {children}
    </div>
  );
}

function BulletSection({ title, items }: { title: string; items: string[] }) {
  return (
    <Section title={title}>
      <ul className="list-outside list-disc space-y-1.5 pl-5 text-ink">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </Section>
  );
}
