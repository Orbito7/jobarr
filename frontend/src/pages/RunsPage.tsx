import { useCallback, useEffect, useRef, useState } from "react";
import type { AppConfig, Run, RunsResponse, UserStatus, WorkerState } from "../lib/types";
import { api, ApiError } from "../lib/api";
import { useQuery, type Navigate } from "../lib/router";
import { Loading, EmptyState, ErrorState, Notice, PageHeader, UndoToast } from "../components/ui";
import { safeHttpUrl } from "../lib/format";
import { RunStatusPill } from "../components/RunStatusPill";
import { External, Play, Search } from "../components/icons";
import { RunsBoard } from "../components/RunsBoard";
import { PROGRESS_POLL_MS } from "../lib/progress";
import { bumpCounts } from "../lib/useCounts";
import { buildBoard, type Act } from "../lib/runsBoard";

const POLL_MS = 5000;
const APPLY_POLL_MS = PROGRESS_POLL_MS; // while the extension reports progress
const IDLE_POLL_MS = 20_000;
const SEARCH_DEBOUNCE_MS = 250;
const PAGE_RUNS = 100;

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

// A job just removed (marked ignored), with the status it had before, for the Undo toast.
type Removed = { ats: string; company: string; job_id: string; name: string; previous: UserStatus };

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
  const showRemovedRuns = params.get("removed") === "1" && !batch;
  const reload = useCallback(() => setNonce((n) => n + 1), []);

  // "Remove" on a Ready to apply or Autopilot stopped row marks the job ignored; Undo puts back the status it had.
  const [toast, setToast] = useState<{ text: string; item: Removed | null; error?: boolean; undoRun?: number } | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(toastTimer.current), []);
  const showToast = (t: { text: string; item: Removed | null; error?: boolean; undoRun?: number }) => {
    window.clearTimeout(toastTimer.current);
    setToast(t);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  };
  const showRemoved = (r: Removed) => showToast({ text: `Removed ${r.name}`, item: r });
  const undoRemove = async () => {
    const a = toast?.item;
    const runId = toast?.undoRun;
    if (runId !== undefined) {
      setToast(null);
      try {
        await api.unarchiveRun(runId);
        bumpCounts();
        reload();
      } catch (err) {
        showToast({ text: err instanceof ApiError ? err.message : "Undo failed.", item: null, error: true });
      }
      return;
    }
    if (!a) return;
    setToast(null);
    try {
      await api.setStatus(a.ats, a.company, a.job_id, a.previous);
      reload();
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "Undo failed.", item: null, error: true });
    }
  };

  // One handler for every row button and menu item; failures show in the toast.
  const onAct = async (a: Act) => {
    try {
      switch (a.t) {
        case "open":
          onNavigate({ name: "run", id: a.runId });
          return;
        case "posting": {
          const href = safeHttpUrl(a.url);
          if (href) window.open(href, "_blank", "noopener,noreferrer");
          return;
        }
        case "stop":
          await api.stopAutoapply(a.source, a.jobId);
          showToast({ text: "Autopilot stopped.", item: null });
          break;
        case "autopilot":
          await api.requestAutopilot(a.source, a.jobId);
          showToast({ text: "Autopilot will apply when the documents are ready.", item: null });
          break;
        case "requeue":
          await api.requeueAutoapply(a.source, a.jobId);
          break;
        case "rerun":
          await api.rerun(a.runId);
          break;
        case "archive":
          await api.archiveRun(a.runId);
          showToast({ text: "Removed from Runs.", item: null, undoRun: a.runId });
          bumpCounts();
          break;
        case "looksFine":
          await api.warningsOk(a.runId);
          break;
        case "markApplied":
          await api.setStatus(a.source, a.company, a.jobId, "applied");
          break;
        case "remove": {
          const res = await api.setStatus(a.source, a.company, a.jobId, "ignored");
          showRemoved({ ats: a.source, company: a.company, job_id: a.jobId, name: a.name, previous: res.previous === "interested" ? "interested" : "" });
          break;
        }
      }
      reload();
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "That didn't work. Try again.", item: null, error: true });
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
    let applying = false;
    const schedule = () => {
      window.clearTimeout(timer.current);
      if (live && !document.hidden) timer.current = window.setTimeout(tick, applying ? APPLY_POLL_MS : lastActive ? POLL_MS : IDLE_POLL_MS);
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
          showRemovedRuns,
        );
        if (!live) return;
        setFetched({ data: res, q: urlQ });
        setError(null);
        applying = !!res.autopilot_queued?.some((q) => q.progress);
        lastActive = res.runs.some(isActive) || !!res.autopilot_queued?.length;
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
  }, [batch, urlQ, nonce, limit, showRemovedRuns]);

  // A new batch (or the first visit) starts from a blank page; later refreshes keep the old data on screen.
  useEffect(() => {
    setFetched(null);
    setError(null);
  }, [batch, showRemovedRuns]);

  const data = fetched?.data ?? null;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return <Loading label="Loading runs" />;

  const { runs, worker } = data;
  const board = buildBoard(data, config, formatWhen);
  const empty =
    runs.length === 0 && !board.needs.length && !board.ready.length && !board.applying.length && !board.tailoring.length;
  const needsHint = [
    ...new Set(
      (data.needs_answers ?? [])
        .map((n) => config.sources.find((x) => x.key === n.source)?.hints.needs_answers)
        .filter((h): h is string => !!h),
    ),
  ].join(" ");
  const searching = !batch && urlQ !== "";
  const queryPending = !batch && fetched !== null && fetched.q !== urlQ;

  async function onRestore(id: number) {
    try {
      await api.unarchiveRun(id);
      bumpCounts();
      showToast({ text: "Back in Runs.", item: null });
      reload();
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "That didn't work. Try again.", item: null, error: true });
    }
  }

  async function applyAll() {
    let sent = 0;
    let failed = 0;
    for (const j of board.bulk.jobs) {
      try {
        await api.requestAutopilot(j.source, j.jobId);
        sent++;
      } catch {
        failed++;
      }
    }
    showToast({ text: failed ? `Sent ${sent} to autopilot, ${failed} failed.` : `Sent ${sent} to autopilot.`, item: null, error: failed > 0 });
    reload();
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:py-8">
      <PageHeader title="Runs">What needs you, what is ready, and what is in progress.</PageHeader>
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
      {!batch && (
        <button
          type="button"
          aria-pressed={showRemovedRuns}
          onClick={() => onNavigate({ name: "runs" }, showRemovedRuns ? { replace: true } : { query: { removed: "1" }, replace: true })}
          className="self-start rounded-md px-1 py-1 text-[13px] text-muted transition-colors hover:text-ink"
        >
          {showRemovedRuns ? "Back to Runs" : "Show removed"}
        </button>
      )}
      {worker.state === "paused_manual" && <Notice tone="warn">Paused while a manual Claude session runs. Queued runs start when it ends.</Notice>}
      {!worker.stale && <WorkerLine worker={worker} />}
      {worker.stale && <Notice tone="warn">Worker offline. Queued runs won't start until the claude-code container is back up.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      {batch && <Recap runs={runs} onNavigate={onNavigate} />}
      {showRemovedRuns ? (
        runs.length === 0 ? (
          <EmptyState title="Nothing removed" hint="Runs you remove from Runs show up here." icon={<Play width={22} height={22} />} />
        ) : (
          <RunList
            runs={runs}
            onNavigate={onNavigate}
            onRestore={(id) => void onRestore(id)}
          />
        )
      ) : queryPending ? (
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
          {batch ? (
            runs.length === 0 ? (
              <EmptyState title="No runs yet" hint="Start one from the Jobs page or Intake." icon={<Play width={22} height={22} />} />
            ) : (
              <RunList runs={runs} onNavigate={onNavigate} />
            )
          ) : empty ? (
            <EmptyState title="No runs yet" hint="Start one from the Jobs page or Intake." icon={<Play width={22} height={22} />} />
          ) : (
            <RunsBoard
              board={board}
              needsHint={needsHint}
              hasMore={!!data.has_more}
              onLoadMore={loadMore}
              onAct={onAct}
              onApplyAll={applyAll}
            />
          )}
        </>
      )}
      {toast && <UndoToast text={toast.text} error={toast.error} onUndo={toast.item || toast.undoRun !== undefined ? undoRemove : undefined} />}
    </div>
  );
}

function RunList({ runs, onNavigate, onRestore }: { runs: Run[]; onNavigate: Navigate; onRestore?: (id: number) => void }) {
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
              <RunStatusPill status={r.status} fit={r.fit} stopping={!!r.cancel_requested_at} />
            </span>
          </button>
          {onRestore && (
            <button
              type="button"
              onClick={() => onRestore(r.id)}
              className="h-10 shrink-0 rounded-md px-2.5 text-[13px] font-medium text-accent-ink hover:bg-elevated"
            >
              Restore
            </button>
          )}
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
