import type { ReactNode } from "react";

import type { RiskState } from "@/lib/api";
import { formatDay } from "@/lib/format";

/** What each source says about risk, side by side. The app never picks between them. */
export default function RiskAnswers({ risk, analyzedAt }: { risk: RiskState; analyzedAt: string }) {
  const { file, household } = risk;
  return (
    <dl className="mt-3 grid gap-px overflow-hidden rounded-md border border-line bg-line text-sm sm:grid-cols-2">
      <Source name="This file" date={`Analyzed ${formatDay(new Date(analyzedAt).toLocaleDateString("en-CA"))}`}>
        {risk.file_complete ? (
          file.map(({ answer, rows }) => (
            <p key={answer}><span className="font-medium">{answer}</span>{rows !== null && ` in ${rows} row${rows === 1 ? "" : "s"}`}</p>
          ))
        ) : (
          <p><span className="font-medium">{file[0].answer}</span> in the first row, and at least one other answer that was not recorded</p>
        )}
      </Source>
      <Source name="Household profile" date={household ? `${household.name}, version ${household.version}, as of ${formatDay(household.as_of)}` : "None is attached to this analysis"}>
        {household && (
          <>
            <p className="font-medium">{household.answer ?? "Not known"}</p>
            <p className="mt-1 whitespace-pre-wrap break-words">Capacity for loss: {household.capacity_notes || "not recorded"}</p>
          </>
        )}
      </Source>
    </dl>
  );
}

function Source({ name, date, children }: { name: string; date: string; children: ReactNode }) {
  return (
    <div className="min-w-0 bg-surface px-4 py-3">
      <dt className="text-muted">{name}</dt>
      <dd className="mt-1">
        {children}
        <p className="mt-1 break-words text-xs text-muted">{date}</p>
      </dd>
    </div>
  );
}
