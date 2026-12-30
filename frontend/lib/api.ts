import { REVIEW_SETTINGS } from "./review-settings";

// All API traffic goes to this site's own authenticated server routes, which forward
// to the analysis service with a server-only credential. No API URL or secret is
// configured in the browser.
export const API_BASE = "/api";

let csrfToken: Promise<string> | null = null;

function redirectToSignIn(): void {
  if (typeof window === "undefined" || window.location.pathname === "/login") return;
  // Full navigation so the server re-checks access and in-memory data is discarded.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
}

function getCsrfToken(): Promise<string> {
  csrfToken ??= fetch(`${API_BASE}/auth/session`, { cache: "no-store" })
    .then(async (response) => {
      if (!response.ok) {
        if (response.status === 401) {
          redirectToSignIn();
          throw new Error("Your session has ended. Sign in again.");
        }
        throw new Error("The server could not confirm your session. Try again in a moment.");
      }
      return (await response.json()).csrfToken as string;
    })
    .catch((error: unknown) => {
      csrfToken = null; // Never cache a failure (e.g. offline): the next request asks again.
      throw error;
    });
  return csrfToken;
}

/** Fetch an API route with the session cookie, adding the CSRF token to state-changing requests. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const send = async () => {
    const headers = new Headers(init.headers);
    if (method !== "GET") headers.set("X-CSRF-Token", await getCsrfToken());
    return fetch(`${API_BASE}${path}`, { ...init, headers, cache: "no-store", credentials: "same-origin" });
  };
  let response = await send();
  if (response.status === 403 && method !== "GET") {
    csrfToken = null; // The session may have been replaced by a sign-in in another tab.
    response = await send();
  }
  if (response.status === 401) redirectToSignIn();
  return response;
}

export interface AllocationItem {
  name: string;
  market_value: number;
  weight_pct: number;
  /** What the checks count an asset class or a sector label as. Absent on accounts and older analyses. */
  counted_as?: string;
}

export interface TopHolding {
  ticker: string;
  security_name: string;
  asset_class: string;
  market_value: number;
  weight_pct: number;
  unrealized_gain_loss: number;
}

export interface Holding extends TopHolding {
  sector: string;
  account_type: string;
  cost_basis: number;
  /** One company, a fund or a US Treasury security. Absent on cash and older analyses. */
  security_type?: string | null;
  type_source?: "file" | "name" | "assumed" | null;
  /** Present when the file names the company behind the security. */
  issuer?: string;
}

export type RuleCheck =
  | {
      rule_id: string;
      name: string;
      status: "exceeded" | "within" | "undetermined" | "not_applicable";
      subject: string | null;
      measured_pct: number;
      /** Sent when a label in the file leaves an amount open: measured_pct is then the lowest share. */
      highest_pct?: number;
      /** What the check leaves out or had to assume. */
      note?: string;
      /** Sent when the outcome depends on which of several risk answers applies. */
      waiting_on?: "risk_answer";
      threshold_pct: number;
      /** Dollars above the threshold, sent when the rounded share looks equal to it. */
      above_by?: number;
    }
  | { rule_id: string; name: string; status: "noted" | "clear"; subject: null; count: number; amount: number };

export interface AuditEvent {
  event: string;
  detail: Record<string, unknown>;
  created_at: string;
}

/** The limits an analysis was made with, in percent of total portfolio value. */
export interface ReviewSettings {
  single_company_max_pct: number;
  sector_max_pct: number;
  cash_max_pct: number;
  conservative_equity_max_pct: number;
}

export interface PortfolioSummary {
  total_market_value: number;
  total_cost_basis: number;
  total_unrealized_gain_loss: number;
  total_unrealized_gain_loss_pct: number | null;
  holdings_count: number;
  asset_allocation: AllocationItem[];
  sector_allocation: AllocationItem[];
  account_type_allocation: AllocationItem[];
  top_holdings: TopHolding[];
  holdings: Holding[];
  review_settings: ReviewSettings;
  /** Absent on analyses saved before engine 0.2.0. */
  rule_checks?: RuleCheck[];
}

export interface Flag {
  rule_id: string;
  severity: "high" | "medium" | "info";
  title: string;
  message: string;
  threshold: string;
  evidence: Record<string, unknown>;
}

export type RiskAnswer = "Conservative" | "Moderate" | "Aggressive";
export const RISK_ANSWERS: RiskAnswer[] = ["Conservative", "Moderate", "Aggressive"];
/** The finding that asks which of several risk answers applies. Its review can hold an answer. */
export const RISK_CONFLICT = "risk_answer_conflict";

