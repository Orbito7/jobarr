import { useCallback, useEffect, useState } from "react";
import type { Counts } from "./types";
import { api } from "./api";

const EVENT = "jobhub:counts";
const POLL_MS = 15_000;

/** Ask the nav to refetch its counts (after Prepare, starring, etc.). */
export function bumpCounts(): void {
  window.dispatchEvent(new Event(EVENT));
}

/** Saved / active-run counts for the nav: polled while the tab is visible
 *  and refreshed on bumpCounts(). Counts are best-effort; errors keep the
 *  last value. */
export function useCounts(): { counts: Counts | null; refresh: () => void } {
  const [counts, setCounts] = useState<Counts | null>(null);

  const refresh = useCallback(() => {
    api.counts().then(setCounts, () => {});
  }, []);

  useEffect(() => {
    refresh();
    const tick = () => document.visibilityState === "visible" && refresh();
    const t = window.setInterval(tick, POLL_MS);
    window.addEventListener(EVENT, refresh);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(t);
      window.removeEventListener(EVENT, refresh);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [refresh]);

  return { counts, refresh };
}
