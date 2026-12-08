// Autopilot's live progress while the browser extension applies (POST .../queue/<id>/progress).
import type { AutoapplyProgress } from "./types";

export const STUCK_AFTER_S = 90;
export const PROGRESS_POLL_MS = 3000;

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
