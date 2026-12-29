# Current versus target allocation

Open an analysis and choose **Compare**. The advisor enters target percentages; AdvisorLens
calculates the difference and records it. It never proposes a target or names a security.

## Calculation

- Input is the holdings stored with the analysis, grouped by asset class, for the whole file
  or one account type.
- Arithmetic uses exact decimals. Results are rounded half up to two places for display only,
  so a displayed 0.00 pp difference can still carry a small dollar difference.
- Targets take at most two decimals and must total exactly 100. Every asset class held in the
  scope needs a target; enter 0 to mean none. Classes not held today can be added.
- *Reallocated value* is half the sum of absolute dollar changes, because each dollar leaving
  one class arrives in another.
- For the whole file, the result says whether cash (and equity, for a Conservative profile) is
  above its review setting today and at the target. It uses the settings saved with the analysis
  (`review_settings.py`). They are defined for a whole portfolio, so an account-type comparison
  omits them.

It excludes taxes, transaction costs, account limits and market movement since the file was
prepared, and says so next to every result.

## Records

Saving writes the input, the calculated result and an audit event in one transaction. Database
triggers reject updates and deletes: a revision is a new record. Comparisons are internal. They
are not sent to an LLM and do not appear in briefs or client reports.

## API

- POST `/analyses/{id}/comparisons/preview`: `{scope, targets: [{asset_class, target_pct}]}`, not saved
- POST `/analyses/{id}/comparisons`: adds `name`, `rationale`, `constraints` (201)
- GET `/analyses/{id}/comparisons`: newest first

Unknown analyses return 404 and invalid targets 422. The browser never repeats the arithmetic:
the live preview uses the same code path as a saved comparison.

## Not covered yet

Household or rollover scope, security-level proposals, tax estimates, and including a saved
comparison in a client report.
