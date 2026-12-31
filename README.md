# AdvisorLens

AdvisorLens is a **portfolio review workspace for financial advisors**, with optional AI drafting.
Upload (or pick) a **synthetic** portfolio CSV and AdvisorLens runs **deterministic review
rules** against it. The advisor then works the review through: record decisions and follow-up
dates per finding, compare the allocation with advisor-entered targets, attach household
context, and produce a **meeting brief** and an **approved client report** (Markdown, HTML, PDF).
Every analysis is stored with an audit trail.

## The workspace

| Where | What it does |
|---|---|
| **Overview** | Start a review (drag and drop, template, or sample), see follow-ups from every analysis by due date, and reopen recent work |
| **Review** | All five checks with measured value against threshold, including those that passed; findings with evidence, status, note, follow-up date and revision history |
| **Portfolio** | Asset, sector and account-type allocation; every holding, searchable and sortable, combined across accounts or not |
| **Compare** | Current allocation against advisor-entered targets in percentage points and dollars, saved as immutable records ([details](docs/ALLOCATION-COMPARISON.md)) |
| **Meeting brief / Client report** | Internal brief with exports; client report built from explicit selections and frozen on approval |

The address bar records the open analysis and tab, so refresh, Back and shared links work.
Drafts survive moving around the workspace, and leaving one asks first. Light and dark themes.

> **Compliance posture**
> - Synthetic sample data only — no real client data, no brokerage connections, no market data APIs.
> - Advisor-support language only (*review, evaluate, consider, may indicate*). A runtime guard and tests screen a configured banned-phrase list
>   (buy, sell, guaranteed, risk-free, best investment, will outperform).
> - Every finding traces back to the uploaded file (SHA-256 recorded) and a named
>   deterministic rule with its threshold and evidence values.
> - This is an advisor-support tool, **not** a robo-advisor, and does not provide investment,
>   tax, or legal advice.

## Stack

| Layer     | Choice                                   |
|-----------|------------------------------------------|
| Frontend  | Next.js 16 (App Router) + Tailwind CSS 4 |
| Backend   | FastAPI (Python 3.11)                     |
| Analytics | Pandas                                    |
| Storage   | SQLite (analyses, reviews, comparisons, households, briefs, reports, append-only audit log) |
| PDF export| Headless Chromium via Playwright (renders the same HTML template) |
| LLM (optional) | OpenAI-compatible `/chat/completions` provider behind the `GENERATORS` registry |
| Tests     | pytest (864 tests) plus a browser acceptance suite covering every workflow                        |

shadcn/ui and integrations (FMP/Plaid/SnapTrade/Langfuse) are deliberately deferred. The
brief generator is deterministic by default; an optional LLM generator (`llm-v1`) drafts
narrative language only and requires no API keys unless explicitly enabled.

## Project structure

```
backend/
  app/
    ingestion.py    # CSV parsing + validation (schema, numerics, enums)
    account_types.py # one list of account types for files and household profiles
    classification.py  # what an asset class or sector label counts as, and when a label cannot tell
    analytics.py    # total value, asset/sector allocation, top holdings, unrealized G/L
    review_settings.py # the four limits, in one record saved with each analysis
    limits.py       # the only comparison of an amount with a limit, in whole cents
    rules.py        # deterministic review rules -> Flags with evidence, plus every check's outcome
    client_wording.py # the same findings in words for the client
    risk.py         # the client's risk answer when the file and the household disagree
    reviews.py      # decisions, notes, follow-up dates, revision history, worklist
    allocations.py  # current-versus-target comparison (exact Decimal arithmetic)
    households.py   # versioned household profiles and cash flow
    reports.py      # approved client reports with frozen exports
    tieout.py       # report check: totals against the uploaded file, a source for every typed figure
    security.py     # shared-demo access control
    compliance.py   # banned-phrase guard applied to every generated flag and brief
    brief.py        # Client Portfolio Review Brief generators + Markdown/HTML rendering
    llm.py          # optional LLM config (env) + OpenAI-compatible/mock providers
    llm_brief.py    # llm-v1: input packet, prompt, validation + fact-token guard
    pdf_export.py   # renders the brief's HTML export to PDF via headless Chromium
    db.py           # SQLite: analyses + briefs + audit_log
    service.py      # ingest -> summarize -> rules -> persist pipeline
    main.py         # FastAPI endpoints
  tests/            # pytest suite
frontend/           # Next.js: landing page (/) + workspace (/workspace: analyze, history, review brief)
data/samples/       # 4 synthetic portfolio CSVs
```

