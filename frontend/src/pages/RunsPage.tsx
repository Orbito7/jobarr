import { useCallback, useEffect, useRef, useState } from "react";
import type { AppConfig, AutopilotAttention, NeedsAnswers, ReadyToApply, Run, RunHistory, RunsResponse, UserStatus, WorkerState } from "../lib/types";
import { api, ApiError } from "../lib/api";
import { useQuery, type Navigate } from "../lib/router";
import { Loading, EmptyState, ErrorState, Notice, PageHeader, UndoToast } from "../components/ui";
import { safeHttpUrl } from "../lib/format";
import { RunStatusPill } from "../components/RunStatusPill";
import { ChevronRight, External, Play, Search } from "../components/icons";

const POLL_MS = 5000;
const IDLE_POLL_MS = 20_000;
const SEARCH_DEBOUNCE_MS = 250;
const PAGE_RUNS = 100;
const HISTORY_STEP = 20;

const isActive = (r: Run) => r.status === "queued" || r.status === "running";

export function formatWhen(ts: string): string {
  const t = Date.parse(ts);
  if (Number.isNaN(t)) return ts.slice(0, 16);
  const mins = Math.floor((Date.now() - t) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function RunsPage({ config, onNavigate }: { config: AppConfig; onNavigate: Navigate }) {
  const params = useQuery();
  const batch = params.get("batch") || undefined;
  const urlQ = batch ? "" : (params.get("q") ?? "").trim();

  // Search box text (local while typing, synced to ?q= after a short debounce).
  const [searchText, setSearchText] = useState(() => (batch ? "" : params.get("q") ?? ""));
  const lastWrittenQ = useRef(urlQ);

  useEffect(() => {
    if (urlQ !== lastWrittenQ.current) {
      lastWrittenQ.current = urlQ;
      setSearchText(urlQ);
    }
  }, [urlQ]);

  useEffect(() => {
    if (batch) return;
    const trimmed = searchText.trim();
    if (trimmed === urlQ) return;
    const t = window.setTimeout(() => {
      lastWrittenQ.current = trimmed;
      onNavigate({ name: "runs" }, trimmed ? { query: { q: trimmed }, replace: true } : { replace: true });
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(t);
  }, [batch, searchText, urlQ, onNavigate]);

  const clearSearch = () => {
    setSearchText("");
    if (urlQ) {
      lastWrittenQ.current = "";
      onNavigate({ name: "runs" }, { replace: true });
    }
  };

  const [fetched, setFetched] = useState<{ data: RunsResponse; q: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const ctrl = useRef<AbortController | null>(null);
  const [nonce, setNonce] = useState(0);
  const reload = useCallback(() => setNonce((n) => n + 1), []);

  // "Remove" on a Ready to apply or Autopilot stopped row marks the job ignored; Undo puts back the status it had.
  const [toast, setToast] = useState<{ text: string; item: Removed | null; error?: boolean } | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(toastTimer.current), []);
  const showToast = (t: { text: string; item: Removed | null; error?: boolean }) => {
    window.clearTimeout(toastTimer.current);
    setToast(t);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  };
  const showRemoved = (r: Removed) => showToast({ text: `Removed ${r.name}`, item: r });
  const undoRemove = async () => {
    const a = toast?.item;
    if (!a) return;
    setToast(null);
    try {
      await api.setStatus(a.ats, a.company, a.job_id, a.previous);
      reload();
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "Undo failed.", item: null, error: true });
    }
  };

  // How many runs to ask for; History's and search's "Show more" raises it once the loaded ones run out.
  const queryKey = `${batch ?? ""}\0${urlQ}`;
  const [limitState, setLimitState] = useState({ key: queryKey, value: PAGE_RUNS });
  const limit = limitState.key === queryKey ? limitState.value : PAGE_RUNS;
  const loadMore = () => setLimitState({ key: queryKey, value: limit + PAGE_RUNS });

  // Refresh live: fast while something is queued or running, slower otherwise (autopilot
  // and the extension change things too), paused while the tab is hidden, and right away
  // when it comes back.
  useEffect(() => {
    let live = true;
    let lastActive = false;
    const schedule = () => {
      window.clearTimeout(timer.current);
      if (live && !document.hidden) timer.current = window.setTimeout(tick, lastActive ? POLL_MS : IDLE_POLL_MS);
    };
    const tick = async () => {
      ctrl.current?.abort();
      ctrl.current = new AbortController();
      try {
        const res = await api.runs(
          batch,
          ctrl.current.signal,
          limit === PAGE_RUNS ? undefined : limit,
          urlQ || undefined,
        );
        if (!live) return;
        setFetched({ data: res, q: urlQ });
        setError(null);
        lastActive = res.runs.some(isActive);
      } catch (e) {
        if (!live || (e instanceof DOMException && e.name === "AbortError")) return;
        setError(e instanceof ApiError ? e.message : "Something went wrong.");
      }
      schedule();
    };
    const onVisible = () => {
      if (document.hidden) window.clearTimeout(timer.current);
      else tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    tick();
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", onVisible);
      ctrl.current?.abort();
      window.clearTimeout(timer.current);
    };
  }, [batch, urlQ, nonce, limit]);

  // A new batch (or the first visit) starts from a blank page; later refreshes keep the old data on screen.
  useEffect(() => {
    setFetched(null);
    setError(null);
  }, [batch]);

  const data = fetched?.data ?? null;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Loading label="Loading runs" />;

  const { runs, worker } = data;
  const needs = data.needs_answers ?? [];
  const attention = data.autopilot_attention ?? [];
  const ready = data.ready_to_apply ?? [];
  const searching = !batch && urlQ !== "";
  const queryPending = !batch && fetched !== null && fetched.q !== urlQ;

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:py-8">
      <PageHeader
        title="Runs"
      >
        Tailoring runs: what's ready to send, what needs you, and what's done.</PageHeader>
      {!batch && (
        <div role="search" className="flex items-center gap-2">
          <input
            type="search"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape" && searchText) clearSearch();
            }}
            placeholder="Search runs by company, title or #id"
            aria-label="Search runs by company, title or #id"
            className="h-10 w-full min-w-0 rounded-md border border-line bg-surface px-3 text-[16px] text-ink sm:h-8 sm:w-80 sm:text-[13px] placeholder:text-faint focus:border-accent/60 focus:outline-none"
          />
          {searchText && (
            <button
              type="button"
              onClick={clearSearch}
              className="h-10 shrink-0 rounded-md px-2 text-[13px] text-muted transition-colors hover:bg-elevated hover:text-ink sm:h-8"
            >
              Clear
            </button>
          )}
        </div>
      )}
      {worker.state === "paused_manual" && <Notice tone="warn">Paused while a manual Claude session runs. Queued runs start when it ends.</Notice>}
      {!worker.stale && <WorkerLine worker={worker} />}
      {worker.stale && <Notice tone="warn">Worker offline. Queued runs won't start until the claude-code container is back up.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      {batch && <Recap runs={runs} onNavigate={onNavigate} />}
      {queryPending ? (
        error ? null : <Loading label={searching ? "Searching runs" : "Loading runs"} />
      ) : searching ? (
        <SearchResults
          runs={runs}
          hasMore={!!data.has_more}
          onLoadMore={loadMore}
          onNavigate={onNavigate}
        />
      ) : (
        <>
          {!batch && ready.length > 0 && <ReadyList items={ready} autopilot={config.autopilot} onNavigate={onNavigate} onChanged={reload} onRemoved={showRemoved} />}
          {!batch && needs.length > 0 && <NeedsAnswersList items={needs} config={config} onNavigate={onNavigate} onChanged={reload} />}
          {!batch && attention.length > 0 && (
            <AttentionList items={attention} onNavigate={onNavigate} onChanged={reload} onRemoved={showRemoved} />
          )}
          {runs.length === 0 ? (
            <EmptyState
              title="No runs yet"
              hint="Start one from the Jobs page or Intake."
              icon={<Play width={22} height={22} />}
            />
          ) : batch ? (
            <RunList runs={runs} onNavigate={onNavigate} />
          ) : (
            <>
              <InProgress runs={runs.filter((r) => !r.history)} onNavigate={onNavigate} />
              <History
                runs={runs.filter((r) => r.history)}
                hasMore={!!data.has_more}
                onLoadMore={loadMore}
                onNavigate={onNavigate}
              />
            </>
          )}
        </>
      )}
      {toast && <UndoToast text={toast.text} error={toast.error} onUndo={toast.item ? undoRemove : undefined} />}
    </div>
  );
}

