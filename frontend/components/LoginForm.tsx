"use client";

import { useState } from "react";

export default function LoginForm({ next }: { next: string }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
        cache: "no-store",
      });
      if (response.ok) {
        window.location.assign(next);
        return;
      }
      const body = await response.json().catch(() => ({}));
      setError(typeof body.detail === "string" ? body.detail : "Sign-in failed. Try again.");
      setPassword("");
    } catch {
      setError("Sign-in is unavailable right now. Try again shortly.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="mt-6 space-y-4">
      <div>
        <label htmlFor="demo-password" className="text-sm font-medium">
          Demo password
        </label>
        <input
          id="demo-password"
          type="password"
          autoComplete="current-password"
          required
          maxLength={256}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="field mt-1"
        />
      </div>
      {error && (
        <p role="alert" className="rounded-md bg-high-soft p-3 text-sm text-high">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={busy || !password}
        className="btn-primary w-full"
      >
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