/** What each source says about the client's risk tolerance. More than one possible answer means it is still open. */
export interface RiskState {
  possible: RiskAnswer[];
  file: { answer: RiskAnswer; rows: number | null }[];
  /** False for an older analysis that kept only the first of several answers in the file. */
  file_complete: boolean;
  household: { answer: RiskAnswer | null; name: string; version: number; as_of: string; capacity_notes: string } | null;
  confirmed_at: string | null;
}

export interface AnalysisResult {
  analysis_id: number;
  engine_version: string;
  source_name: string;
  file_sha256: string;
  client_profile: { risk_tolerance: string; client_goal: string };
  risk: RiskState;
  summary: PortfolioSummary;
  /** The findings that count now. Which ones do can depend on the risk answer. */
  flags: Flag[];
  warnings: string[];
  disclaimer: string;
  created_at: string;
  audit_log: AuditEvent[];
}

export interface SavedAnalysis {
  id: number;
  created_at: string;
  source_name: string;
  file_sha256: string;
  engine_version: string;
  risk_tolerance: string;
  client_goal: string;
  total_market_value: number;
  flag_count: number;
  has_brief: boolean;
  /** A decision, note, household, comparison or report was saved on it. */
  has_saved_work: boolean;
  resolved_count: number;
  in_progress_count: number;
  household_name: string | null;
}

export interface BriefSections {
  executive_summary: string[];
  portfolio_snapshot: {
    total_market_value: number;
    total_cost_basis: number;
    total_unrealized_gain_loss: number;
    holdings_count: number;
    risk_tolerance: string;
    client_goal: string;
    asset_allocation: AllocationItem[];
    sector_allocation: AllocationItem[];
    top_holdings: TopHolding[];
  };
  key_review_items: { rule_id: string; severity: Flag["severity"]; title: string; message: string }[];
  advisor_talking_points: string[];
  client_discussion_questions: string[];
  follow_up_items: string[];
  evidence_table: {
    rule_id: string;
    severity: Flag["severity"];
    threshold: string;
    evidence: Record<string, unknown>;
  }[];
  data_assumptions: string[];
  compliance_disclaimer: string;
}

export interface GeneratorMetadata {
  requested_generator?: string;
  provider?: string | null;
  model?: string | null;
  prompt_version?: string | null;
  validation_status?: string;
  fallback_reason?: string | null;
}

export interface Brief {
  analysis_id: number;
  source_name: string;
  generator: string;
  generator_metadata?: GeneratorMetadata;
  engine_version: string;
  generated_at: string;
  sections: BriefSections;
}

export interface GeneratorInfo {
  engine_version: string | null;
  default_brief_generator: string;
  llm_configured: boolean;
  llm_model: string | null;
}

export const FALLBACK_DISCLAIMER =
  "Prepared for advisor review using synthetic data and deterministic rules only. " +
  "Every finding traces to the uploaded file. This is an advisor-support tool and does " +
  "not provide investment, tax, or legal advice.";

export interface Sample {
  file: string;
  /** Tells an earlier analysis of the sample from an edited copy with its name. */
  sha256: string | undefined;
}

export async function fetchSamples(): Promise<Sample[]> {
  const res = await apiFetch("/samples");
  if (!res.ok) throw new Error(`Failed to load samples (${res.status})`);
  const body: { samples: string[]; sha256?: Record<string, string> } = await res.json();
  return body.samples.map((file) => ({ file, sha256: body.sha256?.[file] }));
}

/** Returns the new analysis ID; the workspace then loads the stored record like any other. */
export async function analyzeSample(name: string): Promise<number> {
  const res = await apiFetch(`/analyze/sample/${encodeURIComponent(name)}`, {
    method: "POST",
  });
  return handleAnalysisResponse(res);
}

export async function analyzeUpload(file: File): Promise<number> {
  const form = new FormData();
  form.append("file", file);
  const res = await apiFetch("/analyze/upload", { method: "POST", body: form });
  return handleAnalysisResponse(res);
}

export async function listAnalyses(): Promise<SavedAnalysis[]> {
  const res = await apiFetch("/analyses?limit=100");
  if (!res.ok) throw new Error(`Failed to load saved analyses (${res.status})`);
  return (await res.json()).analyses;
}

