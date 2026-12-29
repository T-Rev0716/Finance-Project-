# Advisor review queue — implementation notes

This increment builds on the data-integrity branch, without merging it or deploying.

## Shipped behavior

- One saved status and note per analysis/finding; stable identities include the immutable analysis ID and original finding.
- Four statuses with a required note for resolution; reopening is allowed and recorded.
- Atomic state, revision snapshot, and audit-log persistence. No update/delete endpoint for decision history.
- Optimistic concurrency inside a serialized SQLite write transaction. Stale requests cannot overwrite notes.
- Accessible labels, saved-status filters/counts, explicit save, unsaved/error/conflict states, and expandable evidence/history.
- Existing analyses gain the workflow without migration of their financial data.
- Top-holdings table scrolls locally on narrow screens.

## Follow-up dates and worklist (December 2026)

- A finding with the Follow-up status can carry a date. Other statuses reject one (422).
- Dates live in `review_due_dates`, keyed by review revision, so history shows the date each
  revision had. The separate table leaves existing databases and backups valid.
- `GET /worklist` lists Discussed and Follow-up findings across analyses, soonest date first.
  Untouched findings are counted in the analysis list instead. "Overdue" is decided in the
  browser against the advisor's local date.

## Two risk answers (December 2026)

The rows of a file can give different risk answers, and so can the file and the household attached
to it. The app never picks one. `app/risk.py` works out the state each time an analysis is read:

- **Open.** The analysis gets the finding `risk_answer_conflict`. Every page says the risk tolerance
  is to be confirmed, and the equity check, which is only for a Conservative client, says it cannot
  tell. Stocks within the limit are within it whichever answer applies.
- **Confirmed.** Resolving that finding means choosing the answer that applies, with a note
  (`risk_answer` in the PUT request; 422 without one). Every page then uses that answer.
- **Reopened.** Any other status opens the question again. So does attaching a household that says
  something else than the confirmed answer.

The finding shows the file's answers with their number of rows, and the household's answer with its
date and the notes on capacity for loss. Findings that apply only to a Conservative client are left
out while the question is open or another answer is confirmed. If work on one was saved, it stays
listed as set aside, with its notes and history.

Stored findings are never rewritten. Confirmed answers live in `review_risk_answers`, one per review
revision, and cannot be changed. A stored brief is replaced by a new one when the risk answer it
states has changed, and a client report drafted from the old one is refused (409).

Analyses saved before this change kept only the first row's answer, with a warning. They count as
open until an answer is confirmed.

## Scope boundaries

Update: household profiles and valuation dates are now implemented in the subsequent
household increment; see [HOUSEHOLDS.md](HOUSEHOLDS.md) and [ROADMAP.md](ROADMAP.md).
The original scope notes below describe the review-queue increment in isolation.

Notes remain internal, separate from client reports and LLM input. Resolving a finding also
unticks it in the client report, where the advisor can tick it again. Household entities,
review ownership/authentication, valuation dates, follow-up due dates, and explicit
selection of notes for a meeting report are later increments. Existing generated briefs
remain cached financial snapshots; review edits do not imply their text changed.

## Verification

19 workflow tests cover persistence, isolation between analyses/findings, validation,
unknown records, no-op saves, concurrent writers, transactional rollback, legacy tables,
and exclusion of internal notes from briefs. Frontend lint and production build pass.
The full local run has 147 passing tests and five pre-existing PDF failures caused by
blocked Chromium execution. No tests were disabled to conceal this limitation.

The browser acceptance script and GitHub workflow provision a browser and exercise the
working UI plus PDF export. Their execution status is reported in the PR; adding the
script alone does not prove browser verification passed.
