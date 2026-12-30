import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import LoginForm from "@/components/LoginForm";
import { pageSessionState } from "@/lib/server/page-access";

export const metadata: Metadata = { title: "Sign in" };

const PROTECTED = ["/workspace", "/households"];

// Only return to this site's own protected pages after sign-in (no open redirects).
function safeNext(value: string | string[] | undefined): string {
  const next = typeof value === "string" ? value : "";
  return PROTECTED.some((p) => next === p || next.startsWith(`${p}?`)) ? next : "/workspace";
}

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const next = safeNext(params.next);
  // Skip the form only for a session the API confirms; a signed-out cookie stays here.
  // A confirmed session is never told it has signed out, whatever the URL says.
  const state = await pageSessionState();
  if (state === "granted") redirect(next);
  const configured = state !== "misconfigured";
  const signedOut = params.signedOut !== undefined && state === "signed-out";

  return (
    <main className="flex min-h-screen items-center justify-center bg-shell px-6 font-sans text-ink">
      <div className="w-full max-w-sm rounded-lg bg-surface p-8 shadow-xl">
        <Link href="/" className="text-sm font-semibold tracking-tight text-ink">
          AdvisorLens
        </Link>
        <h1 className="mt-4 text-xl font-semibold">Sign in to the demo workspace</h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          This is a shared demonstration workspace with fictional data. Everyone who signs in with the demo
          password sees and edits the same analyses, households and reports.
        </p>
        {signedOut && (
          <p role="status" className="mt-4 rounded-md bg-good-soft p-3 text-sm text-good">
            You have been signed out.
          </p>
        )}
        {configured ? (
          <LoginForm next={next} />
        ) : (
          <p role="alert" className="mt-6 rounded-md bg-high-soft p-3 text-sm text-high">
            Access protection is not configured on this server, so sign-in is disabled.
          </p>
        )}
      </div>
    </main>
  );
}
