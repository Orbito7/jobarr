import { useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "../lib/api";
import { Notice } from "../components/ui";
import { LogoMark } from "../components/icons";

export function LoginPage({ onDone }: { onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || !password) return;
    setBusy(true);
    setError(null);
    try {
      await api.login(password);
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Login failed.");
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-1 items-center justify-center px-4 py-10">
      <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-3">
        <span className="flex items-center gap-2 text-[15px] font-semibold tracking-tight text-muted">
          <LogoMark width={16} height={21} />
          Jobarr
        </span>
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">Sign in</h1>
        {error && <Notice tone="error">{error}</Notice>}
        <label className="flex flex-col gap-1">
          <span className="text-[12px] font-medium text-muted">Password</span>
          {/* text-base (16px) so iOS Safari does not zoom on focus */}
          <input
            type="password"
            autoComplete="current-password"
            autoFocus
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="h-11 w-full rounded-md border border-line bg-surface px-3 text-base text-ink placeholder:text-faint transition-colors focus:border-accent/60 focus:outline-none"
          />
        </label>
        <button
          type="submit"
          disabled={busy || !password}
          className="h-11 rounded-md bg-accent px-3 text-[14px] font-medium text-app transition-colors hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
        >
          {busy ? "Signing in" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