export async function getAnalysis(id: number): Promise<AnalysisResult> {
  const res = await apiFetch(`/analyses/${id}`);
  if (res.status === 404) throw new Error(`Analysis #${id} was not found. It may belong to a different database.`);
  if (!res.ok) throw new Error(`Analysis #${id} could not be loaded (error ${res.status}). Try again.`);
  const stored = await res.json();
  // Adapt the stored record to the analyze-response shape used by the dashboard.
  return {
    analysis_id: stored.id,
    engine_version: stored.engine_version,
    source_name: stored.source_name,
    file_sha256: stored.file_sha256,
    client_profile: {
      risk_tolerance: stored.risk_tolerance,
      client_goal: stored.client_goal,
    },
    // While a new version is deployed, these screens can meet a backend that sends neither yet. It used the same limits.
    risk: stored.risk ?? {
      possible: [stored.risk_tolerance], file: [{ answer: stored.risk_tolerance, rows: null }], file_complete: true, household: null, confirmed_at: null,
    },
    summary: { review_settings: REVIEW_SETTINGS, ...stored.summary },
    flags: stored.flags,
    warnings: stored.warnings,
    disclaimer: FALLBACK_DISCLAIMER,
    created_at: stored.created_at,
    audit_log: stored.audit_log,
  };
}

export async function getBrief(analysisId: number): Promise<Brief> {
  const res = await apiFetch(`/analyses/${analysisId}/brief`);
  if (!res.ok) throw new Error(`Failed to generate brief (${res.status})`);
  return res.json();
}

export async function regenerateBrief(analysisId: number, generator?: string): Promise<Brief> {
  const query = generator ? `?generator=${encodeURIComponent(generator)}` : "";
  const res = await apiFetch(`/analyses/${analysisId}/brief${query}`, { method: "POST" });
  if (!res.ok) throw new Error(`Failed to generate brief (${res.status})`);
  return res.json();
}

export async function fetchGeneratorInfo(): Promise<GeneratorInfo> {
  const res = await apiFetch("/generator");
  if (!res.ok) throw new Error(`Failed to load generator info (${res.status})`);
  const body = await res.json();
  return {
    engine_version: body.engine_version ?? null,
    default_brief_generator: body.default_brief_generator ?? "deterministic-v1",
    llm_configured: Boolean(body.llm_configured),
    llm_model: body.llm_model ?? null,
  };
}

export function briefExportUrl(analysisId: number, format: "markdown" | "html" | "pdf"): string {
  return `${API_BASE}/analyses/${analysisId}/brief/${format}`;
}

/** A rejected file, with one message per problem so each row can be fixed. */
export class ImportError extends Error {
  constructor(public problems: string[]) {
    super(problems.join(" "));
  }
}

async function handleAnalysisResponse(res: Response): Promise<number> {
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    throw new ImportError(
      Array.isArray(detail?.errors)
        ? detail.errors
        : [typeof detail === "string" ? detail : "The portfolio could not be analyzed. Try again."],
    );
  }
  return body.analysis_id;
}

export type ReviewStatus = "open" | "discussed" | "follow_up" | "resolved";
export interface ReviewEvent {
  finding_id: string;
  status: ReviewStatus;
  note: string;
  version: number;
  created_at: string;
  due_date: string | null;
  risk_answer: RiskAnswer | null;
}
export interface FindingReview {
  finding_id: string;
  flag: Flag;
  /** False once it is settled or set aside. It stays listed because work on it was saved. */
  in_force: boolean;
  set_aside: string | null;
  status: ReviewStatus;
  note: string;
  version: number;
  updated_at: string | null;
  due_date: string | null;
  /** The answer that settled a conflict between risk answers. */
  risk_answer: RiskAnswer | null;
  history: ReviewEvent[];
}
export async function getReviews(analysisId: number): Promise<FindingReview[]> {
  const response = await apiFetch(`/analyses/${analysisId}/reviews`);
  if (!response.ok) throw new Error("Unable to load saved review decisions. Try again.");
  return (await response.json()).items;
}
export class ReviewSaveError extends Error {
  constructor(message: string, public statusCode: number) { super(message); }
}
export async function saveReview(analysisId: number, findingId: string, update: {
  status: ReviewStatus; note: string; expected_version: number; due_date: string | null; risk_answer: RiskAnswer | null;
}): Promise<Pick<FindingReview, "status" | "note" | "version" | "updated_at" | "due_date" | "risk_answer">> {
  const response = await apiFetch(`/analyses/${analysisId}/reviews/${findingId}`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(update),
  });
  if (!response.ok) {
    const body = await response.json();
    const detail = typeof body.detail === "string" ? body.detail : "Review could not be saved. Check the status and note (maximum 4,000 characters).";
    throw new ReviewSaveError(detail, response.status);
  }
  return response.json();
}

export interface WorklistItem {
  analysis_id: number;
  finding_id: string;
  title: string;
  severity: Flag["severity"];
  status: "follow_up" | "discussed";
  note: string;
  due_date: string | null;
  updated_at: string;
  source_name: string;
  household_name: string | null;
}
export async function getWorklist(): Promise<WorklistItem[]> {
  const response = await apiFetch("/worklist");
  if (!response.ok) throw new Error("Follow-ups could not be loaded. Try again.");
  return (await response.json()).items;
}