## Portfolio CSV format

One row per holding:

```
ticker,security_name,asset_class,sector,shares,market_value,cost_basis,account_type,risk_tolerance,client_goal
```

- `asset_class`: Equity, Fixed Income, Cash, …
- `account_type`: Taxable, Individual, Joint or Savings (taxable), or Traditional IRA, Rollover IRA, Roth IRA, 401(k) or 403(b)
  (retirement). `401k` and `roth ira` are read the same way. Household profiles use the same list.
- `risk_tolerance`: Conservative, Moderate, Aggressive. If the rows disagree, the advisor is asked to confirm one.
- Market value is the authoritative amount; percentages are of total portfolio market value.
- Amounts may be written `60000`, `"60,000.00"` or `"$60,000.00"`. A value with a comma in it needs the quotation marks.
- The file is read as UTF-8. Excel's plain "CSV" on Windows is not, so it is read as Windows text, and a note shows the names
  with special characters.

Two columns are optional:

- `security_type`: Company, Fund or US Treasury. Without it, the type is read from the name, and the holdings list says so.
- `issuer`: the company behind a security. Securities with the same issuer count as one in the company check, so that 11% in
  GOOG and 11% in GOOGL read as 22% in Alphabet. Without it, every ticker counts on its own.

Any other column is not read, and the analysis names it. A column that appears twice is refused.

## Five advisor review rules plus one compliance guardrail

| rule_id                        | Raised by                                                        | Review setting | Review priority |
|--------------------------------|------------------------------------------------------------------|----------------|-----------------|
| `concentration_single_holding` | One company above its share of the portfolio (funds are left out) | 20%            | high            |
| `concentration_sector`         | One recognized sector above its share of the portfolio           | 35%            | medium          |
| `cash_drag`                    | Cash above its share of the portfolio                            | 10%            | medium          |
| `risk_tolerance_mismatch`      | Stocks above their share, for a Conservative answer              | 60%            | high            |
| `tax_review_taxable_loss`      | Any unrealized loss in a **taxable** account (surfaced as a "tax-related review consideration") | none | for information |

The four numbers are AdvisorLens review settings. They prompt a conversation and are not rules of
finance. They live in one record, `backend/app/review_settings.py`. Each analysis stores the settings
it was made with, and every page, brief and report reads them from there, so changing the record
never changes an earlier analysis. A test keeps this table and the landing page in step with it.

Two more findings ask for a decision instead of a discussion, because the app does not guess:
`classification_needed` when a label in the file leaves a check undecided, and `risk_answer_conflict`
when the file and the attached household, or two rows of the file, give different risk answers.

**Compliance guardrail (not a user-facing review flag):** retirement accounts never
receive tax review language — enforced inside the rule, re-checked by the runtime
compliance guard, and covered by tests.

## Sample portfolios

| File                        | Demonstrates                                                        |
|-----------------------------|---------------------------------------------------------------------|
| `growth_concentrated.csv`   | Single-company concentration (NVDA 24%), Technology sector 56%, tax-related review consideration |
| `conservative_mismatch.csv` | Conservative profile with 70% equity, tax-related review consideration (IRA losses correctly ignored) |
| `retiree_cash_drag.csv`     | 18% cash and a retirement-account loss that produces no tax language |
| `margaret_retiree_tech_heavy.csv` | "Margaret, 62", the landing page's fictional sample client: AAPL 22%, Technology 40%, Conservative profile with 62% equity, taxable BND loss (IRA loss on JNJ correctly ignored) |

