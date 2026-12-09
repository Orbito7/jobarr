import { useState, type ReactNode } from "react";
import type { Act, Board, BoardRow } from "../lib/runsBoard";
import { isStuck, progressText } from "../lib/progress";
import { primaryBtn, RowMenu } from "./ui";
import { Bolt, ChevronDown } from "./icons";

const rowBtn =
  "inline-flex h-10 shrink-0 items-center justify-center whitespace-nowrap rounded-md border border-line bg-elevated px-3 text-[13px] font-medium text-ink transition-colors hover:border-raised hover:bg-raised disabled:opacity-60 sm:h-8 sm:text-[12px]";
const rowBtnPrimary =
  "inline-flex h-10 shrink-0 items-center justify-center whitespace-nowrap rounded-md bg-accent px-3 text-[13px] font-semibold text-app transition-[filter] hover:brightness-110 disabled:opacity-60 sm:h-8 sm:text-[12px]";

const HISTORY_STEP = 20;

function KindTag({ kind }: { kind: string }) {
  return (
    <span className="inline-flex h-[18px] shrink-0 items-center rounded border border-line bg-elevated px-1.5 text-[11px] font-medium text-muted">
      {kind}
    </span>
  );
}

// "N questions to answer", the questions behind a toggle.
function Questions({ questions }: { questions: string[] }) {
  return (
    <details className="text-[12px] text-faint">
      <summary className="min-h-[28px] cursor-pointer select-none py-1 hover:text-ink">Show the questions</summary>
      <ul className="ml-4 list-disc break-words pb-1 text-muted">
        {questions.map((q, i) => (
          <li key={i}>{q}</li>
        ))}
      </ul>
    </details>
  );
}

function Row({ r, onAct, slot }: { r: BoardRow; onAct: (a: Act) => Promise<void>; slot: boolean }) {
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try {
      await onAct(r.action.act);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="py-2.5">
      <div className="flex items-center gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <p className="truncate text-[14px] text-muted">
            {r.runId !== null ? (
              <button type="button" onClick={() => onAct({ t: "open", runId: r.runId as number })} className="font-medium text-ink hover:underline">
                {r.title}
              </button>
            ) : (
              <span className="font-medium text-ink">{r.title}</span>
            )}
            <span className="text-faint">{" · "}</span>
            {r.company}
          </p>
          <p className="flex min-w-0 items-center gap-2 text-[12px] text-faint">
            <KindTag kind={r.kind} />
            {r.progress ? (
              <>
                <span className="truncate">{progressText(r.progress)}</span>
                {isStuck(r.progress) && <span className="shrink-0 font-medium text-warn-ink">Looks stuck</span>}
              </>
            ) : (
              <span className="truncate">{r.status}</span>
            )}
          </p>
        </div>
        <button type="button" disabled={busy} onClick={run} className={r.action.primary ? rowBtnPrimary : rowBtn}>
          {r.action.label}
        </button>
        {r.menu.length === 0 && slot && <span className="-ml-1.5 w-10 shrink-0 sm:w-8" aria-hidden />}
        {r.menu.length > 0 && (
          <span className="-ml-1.5 flex shrink-0">
            <RowMenu
              label={`More actions for ${r.title}`}
              items={r.menu.map((m) => ({ label: m.label, onSelect: () => void onAct(m.act) }))}
            />
          </span>
        )}
      </div>
      {r.questions && <Questions questions={r.questions} />}
    </li>
  );
}

function Rows({ rows, onAct, tone }: { rows: BoardRow[]; onAct: (a: Act) => Promise<void>; tone?: "warn" }) {
  // Rows with no menu keep its width, so the buttons line up in a section that has some.
  const slot = rows.some((r) => r.menu.length > 0);
  return (
    <ul className={"flex flex-col divide-y " + (tone === "warn" ? "divide-warn/20" : "divide-line-soft")}>
      {rows.map((r) => (
        <Row key={r.key} r={r} onAct={onAct} slot={slot} />
      ))}
    </ul>
  );
}

