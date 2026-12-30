import { apiFetch } from "./api";

export interface TargetRow {
  asset_class: string;
  target_pct: string;
}
/** kept: the advisor left this class as it is today, so it holds its exact dollars. */
export type Target = TargetRow & { kept?: boolean };
export interface ComparisonInput {
  scope: string;
  targets: Target[];
}
export interface ComparisonResult {
  scope: string;
  scope_value: string;
  holdings_in_scope: number;
  rows: {
    asset_class: string;
    held: boolean;
    current_value: string;
    current_pct: string;
    target_pct: string;
    target_value: string;
    difference_pp: string;
    difference_value: string;
  }[];
  reallocated_value: string;
  reallocated_pct: string;
  thresholds: {
    rule_id: string;
    label: string;
    threshold_pct: string;
    current_pct: string;
    target_pct: string;
    /** Sent when a label leaves an amount open: the _pct beside it is then the lowest share. */
    current_highest_pct?: string;
    target_highest_pct?: string;
    /** null: the answer depends on a label that does not settle the asset class. */
    current_exceeds: boolean | null;
    target_exceeds: boolean | null;
    /** Dollars above the threshold, sent when the rounded share looks equal to it. */
    current_above_by?: string;
    target_above_by?: string;
  }[];
  statement: string;
}
export interface SavedComparison {
  id: number;
  name: string;
  created_at: string;
  input: ComparisonInput & { name: string; rationale: string; constraints: string };
  result: ComparisonResult;
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await apiFetch(path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: { msg: string }) => d.msg.replace(/^Value error, /, "")).join(" ")
          : "The comparison could not be completed. Try again.",
    );
  }
  return data as T;
}

export const previewComparison = (analysisId: number, input: ComparisonInput) =>
  request<ComparisonResult>(`/analyses/${analysisId}/comparisons/preview`, input);

export const saveComparison = (analysisId: number, input: SavedComparison["input"]) =>
  request<SavedComparison>(`/analyses/${analysisId}/comparisons`, input);

export const listComparisons = async (analysisId: number) =>
  (await request<{ comparisons: SavedComparison[] }>(`/analyses/${analysisId}/comparisons`)).comparisons;

/** The spelling the server gives an asset class: "us equity" and "US EQUITY" are both "US Equity". */
export function tidyLabel(text: string): string {
  return text.trim().split(/\s+/).join(" ").replace(/\p{L}+('\p{L}+)?/gu, (word) => {
    const acronym = /^(ADR|CD|ETF|ETN|EU|MBS|MLP|REIT|TIPS|UK|US|USD)(S?)$/i.exec(word);
    return acronym ? acronym[1].toUpperCase() + acronym[2].toLowerCase() : word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
  });
}

/** Percent text to whole hundredths ("12.5" -> 1250), or null if it is not a valid target. */
export function toHundredths(text: string): number | null {
  const match = /^(\d{1,3})(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!match) return null;
  const value = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return value <= 10000 ? value : null;
}

export function fromHundredths(value: number): string {
  return (value / 100).toFixed(2).replace(/\.?0+$/, "");
}

/** Current weights as targets adding up to exactly 100.00 (largest remainder). */
export function currentAsTargets(values: { asset_class: string; value: number }[]): TargetRow[] {
  const total = values.reduce((sum, v) => sum + v.value, 0);
  if (total <= 0) return values.map((v) => ({ asset_class: v.asset_class, target_pct: "0" }));
  const shares = values.map((v, index) => {
    const exact = (v.value / total) * 10000;
    return { index, floor: Math.floor(exact), remainder: exact - Math.floor(exact) };
  });
  let left = 10000 - shares.reduce((sum, s) => sum + s.floor, 0);
  for (const share of [...shares].sort((a, b) => b.remainder - a.remainder)) {
    if (left <= 0) break;
    share.floor += 1;
    left -= 1;
  }
  return shares.map((s) => ({ asset_class: values[s.index].asset_class, target_pct: fromHundredths(s.floor) }));
}
