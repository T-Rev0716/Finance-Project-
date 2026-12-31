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
3. **Check.** Above the approve button, the [report check](#the-report-check) says whether the
   report matches the uploaded file and whether every figure has a source. A line marked
   “Stops approval” turns the button off. The advisor corrects the figure, removes it, or ticks
   “I typed $885,000 and can vouch for it”. A tick loads a new preview and belongs to that
   preview only, so after any edit the figure has to be confirmed again.
4. **Approve.** The server rebuilds the report from current records. If the digest differs
   (draft edited, newer brief, review revision changed, household snapshot mismatch), it
   returns 409 and nothing is saved; the advisor reloads sources and previews again. If the
   report check finds something against the report, it returns 422 and nothing is saved.
   Otherwise it stores the content, sources, and rendered Markdown/HTML/PDF bytes.
5. **Refresh.** *Refresh sources* reloads review revisions and household availability
   without discarding the advisor's summary, follow-up text or tick boxes; saving a review
   or attaching a household in the workspace triggers the same refresh. A tick box the
   advisor has not touched follows the review, so a finding resolved meanwhile turns off.
   Newly available household context stays unselected until the advisor chooses it.
6. **Download.** `/reports/{id}/{format}` returns the stored bytes, so downloads are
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
household details and for each figure the advisor confirmed. How the checks read the file's
labels, and the review settings, stay in the brief, because they would tell the client about
findings the advisor left out.

## The report check

An approved report can never be edited, so `backend/app/tieout.py` checks it in the preview and
again at approval.

1. **Totals.** The app does not keep the uploaded file. At upload, a second reader (Python's own
   CSV reader and exact decimals, no pandas) adds the file up again, and the analysis stores the
   result. The total value, the gain or loss, every asset class and the number of holdings in the
   report have to equal it. Each holding is rounded to whole cents before anything is added:
   rounding only the sum would refuse correct reports on files with fractions of a cent. The
   asset classes also have to add up to the total, and each weight has to follow from its dollars.
   An analysis saved before these totals were stored says that it cannot be compared, never that
   it matches.
2. **Findings.** Each finding in the report has to be above the limit its analysis used, going by
   the finding's own amounts and the total the report prints. Every figure in the client's
   sentence has to be in the finding's evidence.
3. **Typed figures.** Every dollar and percent figure in the summary and the follow-ups needs a
   source: the analysis, the sums the Portfolio tab shows, or the household details that the
   report includes. Rounding is fine, so “22%” stands for 21.5 to 22.5. A holding's gain in
   percent counts only where the text names the holding, by its ticker or the first word of its
   name, because in a large file some gain lies near almost any whole percentage.

An amount is read with or without a dollar sign: `$885,000`, `885,000 dollars`, `885000`, `$885k`,
`0.885 million dollars`. A figure in words (“fifty percent”) has to be written in digits or
confirmed.

Each of these seven reports is a test, including the two that the check misses:

| Report | Result |
|---|---|
| The advisor types a total of $885,000 for an $850,000 file | Stopped |
| Apple typed as 25%, the file says 22% | Stopped |
| A finding says “above 10%” when cash is exactly 10% | Stopped |
| The asset classes add up to $30,000.00 and the total prints $30,000.01 | Stopped |
| “22% of the $850,000 portfolio”, which is right | Approved |
| Apple typed as 29%, which is the share of the bonds | Missed |
| A $132,000 bond fund that is not in the file | Missed |

What the check cannot tell:

- It shows that a figure is on record. It does not see whether the figure stands beside the right
  holding, or whether a gain is called a loss.
- A wrong whole percentage can match another figure by chance, such as one of the review limits.
  In random files of 9 to 320 holdings, about 80 of the 100 whole percentages from 1 to 100 had
  no source, so about one in five wrong ones passes. A wrong dollar amount almost never does.
- It does not read shares without a percentage (“a quarter”, “60/40”), basis points, or short
  numbers without a unit (“9500”).
- A right figure that the advisor works out, or takes from a saved comparison, has no source
  either and has to be confirmed.
- It does not know what the file leaves out, and it compares household details with nothing.
- An advisor can confirm a wrong figure. The confirmation stays on record, and the client reads
  “Your advisor added the figure $885,000. It was not found in that file.”

## Guarantees and their enforcement

| Guarantee | Enforcement |
|---|---|
| Approved content and files never change | SQLite triggers abort any UPDATE/DELETE on `approved_reports` and `approved_report_files`; exports are served from stored bytes |
| Approval matches the preview | Digest re-derived at approval and again under the write lock |
| The totals match the uploaded file | Compared with a second reading of the file, in the preview and at approval (422 if anything differs); an older analysis says that it cannot be compared |
| No typed dollar or percent figure goes out without a source or a confirmation | Checked on the server at approval (422 otherwise); confirmations are part of the digest, the stored sources, the audit log and the client's data notes |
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
  `sources.check` holds the report check: `lines` (`stop`, `unknown`, `note` or `ok`, with the
  text) and `typed`, every typed figure without a source. The draft's optional
  `confirmed_figures` repeats the figures from `typed` that the advisor vouches for.
- POST `/analyses/{id}/reports` — `{draft, preview_sha256}` → approved record (201), 409 or 422
- GET `/analyses/{id}/reports`, GET `/reports/{report_id}`
- GET `/reports/{report_id}/{markdown|html|pdf}` — stored bytes, `X-Content-SHA256` header

## Limitations

- The demo has one shared password and no accounts, so an approval records no actor identity.
- The client's sentences are fixed templates. An advisor who wants other words leaves the
  finding out and writes a follow-up or the summary instead.
- Household account inventory is not reconciled with imported holdings; the report says so
  rather than attempting reconciliation.
- Approval holds the SQLite write lock while the PDF renders (about 1–2 s), serializing
  concurrent approvals. Acceptable for the demo; revisit with a production database.
