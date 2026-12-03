import { useCallback, useEffect, useState } from "react";
import type { AppConfig } from "./types";
import { api } from "./api";

const EVENT = "jobhub:config";

/** Ask the app to refetch /api/config (after a Profile save, a footer change or a setting). */
export function bumpConfig(): void {
  window.dispatchEvent(new Event(EVENT));
}

/** The app config. A refetch keeps the old value on screen until the new one arrives. */
export function useConfig(): { data: AppConfig | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<AppConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const reload = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    const ctrl = new AbortController();
    api.config(ctrl.signal).then(
      (c) => {
        setData(c);
        setError(null);
      },
      (e) => {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e.message : "Something went wrong.");
      },
    );
    return () => ctrl.abort();
  }, [nonce]);

  useEffect(() => {
    window.addEventListener(EVENT, reload);
    return () => window.removeEventListener(EVENT, reload);
  }, [reload]);

  return { data, error, reload };
}