// "Stop autopilot for this job": withdraws the Send's "apply when ready" (a new Send re-queues it).
export function StopAutopilot({ source, jobId, onDone }: { source: string; jobId: string; onDone?: (msg: string) => void }) {
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  if (state === "done") return <span className="shrink-0 text-[12px] text-faint">Autopilot stopped</span>;
  return (
    <button
      type="button"
      disabled={state === "busy"}
      onClick={async () => {
        setState("busy");
        try {
          await api.stopAutoapply(source, jobId);
          setState("done");
          onDone?.(`Autopilot stopped for ${jobId}.`);
        } catch {
          setState("error");
        }
      }}
      className="min-h-[40px] shrink-0 rounded-md border border-line px-2 text-[12px] text-muted hover:border-raised hover:text-ink disabled:opacity-60"
    >
      {state === "error" ? "Couldn't stop — retry" : "Stop autopilot for this job"}
    </button>
  );
}

// Jobs the extension's autopilot is holding back until their questions are answered.
const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function NeedsAnswersList({ items, config, onNavigate, onChanged }: { items: NeedsAnswers[]; config: AppConfig; onNavigate: Navigate; onChanged: () => void }) {
  const hints = [...new Set(items.map((n) => config.sources.find((s) => s.key === n.source)?.hints.needs_answers).filter((h): h is string => !!h))];
  return (
    <section className="flex flex-col gap-2 rounded-lg border border-warn/30 bg-warn-soft p-4">
      <h2 className="text-[14px] font-semibold text-warn-ink">Needs you ({items.length})</h2>
      <p className="text-[12px] text-warn-ink">
        Jobs with open questions. Autopilot applies them once you answer and the revision is ready.
        {hints.map((h) => ` ${h}`).join("")}
      </p>
      <ul className="flex flex-col">
        {items.map((n) => (
          <li key={`${n.source}|${n.job_id}`} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => onNavigate({ name: "run", id: n.run_id })}
              className="min-h-[40px] min-w-0 flex-1 break-words py-2 text-left text-[13px] text-muted hover:text-ink"
            >
              <span className="text-ink">{n.organization}</span> {n.title}
              {n.ref && !n.title.trim().endsWith(n.ref) && <span className="text-faint"> · {n.ref}</span>}
              {n.reason && <span className="block text-[12px] text-faint">{capitalize(n.reason)}</span>}
            </button>
            {n.autoapply === "pending" && <StopAutopilot source={n.source} jobId={n.job_id} onDone={onChanged} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

// A job just removed (marked ignored), with the status it had before, for the Undo toast.
type Removed = { ats: string; company: string; job_id: string; name: string; previous: UserStatus };

// Finished jobs the user still applies to by hand; Mark applied clears them, Remove drops them.
function ReadyList({
  items,
  autopilot,
  onNavigate,
  onChanged,
  onRemoved,
}: {
  items: ReadyToApply[];
  autopilot: boolean;
  onNavigate: Navigate;
  onChanged: () => void;
  onRemoved: (r: Removed) => void;
}) {
  return (
    <section className="flex flex-col gap-2 rounded-lg border border-good/30 bg-good-soft p-4">
      <h2 className="text-[14px] font-semibold text-good-ink">Ready to apply ({items.length})</h2>
      <p className="text-[12px] text-good-ink">
        Resume and cover letter are done.{" "}
        {autopilot
          ? "Autopilot won't apply to these, so apply yourself, then mark them applied."
          : "Apply yourself, then mark them applied."}
        Remove the ones you've decided to skip.
      </p>
      <ul className="flex flex-col">
        {items.map((r) => (
          <li key={r.run_id} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => onNavigate({ name: "run", id: r.run_id })}
              className="min-h-[40px] min-w-0 flex-1 break-words py-2 text-left text-[13px] text-muted hover:text-ink"
            >
              <span className="text-ink">{r.company_name}</span> {r.title}
              <span className="text-faint">
                {r.ref && !r.title.trim().endsWith(r.ref) ? ` · ${r.ref}` : ""}
                {r.fit !== null ? ` · fit ${r.fit}/10` : ""}
                {r.open_questions ? " · open questions" : ""}
              </span>
              {r.last_error && <span className="block text-[12px] text-faint">Autopilot: {r.last_error}</span>}
            </button>
            {safeHttpUrl(r.url) && (
              <a
                href={safeHttpUrl(r.url) ?? undefined}
                target="_blank"
                rel="noreferrer"
                aria-label={`Open the ${r.title} posting`}
                title="Open posting"
                className="grid min-h-[40px] min-w-[40px] shrink-0 place-items-center rounded-md text-muted hover:text-ink"
              >
                <External width={16} height={16} />
              </a>
            )}
            <MarkApplied item={{ ats: r.source, company: r.company, job_id: r.job_id }} onDone={onChanged} />
            <RowAction
              label="Remove"
              run={async () => {
                const res = await api.setStatus(r.source, r.company, r.job_id, "ignored");
                onRemoved({
                  ats: r.source, company: r.company, job_id: r.job_id, name: r.company_name || r.title,
                  previous: res.previous === "interested" ? "interested" : "",
                });
              }}
              onDone={onChanged}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

function MarkApplied({ item, onDone }: { item: { ats: string; company: string; job_id: string }; onDone: () => void }) {
  return (
    <RowAction
      label="Mark applied"
      run={() => api.setStatus(item.ats, item.company, item.job_id, "applied")}
      onDone={onDone}
    />
  );
}

// A small row button that runs one request, then reloads the list.
function RowAction({ label, run, onDone }: { label: string; run: () => Promise<unknown>; onDone: () => void }) {
  const [state, setState] = useState<"idle" | "busy" | "error">("idle");
  const [message, setMessage] = useState<string | null>(null);
  return (
    <>
      <button
        type="button"
        disabled={state === "busy"}
        onClick={async () => {
          setState("busy");
          setMessage(null);
          try {
            await run();
            onDone();
          } catch (err) {
            setMessage(err instanceof ApiError ? err.message : null);
            setState("error");
          }
        }}
        className="min-h-[40px] shrink-0 rounded-md border border-line px-2 text-[12px] text-muted hover:border-raised hover:text-ink disabled:opacity-60"
      >
        {state === "error" ? `${label} failed — retry` : label}
      </button>
      {message && <span className="max-w-[200px] self-center text-[12px] text-flag-ink">{message}</span>}
    </>
  );
}

// Jobs autopilot held up (never retried until you act) or gave up on, with why.
function AttentionList({
  items,
  onNavigate,
  onChanged,
  onRemoved,
}: {
  items: AutopilotAttention[];
  onNavigate: Navigate;
  onChanged: () => void;
  onRemoved: (r: Removed) => void;
}) {
  return (
    <section className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-4">
      <h2 className="text-[14px] font-semibold text-ink">Held up and stopped ({items.length})</h2>
      <p className="text-[12px] text-muted">
        Autopilot won't apply these on its own. Looks fine, Tailor anyway or Apply now sends them back to it; Remove marks them ignored.
      </p>
      <ul className="flex flex-col">
        {items.map((a) => {
          const tailor = a.status === "low_fit" || a.status === "tailor_failed";
          return (
            <li key={`${a.source}|${a.job_id}`} className="flex flex-col gap-1 pb-2 sm:flex-row sm:items-center sm:gap-2 sm:pb-0">
              <button
                type="button"
                disabled={a.run_id === null}
                onClick={() => a.run_id !== null && onNavigate({ name: "run", id: a.run_id })}
                className="min-h-[40px] min-w-0 flex-1 break-words py-2 text-left text-[13px] text-muted hover:text-ink"
              >
                <span className="text-ink">{a.organization}</span> {a.title}
                <span className="text-faint">
                  {a.ref && !a.title.trim().endsWith(a.ref) ? ` · ${a.ref}` : ""}
                  {a.status === "failed" ? ` · ${a.attempts}× tried` : ""}
                </span>
                <span className="block text-[12px] text-faint">{a.label}</span>
              </button>
              <div className="flex shrink-0 gap-2">
              {tailor && a.run_id !== null && (
                <RowAction
                  label={a.status === "low_fit" ? "Tailor anyway" : "Retry"}
                  run={() => api.rerun(a.run_id as number)}
                  onDone={onChanged}
                />
              )}
              {a.warnings && a.run_id !== null && (
                <RowAction label="Looks fine" run={() => api.warningsOk(a.run_id as number)} onDone={onChanged} />
              )}
              {!tailor && !a.warnings && (
                <RowAction label="Apply now" run={() => api.requeueAutoapply(a.source, a.job_id)} onDone={onChanged} />
              )}
              {!tailor && !a.warnings && a.company && (
                <MarkApplied item={{ ats: a.source, company: a.company, job_id: a.job_id }} onDone={onChanged} />
              )}
              {a.company && (
                <RowAction
                  label="Remove"
                  run={async () => {
                    const res = await api.setStatus(a.source, a.company as string, a.job_id, "ignored");
                    onRemoved({
                      ats: a.source, company: a.company as string, job_id: a.job_id,
                      name: a.organization || a.ref || a.job_id,
                      previous: res.previous === "interested" ? "interested" : "",
                    });
                  }}
                  onDone={onChanged}
                />
              )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function RunList({ runs, onNavigate }: { runs: Run[]; onNavigate: Navigate }) {
  return (
    <ul className="flex flex-col gap-2">
      {runs.map((r) => (
        <li key={r.id} className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => onNavigate({ name: "run", id: r.id })}
            className="flex min-h-[64px] min-w-0 flex-1 items-center gap-4 rounded-lg border border-line bg-surface px-4 py-3 text-left transition-colors hover:border-raised hover:bg-elevated active:scale-[0.99]"
          >
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[14px] font-medium text-ink">{r.title}</span>
              <span className="block truncate text-[13px] text-muted">{r.company}</span>
              <span className="mt-1 block text-[12px] text-faint">
                {r.kind === "revise" ? "Revision · " : ""}
                {formatWhen(r.created_at)}
              </span>
            </span>
            <span className="flex shrink-0 flex-col items-end gap-1.5">
              <RunStatusPill status={r.status} fit={r.fit} />
            </span>
          </button>
          {safeHttpUrl(r.posting_url) && (
            <a
              href={safeHttpUrl(r.posting_url) ?? undefined}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open the ${r.title} posting`}
              title="Open posting"
              className="grid min-h-[40px] min-w-[40px] shrink-0 place-items-center rounded-md text-muted hover:text-ink"
            >
              <External width={16} height={16} />
            </a>
          )}
        </li>
      ))}
    </ul>
  );
}

// Matches for the search box on Runs.
function SearchResults({
  runs,
  hasMore,
  onLoadMore,
  onNavigate,
}: {
  runs: Run[];
  hasMore: boolean;
  onLoadMore: () => void;
  onNavigate: Navigate;
}) {
  return (
    <section aria-labelledby="search-results" className="flex flex-col gap-2 pt-2">
      <h2 id="search-results" className="text-[14px] font-semibold text-ink">
        Results (<span aria-live="polite">{runs.length}{hasMore ? "+" : ""}</span>)
      </h2>
      {runs.length === 0 ? (
        <EmptyState
          title="No runs match"
          hint="Try another company, title or #id, or clear the search."
          icon={<Search width={22} height={22} />}
        />
      ) : (
        <>
          <RunList runs={runs} onNavigate={onNavigate} />
          {hasMore && (
            <button
              type="button"
              onClick={onLoadMore}
              className="min-h-[44px] w-full rounded-lg border border-line px-4 text-left text-[13px] font-medium text-accent-ink transition-colors hover:bg-elevated/60 hover:text-ink"
            >
              Show more
            </button>
          )}
        </>
      )}
    </section>
  );
}

// The newest run of every job not yet applied to or removed.
function InProgress({ runs, onNavigate }: { runs: Run[]; onNavigate: Navigate }) {
  return (
    <section aria-labelledby="in-progress" className="flex flex-col gap-2 pt-2">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="in-progress" className="text-[14px] font-semibold text-ink">
          In progress ({runs.length})
        </h2>
        <span className="text-[12px] text-faint">Jobs not applied to yet</span>
      </div>
      {runs.length === 0 ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-[13px] text-muted">
          Nothing in progress. Finished jobs are in History below.
        </p>
      ) : (
        <RunList runs={runs} onNavigate={onNavigate} />
      )}
    </section>
  );
}

const HISTORY_LABEL: Record<RunHistory, string> = {
  applied: "Applied",
  removed: "Removed",
  older: "Older run",
  skipped: "Skipped",
  canceled: "Canceled",
};

function historyTag(r: Run): string {
  const base = HISTORY_LABEL[r.history as RunHistory];
  return r.history === "skipped" && r.fit !== null ? `${base} (fit ${r.fit}/10)` : base;
}

// Applied, removed, replaced, skipped and canceled runs: folded away until opened.
function History({
  runs,
  hasMore,
  onLoadMore,
  onNavigate,
}: {
  runs: Run[];
  hasMore: boolean;
  onLoadMore: () => void;
  onNavigate: Navigate;
}) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(HISTORY_STEP);
  if (runs.length === 0 && !hasMore) return null;
  const visible = runs.slice(0, shown);
  const more = runs.length > shown || hasMore;
  const showMore = () => {
    if (runs.length <= shown) onLoadMore();
    setShown((n) => n + HISTORY_STEP);
  };
  return (
    <section className="rounded-lg border border-line">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="run-history"
        onClick={() => setOpen((o) => !o)}
        className="flex min-h-[48px] w-full items-center gap-2.5 rounded-lg px-4 text-left text-[14px] text-muted transition-colors hover:bg-elevated/60 hover:text-ink"
      >
        <ChevronRight
          width={14}
          height={14}
          className={"shrink-0 transition-transform duration-200 ease-out " + (open ? "rotate-90" : "")}
        />
        <span className="font-medium">
          History ({runs.length}
          {hasMore ? "+" : ""})
        </span>
        <span className="ml-auto hidden text-[12px] text-faint sm:inline">Applied, removed and older runs</span>
      </button>
      {open && (
        <div id="run-history">
          <ul className="flex flex-col">
            {visible.map((r) => (
              <li key={r.id} className="border-t border-line-soft">
                <button
                  type="button"
                  onClick={() => onNavigate({ name: "run", id: r.id })}
                  className="flex min-h-[48px] w-full items-center gap-3 px-4 py-2 text-left text-[13px] text-muted transition-colors hover:bg-elevated/60 hover:text-ink"
                >
                  <span className="min-w-0 flex-1 break-words">
                    <span className="text-ink">{r.company}</span> {r.title}
                    {r.kind === "revise" && <span className="text-faint"> · revision</span>}
                  </span>
                  <span className="inline-flex h-[22px] shrink-0 items-center whitespace-nowrap rounded border border-line px-2 text-[12px] text-muted">
                    {historyTag(r)}
                  </span>
                  <span className="tnum w-[52px] shrink-0 text-right text-[12px] text-faint">
                    {formatWhen(r.finished_at ?? r.created_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {more && (
            <button
              type="button"
              onClick={showMore}
              className="min-h-[44px] w-full border-t border-line-soft px-4 text-left text-[13px] font-medium text-accent-ink hover:text-ink"
            >
              Show more
            </button>
          )}
        </div>
      )}
    </section>
  );
}

function Recap({ runs, onNavigate }: { runs: Run[]; onNavigate: Navigate }) {
  const done = runs.filter((r) => r.status === "done");
  const skipped = runs.filter((r) => r.status === "skipped");
  const failed = runs.filter((r) => r.status === "failed");
  const pending = runs.filter(isActive).length;

  const list = (title: string, items: Run[], extra: (r: Run) => string) =>
    items.length > 0 && (
      <div>
        <h3 className="mb-1 text-[13px] font-semibold text-ink">
          {title} ({items.length})
        </h3>
        <ul className="flex flex-col">
          {items.map((r) => (
            <li key={r.id}>
              <button
                type="button"
                onClick={() => onNavigate({ name: "run", id: r.id })}
                className="min-h-[40px] w-full break-words py-2 text-left text-[13px] text-muted hover:text-ink"
              >
                <span className="text-ink">{r.company}</span> {r.title}
                <span className="text-faint">{extra(r)}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    );

  return (
    <section className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4">
      <h2 className="text-[16px] font-semibold text-ink">
        Batch recap: {runs.length} {runs.length === 1 ? "run" : "runs"}
      </h2>
      {pending > 0 && <p className="text-[13px] text-accent-ink">{pending} still pending</p>}
      {list("Done", done, (r) => (r.fit !== null ? ` · fit ${r.fit}/10` : ""))}
      {list("Skipped", skipped, (r) => (r.fit !== null ? ` · fit ${r.fit}/10` : ""))}
      {list("Failed", failed, (r) => (r.error ? ` · ${r.error}` : ""))}
    </section>
  );
}

// "Tailoring 2 of 3" while runs go; the usage-limit wait when the worker is holding off.
function WorkerLine({ worker }: { worker: WorkerState }) {
  const until = worker.limit_until ? new Date(worker.limit_until) : null;
  if (until && until.getTime() > Date.now()) {
    const at = until.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase();
    return <Notice tone="warn">Waiting for Claude usage limit (resets {at})</Notice>;
  }
  const active = worker.active ?? [];
  if (!active.length) return null;
  return (
    <p className="tnum text-[13px] text-muted">
      Tailoring {active.length} of {worker.concurrency ?? active.length}
    </p>
  );
}
