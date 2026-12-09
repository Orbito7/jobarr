// Pieces of the run detail page: the shared button looks, the folded sections, the
// finished-run log and the saved application answers.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ApplicationAnswer } from "../lib/types";
import { api, ApiError } from "../lib/api";
import { ChevronRight } from "./icons";
import { primaryBtn } from "./ui";

export { primaryBtn };
export const btn =
  "inline-flex h-11 items-center justify-center gap-2 rounded-md border border-line bg-elevated px-4 text-[14px] font-medium text-ink transition-colors " +
  "hover:border-raised hover:bg-raised active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 sm:h-10 sm:text-[13px]";
export const quietActionBtn = btn + " sm:border-transparent sm:bg-transparent sm:text-muted";
export const fieldCls =
  "w-full rounded-md border border-line bg-elevated p-3 text-[16px] text-ink focus:border-accent/60 focus:outline-none sm:text-[14px]";

/** A collapsed section: the title, an optional count, a chevron. */
export function Fold({
  title,
  count,
  open,
  onToggle,
  children,
}: {
  title: string;
  count?: number;
  open?: boolean;
  onToggle?: (e: React.SyntheticEvent<HTMLDetailsElement>) => void;
  children: ReactNode;
}) {
  return (
    <details open={open} onToggle={onToggle} className="group rounded-lg border border-line bg-surface">
      <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-3 px-4 py-3 text-[14px] font-medium text-ink [&::-webkit-details-marker]:hidden">
        <span>
          {title}
          {count !== undefined && <span className="tnum ml-1.5 text-faint">{count}</span>}
        </span>
        <ChevronRight width={15} height={15} className="text-muted transition-transform group-open:rotate-90" />
      </summary>
      <div className="border-t border-line p-4 text-[13px] leading-relaxed text-muted">{children}</div>
    </details>
  );
}

const logCls = "max-h-96 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-muted";

/** Log of a finished run, collapsed by default. Fetched once, on first expand;
 *  it's the main debugging aid for a failed run. */
export function FinishedLog({ id }: { id: number }) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);
  const ctrl = useRef<AbortController | null>(null);

  useEffect(() => () => ctrl.current?.abort(), []);

  function onToggle(e: React.SyntheticEvent<HTMLDetailsElement>) {
    if (!e.currentTarget.open || started.current) return;
    started.current = true;
    setError(null);
    ctrl.current = new AbortController();
    api
      .runLog(id, 0, ctrl.current.signal)
      .then((res) => setLines(res.lines))
      .catch((err) => {
        if (ctrl.current?.signal.aborted) return;
        started.current = false; // allow a retry by collapsing and expanding
        setError(err instanceof ApiError ? err.message : "Couldn't load the log.");
      });
  }

  return (
    <Fold title="Log" onToggle={onToggle}>
      <pre className={logCls}>
        {error ?? (lines === null ? "Loading..." : lines.length ? lines.join("\n") : "No output.")}
      </pre>
    </Fold>
  );
}

/** The live log of a queued or running run (open, follows the output). */
export function LiveLog({ lines }: { lines: string[] }) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);
  return (
    <Fold title="Log" open>
      <pre ref={ref} className={logCls + " h-56"}>
        {lines.length ? lines.join("\n") : "Waiting for output..."}
      </pre>
    </Fold>
  );
}

/** The run's saved application answers: load, edit, save one at a time. Shared by the
 *  What's next card (the form's open questions) and the Application answers section. */
export function useApplicationAnswers(id: number, enabled: boolean, refreshKey = "") {
  const [items, setItems] = useState<ApplicationAnswer[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const ctrl = new AbortController();
    api
      .applicationAnswers(id, ctrl.signal)
      .then((r) => setItems(r.answers))
      .catch(() => setItems([]));
    return () => ctrl.abort();
  }, [id, enabled, refreshKey]);

  useEffect(() => {
    if (!saved) return;
    const t = window.setTimeout(() => setSaved(null), 2500);
    return () => window.clearTimeout(t);
  }, [saved]);

  const savedAnswer = (q: string) =>
    (items ?? []).find((i) => i.question.trim().toLowerCase() === q.trim().toLowerCase() && i.answer.trim())
      ?.answer ?? "";
  const setDraft = (q: string, v: string) => setDrafts((d) => ({ ...d, [q]: v }));

  /** Save one answer; the saved row stays in the list so "Saved" shows. */
  async function save(q: string, value?: string): Promise<boolean> {
    setSaving(q);
    setError(null);
    try {
      const r = await api.saveApplicationAnswer(id, q, value ?? drafts[q] ?? "");
      setItems(r.answers);
      setSaved(q);
      setDrafts((d) => {
        const { [q]: _gone, ...rest } = d;
        return rest;
      });
      return true;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save.");
      return false;
    } finally {
      setSaving(null);
    }
  }

  return { items, drafts, setDraft, saving, saved, error, setError, savedAnswer, save };
}
export type AnswersState = ReturnType<typeof useApplicationAnswers>;

/** The "Application answers" section: Claude's drafted answers, editable. */
export function ApplicationAnswersFold({ state }: { state: AnswersState }) {
  const { items, drafts, setDraft, saving, saved, error, save } = state;
  if (!items || items.length === 0) return null;
  const label = (q: string) => (saving === q ? "Saving..." : saved === q ? "Saved" : "Save");
  return (
    <Fold title="Application answers" count={items.length}>
      <p className="mb-4 text-pretty">
        Written by Claude from your resume and profile for this application's free-text questions. The
        browser extension pastes them into the form. Edit anything before you apply.
      </p>
      {error && (
        <p role="alert" className="mb-3 text-flag-ink">
          {error}
        </p>
      )}
      <div className="flex flex-col gap-4">
        {items.map((it) => {
          const value = drafts[it.question] ?? it.answer;
          const dirty = value.trim() !== it.answer.trim();
          return (
            <div key={it.question} className="flex flex-col gap-2">
              <span className="text-pretty text-[14px] leading-relaxed text-ink">{it.question}</span>
              {it.needs_user && !dirty && !it.answer ? <p>You'll answer this one.</p> : null}
              <textarea
                rows={4}
                maxLength={5000}
                value={value}
                placeholder={it.needs_user ? "Write your own answer (optional)" : ""}
                onChange={(e) => setDraft(it.question, e.target.value)}
                className={fieldCls}
              />
              <div>
                <button
                  type="button"
                  className={btn}
                  disabled={!dirty || saving === it.question}
                  onClick={() => save(it.question)}
                >
                  {label(it.question)}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </Fold>
  );
}
