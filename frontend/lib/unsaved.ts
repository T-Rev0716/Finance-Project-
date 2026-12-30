import { useEffect } from "react";

// Drafts that would be lost by leaving. One registry lets any navigation control ask
// once, whichever part of the page holds the draft.
const drafts = new Map<string, string>();

export function useUnsaved(key: string, label: string, dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return;
    drafts.set(key, label);
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => {
      drafts.delete(key);
      window.removeEventListener("beforeunload", warn);
    };
  }, [key, label, dirty]);
}

export function isUnsaved(key: string): boolean {
  return drafts.has(key);
}

/** True when nothing is unsaved, or the advisor agrees to discard it. */
export function confirmLeave(): boolean {
  if (drafts.size === 0) return true;
  const labels = [...new Set(drafts.values())].join(", ");
  return window.confirm(`Discard unsaved changes? Not saved: ${labels}.`);
}
