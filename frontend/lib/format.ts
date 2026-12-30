import type { Flag } from "./api";

export function formatMoney(value: number, cents = false): string {
  return value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: cents ? 2 : 0,
    maximumFractionDigits: cents ? 2 : 0,
  });
}

export function signedMoney(value: number, cents = false): string {
  return `${value > 0 ? "+" : ""}${formatMoney(value, cents)}`;
}

export function formatPct(value: number, digits = 1): string {
  return `${value.toFixed(digits)}%`;
}

/** A limit as it was set, never rounded: 20%, 12.5%. */
export function formatLimit(pct: number): string {
  return `${Number(pct.toFixed(2))}%`;
}

/** A share beside its limit: one decimal, or two when one decimal would make them look equal. */
export function formatShare(value: number, limit: number): string {
  return formatPct(value, value !== limit && value.toFixed(1) === limit.toFixed(1) ? 2 : 1);
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

/** Calendar dates (YYYY-MM-DD) have no time zone; parsing them as UTC can show the day before. */
export function formatDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export function localToday(): string {
  return new Date().toLocaleDateString("en-CA");
}

/** "Conservative profile", unless two sources disagree and the advisor has not decided yet. */
export function profileText(riskTolerance: string): string {
  return riskTolerance === "To be confirmed" ? "Risk tolerance to be confirmed" : `${riskTolerance} profile`;
}

export type DueState = "overdue" | "today" | "soon" | "later";

export function dueState(day: string, today = localToday()): DueState {
  if (day < today) return "overdue";
  if (day === today) return "today";
  const [y, m, d] = today.split("-").map(Number);
  return day <= new Date(y, m - 1, d + 7).toLocaleDateString("en-CA") ? "soon" : "later";
}

const EVIDENCE_LABELS: Record<string, string> = {
  ticker: "Ticker",
  tickers: "Holdings",
  security_name: "Security",
  issuer: "Issuer",
  market_value: "Market value",
  cash_market_value: "Cash value",
  equity_market_value: "Equity value",
  portfolio_total: "Portfolio total",
  weight_pct: "Weight",
  equity_weight_pct: "Equity weight",
  equity_highest_pct: "Equity weight at most",
  file_answers: "Answers in the file",
  household_answer: "Household profile",
  household_as_of: "Household profile as of",
  sector: "Sector",
  risk_tolerance: "Stated risk tolerance",
  account_type: "Account type",
  is_retirement_account: "Retirement account",
  cost_basis: "Cost basis",
  unrealized_gain_loss: "Unrealized gain/loss",
  above_by: "Above the threshold by",
  security_type: "Read as",
  type_source: "How the type is known",
  sector_labels: "Labels added together",
  not_broken_down_pct: "Not broken down by sector",
  not_broken_down: "Holdings not broken down",
  asset_classes: "Asset class labels",
  sectors: "Sector labels",
  unclassified_market_value: "Value under these labels",
  undecided_checks: "Checks left undecided",
};

/** A finding's severity in words. It says when to look at a finding, not how bad it is. */
export const PRIORITY: Record<Flag["severity"], string> = {
  high: "High priority",
  medium: "Medium priority",
  info: "For information",
};

/** Where a holding's type (Company, Fund) comes from. */
export const TYPE_SOURCE: Record<string, string> = {
  file: "given in the file",
  name: "read from its name",
  assumed: "assumed, the file gives no type",
};

/** Rule evidence as label/value pairs. Unknown keys still appear, so nothing is hidden. */
export function describeEvidence(evidence: Record<string, unknown>): { key: string; label: string; value: string }[] {
  return Object.entries(evidence).map(([key, value]) => {
    let text: string;
    if (key === "type_source") text = TYPE_SOURCE[String(value)] ?? String(value);
    else if (key === "household_as_of") text = formatDay(String(value));
    else if (typeof value === "boolean") text = value ? "Yes" : "No";
    else if (Array.isArray(value)) text = value.join(", ");
    else if (typeof value === "number") {
      if (key.endsWith("_pct")) text = `${value}%`;
      else if (/value|total|basis|gain_loss|above_by/.test(key)) text = formatMoney(value, true);
      else text = String(value);
    } else text = String(value);
    return { key, label: EVIDENCE_LABELS[key] ?? key, value: text };
  });
}

/** Measured weight and limit behind a finding, when its rule compares percentages. */
export function findingMeasure(flag: { threshold: string; evidence: Record<string, unknown> }) {
  const measured = flag.evidence.weight_pct ?? flag.evidence.equity_weight_pct;
  const limit = /> ([\d.]+)%/.exec(flag.threshold);
  return typeof measured === "number" && limit ? { measured, limit: Number(limit[1]) } : null;
}
