import type { Metadata } from "next";
import { Suspense } from "react";

import AccessUnavailable from "@/components/AccessUnavailable";
import Workspace from "@/components/Workspace";
import { requirePageSession } from "@/lib/server/page-access";
import { workspacePath } from "@/lib/workspace-url";

export const metadata: Metadata = {
  title: "Workspace",
};

export default async function WorkspacePage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  // The gate lives on the page rather than a layout because only pages receive the query,
  // which has to survive sign-in for a shared link to open the right analysis.
  const access = await requirePageSession(workspacePath(await searchParams));
  if (access !== "granted") return <AccessUnavailable reason={access} />;
  return (
    <Suspense>
      <Workspace />
    </Suspense>
  );
}
