// Saved: starred jobs still waiting on the user. Jobs with no description get
// an inline paste box, so the description goes straight into a run that stays
// linked to the job.
import { useEffect, useRef, useState } from "react";
import type { AlreadyDoneBody, NeedsPasteBody, SavedJob } from "../lib/types";
import type { Navigate } from "../lib/router";
import { useQuery } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { usePolling } from "../lib/usePolling";
import { jobsPollMs } from "../lib/progress";
import { bumpCounts } from "../lib/useCounts";
import { Loading, EmptyState, ErrorState, PageHeader } from "../components/ui";
import { Bookmark, External, Play, ChevronRight } from "../components/icons";
import { jobKey } from "./JobsPage";
import { safeHttpUrl } from "../lib/format";

const REPREPARE_CONFIRM =
  "This job already has finished documents. Prepare it again from scratch? That's another ~15 minute run, and it adds a new tracker row.";

export function SavedPage({ onNavigate }: { onNavigate: Navigate }) {
  const res = useAsync((signal) => api.saved(signal), []);
  usePolling(res.refresh, jobsPollMs(res.data?.rows), []);
  const openKey = useQuery().get("open");
  const [hidden, setHidden] = useState<Set<string>>(new Set());

  if (res.error) return <ErrorState message={res.error} onRetry={res.reload} />;
  if (!res.data) return <Loading label="Loading saved jobs" />;

  const rows = res.data.rows.filter((j) => !hidden.has(jobKey(j)));

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:py-8">
      <PageHeader title="Saved">Jobs you starred, and ones that need a description before they can be prepared.</PageHeader>

      {rows.length === 0 ? (
        <EmptyState
          icon={<Bookmark width={24} height={24} />}
          title="Nothing saved"
          hint="Star jobs on the Jobs page, or they'll land here when they need a description."
        />
      ) : (
        <ul className="flex flex-col divide-y divide-line-soft border-y border-line-soft">
          {rows.map((job) => (
            <SavedRow
              key={jobKey(job)}
              job={job}
              startOpen={openKey === jobKey(job)}
              onNavigate={onNavigate}
              onUnsave={() => setHidden((h) => new Set(h).add(jobKey(job)))}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function SavedRow({
  job,
  startOpen,
  onNavigate,
  onUnsave,
}: {
  job: SavedJob;
  startOpen: boolean;
  onNavigate: Navigate;
  onUnsave: () => void;
}) {
  // A Workday JD that can't be fetched turns the row into paste mode.
  const [needsPaste, setNeedsPaste] = useState(job.needs_description || (startOpen && job.has_description !== true));
  const [open, setOpen] = useState(startOpen && job.has_description !== true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLLIElement>(null);
  const boxId = `paste-${jobKey(job)}`;

  useEffect(() => {
    if (startOpen) ref.current?.scrollIntoView({ block: "center" });
  }, [startOpen]);

  async function prepare() {
    if (busy) return;
    if (needsPaste && !text.trim()) {
      setOpen(true);
      setError("Paste the job description first.");
      return;
    }
    setBusy(true);
    setError(null);
    const ref = { ats: job.ats, company: job.company, job_id: job.job_id };
    const desc = needsPaste ? { description: text } : {};
    try {
      let res;
      try {
        res = await api.createRun({ job: ref, ...desc });
      } catch (err) {
        const done =
          err instanceof ApiError && err.status === 409 && (err.body as AlreadyDoneBody | undefined)?.already_done;
        if (!done) throw err;
        if (!window.confirm(REPREPARE_CONFIRM)) return;
        res = await api.createRun({ job: ref, ...desc, force: true });
      }
      bumpCounts();
      onNavigate({ name: "run", id: res.run.id });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && (err.body as NeedsPasteBody | undefined)?.needs_paste) {
        const why = (err.body as NeedsPasteBody).reason;
        setNeedsPaste(true);
        setOpen(true);
        setError(
          (why ? why + ". " : "Couldn't get the description from the posting. ") +
            "Open it, copy the description, and paste it here.",
        );
        return;
      }
      setError(err instanceof ApiError ? err.message : "Couldn't queue the run. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  async function unsave() {
    try {
      await api.setStatus(job.ats, job.company, job.job_id, "");
      bumpCounts();
      onUnsave();
    } catch {
      setError("Couldn't remove it from Saved.");
    }
  }

  const failed = job.run && ["failed", "skipped", "canceled"].includes(job.run.status) ? job.run : null;
  const jobUrl = safeHttpUrl(job.url);

  return (
    <li ref={ref} className="flex flex-col gap-3 py-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 sm:flex-nowrap">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={needsPaste ? boxId : undefined}
          disabled={!needsPaste}
          className="flex min-h-11 min-w-0 flex-1 basis-full items-center gap-2 rounded-md text-left disabled:cursor-default sm:basis-auto"
        >
          {needsPaste && (
            <ChevronRight
              width={14}
              height={14}
              className={"shrink-0 text-faint transition-transform duration-150 " + (open ? "rotate-90" : "")}
            />
          )}
          <span className="min-w-0">
            <span className="block truncate text-[15px] font-medium text-ink">{job.title}</span>
            <span className="flex min-w-0 items-center gap-2 text-[13px] text-muted">
              <span className="truncate">{job.company_name}</span>
              {needsPaste && (
                <span className="shrink-0 rounded border border-warn/30 bg-warn-soft px-1.5 text-[11px] font-semibold text-warn-ink">
                  needs description
                </span>
              )}
            </span>
          </span>
        </button>

        <span className="flex-1 sm:hidden" aria-hidden />
        {failed && (
          <button
            type="button"
            onClick={() => onNavigate({ name: "run", id: failed.id })}
            className="h-10 shrink-0 px-1 text-[12px] text-flag-ink underline-offset-2 hover:underline sm:h-8"
          >
            Last run {failed.status}
          </button>
        )}
        {jobUrl && (
          <a
            href={jobUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-10 shrink-0 items-center gap-1 rounded-md px-2 text-[13px] text-accent-ink hover:underline sm:h-8"
          >
            <span className="hidden sm:inline">Open posting</span>
            <span className="sm:hidden">Posting</span>
            <External width={13} height={13} />
          </a>
        )}
        {!needsPaste && (
          <button
            type="button"
            onClick={prepare}
            disabled={busy}
            className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md bg-accent px-3 text-[13px] font-semibold text-app transition-[filter] hover:brightness-110 disabled:opacity-60 sm:h-8"
          >
            <Play width={12} height={12} />
            Prepare
          </button>
        )}
        <button
          type="button"
          onClick={unsave}
          aria-label={`Remove ${job.title} from Saved`}
          title="Remove from Saved"
          className="grid h-10 w-10 shrink-0 place-items-center rounded-md text-accent-ink transition-colors hover:bg-elevated sm:h-8 sm:w-8"
        >
          <Bookmark width={17} height={17} fill="currentColor" />
        </button>
      </div>

      {open && needsPaste && (
        <div id={boxId} className="flex flex-col gap-2 pl-5">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={8}
            autoFocus={startOpen}
            aria-label="Job description"
            placeholder="Paste the full job description from the posting"
            className="w-full resize-y rounded-md border border-line bg-surface p-3 text-[16px] leading-relaxed text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:text-[13px]"
          />
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={prepare}
              disabled={busy}
              className="inline-flex h-10 items-center gap-2 rounded-md bg-accent px-4 text-[14px] font-semibold text-app transition-[filter] hover:brightness-110 disabled:opacity-60"
            >
              {busy && (
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />
              )}
              Prepare
            </button>
            <span className="text-[13px] text-muted">Saved with the job, so you won't need to paste it again.</span>
          </div>
        </div>
      )}
      {error && (
        <p role="alert" className="pl-5 text-[13px] text-flag-ink">
          {error}
        </p>
      )}
    </li>
  );
}
