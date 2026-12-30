"use client";

import { useEffect, useRef, useState } from "react";

import { ImportError, analyzeSample, analyzeUpload, fetchSamples } from "@/lib/api";
import { TEMPLATE_URL, sampleDetails } from "@/lib/samples";

import { Loading } from "./ui";

const MAX_BYTES = 1_000_000;
const SHOWN_PROBLEMS = 8;

/** Upload or pick a fictional sample. Reports each file problem on its own line. */
export default function StartReview({ onAnalyzed }: { onAnalyzed: (analysisId: number) => void }) {
  const [samples, setSamples] = useState<string[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problems, setProblems] = useState<{ file: string; list: string[] } | null>(null);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    fetchSamples()
      .then((list) => active && setSamples(list))
      .catch(() => active && setSamples([]));
    return () => {
      active = false;
    };
  }, []);

  async function run(label: string, action: () => Promise<number>) {
    setBusy(label);
    setProblems(null);
    try {
      onAnalyzed(await action());
    } catch (e) {
      const list = e instanceof ImportError ? e.problems : [e instanceof Error ? e.message : "The portfolio could not be analyzed."];
      setProblems({ file: label, list });
      setBusy(null);
    }
  }

  function upload(files: FileList | null) {
    const file = files?.[0];
    if (!file || busy) return;
    if (!file.name.toLowerCase().endsWith(".csv")) {
      setProblems({ file: file.name, list: ["Choose a .csv file. Spreadsheets can be exported as CSV first."] });
    } else if (file.size > MAX_BYTES) {
      setProblems({ file: file.name, list: ["The file is larger than the 1 MB limit."] });
    } else {
      run(file.name, () => analyzeUpload(file));
    }
  }

  return (
    <section className="panel" aria-label="Start a review">
      <h2 className="panel-title">Start a review</h2>
      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            upload(e.dataTransfer.files);
          }}
          className={`flex flex-col items-start justify-center rounded-md border-2 border-dashed p-5 transition-colors ${
            dragging ? "border-accent bg-accent-soft" : "border-line-strong"
          }`}
        >
          <p className="font-medium">Drop a holdings CSV here</p>
          <p className="mt-1 text-sm text-muted">One row per holding, up to 1 MB. Use fictional data only.</p>
          <p className="mt-1 text-sm text-muted">
            Optional columns: security_type (Company or Fund, otherwise read from the name) and issuer, which adds share classes of one
            company together.
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <button type="button" className="btn-primary" disabled={busy !== null} onClick={() => input.current?.click()}>
              Choose a file
            </button>
            <a href={TEMPLATE_URL} download="advisorlens-template.csv" className="btn-quiet">
              Download template
            </a>
          </div>
          <input
            ref={input}
            type="file"
            accept=".csv,text/csv"
            aria-label="Portfolio CSV file"
            className="sr-only"
            tabIndex={-1}
            onChange={(e) => {
              upload(e.target.files);
              e.target.value = "";
            }}
          />
        </div>
        <div>
          <p className="text-sm font-medium">Or open a fictional portfolio</p>
          {samples === null && <Loading>Loading samples…</Loading>}
          {samples?.length === 0 && <p className="mt-2 text-sm text-muted">Samples are unavailable right now. Reload the page to try again.</p>}
          <ul className="mt-2 grid gap-2 sm:grid-cols-2">
            {samples?.map((file) => {
              const { title, summary } = sampleDetails(file);
              return (
                <li key={file}>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => run(title, () => analyzeSample(file))}
                    className="flex h-full w-full flex-col justify-start rounded-md border border-line bg-surface px-4 py-3 text-left transition-colors hover:border-accent hover:bg-accent-soft disabled:opacity-50"
                  >
                    <span className="block text-sm font-medium">{title}</span>
                    <span className="mt-0.5 block text-sm text-muted">{summary}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
      {busy && <div className="mt-3"><Loading>Analyzing {busy}…</Loading></div>}
      {problems && (
        <div role="alert" className="mt-4 rounded-md bg-high-soft px-4 py-3 text-sm text-high">
          <p className="font-medium">{problems.file} was not analyzed.</p>
          <ul className="mt-1 list-inside list-disc space-y-0.5">
            {problems.list.slice(0, SHOWN_PROBLEMS).map((p, i) => (
              <li key={i} className="break-words">{p}</li>
            ))}
          </ul>
          {problems.list.length > SHOWN_PROBLEMS && <p className="mt-1">And {problems.list.length - SHOWN_PROBLEMS} more. Fix these first, then upload again.</p>}
        </div>
      )}
    </section>
  );
}
