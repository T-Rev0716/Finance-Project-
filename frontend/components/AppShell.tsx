"use client";

import Link from "next/link";
import { useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import SignOutButton from "@/components/SignOutButton";
import { currentTheme, setTheme, subscribeToTheme } from "@/lib/theme";
import { confirmLeave } from "@/lib/unsaved";

export type Section = "overview" | "history" | "households";

const NAV: { id: Section; label: string; href: string }[] = [
  { id: "overview", label: "Overview", href: "/workspace" },
  { id: "history", label: "History", href: "/workspace?view=history" },
  { id: "households", label: "Households", href: "/households" },
];

/** Header, navigation and page frame shared by every signed-in page. */
export default function AppShell({
  active,
  keepsDrafts = false,
  children,
}: {
  active: Section | null;
  /** The workspace keeps an open analysis mounted while browsing, so its links lose nothing. */
  keepsDrafts?: boolean;
  children: ReactNode;
}) {
  function guard(event: React.MouseEvent, section: Section | "home") {
    const staysInWorkspace = keepsDrafts && (section === "overview" || section === "history");
    if (!staysInWorkspace && !confirmLeave()) event.preventDefault();
  }
  return (
    <div className="flex min-h-screen flex-col bg-canvas text-ink">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-surface px-4 py-2 text-sm font-medium focus:not-sr-only focus:fixed focus:left-4 focus:top-3"
      >
        Skip to content
      </a>
      <header className="bg-shell text-white print:hidden">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-8 gap-y-1 px-4 py-2.5 sm:px-6">
          <Link href="/" onClick={(e) => guard(e, "home")} className="flex items-center gap-2 text-[17px] font-semibold tracking-tight focus-visible:outline-white">
            <LensMark />
            AdvisorLens
          </Link>
          <nav aria-label="Main" className="order-last -mx-2 flex w-full gap-1 sm:order-none sm:mx-0 sm:w-auto">
            {NAV.map((item) => (
              <Link
                key={item.id}
                href={item.href}
                aria-current={active === item.id ? "page" : undefined}
                onClick={(e) => guard(e, item.id)}
                className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-white ${
                  active === item.id ? "bg-white/15 text-white" : "text-teal-100/80 hover:bg-white/10 hover:text-white"
                }`}
              >
                {item.label}
              </Link>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <SignOutButton />
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 sm:py-8">
        {children}
      </main>
      <footer className="mx-auto w-full max-w-7xl px-4 pb-8 text-xs leading-relaxed text-faint sm:px-6 print:hidden">
        Fictional data only. AdvisorLens supports an advisor&apos;s review and does not provide investment, tax, or
        legal advice.
      </footer>
    </div>
  );
}

function ThemeToggle() {
  const theme = useSyncExternalStore(subscribeToTheme, currentTheme, () => "light" as const);
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme`}
      className="inline-flex h-9 w-9 items-center justify-center rounded-md text-teal-100/80 hover:bg-white/10 hover:text-white focus-visible:outline-white"
    >
      <svg viewBox="0 0 20 20" className="h-[18px] w-[18px]" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
        {theme === "dark" ? (
          <>
            <circle cx="10" cy="10" r="3.4" />
            <path d="M10 2.2v1.6M10 16.2v1.6M2.2 10h1.6M16.2 10h1.6M4.5 4.5l1.1 1.1M14.4 14.4l1.1 1.1M15.5 4.5l-1.1 1.1M5.6 14.4l-1.1 1.1" />
          </>
        ) : (
          <path d="M16.6 11.8A7 7 0 0 1 8.2 3.4a7 7 0 1 0 8.4 8.4Z" strokeLinejoin="round" />
        )}
      </svg>
    </button>
  );
}

function LensMark() {
  return (
    <svg viewBox="4 4 24 24" className="h-7 w-7" fill="none" aria-hidden="true">
      <circle cx="14.5" cy="14.5" r="6.75" stroke="white" strokeWidth="2.5" />
      <circle cx="14.5" cy="14.5" r="2.25" fill="#34d399" />
      <path d="M19.6 19.6L24 24" stroke="white" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}