The landing page's sample brief (`frontend/public/samples/margaret-review-brief.pdf`, plus a
first-page preview image) is generated from `margaret_retiree_tech_heavy.csv` by the real
engine. Regenerate it after changing rules or brief templates so the published sample stays in
sync (the preview image needs `pdftoppm` from poppler-utils):

```bash
cd backend && .venv/bin/python scripts/build_sample_brief.py
```

## Running it

The workspace is a password-protected, shared demo with fictional data (see
[DEPLOY.md](DEPLOY.md) for the security model). Both services need explicit configuration;
neither runs unprotected.

1. Copy `backend/.env.example` → `backend/.env` and `frontend/.env.example` →
   `frontend/.env.local`. Generate the backend and session secrets with
   `python3 -c "import secrets; print(secrets.token_urlsafe(48))"` (two different values;
   the backend secret goes in both files) and the password hash with
   `cd backend && .venv/bin/python -m app.security hash-password`.

2. Backend (port 8000):

   ```bash
   cd backend
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   set -a && . ./.env && set +a
   .venv/bin/uvicorn app.main:app --reload --port 8000
   ```

3. Frontend (port 3000):

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

Open http://localhost:3000 for the landing page, or http://localhost:3000/workspace, which
asks for the demo password first.

The browser only calls the Next.js server; its authenticated `/api/*` routes forward an
allowlisted set of routes to the API with a server-only secret. Calling the API directly
needs that secret plus a session ID (any well-formed ID that has not been signed out):

```bash
H=(-H "x-advisorlens-backend-secret: $ADVISORLENS_BACKEND_SECRET" -H "x-advisorlens-session: local-cli-session-01")
curl localhost:8000/health                                   # public: {"status":"ok"}
curl "${H[@]}" -X POST localhost:8000/analyze/sample/growth_concentrated.csv
curl "${H[@]}" localhost:8000/analyses                       # saved analyses
curl "${H[@]}" localhost:8000/analyses/1/brief               # generate/view review brief (cached)
curl "${H[@]}" localhost:8000/analyses/1/brief/pdf -o brief.pdf
```

PDF export renders the same HTML template through headless Chromium (via Playwright),
so the two stay visually consistent by construction. It needs a Chromium binary — run
`playwright install chromium` after installing requirements, or set
`ADVISORLENS_CHROMIUM_PATH` to point at one already installed elsewhere.

Tests:

```bash
cd backend && .venv/bin/python -m pytest
```

Deploying to a real URL (Vercel + Railway, with git-based continuous
deployment): see [DEPLOY.md](DEPLOY.md).

## Client Portfolio Review Brief

Generated per analysis (`GET /analyses/{id}/brief`, cached in SQLite; `POST` regenerates)
with nine sections: Executive Summary, Portfolio Snapshot, Key Review Items, Advisor
Talking Points, Client Discussion Questions, Follow-Up Items, Evidence Table, Data
Assumptions, and Compliance Disclaimer.

Grounding guarantees (tested):
- Built **only** from the stored analysis record — summary, flags, evidence, and audit
  metadata. Review items in the brief are exactly the stored flags, in order.
- Every review item and evidence row carries its rule ID and threshold.
- All brief text passes the banned-phrase compliance guard at generation time.
- Tax items use "tax-related review consideration" wording, and the brief states it is
  not tax, legal, or investment advice.

The History tab lists every saved analysis with a Generated / Not generated brief status
badge, plus Open, a Generate Brief / View Brief action (label reflects that status), and
Export Markdown / Export HTML / Export PDF actions per row — every export generates the
brief on first request if one doesn't exist yet.

## Optional LLM-backed briefs (llm-v1)

The `GENERATORS` registry has a second entry, `llm-v1`, which asks an LLM to **rewrite the
narrative language only** — deterministic rules remain the source of truth, and this does not
turn AdvisorLens into a robo-advisor. It is a compliance-conscious MVP feature, not a
production compliance system.

