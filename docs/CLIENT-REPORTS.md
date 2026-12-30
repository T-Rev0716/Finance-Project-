# Approved client reports

Open an analysis in the workspace, generate its review brief, then use **Client report**.

## Workflow

1. **Draft.** Edit a client-facing summary (prefilled from the analysis, separate from
   internal notes) and choose the findings the client sees. Every finding has a tick box and
   shows the sentence the client would read. Resolved findings start unticked, all others
   ticked. Add a follow-up with client-facing text to any finding, ticked or not. Internal
   review notes are shown to the advisor as "not included"; they only reach a report if the
   advisor explicitly copies them into client text. Household context (priorities, goals,
   account inventory) is included only when selected, and only from the snapshot permanently
   attached to the analysis.
2. **Preview.** The server builds the report and returns its HTML plus a SHA-256 digest of
   the content and its source references (analysis, brief ID, review revisions, household
   version). The findings come right after the summary, and the box with the approve button
   lists every finding that is left out. Any draft edit clears the preview, and a preview
   response that arrives after the draft changed is discarded (the form tracks a draft
   revision per request). The form is locked while an approval is in flight.
3. **Approve.** The server rebuilds the report from current records. If the digest differs
   (draft edited, newer brief, review revision changed, household snapshot mismatch), it
   returns 409 and nothing is saved; the advisor reloads sources and previews again.
   Otherwise it stores the content, sources, and rendered Markdown/HTML/PDF bytes.
4. **Refresh.** *Refresh sources* reloads review revisions and household availability
   without discarding the advisor's summary, follow-up text or tick boxes; saving a review
   or attaching a household in the workspace triggers the same refresh. A tick box the
   advisor has not touched follows the review, so a finding resolved meanwhile turns off.
   Newly available household context stays unselected until the advisor chooses it.
5. **Download.** `/reports/{id}/{format}` returns the stored bytes, so downloads are
   byte-for-byte identical however sources change later.

## What the client reads

Each finding stores two sentences. The advisor's names the review threshold and what to
confirm. The client's says the same in plain words, without the threshold:

| Check | Advisor reads | Client reads |
|---|---|---|
| Cash | Cash is 18.0% of the portfolio, above the 10.0% review threshold. Confirm what it is for, when it will be needed and how easily it can be reached. | Cash is 18.0% of the portfolio. We would like to confirm what it is set aside for and when you expect to need it. |
| One company | NVIDIA Corp (NVDA) is 24.0% of the portfolio in directly held shares, above the 20.0% review threshold for one company. | One company, NVIDIA Corp, makes up 24.0% of the portfolio. We would like to talk through how much depends on it. |

All client sentences are in `backend/app/client_wording.py`. They come from the finding's
evidence, never from the brief, so wording drafted by a language model cannot reach a
client. Findings saved before engine 0.3.0 get theirs when a report is prepared.

The data notes name every source: the file for the portfolio figures, the advisor for
household details. How the checks read the file's labels, and the review settings, stay in
the brief, because they would tell the client about findings the advisor left out.

## Guarantees and their enforcement

| Guarantee | Enforcement |
|---|---|
| Approved content and files never change | SQLite triggers abort any UPDATE/DELETE on `approved_reports` and `approved_report_files`; exports are served from stored bytes |
| Approval matches the preview | Digest re-derived at approval and again under the write lock |
| Findings, notes and context that are not selected stay out | Report content is built only from selected IDs and advisor-written text; tests scan Markdown, HTML and extracted PDF text |
| No finding is left out by accident | A draft must say yes or no for every finding (409 otherwise); the approved record lists each one, its status and whether the client sees it |
| Analyzed CSV kept separate from household inventory | Every report states the file it analyzed and that it may not cover every account; inventory is labelled advisor-entered and not reconciled, never added to portfolio totals; unknown balances show "Not established" |
| Brief history preserved | Existing brief endpoints unchanged; regeneration still appends; each report cites the brief ID it used |
| Client-facing wording | Advisor-written summary and follow-up text pass the base banned-phrase check (422 otherwise) |

The approval stamp ("Approved client report #N · time · digest") is the only difference
between the previewed and approved renderings. PDF rendering happens during approval; if it
fails, nothing is approved.

## API

- GET `/analyses/{id}/reports/draft` — latest brief ID, default summary, review items
  (the client's sentence, whether it starts ticked, and internal notes for the advisor's
  screen), attached household summary
- POST `/analyses/{id}/reports/preview` — draft → `{preview_sha256, content, sources, html}`.
  The draft's `findings` list holds `{finding_id, review_version, include}` for every finding.
- POST `/analyses/{id}/reports` — `{draft, preview_sha256}` → approved record (201) or 409
- GET `/analyses/{id}/reports`, GET `/reports/{report_id}`
- GET `/reports/{report_id}/{markdown|html|pdf}` — stored bytes, `X-Content-SHA256` header

## Limitations

- No authentication or authorization; approval records no actor identity. Do not deploy
  this publicly until the protected-demo increment lands.
- The client's sentences are fixed templates. An advisor who wants other words leaves the
  finding out and writes a follow-up or the summary instead.
- Household account inventory is not reconciled with imported holdings; the report says so
  rather than attempting reconciliation.
- Approval holds the SQLite write lock while the PDF renders (about 1–2 s), serializing
  concurrent approvals. Acceptable for the demo; revisit with a production database.
