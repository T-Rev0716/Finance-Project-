import type { ReviewSettings } from "./api";

/**
 * The limits used for new analyses, for pages that show no analysis. An analysis carries its own
 * (summary.review_settings). The record itself is backend/app/review_settings.py, and a backend
 * test fails when these numbers differ from it.
 */
export const REVIEW_SETTINGS: ReviewSettings = {
  single_company_max_pct: 20,
  sector_max_pct: 35,
  cash_max_pct: 10,
  conservative_equity_max_pct: 60,
};