**Deterministic stays the default.** `llm-v1` runs only when explicitly requested via
`POST /analyses/{id}/brief?generator=llm-v1` or `ADVISORLENS_BRIEF_GENERATOR=llm-v1` —
never merely because credentials are configured. With no environment variables set, the
app is fully deterministic and needs no API keys.

Configuration (environment variables only; no secrets are ever stored or logged):

| Variable | Meaning |
|---|---|
| `ADVISORLENS_LLM_PROVIDER` | `openai-compatible` (any `/chat/completions` endpoint: OpenAI, Hermes, gateways) or `mock` (keyless test/demo provider) |
| `ADVISORLENS_LLM_MODEL` | model name passed to the endpoint |
| `ADVISORLENS_LLM_API_KEY` | bearer token (required for `openai-compatible`) |
| `ADVISORLENS_LLM_BASE_URL` | endpoint base, default `https://api.openai.com/v1` |
| `ADVISORLENS_LLM_TIMEOUT_SECONDS` | request timeout, default 30 |
| `ADVISORLENS_BRIEF_GENERATOR` | default generator override (`deterministic-v1` or `llm-v1`) |

Grounding and safety (all tested):
- The model receives a **normalized input packet** (analysis metadata, summary, flags with
  rule IDs/thresholds/evidence) and may return only the five narrative sections as strict JSON.
- Portfolio snapshot, evidence table, data assumptions, and the compliance disclaimer are
  copied **verbatim from the deterministic generator** — the model cannot alter them.
- Validation compares the output back against the packet: exact 1:1 rule-ID mapping (no
  invented or dropped review items), a stricter banned-phrase list (adds should invest,
  tax-loss harvesting, harvest losses, execute trades, rebalance now, hold, …), and a
  **fact-token guard**: any dollar amount, percentage, ticker-like symbol, or snake_case
  identifier in the narrative must already appear in the packet.
- Any provider error, invalid JSON, or validation failure falls back safely to the
  deterministic brief, stored as `deterministic-fallback-after-llm-failure` with the reason
  in `generator_metadata` and in the audit log (prompt version only — never prompt text or
  keys). The UI shows a subtle rule-based-fallback note and never surfaces raw provider
  errors, prompts, or validation internals.
- The fact-token guard accepts figures rounded to fewer decimals than the packet value
  (a model writing "57%" for 57.22 is fine); values no packet number rounds to still fail.

### Verifying llm-v1 against a real endpoint

`backend/scripts/verify_llm_live.py` runs one LLM-backed brief generation on synthetic
sample data and checks every guarantee end to end: generator is `llm-v1`, model metadata,
exact rule-ID mapping, evidence table identical to the deterministic generator's,
disclaimer present, no banned phrases, and Markdown/HTML/PDF exports (with PDF text
extraction). It is CI-safe — with no provider configured it prints SKIPPED and exits 0
(`--strict` exits 1) — and it never prints or stores the API key.

```bash
cd backend
export ADVISORLENS_LLM_PROVIDER=openai-compatible
export ADVISORLENS_LLM_MODEL=<model>                # e.g. a Hermes/GPT-class model
export ADVISORLENS_LLM_API_KEY=<key>                # from your shell, never committed
export ADVISORLENS_LLM_BASE_URL=<https://.../v1>    # optional; OpenAI default
.venv/bin/python scripts/verify_llm_live.py         # add --skip-pdf for a faster run
```

Keyless demo of the identical pipeline: `ADVISORLENS_LLM_PROVIDER=mock
.venv/bin/python scripts/verify_llm_live.py`. A fallback brief counts as verification
FAILURE (exit 1) so a misconfigured endpoint can't silently look green.

## Storage & audit

Each analysis is saved to SQLite (`backend/advisorlens.db`, created on first run) with the
source filename, file SHA-256, engine version, client profile, full summary, and all flags.
Generated briefs are stored in a `briefs` table. An append-only `audit_log` records
completion events (including which rules fired), brief generations, and rejected
ingestions with their validation errors.

## Current review and next milestones

See [the November 6 source review](docs/REVIEW-2026-11-06.md) for data-integrity fixes, verification limits, real-client readiness gaps, and the recommended advisor-review workflow.

