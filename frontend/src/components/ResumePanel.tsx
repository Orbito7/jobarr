// Profile › Resume at rest: only the live resume (its compiled pages), a status line, and
// quiet Undo / Open PDF beside the Edit button. An open draft shows a notice that leads back
// to the Edit page.
import { useEffect, useRef, useState } from "react";
import type { ResumeSource } from "../lib/types";
import type { Navigate } from "../lib/router";
import { useRouteState } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { shortDateTime } from "../lib/format";
import { ErrorState, Loading, Notice, UndoToast, primaryBtn, quietBtn } from "./ui";
import { External } from "./icons";
import { ResumeImport } from "./ResumeImport";

export const SOURCE_LABEL: Record<ResumeSource, string> = {
  import: "imported",
  dev: "loaded on the server",
  layout: "layout edited",
  editor: "edited by hand",
  claude: "edited with Claude",
  undo: "undone",
  blocks: "updated for editing",
  template: "starting template",
};

const DRAFT_NOTE: Record<string, string> = {
  drafting: "Draft in progress",
  checking: "Draft in progress",
  ready: "Draft ready, review",
  failed: "Draft needs attention",
};

export { primaryBtn, quietBtn };

export function ResumePage({ url, n, highlight }: { url: string; n: number; highlight?: boolean }) {
  return (
    <figure className="flex flex-col gap-1.5">
      <img
        src={url}
        alt={`Resume page ${n}`}
        loading="lazy"
        className={
          "w-full rounded-md border bg-white shadow-[0_6px_20px_rgba(0,0,0,0.35)] " +
          (highlight ? "border-accent ring-2 ring-accent/40" : "border-line")
        }
      />
      <figcaption className="text-center text-[11px] text-faint">Page {n}</figcaption>
    </figure>
  );
}

export function ResumePanel({ onNavigate }: { onNavigate: Navigate }) {
  const res = useAsync((signal) => api.resume(signal), []);
  const state = useRouteState<{ approved?: number }>();
  const [toast, setToast] = useState<{ text: string; error?: boolean; undoFrom?: number } | null>(null);
  const [undoing, setUndoing] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  function show(t: { text: string; error?: boolean; undoFrom?: number }) {
    setToast(t);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast(null), 6000);
  }

  useEffect(() => {
    if (state?.approved) {
      show({ text: "Resume updated.", undoFrom: state.approved });
      // shown once: a reload mustn't offer Undo again
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    return () => window.clearTimeout(timer.current);
  }, [state?.approved]);

  async function undo(expected: number) {
    setUndoing(true);
    setToast(null);
    try {
      await api.resumeUndo(expected);
      show({ text: "Went back one change." });
    } catch (e) {
      show({ text: e instanceof ApiError ? e.message : "Couldn't undo. Try again.", error: true });
    } finally {
      setUndoing(false);
      res.reload();
    }
  }

  if (res.error) return <ErrorState message={res.error} onRetry={res.reload} />;
  if (!res.data) return <Loading label="Loading resume" />;
  const { live, is_template, needs_blocks, can_undo, open_draft, backup } = res.data;

  // no resume yet, or only the starting template: ask for the person's own instead of showing it
  if (is_template || !live) {
    return open_draft ? (
      <Notice tone={open_draft.status === "failed" ? "warn" : "info"}>
        <button type="button" onClick={() => onNavigate({ name: "resume-edit" })} className="font-semibold hover:underline">
          {DRAFT_NOTE[open_draft.status] ?? "Draft open"} →
        </button>
      </Notice>
    ) : (
      <ResumeImport onStarted={() => onNavigate({ name: "resume-edit" })} />
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <p className="min-w-[16rem] flex-1 text-[13px] text-muted">
          Live since {shortDateTime(live.created_at)} · {SOURCE_LABEL[live.source] ?? live.source}
          {live.note && (live.source === "claude" || live.source === "layout" || live.source === "dev") && (
            <span className="text-faint"> · {live.note}</span>
          )}
        </p>
        <div className="flex shrink-0 items-center gap-1">
          <button type="button" className={quietBtn} disabled={!can_undo || undoing} onClick={() => undo(live.id)}>
            Undo last change
          </button>
          {live.pdf_url && (
            <a href={live.pdf_url} target="_blank" rel="noreferrer" className={quietBtn}>
              Open PDF <External width={12} height={12} />
            </a>
          )}
          {needs_blocks ? (
            <span className="ml-1 text-[13px] text-muted">Run the one-time resume update (see Resume header and footer markers in deploy/DEPLOY.md).</span>
          ) : (
            <button type="button" className={primaryBtn + " ml-1"} onClick={() => onNavigate({ name: "resume-edit" })}>
              Edit
            </button>
          )}
        </div>
      </div>

      {open_draft && (
        <Notice tone={open_draft.status === "failed" ? "warn" : "info"}>
          <button type="button" onClick={() => onNavigate({ name: "resume-edit" })} className="font-semibold hover:underline">
            {DRAFT_NOTE[open_draft.status] ?? "Draft open"} →
          </button>
        </Notice>
      )}

      {backup.error && (
        <p className="text-[12px] text-faint">Backup to GitHub failed: {backup.error}. It retries on its own.</p>
      )}

      {live.page_urls.length === 0 ? (
        <p className="text-[13px] text-muted">No page images for this version.</p>
      ) : (
        <div className="flex flex-col gap-5">
          {live.page_urls.map((u, i) => (
            <ResumePage key={u} url={u} n={i + 1} />
          ))}
        </div>
      )}

      {toast && (
        <UndoToast
          text={toast.text}
          error={toast.error}
          onUndo={toast.undoFrom ? () => undo(toast.undoFrom!) : undefined}
        />
      )}
    </div>
  );
}
