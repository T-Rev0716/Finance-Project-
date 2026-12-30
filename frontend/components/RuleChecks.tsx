import type { RuleCheck } from "@/lib/api";
import { formatLimit, formatMoney, formatShare } from "@/lib/format";

import { ThresholdGauge } from "./ui";

const OUTCOME: Record<RuleCheck["status"], { label: string; className: string }> = {
  exceeded: { label: "Above threshold", className: "text-high" },
  within: { label: "Within threshold", className: "text-good" },
  undetermined: { label: "Cannot tell from the file", className: "text-medium" },
  not_applicable: { label: "Does not apply", className: "text-faint" },
  noted: { label: "Noted", className: "text-info" },
  clear: { label: "None found", className: "text-good" },
};

const WAITING = { label: "Cannot tell yet", className: "text-medium" }; // Its note says what for.

/** Every rule that ran, so a quiet result reads as "checked", not "missing". */
export default function RuleChecks({ checks, riskTolerance }: { checks: RuleCheck[]; riskTolerance: string }) {
  const raised = checks.filter((c) => ["exceeded", "undetermined", "noted"].includes(c.status)).length;
  return (
    <section className="panel" aria-label="Review checks">
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 className="panel-title">
          {raised === 0 ? "No check raised anything to review" : `${raised} of ${checks.length} checks raised something to review`}
        </h2>
        <p className="flex items-center gap-2 text-xs text-muted">
          <span aria-hidden="true" className="inline-block h-3.5 border-l-2 border-dashed border-ink" />
          Review setting, on a 0–100% scale of portfolio value
        </p>
      </div>
      <ul className="mt-4 divide-y divide-line">
        {checks.map((check) => {
          const outcome = "waiting_on" in check && check.waiting_on ? WAITING : OUTCOME[check.status];
          return (
          <li key={check.rule_id} className="grid grid-cols-[1fr_auto] items-center gap-x-6 gap-y-1 py-2.5 md:grid-cols-[15rem_1fr_13rem]">
            <div className="min-w-0 text-sm">
              <span className="font-medium">{check.name}</span>
              {check.subject && check.status !== "not_applicable" && check.subject !== "Cash" && check.subject !== "Equity" && (
                <span className="block text-muted">{check.subject}</span>
              )}
              {check.status === "not_applicable" && (
                <span className="block text-muted">
                  {riskTolerance === "To be confirmed" ? "No answer on record is Conservative" : `Profile is ${riskTolerance}`}
                </span>
              )}
            </div>
            <div className="order-last col-span-2 min-w-0 md:order-none md:col-span-1">
              {"measured_pct" in check ? (
                <>
                  <ThresholdGauge
                    measured={check.measured_pct}
                    highest={check.highest_pct}
                    limit={check.threshold_pct}
                    exceeded={check.status === "exceeded"}
                    muted={check.status === "not_applicable"}
                  />
                  {check.note && <p className="text-xs text-muted">{check.note}</p>}
                </>
              ) : (
                <p className="text-sm text-muted">
                  {check.count === 0
                    ? "No taxable holding is below its cost basis."
                    : `${check.count} holding${check.count === 1 ? "" : "s"} below cost basis, ${formatMoney(check.amount)} in total. Retirement accounts are excluded.`}
                </p>
              )}
            </div>
            <div className="text-right text-sm tabular-nums">
              {"measured_pct" in check && (
                <span className="font-medium">
                  {formatShare(check.measured_pct, check.threshold_pct)}
                  {check.highest_pct !== undefined && ` to ${formatShare(check.highest_pct, check.threshold_pct)}`} <span className="ml-1 font-normal text-muted">limit {formatLimit(check.threshold_pct)}</span>
                </span>
              )}
              <span className={`block text-xs font-medium ${outcome.className}`}>
                {outcome.label}
                {"above_by" in check && check.above_by !== undefined && ` by ${formatMoney(check.above_by, true)}`}
              </span>
            </div>
          </li>
          );
        })}
      </ul>
      <p className="mt-3 text-xs text-muted">
        The limits are AdvisorLens review settings. They prompt a conversation and are not rules of finance.
      </p>
    </section>
  );
}
