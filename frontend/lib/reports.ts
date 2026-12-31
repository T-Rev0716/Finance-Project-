import { API_BASE, apiFetch, ReviewStatus } from "./api";
import type { AttachedVersion } from "./households";

export type ReportFormat = "markdown" | "html" | "pdf";

export interface DraftReview {
  finding_id: string;
  title: string;
  /** The sentence the client reads. The app writes it, never a language model. */
  client_message: string;
  /** Whether the finding starts ticked. */
  include: boolean;
  status: ReviewStatus;
  version: number;
  internal_note: string;
}

export interface DraftDefaults {
  analysis_id: number;
  brief_id: number | null;
  client_summary: string;
  reviews: DraftReview[];
  household: (AttachedVersion & {
    household_id: number;
    name: string;
    as_of: string;
    has_priorities: boolean;
    goal_count: number;
    account_count: number;
  }) | null;
}

export interface ReportDraft {
  brief_id: number;
  client_summary: string;
  /** One entry for every finding, so that none is left out by accident. */
  findings: { finding_id: string; review_version: number; include: boolean }[];
  follow_ups: { finding_id: string; review_version: number; client_text: string }[];
  household: {
    household_id: number;
    version: number;
    priorities: boolean;
    goals: boolean;
    accounts: boolean;
  } | null;
  /** Typed figures without a source, as the check writes them, that the advisor vouches for. */
  confirmed_figures?: string[];
}

export interface CheckResult {
  /** What stops the approval comes first. */
  lines: { state: "stop" | "unknown" | "note" | "ok"; text: string }[];
  /** Every typed figure without a source, with the sentences it stands in. */
  typed: { figure: string; found_in: string[]; confirmed: boolean }[];
}

export interface ReportSources {
  /** Every finding. Reports approved before the tick boxes existed have no list. */
  findings?: { finding_id: string; title: string; status: ReviewStatus; included: boolean }[];
  /** Reports approved before the check existed have none. */
  check?: CheckResult;
}

export interface ReportPreview {
  preview_sha256: string;
  html: string;
  sources: ReportSources;
}

export interface ApprovedReport {
  id: number;
  analysis_id: number;
  approved_at: string;
  content_sha256: string;
  sources: ReportSources;
  files: Record<ReportFormat, string>;
}

export class ReportError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function request<T>(path: string, method = "GET", payload?: unknown): Promise<T> {
  const response = await apiFetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: { msg: string }) => d.msg).join("; ")
          : "The report request failed. Please try again.";
    throw new ReportError(message, response.status);
  }
  return data as T;
}

export const getDraftDefaults = (analysisId: number) =>
  request<DraftDefaults>(`/analyses/${analysisId}/reports/draft`);

export const previewReport = (analysisId: number, draft: ReportDraft) =>
  request<ReportPreview>(`/analyses/${analysisId}/reports/preview`, "POST", draft);

export const approveReport = (analysisId: number, draft: ReportDraft, previewSha256: string) =>
  request<ApprovedReport>(`/analyses/${analysisId}/reports`, "POST", {
    draft,
    preview_sha256: previewSha256,
  });

export const listReports = (analysisId: number) =>
  request<{ reports: ApprovedReport[] }>(`/analyses/${analysisId}/reports`).then((r) => r.reports);

export const reportFileUrl = (reportId: number, format: ReportFormat) =>
  `${API_BASE}/reports/${reportId}/${format}`;
