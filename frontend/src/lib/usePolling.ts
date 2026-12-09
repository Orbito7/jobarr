// One shared poller for live pages. The page says how often it wants to be refreshed
// (`delayMs`, null = not at all) and what to fetch; the hook does the rest: waits between
// fetches, pauses while the tab is hidden, fetches right away when it comes back, and backs
// off quietly (doubling, up to a minute) while fetches fail. The fetch should throw on
// failure and update page state itself, ideally only when the data changed, so open
// editors and forms are never re-mounted.
import { useEffect, useRef } from "react";

export const POLL_ACTIVE_MS = 3000; // something is in flight
export const POLL_IDLE_MS = 20_000; // nothing running, but autopilot may still act
const BACKOFF_MAX_MS = 60_000;

export function usePolling(
  poll: (signal: AbortSignal) => Promise<void>,
  delayMs: number | null,
  deps: unknown[] = [],
  opts: { immediate?: boolean } = {},
): void {
  const pollRef = useRef(poll);
  pollRef.current = poll;
  const delayRef = useRef(delayMs);
  delayRef.current = delayMs;
  const rescheduleRef = useRef<() => void>(() => {});

  useEffect(() => {
    let live = true;
    let inFlight = false;
    let fails = 0;
    let timer: number | undefined;
    let ctrl = new AbortController();

    const hidden = () => document.visibilityState === "hidden";
    const schedule = () => {
      window.clearTimeout(timer);
      const d = delayRef.current;
      if (!live || inFlight || hidden() || d === null) return;
      timer = window.setTimeout(run, Math.min(d * 2 ** fails, Math.max(d, BACKOFF_MAX_MS)));
    };
    const run = async () => {
      window.clearTimeout(timer);
      if (!live || inFlight) return;
      inFlight = true;
      ctrl = new AbortController();
      try {
        await pollRef.current(ctrl.signal);
        fails = 0;
      } catch {
        if (!ctrl.signal.aborted) fails = Math.min(fails + 1, 6);
      } finally {
        inFlight = false;
      }
      schedule();
    };
    const onVisibility = () => {
      if (hidden()) {
        window.clearTimeout(timer);
        ctrl.abort();
      } else if (delayRef.current !== null) {
        void run();
      }
    };

    rescheduleRef.current = schedule;
    document.addEventListener("visibilitychange", onVisibility);
    if (opts.immediate) void run();
    else schedule();
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearTimeout(timer);
      ctrl.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  // The wanted pace changed (a run went active, or finished): re-plan the next fetch.
  useEffect(() => {
    rescheduleRef.current();
  }, [delayMs]);
}
