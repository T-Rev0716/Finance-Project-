export const TABS = [
  { id: "review", label: "Review" },
  { id: "portfolio", label: "Portfolio" },
  { id: "compare", label: "Compare" },
  { id: "brief", label: "Meeting brief" },
  { id: "report", label: "Client report" },
] as const;
export type Tab = (typeof TABS)[number]["id"];

export interface WorkspaceState {
  analysis: number | null;
  tab: Tab;
  history: boolean;
}

type Params = Record<string, string | string[] | undefined>;

/** Only recognised values are used, so a crafted link cannot carry anything else through sign-in. */
export function readWorkspace(params: Params): WorkspaceState {
  const id = typeof params.analysis === "string" && /^[1-9]\d{0,8}$/.test(params.analysis) ? Number(params.analysis) : null;
  const tab = TABS.find((t) => t.id === params.tab)?.id ?? "review";
  return { analysis: id, tab, history: id === null && params.view === "history" };
}

export function workspaceUrl({ analysis, tab, history }: Partial<WorkspaceState>): string {
  if (analysis) return `/workspace?analysis=${analysis}${tab && tab !== "review" ? `&tab=${tab}` : ""}`;
  return history ? "/workspace?view=history" : "/workspace";
}

export function workspacePath(params: Params): string {
  return workspaceUrl(readWorkspace(params));
}