function Section({
  title,
  hint,
  rows,
  action,
  onAct,
  tone,
}: {
  title: string;
  hint?: ReactNode;
  rows: BoardRow[];
  action?: ReactNode;
  onAct: (a: Act) => Promise<void>;
  tone?: "warn";
}) {
  if (rows.length === 0) return null;
  const warn = tone === "warn";
  return (
    <section
      aria-label={title}
      className={
        "flex flex-col gap-1 rounded-lg border px-4 py-3 " + (warn ? "border-warn/30 bg-warn-soft" : "border-line bg-surface")
      }
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
        <div className="min-w-0">
          <h2 className={"text-[14px] font-semibold " + (warn ? "text-warn-ink" : "text-ink")}>
            {title} <span className={"tnum font-medium " + (warn ? "opacity-80" : "text-faint")}>{rows.length}</span>
          </h2>
          {hint && <p className={"text-[12px] " + (warn ? "text-warn-ink" : "text-muted")}>{hint}</p>}
        </div>
        {action}
      </div>
      <Rows rows={rows} onAct={onAct} tone={tone} />
    </section>
  );
}

function Done({ rows, hasMore, onLoadMore, onAct }: { rows: BoardRow[]; hasMore: boolean; onLoadMore: () => void; onAct: (a: Act) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(HISTORY_STEP);
  if (rows.length === 0 && !hasMore) return null;
  const more = rows.length > shown || hasMore;
  const showMore = () => {
    if (rows.length <= shown) onLoadMore();
    setShown((n) => n + HISTORY_STEP);
  };
  return (
    <section className="rounded-lg border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-controls="run-history"
        className="flex h-12 w-full items-center justify-between gap-3 px-4 text-left text-[14px] font-medium text-ink"
      >
        <span>
          Done and older{" "}
          <span className="tnum text-faint">
            {rows.length}
            {hasMore ? "+" : ""}
          </span>
        </span>
        <ChevronDown width={16} height={16} className={"text-muted transition-transform " + (open ? "rotate-180" : "")} />
      </button>
      {open && (
        <div id="run-history" className="border-t border-line px-4 pb-1">
          <Rows rows={rows.slice(0, shown)} onAct={onAct} />
          {more && (
            <button type="button" onClick={showMore} className="min-h-[44px] w-full border-t border-line-soft text-left text-[13px] font-medium text-accent-ink hover:text-ink">
              Show more
            </button>
          )}
        </div>
      )}
    </section>
  );
}

export function RunsBoard({
  board,
  needsHint,
  hasMore,
  onLoadMore,
  onAct,
  onApplyAll,
}: {
  board: Board;
  needsHint?: string;
  hasMore: boolean;
  onLoadMore: () => void;
  onAct: (a: Act) => Promise<void>;
  onApplyAll: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const { bulk } = board;
  const applyAll = (
    <div className="flex shrink-0 flex-col items-stretch gap-1 sm:items-end">
      <button
        type="button"
        disabled={busy || bulk.send === 0}
        onClick={async () => {
          setBusy(true);
          try {
            await onApplyAll();
          } finally {
            setBusy(false);
          }
        }}
        className={primaryBtn + " !h-10 w-full shrink-0 !px-3 !text-[13px] sm:!h-8 sm:w-auto sm:!text-[12px]"}
      >
        <Bolt width={13} height={13} />
        Apply all with autopilot{bulk.send > 0 ? ` (${bulk.send})` : ""}
      </button>
      {bulk.note && <span className="text-[11px] text-faint">{bulk.note}</span>}
    </div>
  );
  return (
    <>
      <Section
        tone="warn"
        title="Needs you"
        hint={"Autopilot is waiting on you, or a run has a warning or failed." + (needsHint ? ` ${needsHint}` : "")}
        rows={board.needs}
        onAct={onAct}
      />
      <Section
        title="Ready to apply"
        hint="Documents are done. Apply yourself or let autopilot do it."
        rows={board.ready}
        action={bulk.send > 0 || bulk.note ? applyAll : undefined}
        onAct={onAct}
      />
      <Section title="Autopilot is applying" rows={board.applying} onAct={onAct} />
      <Section title="Tailoring" rows={board.tailoring} onAct={onAct} />
      <Done rows={board.done} hasMore={hasMore} onLoadMore={onLoadMore} onAct={onAct} />
    </>
  );
}
