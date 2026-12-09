// Autopilot's live progress while the browser extension applies (POST .../queue/<id>/progress).
import type { AutoapplyProgress, Run, RunsResponse } from "./types";
import { POLL_ACTIVE_MS, POLL_IDLE_MS } from "./usePolling";

export const STUCK_AFTER_S = 90;
export const PROGRESS_POLL_MS = POLL_ACTIVE_MS;

export const PROGRESS_STEPS = ["Open", "Answers", "Fill", "Check", "Submit"] as const;

/** Index of the step the extension named, or -1 when it isn't one of the five. */
export function stepIndex(step: string): number {
  const s = step.trim().toLowerCase();
  return PROGRESS_STEPS.findIndex((x) => s.startsWith(x.toLowerCase()));
}

export function secondsSince(at: string | null | undefined, now = Date.now()): number | null {
  const t = at ? Date.parse(at) : NaN;
  return Number.isNaN(t) ? null : Math.max(0, Math.round((now - t) / 1000));
}

export function agoText(s: number): string {
  if (s < 60) return `${s} s ago`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} min ago` : `${Math.floor(m / 60)} h ago`;
}

export function isStuck(p: AutoapplyProgress | null | undefined, now = Date.now()): boolean {
  const s = secondsSince(p?.at, now);
  return s !== null && s > STUCK_AFTER_S;
}

/** "Filled 14 of 19 fields · 20 s ago" (detail falls back to the step). */
export function progressText(p: AutoapplyProgress, now = Date.now()): string {
  const s = secondsSince(p.at, now);
  const base = p.detail || p.step;
  return s === null ? base : `${base} · ${agoText(s)}`;
}

// How often a page should refresh, from what it last saw (null: nothing can change by itself).

const SUBMIT_LOCK_STEP = "submit-unconfirmed";
// Autopilot states that move within seconds: Claude writing answers, tailoring, the extension about to claim or applying.
const AUTOPILOT_FAST_STATES = ["answering", "tailoring", "queued", "applying"];

/** The run's own work: queued or running (a cancel in flight is still running). */
export const runInFlight = (r: { status: string }) => r.status === "queued" || r.status === "running";

/** Refresh pace for one run's page: 3 s while the run or autopilot's apply is moving, slow while
 * autopilot waits on something else (a retry, answers), none once the run is terminal and
 * autopilot is applied, held, failed, cancelled or was never on. */
export function runPollMs(run: Run | null | undefined): number | null {
  if (!run) return null;
  if (runInFlight(run)) return POLL_ACTIVE_MS;
  if (run.user_status === "applied" || run.user_status === "ignored") return null;
  // the extension claimed the submit (held on its lock) and waits for the confirmation
  if (run.autoapply_step === SUBMIT_LOCK_STEP && run.autoapply !== "applied") return POLL_ACTIVE_MS;
  if (run.autoapply !== "pending") return null;
  if (run.autoapply_progress || AUTOPILOT_FAST_STATES.includes(run.autoapply_state ?? "")) return POLL_ACTIVE_MS;
  return POLL_IDLE_MS;
}

/** Refresh pace for the Runs list: 3 s while a run is queued or running or autopilot has a job in
 * flight, otherwise a slow pace (the extension and other tabs change things too). */
export function runsPollMs(res: RunsResponse | null | undefined): number | null {
  if (!res) return null;
  if (res.runs.some(runInFlight)) return POLL_ACTIVE_MS;
  if (res.autopilot_queued?.some((q) => q.progress || AUTOPILOT_FAST_STATES.includes(q.state))) return POLL_ACTIVE_MS;
  return POLL_IDLE_MS;
}

/** How often a jobs list (Jobs, Saved) refreshes while something is moving. Every refresh scans the
 * whole feed database, so this is slower than the Runs page; Runs carries the fast live progress. */
export const JOBS_ACTIVE_MS = 12_000;

type JobPollRow = {
  run: { status: string } | null;
  autoapply?: string | null;
  autoapply_step?: string | null;
  user_status?: string | null;
};

/** Refresh pace for a jobs list: 12 s while a row's run is moving, autopilot has a row (the badge goes
 * Sent to autopilot, then Applied or Held) or the extension claimed a submit and waits for the
 * confirmation; otherwise none. */
export function jobsPollMs(rows: JobPollRow[] | undefined): number | null {
  if (!rows) return null;
  const moving = (j: JobPollRow) =>
    (j.run && runInFlight(j.run)) ||
    j.autoapply === "pending" ||
    (j.autoapply_step === SUBMIT_LOCK_STEP && j.autoapply !== "applied" && !["applied", "ignored"].includes(j.user_status ?? ""));
  return rows.some(moving) ? JOBS_ACTIVE_MS : null;
}