Security exposure is consolidated by normalized ticker across account rows and display-name variants. Conflicting classifications, missing required text, and nonfinite numeric inputs are rejected. Ticker identity is limited to this single-currency demo; multi-exchange use needs stronger security identifiers.

## Phase 3D+ candidates (not built)

- An actual live run of `scripts/verify_llm_live.py` with real credentials (the tooling
  exists; no keys are present in the development environment)
- An Anthropic-native provider
- LLM observability (Langfuse) and further prompt iteration from live outputs
- shadcn/ui component polish
- Real market data (FMP), account aggregation (Plaid/SnapTrade)
- Authentication and multi-user support


## Advisor review queue

Open an analysis in the workspace to track each finding as **Open**, **Discussed**,
**Follow-up**, or **Resolved**. Add an advisor note and explicitly choose **Save review**.
Resolving a finding requires a decision note. Filters show saved statuses; unsaved
edits are labeled. Notes support up to 4,000 characters.

Each decision is tied to one immutable analysis and one stable finding ID. Changes
are stored in SQLite with revision history and an audit event in the same transaction.
Conflicting updates return HTTP 409 instead of overwriting another tab's work; the UI
keeps the draft and offers an explicit discard-and-reload action. Reopening a resolved
item preserves its earlier decisions. Existing databases gain the new tables without
rewriting stored analyses.

Internal notes are deliberately excluded from AI prompts and brief exports, and reach an
approved client report only if the advisor explicitly copies them into client-facing text.
The original deterministic evidence remains unchanged when an item is resolved.
This remains a local synthetic-data demo without user authentication; analysis separation
is not a substitute for per-user authorization or a household data model.

Endpoints:
- `GET /analyses/{id}/reviews` — findings with saved state and decision history.
- `PUT /analyses/{id}/reviews/{finding_id}` — JSON `status`, `note`, `expected_version`.

Validation:
```bash
cd backend
.venv/bin/python -m pytest tests/test_reviews.py -q
```

After building the frontend, run `python backend/scripts/verify_review_workflow.py`
from the repository root with the backend environment active. This starts isolated
synthetic services on ports 8000 and 3100; those ports must be unused. It needs installed
Playwright Chromium (or `ADVISORLENS_CHROMIUM_PATH`). It verifies saving/reloading,
resolution requirements, history, stale-tab conflicts, mobile overflow, browser errors,
and PDF export, and writes evidence to `/tmp/advisorlens-browser-evidence` by default.
The GitHub verification workflow runs these checks and uploads browser evidence.

### Household planning foundation

Open **Households** from the workspace, then **Use fictional example** to explore
members, goals, ownership, valuation dates, and monthly/annual cash flow. A completed
cash-flow inventory is required before a surplus or shortfall is shown. Save a profile,
then attach its fixed version to a portfolio analysis for internal meeting context
(the workspace asks for confirmation first, because the attachment is permanent).
Household data stays out of AI prompts, and reaches a client report only when the advisor
selects it. Use fictional information only.

Details: [Household workflow](docs/HOUSEHOLDS.md).

### Approved client reports

From an analysis, **Client report** lets the advisor write a client-facing summary, tick the
findings the client sees, add follow-ups (with separate client-facing text) and household
context, preview the exact report, and approve it. Resolved findings start unticked, and the
approval box lists what is left out. The client reads a sentence written for clients, never the
advisor's or a language model's. Before approval, the report check adds the uploaded file up a
second time and stops on any dollar or percent figure it cannot trace, until the advisor corrects,
removes or confirms it. It shows that a figure is on record, not that it stands beside the right
holding. Approval is also refused if any cited source changed after the preview.
Approved reports and their Markdown/HTML/PDF files are stored and cannot be modified, so later
edits never change an earlier report. Each report states that it covers only the analyzed CSV
and labels any household account inventory as advisor-entered and unreconciled.

Details: [Approved client reports](docs/CLIENT-REPORTS.md).
The [revised build roadmap](docs/ROADMAP.md) supersedes the feature order in the original review.
