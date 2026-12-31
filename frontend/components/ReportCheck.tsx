import { useId } from "react";

import type { CheckResult } from "@/lib/reports";

const STATES: Record<CheckResult["lines"][number]["state"], { label: string; className: string }> = {
  stop: { label: "Stops approval", className: "text-high" },
  unknown: { label: "Cannot tell", className: "text-medium" },
  note: { label: "Note", className: "text-info" },
  ok: { label: "Checked", className: "text-good" },
};

/** What the check found, above the button that approves the report, and a box for each figure only the advisor knows. */
export default function ReportCheck({
  check,
  confirmed,
  disabled,
  onConfirm,
}: {
  check: CheckResult;
  /** The ticked figures. Ahead of the check while its new result is loading. */
  confirmed: string[];
  disabled: boolean;
  onConfirm: (figure: string, vouched: boolean) => void;
}) {
  const id = useId();
  return (
    <div role="group" aria-label="Report check" className="mt-3 rounded border border-line-strong bg-surface p-3 text-sm">
      <h3 className="font-semibold">Report check</h3>
      <ul aria-live="polite" className="mt-2 space-y-2">
        {check.lines.map(({ state, text }) => (
          <li key={text} className="sm:grid sm:grid-cols-[7.5rem_1fr] sm:gap-x-3">
            <span className={`block font-medium ${STATES[state].className}`}>{STATES[state].label}</span>
            <span className="block min-w-0 max-w-prose break-words">{text}</span>
          </li>
        ))}
      </ul>
      {check.typed.length > 0 && (
        <fieldset disabled={disabled} className="mt-4 min-w-0">
          <legend className="font-medium">Typed figures without a source</legend>
          <p className="mt-1 max-w-prose text-muted">
            Tick a figure that only you can vouch for. The client then reads that you added it.
          </p>
          <ul className="mt-2 space-y-2">
            {check.typed.map(({ figure, found_in }, index) => (
              <li key={figure}>
                <label className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    className="mt-1"
                    aria-describedby={`${id}-${index}`}
                    checked={confirmed.includes(figure)}
                    onChange={(e) => onConfirm(figure, e.target.checked)}
                  />
                  <span className="min-w-0 break-words">I typed {figure} and can vouch for it.</span>
                </label>
                <div id={`${id}-${index}`} className="max-w-prose break-words pl-[21px] text-muted">
                  {found_in.map((sentence) => <p key={sentence}>{sentence}</p>)}
                </div>
              </li>
            ))}
          </ul>
        </fieldset>
      )}
      <p className="mt-3 max-w-prose text-muted">
        A source shows that a figure is on record. This check cannot tell whether it stands beside the right holding, or
        what the file leaves out.
      </p>
    </div>
  );
}
