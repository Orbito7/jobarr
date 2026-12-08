import type { JobBoard } from "../lib/types";
import { Bolt } from "./icons";

export const BOARD_LABELS: Record<string, string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  workday: "Workday",
  other: "Other",
};

export function boardLabel(board: JobBoard | string | undefined): string {
  return BOARD_LABELS[board ?? "other"] ?? "Other";
}

// Which job board a job is on, plus a bolt when autopilot can apply there.
export function BoardBadge({ board, ready }: { board?: JobBoard; ready?: boolean }) {
  return (
    <span className="inline-flex shrink-0 items-center gap-1 text-[12px] text-muted">
      {boardLabel(board)}
      {ready && (
        <span title="Autopilot can apply here" aria-label="Autopilot can apply here" className="inline-flex text-accent-ink">
          <Bolt width={12} height={12} />
        </span>
      )}
    </span>
  );
}
