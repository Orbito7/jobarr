// "Edit description" on the run page: the job description this run works from, in a textarea.
// Save replaces it (the old text is kept, and Restore puts it back); Save & retry also queues
// the run again with the new text, for a run that failed.
import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { RunDescription } from "../lib/types";
import { Notice } from "./ui";
import { btn, fieldCls, primaryBtn } from "./RunParts";

/** Whether a failure reads as a problem with the job description (missing, pasted for another
 * posting, too short), so the card can offer Edit description next to Retry. */
export function isJdProblem(error: string | null | undefined): boolean {
  return !!error && /\b(pasted|re-?paste|job description|JD|description|posting)\b/i.test(error);
}

export function RunJdEditor({
  id,
  canRetry,
  onClose,
  onRetry,
}: {
  id: number;
  canRetry: boolean;
  onClose: () => void;
  onRetry: () => void;
}) {
  const [text, setText] = useState<string | null>(null);
  const [hasPrev, setHasPrev] = useState(false);
  const [maxChars, setMaxChars] = useState(100000);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .runDescription(id, ctrl.signal)
      .then((d) => {
        setText(d.text);
        setHasPrev(d.has_prev);
        setMaxChars(d.max_chars);
        if (!d.can_edit) setError("The description can't change while the run is queued or running.");
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) setError(e instanceof ApiError ? e.message : "Couldn't load the description.");
      });
    return () => ctrl.abort();
  }, [id]);

  async function run(fn: () => Promise<RunDescription>, after?: () => void) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const d = await fn();
      setText(d.text);
      setHasPrev(d.has_prev);
      if (after) after();
      else setSaved(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save the description.");
    } finally {
      setBusy(false);
    }
  }

  const empty = text === null || !text.trim();
  return (
    <section className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4 sm:p-5">
      <h2 className="text-[16px] font-semibold text-ink">Job description</h2>
      <p className="text-pretty text-[13px] leading-relaxed text-muted">
        This is the text Claude reads for this run. Replace it with the right posting. The old text is
        kept, so you can restore it.
      </p>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="info">Saved. A retry or a new Prepare uses this text.</Notice>}
      <textarea
        rows={12}
        maxLength={maxChars}
        value={text ?? ""}
        disabled={text === null}
        aria-label="Job description"
        placeholder={text === null ? "Loading..." : "Paste the job description."}
        onChange={(e) => {
          setText(e.target.value);
          setSaved(false);
        }}
        className={fieldCls + " font-mono"}
      />
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <button
          type="button"
          className={canRetry ? btn : primaryBtn}
          disabled={busy || empty}
          onClick={() => void run(() => api.saveRunDescription(id, text ?? ""))}
        >
          {busy ? "Saving..." : "Save"}
        </button>
        {canRetry && (
          <button
            type="button"
            className={primaryBtn}
            disabled={busy || empty}
            onClick={() => void run(() => api.saveRunDescription(id, text ?? ""), onRetry)}
          >
            Save &amp; retry
          </button>
        )}
        {hasPrev && (
          <button type="button" className={btn} disabled={busy} onClick={() => void run(() => api.undoRunDescription(id))}>
            Restore previous text
          </button>
        )}
        <button type="button" className={btn} disabled={busy} onClick={onClose}>
          Close
        </button>
      </div>
    </section>
  );
}
