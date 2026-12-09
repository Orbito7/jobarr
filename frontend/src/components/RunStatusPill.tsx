// Status pill for a run. Labels are exact copy from the Task 8 brief.
import type { RunStatus } from "../lib/types";

export function runStatusLabel(status: RunStatus, fit: number | null): string {
  const f = fit === null ? "" : ` (fit ${fit}/10)`;
  switch (status) {
    case "queued":
      return "Queued";
    case "running":
      return "Running";
    case "done":
      return `Done${f}`;
    case "skipped":
      return `Skipped${f}`;
    case "failed":
      return "Failed";
    case "canceled":
      return "Canceled";
  }
}

const TONE: Record<RunStatus, string> = {
  queued: "border-line bg-elevated text-muted",
  running: "border-accent/40 bg-accent-soft text-accent-ink",
  done: "border-good/35 bg-good-soft text-good-ink",
  skipped: "border-warn/30 bg-warn-soft text-warn-ink",
  failed: "border-flag/40 bg-flag-soft text-flag-ink",
  canceled: "border-line bg-elevated text-faint",
};

export function RunStatusPill({
  status,
  fit,
  stopping = false,
}: {
  status: RunStatus;
  fit: number | null;
  stopping?: boolean; // a stop was asked for and the run has not ended yet
}) {
  return (
    <span
      className={
        "inline-flex h-[20px] shrink-0 items-center whitespace-nowrap rounded border px-1.5 text-[11px] font-semibold tracking-tight " +
        TONE[status]
      }
    >
      {status === "running" && (
        <span className="mr-1.5 h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
      )}
      {status === "running" && stopping ? "Stopping…" : runStatusLabel(status, fit)}
    </span>
  );
}
