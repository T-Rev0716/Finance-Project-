import type { ReactNode } from "react";

import type { Flag, ReviewStatus } from "@/lib/api";
import { dueState, formatDay, formatPct, formatShare } from "@/lib/format";

export const STATUS_LABELS: Record<ReviewStatus, string> = {
  open: "Open",
  discussed: "Discussed",
  follow_up: "Follow-up",
  resolved: "Resolved",
};

const PILL = "inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap";

const SEVERITY = {
  high: { className: "bg-high-soft text-high", label: "High priority" },
  medium: { className: "bg-medium-soft text-medium", label: "Medium priority" },
  info: { className: "bg-info-soft text-info", label: "For information" },
} satisfies Record<Flag["severity"], { className: string; label: string }>;

export function SeverityPill({ severity }: { severity: Flag["severity"] }) {
  return <span className={`${PILL} ${SEVERITY[severity].className}`}>{SEVERITY[severity].label}</span>;
}

export function SetAsidePill() {
  return <span className={`${PILL} bg-sunken text-muted`}>Set aside</span>;
}

const STATUS_CLASS: Record<ReviewStatus, string> = {
  open: "bg-sunken text-muted",
  discussed: "bg-info-soft text-info",
  follow_up: "bg-medium-soft text-medium",
  resolved: "bg-good-soft text-good",
};

export function StatusPill({ status }: { status: ReviewStatus }) {
  return <span className={`${PILL} ${STATUS_CLASS[status]}`}>{STATUS_LABELS[status]}</span>;
}

export function DuePill({ day }: { day: string }) {
  const state = dueState(day);
  const text = { overdue: `Overdue · ${formatDay(day)}`, today: "Due today", soon: `Due ${formatDay(day)}`, later: `Due ${formatDay(day)}` }[state];
  const tone = { overdue: "bg-high-soft text-high", today: "bg-medium-soft text-medium", soon: "bg-medium-soft text-medium", later: "bg-sunken text-muted" }[state];
  return <span className={`${PILL} ${tone}`}>{text}</span>;
}

export function Alert({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-md bg-high-soft px-4 py-3 text-sm text-high">
      <div className="min-w-0">{children}</div>
      {action}
    </div>
  );
}

export function Loading({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="flex items-center gap-2 py-2 text-sm text-muted">
      <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-line-strong border-t-accent" />
      {children}
    </p>
  );
}

/**
 * A weight measured against its review threshold on a fixed 0–100% scale, so every
 * gauge on the page can be compared by eye. Colour is backed by the wording beside it.
 */
export function ThresholdGauge({
  measured,
  highest = measured,
  limit,
  exceeded,
  muted = false,
}: {
  measured: number;
  /** Upper end of the range when a label in the file leaves an amount open. */
  highest?: number;
  limit: number;
  exceeded: boolean;
  muted?: boolean;
}) {
  const fill = muted ? "var(--series-other)" : exceeded ? "var(--over)" : "var(--accent)";
  return (
    <div
      role="img"
      aria-label={`${formatShare(measured, limit)}${highest > measured ? ` to ${formatShare(highest, limit)}` : ""} measured, ${formatPct(limit)} review threshold`}
      className="relative h-7"
    >
      <div
        className="absolute inset-x-0 top-2 h-3 rounded-r-sm bg-sunken"
        style={{ backgroundImage: "linear-gradient(to right, var(--line) 1px, transparent 1px)", backgroundSize: "10% 100%" }}
      />
      {highest > measured && (
        <div className="absolute left-0 top-2 h-3 rounded-r-[4px] opacity-35" style={{ width: `${Math.min(highest, 100)}%`, background: fill }} />
      )}
      <div className="absolute left-0 top-2 h-3 rounded-r-[4px]" style={{ width: `${measured > 0 ? Math.min(Math.max(measured, 0.4), 100) : 0}%`, background: fill }} />
      <div className="absolute inset-y-0.5 border-l-2 border-dashed border-ink" style={{ left: `calc(${limit}% - 1px)` }} />
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="rounded-md bg-sunken px-5 py-6 text-sm text-muted">
      <p className="font-medium text-ink">{title}</p>
      <div className="mt-1 max-w-prose leading-relaxed">{children}</div>
    </div>
  );
}
