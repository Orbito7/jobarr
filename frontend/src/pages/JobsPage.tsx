import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AlreadyDoneBody,
  AppConfig,
  BatchResponse,
  Job,
  JobFilters,
  JobRef,
  SourceInfo,
  NeedsPasteBody,
  UserStatus,
} from "../lib/types";
import type { Navigate } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { usePolling } from "../lib/usePolling";
import { jobsPollMs } from "../lib/progress";
import { useVirtual } from "../lib/useVirtual";
import { useNarrow } from "../lib/useNarrow";
import { bumpCounts } from "../lib/useCounts";
import { isoDate, relativeDays, deadlineLabel, deadlineLong, safeHttpUrl } from "../lib/format";
import { Chip, Dropdown, RowMenu, Loading, EmptyState, ErrorState, Notice, PageHeader, copyText } from "../components/ui";
import { RunStatusPill } from "../components/RunStatusPill";
import { BoardBadge, BOARD_LABELS } from "../components/BoardBadge";
import { SkillMatchBadge, RedFlagBadge } from "../components/Badges";
import { Search, Star, Briefcase, Play, FileDoc } from "../components/icons";

const ROW_H = 60;
const ROW_H_NARROW = 104; // phone: badge, age and actions on a third line
const NARROW = 639;
const SELECT_CAP = 25;
const US_VALUES = ["untouched", "interested", "applied", "ignored"];
const REPREPARE_CONFIRM =
  "This job already has finished documents. Prepare it again from scratch? That's another ~15 minute run, and it adds a new tracker row.";
type SortMode = "newest" | "skill";
// The Source filter's selectable chips (besides All): each loaded source, and Job boards when the feed is on.
function sourceChoices(config: AppConfig): { value: string; label: string }[] {
  return [
    ...config.sources.map((s) => ({ value: s.key, label: s.label })),
    ...(config.feed_enabled ? [{ value: "boards", label: "Job boards" }] : []),
  ];
}

export function jobKey(j: { ats: string; company: string; job_id: string }) {
  return `${j.ats}|${j.company}|${j.job_id}`;
}

function jobRef(j: Job): JobRef {
  return { ats: j.ats, company: j.company, job_id: j.job_id };
}

const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

type Banner = { tone: "info" | "error"; text: string; link?: "runs" | "home" };

// Plain-language summary of a batch Prepare.
function batchSummary(res: BatchResponse): { text: string; saved: number } {
  const queued = res.runs.length;
  const saved = res.excluded.filter((x) => x.saved).length;
  const already = res.excluded.filter((x) => x.reason.startsWith("already")).length;
  const unsaved = res.excluded.length - saved - already;
  const parts = [`${queued} queued`];
  if (saved) parts.push(`${saved} saved for later: they need a description`);
  if (already) parts.push(`${already} skipped: already prepared`);
  if (unsaved) parts.push(`${unsaved} skipped: no description, and marked applied or ignored`);
  return { text: parts.join(", "), saved };
}

export function JobsPage({ config, onNavigate }: { config: AppConfig; onNavigate: Navigate }) {
  const d = config.jobs_defaults;
  const defaults: JobFilters = useMemo(
    () => ({
      q: "",
      loc: "",
      company: "",
      status: (d.status as JobFilters["status"]) || "active",
      within: d.within,
      use_filters: d.use_filters,
      hide_red: false,
      us: d.user_status.length ? d.user_status : ["all"],
      src: ["all"],
      board: ["all"],
      ready: false,
    }),
    [d],
  );
  const [filters, setFilters] = useState<JobFilters>(defaults);
  const narrow = useNarrow(NARROW);

  // Client-only: instant text search + sort + optimistic status overrides.
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortMode>("newest");
  const [overrides, setOverrides] = useState<Record<string, UserStatus>>({});

  const filterKey = JSON.stringify(filters);
  const res = useAsync((signal) => api.jobs(filters, signal), [filterKey]);
  // Badges follow a job through tailoring and autopilot without a refresh.
  usePolling(res.refresh, jobsPollMs(res.data?.rows), [filterKey]);

  // Reset optimistic overrides whenever the server set changes.
  useEffect(() => setOverrides({}), [res.data]);

  const patch = useCallback((p: Partial<JobFilters>) => setFilters((f) => ({ ...f, ...p })), []);

  const rows = useMemo(() => {
    let list = (res.data?.rows ?? []).map((j) => {
      const ov = overrides[jobKey(j)];
      return ov !== undefined ? { ...j, user_status: ov } : j;
    });
    const q = search.trim().toLowerCase();
    if (q) {
      list = list.filter(
        (j) =>
          j.title.toLowerCase().includes(q) ||
          j.company_name.toLowerCase().includes(q) ||
          (j.location || "").toLowerCase().includes(q),
      );
    }
    if (sort === "skill") {
      list = [...list].sort((a, b) => {
        const s = b.badges.skill_match.length - a.badges.skill_match.length;
        if (s !== 0) return s;
        return (b.first_seen ?? "").localeCompare(a.first_seen ?? "");
      });
    }
    return list;
  }, [res.data, overrides, search, sort]);

  // --- status write (optimistic, toggles off when re-clicking active) ---
  async function setStatus(job: Job, value: UserStatus) {
    const next: UserStatus = job.user_status === value ? "" : value;
    setOverrides((o) => ({ ...o, [jobKey(job)]: next }));
    try {
      await api.setStatus(job.ats, job.company, job.job_id, next);
      bumpCounts();
    } catch {
      setOverrides((o) => ({ ...o, [jobKey(job)]: job.user_status }));
    }
  }

  // --- prepare (single) ---
  const [applying, setApplying] = useState<Set<string>>(new Set());
  const applyingRef = useRef<Set<string>>(new Set());
  const [banner, setBanner] = useState<Banner | null>(null);

  const runApply = useCallback(
    async (job: Job) => {
      const k = jobKey(job);
      if (applyingRef.current.has(k)) return;
      applyingRef.current.add(k);
      setApplying(new Set(applyingRef.current));
      setBanner(null);
      try {
        let res;
        try {
          res = await api.createRun({ job: jobRef(job) });
        } catch (err) {
          // The row's run info can be stale: the server says it's already done.
          const done =
            err instanceof ApiError && err.status === 409 && (err.body as AlreadyDoneBody | undefined)?.already_done;
          if (!done) throw err;
          if (!window.confirm(REPREPARE_CONFIRM)) return;
          res = await api.createRun({ job: jobRef(job), force: true });
        }
        bumpCounts();
        onNavigate({ name: "run", id: res.run.id });
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          const body = err.body as NeedsPasteBody | undefined;
          if (body?.needs_paste && body.saved === false) {
            setBanner({
              tone: "info",
              text: "No description for this posting, and it's marked applied or ignored, so it wasn't saved. Paste the description on Intake to prepare it.",
            });
            return;
          }
          if (body?.needs_paste) {
            // No description: it waits in Saved with its paste box open.
            bumpCounts();
            onNavigate({ name: "saved" }, { query: { open: k } });
            return;
          }
          // The server's own message when the reply carries one (already queued, Profile not
          // filled in); the plain fallback otherwise.
          const reply = err.body as { error?: unknown; code?: unknown } | undefined;
          const said = reply?.error;
          const needsProfile = reply?.code === "profile_incomplete";
          setBanner({
            tone: needsProfile ? "error" : "info",
            text: typeof said === "string" && said ? said : "Already queued or running.",
            link: needsProfile ? "home" : "runs",
          });
        } else {
          setBanner({
            tone: "error",
            text: err instanceof ApiError ? err.message : "Couldn't queue the run. Check your connection and try again.",
          });
        }
      } finally {
        applyingRef.current.delete(k);
        setApplying(new Set(applyingRef.current));
      }
    },
    [onNavigate],
  );

  // --- selection + batch ---
  const [selected, setSelected] = useState<Record<string, JobRef>>({});
  const [batching, setBatching] = useState(false);
  const batchingRef = useRef(false);
  const [result, setResult] = useState<{ text: string; saved: number } | null>(null);
  const selectedCount = Object.keys(selected).length;

  // The batch result stays up for 8s or until dismissed.
  useEffect(() => {
    if (!result) return;
    const t = window.setTimeout(() => setResult(null), 8000);
    return () => window.clearTimeout(t);
  }, [result]);

  const toggleSelect = useCallback((job: Job) => {
    const k = jobKey(job);
    setResult(null);
    setSelected((s) => {
      if (s[k]) {
        const { [k]: _gone, ...rest } = s;
        return rest;
      }
      return { ...s, [k]: jobRef(job) };
    });
  }, []);

  const shownSelectable = useMemo(() => rows.slice(0, SELECT_CAP), [rows]);
  const selectedShown = rows.filter((j) => selected[jobKey(j)]).length;
  const allShownSelected = shownSelectable.length > 0 && shownSelectable.every((j) => selected[jobKey(j)]);
  function toggleSelectAll() {
    setResult(null);
    setSelected(allShownSelected ? {} : Object.fromEntries(shownSelectable.map((j) => [jobKey(j), jobRef(j)])));
  }

  // Selected jobs autopilot can take now: ready, with a finished Prepare run.
  const selectedJobs = rows.filter((j) => selected[jobKey(j)]);
  // Already sent, applied or held: leave those to the row menu.
  const apReady = selectedJobs.filter((j) => j.autopilot_ready && !j.autoapply);
  const apEligible = apReady.filter((j) => j.run?.status === "done");
  const apNeedPrepare = apReady.length - apEligible.length;
  const [autopiloting, setAutopiloting] = useState(false);
  const [apResult, setApResult] = useState<string | null>(null);
  useEffect(() => {
    if (!apResult) return;
    const t = window.setTimeout(() => setApResult(null), 8000);
    return () => window.clearTimeout(t);
  }, [apResult]);

  async function runAutopilot() {
    if (autopiloting || apEligible.length === 0) return;
    setAutopiloting(true);
    setBanner(null);
    let sent = 0;
    let failed = 0;
    for (const j of apEligible) {
      try {
        await api.requestAutopilot(j.source ?? j.ats, j.job_id);
        sent++;
      } catch {
        failed++;
      }
    }
    const skipped = selectedJobs.length - apEligible.length + failed;
    setApResult(`Sent ${sent}, ${skipped} skipped`);
    setSelected({});
    setAutopiloting(false);
    reload();
  }

  async function runBatch() {
    if (batchingRef.current || selectedCount === 0) return;
    batchingRef.current = true;
    setBatching(true);
    setBanner(null);
    try {
      const res = await api.createBatch(Object.values(selected));
      setSelected({});
      setResult(batchSummary(res));
      bumpCounts();
      reload();
    } catch (err) {
      setBanner({
        tone: "error",
        text: err instanceof ApiError ? err.message : "Couldn't queue the batch. Check your connection and try again.",
      });
    } finally {
      batchingRef.current = false;
      setBatching(false);
    }
  }
  const reload = res.reload;

  const showBar = selectedCount > 0 || result !== null || apResult !== null;

  return (
    // Height-bounded so the list scrolls inside JobList and stays virtualized.
    <div className="flex h-[calc(100dvh-var(--bottom-nav))] flex-col overflow-hidden">
      <div className="px-4 pt-5 pb-1 sm:pt-6">
        <PageHeader title="Jobs">New postings from your job feed. Save, prepare, or mark the ones you've applied to.</PageHeader>
      </div>
      <FilterBar
        narrow={narrow}
        config={config}
        filters={filters}
        defaults={defaults}
        patch={patch}
        search={search}
        setSearch={setSearch}
        sort={sort}
        setSort={setSort}
        companies={res.data?.companies ?? []}
        onReset={() => {
          setFilters(defaults);
          setSort("newest");
        }}
      />

      <div className="flex items-center gap-3 px-4 py-2.5 text-[13px] text-muted">
        {res.loading ? (
          <span className="text-faint">Updating…</span>
        ) : (
          <>
            <span className="tnum">
              <strong className="font-semibold text-ink">{rows.length}</strong>
              {search.trim() ? " matching" : ` of ${(res.data?.total ?? 0).toLocaleString()} jobs`}
            </span>
            {(res.data?.red_flagged ?? 0) > 0 && (
              <span className="tnum text-flag-ink/80">{res.data!.red_flagged} red-flagged</span>
            )}
          </>
        )}
        {rows.length > 0 && (
          <label className="ml-auto flex cursor-pointer items-center gap-2 text-ink">
            <input
              type="checkbox"
              checked={allShownSelected}
              onChange={toggleSelectAll}
              className="h-[16px] w-[16px] cursor-pointer accent-[var(--color-accent)]"
            />
            <span className="tnum">
              {selectedShown > 0
                ? `Selected ${selectedShown} of ${rows.length}`
                : rows.length > SELECT_CAP
                  ? `Select all shown (${SELECT_CAP} max)`
                  : "Select all shown"}
            </span>
          </label>
        )}
      </div>

      {banner && (
        <div className="px-4 pb-3">
          <Notice tone={banner.tone}>
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span>{banner.text}</span>
              {banner.link && (
                <button
                  type="button"
                  onClick={() => onNavigate({ name: banner.link === "home" ? "home" : "runs" })}
                  className="font-semibold underline"
                >
                  {banner.link === "home" ? "Open Home" : "View runs"}
                </button>
              )}
              <button type="button" onClick={() => setBanner(null)} className="ml-auto text-[12px] opacity-80 hover:opacity-100">
                Dismiss
              </button>
            </span>
          </Notice>
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col">
        {res.error ? (
          <ErrorState message={res.error} onRetry={res.reload} />
        ) : res.loading && !res.data ? (
          <Loading label="Loading jobs" />
        ) : rows.length === 0 ? (
          <EmptyState
            icon={<Briefcase width={26} height={26} />}
            title={search ? "No jobs match your search" : "No jobs match these filters"}
            hint={search ? "Clear the search box, or widen the filters above." : "Try a longer date range, or Reset the filters."}
          />
        ) : (
          <JobList
            rows={rows}
            narrow={narrow}
            bottomPad={showBar ? 112 : 0}
            onStatus={setStatus}
            onApply={runApply}
            applying={applying}
            selected={selected}
            onToggle={toggleSelect}
            onNavigate={onNavigate}
            onCopied={(text) => setBanner({ tone: "info", text })}
            onChanged={reload}
            sources={config.sources}
          />
        )}
      </div>

      {showBar && (
        <div className="fixed inset-x-0 bottom-[var(--bottom-bar)] z-30 border-t border-line bg-surface/95 backdrop-blur-md md:left-[200px]">
          <div className="mx-auto flex max-w-3xl items-center gap-3 px-4 py-3" aria-live="polite">
            {selectedCount === 0 && (result || apResult) ? (
              <>
                <p className="min-w-0 flex-1 text-[14px] text-ink">{apResult ?? `${result!.text}.`}</p>
                <button type="button" onClick={() => onNavigate({ name: "runs" })} className="shrink-0 text-[13px] font-semibold text-accent-ink hover:underline">
                  View runs
                </button>
                {!apResult && result && result.saved > 0 && (
                  <button type="button" onClick={() => onNavigate({ name: "saved" })} className="shrink-0 text-[13px] font-semibold text-accent-ink hover:underline">
                    Open Saved
                  </button>
                )}
                <button type="button" onClick={() => { setResult(null); setApResult(null); }} className="shrink-0 text-[13px] text-muted hover:text-ink">
                  Dismiss
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={runBatch}
                  disabled={batching}
                  className="inline-flex h-11 flex-1 items-center justify-center gap-2 rounded-md bg-accent px-4 text-[14px] font-semibold text-app transition-[filter,transform] hover:brightness-110 active:scale-[0.98] disabled:opacity-60"
                >
                  {batching && (
                    <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />
                  )}
                  Prepare {plural(selectedCount, "job", "jobs")}
                </button>
                <button
                  type="button"
                  onClick={runAutopilot}
                  disabled={autopiloting || batching || apEligible.length === 0}
                  title="Send selected jobs with finished documents to autopilot"
                  className="inline-flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-md border border-accent/50 bg-accent-soft px-3 text-center text-[13px] font-semibold leading-tight text-accent-ink transition-[filter,transform] hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
                >
                  {autopiloting && (
                    <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-accent/40 border-t-accent" />
                  )}
                  Autopilot {apEligible.length}
                  {apNeedPrepare > 0 ? ` (${apNeedPrepare} need Prepare first)` : ""}
                </button>
                <button
                  type="button"
                  onClick={() => setSelected({})}
                  disabled={batching}
                  className="h-11 rounded-md border border-line bg-elevated px-4 text-[14px] font-medium text-ink disabled:opacity-60"
                >
                  Clear
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------- filter bar
function FilterBar({
  narrow,
  config,
  filters,
  defaults,
  patch,
  search,
  setSearch,
  sort,
  setSort,
  companies,
  onReset,
}: {
  narrow: boolean;
  config: AppConfig;
  filters: JobFilters;
  defaults: JobFilters;
  patch: (p: Partial<JobFilters>) => void;
  search: string;
  setSearch: (v: string) => void;
  sort: SortMode;
  setSort: (m: SortMode) => void;
  companies: string[];
  onReset: () => void;
}) {
  // Debounce the free-text location so typing doesn't refetch on every keystroke.
  const [locInput, setLocInput] = useState(filters.loc);
  useEffect(() => setLocInput(filters.loc), [filters.loc]);
  useEffect(() => {
    const t = setTimeout(() => {
      if (locInput !== filters.loc) patch({ loc: locInput });
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locInput]);

  const usAll = filters.us.includes("all") || filters.us.length === 0;
  function toggleUs(value: string) {
    const base = filters.us.filter((x) => x !== "all");
    const next = base.includes(value) ? base.filter((x) => x !== value) : [...base, value];
    patch({ us: next.length ? next : ["all"] });
  }

  const boardAll = filters.board.includes("all") || filters.board.length === 0;
  function toggleBoard(value: string) {
    const base = filters.board.filter((x) => x !== "all");
    const next = base.includes(value) ? base.filter((x) => x !== value) : [...base, value];
    patch({ board: next.length ? next : ["all"] });
  }

  const srcAll = filters.src.includes("all") || filters.src.length === 0;
  function toggleSrc(value: string) {
    const base = filters.src.filter((x) => x !== "all");
    const next = base.includes(value) ? base.filter((x) => x !== value) : [...base, value];
    patch({ src: next.length ? next : ["all"] });
  }

  const locActive = filters.loc !== defaults.loc;
  const postedActive = filters.within !== defaults.within;
  const yoursActive = JSON.stringify(filters.us) !== JSON.stringify(defaults.us);
  const moreActive =
    filters.status !== defaults.status ||
    filters.use_filters !== defaults.use_filters ||
    filters.hide_red ||
    filters.company !== "" ||
    !srcAll;
  const sortActive = sort !== "newest";
  const srcActive = !srcAll;
  const boardActive = !boardAll || filters.ready;
  const anyActive = locActive || postedActive || yoursActive || moreActive || sortActive || srcActive || boardActive;

  const within = (w: string) => (w === "all" ? "all time" : `${w}d`);
  const yoursLabel = usAll
    ? "all"
    : filters.us[0] + (filters.us.length > 1 ? ` +${filters.us.length - 1}` : "");
  const groupLabel = "mt-1.5 text-[12px] font-medium text-muted first:mt-0";
  const changedCount = [boardActive, locActive, postedActive, yoursActive, moreActive, sortActive].filter(Boolean).length;
  const choices = sourceChoices(config);
  const boardLabelText = boardAll
    ? "All"
    : (BOARD_LABELS[filters.board[0]] ?? filters.board[0]) + (filters.board.length > 1 ? ` +${filters.board.length - 1}` : "");

  // Each filter group, shown either in its own dropdown (wider screens) or
  // stacked in one Filters sheet (phones, where a row of buttons overflowed).
  const boardGroup = (
    <>
      <span className={groupLabel}>Board</span>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={boardAll} onClick={() => patch({ board: ["all"] })}>
          All
        </Chip>
        {Object.entries(BOARD_LABELS).map(([value, label]) => (
          <Chip key={value} active={!boardAll && filters.board.includes(value)} onClick={() => toggleBoard(value)}>
            {label}
          </Chip>
        ))}
        <Chip active={filters.ready} onClick={() => patch({ ready: !filters.ready })} title="Only jobs autopilot can apply to">
          Autopilot only
        </Chip>
      </div>
    </>
  );
  const srcGroup = config.sources.length > 0 && (
    <>
      <span className={groupLabel}>Source</span>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={srcAll} onClick={() => patch({ src: ["all"] })}>
          All
        </Chip>
        {choices.map((x) => (
          <Chip key={x.value} active={!srcAll && filters.src.includes(x.value)} onClick={() => toggleSrc(x.value)}>
            {x.label}
          </Chip>
        ))}
      </div>
    </>
  );
  const locGroup = (
    <>
      <span className={groupLabel}>Location</span>
      <div className="flex flex-wrap gap-1.5">
        {config.location_chips.map((chip) => {
          const on = filters.loc.toLowerCase() === chip.toLowerCase();
          return (
            <Chip key={chip} active={on} onClick={() => patch({ loc: on ? "" : chip })}>
              {chip}
            </Chip>
          );
        })}
      </div>
      <input
        value={locInput}
        onChange={(e) => setLocInput(e.target.value)}
        placeholder="Any location text"
        aria-label="Filter by location text"
        className="h-9 w-full rounded-md border border-line bg-surface px-3 text-[16px] text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none md:text-[13px]"
      />
    </>
  );
  const postedGroup = (
    <>
      <span className={groupLabel}>First seen within</span>
      <div className="flex flex-wrap gap-1.5">
        {config.within_choices.map((w) => (
          <Chip key={w} active={filters.within === w} onClick={() => patch({ within: w })}>
            {within(w)}
          </Chip>
        ))}
      </div>
    </>
  );
  const yoursGroup = (
    <>
      <span className={groupLabel}>Your status</span>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={usAll} onClick={() => patch({ us: ["all"] })}>
          all
        </Chip>
        {US_VALUES.map((v) => (
          <Chip key={v} active={!usAll && filters.us.includes(v)} onClick={() => toggleUs(v)}>
            {v}
          </Chip>
        ))}
      </div>
    </>
  );
  const moreGroup = (
    <>
      <span className={groupLabel}>Postings</span>
      <div className="flex flex-wrap gap-1.5">
        {(["active", "closed", "all"] as const).map((st) => (
          <Chip key={st} active={filters.status === st} onClick={() => patch({ status: st })}>
            {st}
          </Chip>
        ))}
      </div>
      <span className={groupLabel}>filters.yml</span>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={filters.use_filters} onClick={() => patch({ use_filters: true })}>
          on
        </Chip>
        <Chip active={!filters.use_filters} onClick={() => patch({ use_filters: false })}>
          off
        </Chip>
        <Chip
          tone="flag"
          active={filters.hide_red}
          onClick={() => patch({ hide_red: !filters.hide_red })}
          title="Hide jobs that match an exclude pattern in filters.yml"
        >
          hide red-flagged
        </Chip>
      </div>
      {srcGroup}
      <span className={groupLabel}>Company</span>
      <select
        value={filters.company}
        onChange={(e) => patch({ company: e.target.value })}
        aria-label="Filter by company"
        className="h-9 w-full rounded-md border border-line bg-surface px-2 text-[16px] text-ink focus:border-accent/60 focus:outline-none md:text-[13px]"
      >
        <option value="">All companies</option>
        {companies.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
      </select>
    </>
  );
  const sortGroup = (
    <>
      <span className={groupLabel}>Sort</span>
      <div className="flex flex-wrap gap-1.5">
        <Chip active={sort === "newest"} onClick={() => setSort("newest")}>
          newest
        </Chip>
        <Chip active={sort === "skill"} onClick={() => setSort("skill")}>
          skill match
        </Chip>
      </div>
    </>
  );
  const reset = anyActive && (
    <button
      type="button"
      onClick={onReset}
      className="h-9 shrink-0 rounded-md px-2 text-[13px] font-medium text-muted transition-colors hover:text-ink"
    >
      Reset
    </button>
  );

  return (
    <div className="flex flex-col gap-2 border-b border-line px-4 py-3 xl:flex-row xl:items-center">
      <div className="flex min-w-0 items-center gap-2 xl:w-64 xl:shrink-0">
        <div className="relative min-w-0 flex-1">
          <Search width={15} height={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-faint" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search jobs"
            aria-label="Search jobs by title, company or location"
            className="h-10 w-full rounded-md border border-line bg-surface pl-9 pr-3 text-[16px] text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:h-9 sm:text-[13px]"
          />
        </div>
        {narrow && (
          <Dropdown label={changedCount ? `Filters · ${changedCount}` : "Filters"} active={anyActive} tall>
            {boardGroup}
            {locGroup}
            {postedGroup}
            {yoursGroup}
            {moreGroup}
            {sortGroup}
            {anyActive && <div className="pt-1">{reset}</div>}
          </Dropdown>
        )}
      </div>

      {!narrow && (
        <div className="flex flex-wrap items-center gap-2">
          <Dropdown label={`Board: ${boardLabelText}${filters.ready ? " +autopilot" : ""}`} active={boardActive}>
            {boardGroup}
          </Dropdown>
          <Dropdown label={locActive ? `Location: ${filters.loc}` : "Location"} active={locActive}>
            {locGroup}
          </Dropdown>
          <Dropdown label={`Posted: ${within(filters.within)}`} active={postedActive}>
            {postedGroup}
          </Dropdown>
          <Dropdown label={`Yours: ${yoursLabel}`} active={yoursActive}>
            {yoursGroup}
          </Dropdown>
          <Dropdown label="More" active={moreActive}>
            {moreGroup}
          </Dropdown>
          <Dropdown label={sort === "newest" ? "Newest first" : "Best match first"} active={sortActive}>
            {sortGroup}
          </Dropdown>
          {reset}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- the list
interface RowActions {
  onStatus: (job: Job, value: UserStatus) => void;
  onApply: (job: Job) => void;
  applying: Set<string>;
  selected: Record<string, JobRef>;
  onToggle: (job: Job) => void;
  onNavigate: Navigate;
  onCopied: (message: string) => void;
  onChanged: () => void;
  sources: SourceInfo[];
}

function JobList({
  rows,
  narrow,
  bottomPad,
  ...actions
}: { rows: Job[]; narrow: boolean; bottomPad: number } & RowActions) {
  const v = useVirtual(rows.length, narrow ? ROW_H_NARROW : ROW_H);
  return (
    <div ref={v.ref} onScroll={v.onScroll} className="min-h-0 flex-1 overflow-y-auto">
      <div style={{ height: v.totalHeight + bottomPad, position: "relative" }}>
        <div style={{ transform: `translateY(${v.offsetY}px)` }}>
          {rows.slice(v.start, v.end).map((job) => (
            <JobRow key={jobKey(job)} job={job} narrow={narrow} {...actions} />
          ))}
        </div>
      </div>
    </div>
  );
}

// One pill for where a job stands: autopilot state first, then the run.
function JobStatusPill({ job }: { job: Job }) {
  const base =
    "inline-flex h-[20px] shrink-0 items-center whitespace-nowrap rounded border px-1.5 text-[11px] font-semibold tracking-tight ";
  if (job.autoapply === "applied") return <span className={base + "border-good/35 bg-good-soft text-good-ink"}>Applied</span>;
  if (job.autoapply === "pending")
    return <span className={base + "border-accent/40 bg-accent-soft text-accent-ink"}>Sent to autopilot</span>;
  if (job.autoapply === "held_up")
    return (
      <span className={base + "max-w-[180px] truncate border-warn/30 bg-warn-soft text-warn-ink"} title={`Held: ${job.autoapply_step ?? ""}`}>
        Held{job.autoapply_step ? `: ${job.autoapply_step}` : ""}
      </span>
    );
  if (job.run?.status === "done")
    return (
      <span className={base + "border-good/35 bg-good-soft text-good-ink"}>
        Ready{job.run.fit !== null ? ` · fit ${job.run.fit}/10` : ""}
      </span>
    );
  return job.run ? <RunStatusPill status={job.run.status} fit={job.run.fit} /> : null;
}

function JobRow({
  job,
  narrow,
  onStatus,
  onApply,
  applying,
  selected,
  onToggle,
  onNavigate,
  onCopied,
  onChanged,
  sources,
}: { job: Job; narrow: boolean } & RowActions) {
  const sourceInfo = sources.find((s) => s.key === job.source);
  const hints = sourceInfo?.hints ?? {};
  const sourceAutopilot = !!sourceInfo?.autopilot;
  const refLabel = hints.ref_label ?? "reference";
  const key = jobKey(job);
  const busy = applying.has(key);
  const runOpen = job.run && ["done", "queued", "running"].includes(job.run.status) ? job.run : null;
  const saved = job.user_status === "interested";

  const due = deadlineLabel(job.deadline ?? null);
  const dueChip = due && (
    <span
      title={`Application deadline: ${deadlineLong(job.deadline ?? "")}`}
      className={
        "tnum shrink-0 rounded border px-1.5 text-[11px] font-semibold " +
        (due.soon ? "border-warn/30 bg-warn-soft text-warn-ink" : "border-line text-muted")
      }
    >
      {due.text}
    </span>
  );
  // Phones show the deadline on the company line; the third line is too
  // narrow for it next to a run status.
  const wideDue = !narrow && dueChip;
  const signal = job.run ? (
    <>
      {wideDue}
      <JobStatusPill job={job} />
    </>
  ) : (
    <>
      {wideDue}
      <SkillMatchBadge terms={job.badges.skill_match} compact={narrow} />
      <RedFlagBadge flags={job.badges.red_flags} />
    </>
  );
  const age = (
    <span className="tnum shrink-0 text-[12px] text-faint" title={isoDate(job.first_seen)}>
      {relativeDays(job.first_seen)}
    </span>
  );
  const closed = job.status === "closed" && (
    <span className="shrink-0 rounded border border-line px-1.5 text-[11px] text-faint">closed</span>
  );

  const primary = runOpen ? (
    <button
      type="button"
      onClick={() => onNavigate({ name: "run", id: runOpen.id })}
      className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md border border-line bg-elevated px-3 text-[13px] font-semibold text-ink transition-colors hover:border-raised hover:bg-raised sm:h-8"
    >
      <FileDoc width={14} height={14} className="text-muted" />
      Open run
    </button>
  ) : (
    <button
      type="button"
      onClick={() => onApply(job)}
      disabled={busy}
      title="Tailor a resume and cover letter for this job"
      className="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md bg-accent px-3 text-[13px] font-semibold text-app transition-[filter,transform] hover:brightness-110 active:scale-[0.97] disabled:opacity-60 sm:h-8"
    >
      {busy ? (
        <span className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />
      ) : (
        <Play width={12} height={12} />
      )}
      Prepare
    </button>
  );

  const actions = (
    <>
      <button
        type="button"
        onClick={() => onStatus(job, "interested")}
        aria-label={saved ? "Unsave" : "Save"}
        aria-pressed={saved}
        title={saved ? "Saved" : "Save for later"}
        className={
          "grid h-10 w-10 shrink-0 place-items-center rounded-md transition-colors sm:h-8 sm:w-8 " +
          (saved ? "text-accent-ink" : "text-faint hover:bg-elevated hover:text-muted")
        }
      >
        <Star width={17} height={17} fill={saved ? "currentColor" : "none"} />
      </button>
      {primary}
      <RowMenu
        label={`More actions for ${job.title}`}
        items={[
          ...(job.ref
            ? [{
                label: `Copy ${refLabel}`,
                onSelect: () => {
                  const ref = job.ref!;
                  copyText(ref).then((ok) =>
                    onCopied(ok ? `Copied ${refLabel} ${ref}.` : `${capitalize(refLabel)}: ${ref}`),
                  );
                },
              }]
            : []),
          ...(job.source && sourceAutopilot && job.run && job.autoapply !== "pending" && job.autoapply !== "applied"
          && job.user_status !== "applied" && job.user_status !== "ignored"
          && job.autoapply_step !== "submit-unconfirmed"
            ? [{
                label: "Apply with autopilot",
                onSelect: () => {
                  api.requestAutopilot(job.source!, job.job_id).then(
                    () => {
                      onCopied("Autopilot will apply when the documents are ready.");
                      onChanged();
                    },
                    () => onCopied("Couldn't ask autopilot to apply."),
                  );
                },
              }]
            : []),
          ...(job.source && job.autoapply === "pending"
            ? [{
                label: "Stop autopilot for this job",
                onSelect: () => {
                  api.stopAutoapply(job.source!, job.job_id).then(
                    () => {
                      onCopied(["Autopilot stopped.", hints.resend].filter(Boolean).join(" "));
                      onChanged();
                    },
                    () => onCopied("Couldn't stop autopilot for this job."),
                  );
                },
              }]
            : []),
          { label: "Mark applied", active: job.user_status === "applied", onSelect: () => onStatus(job, "applied") },
          { label: "Ignore", active: job.user_status === "ignored", onSelect: () => onStatus(job, "ignored") },
        ]}
      />
    </>
  );

  const jobUrl = safeHttpUrl(job.apply_url) ?? safeHttpUrl(job.url);

  return (
    <div
      className={
        "group flex items-center gap-2 border-b border-line-soft px-2 transition-colors hover:bg-elevated/40 sm:gap-3 sm:px-3 " +
        (job.user_status === "ignored" ? "row-ignored" : "")
      }
      style={{ height: narrow ? ROW_H_NARROW : ROW_H }}
    >
      <label
        className={"grid h-10 w-10 shrink-0 cursor-pointer place-items-center " + (narrow ? "self-start pt-1" : "")}
        title="Select to prepare several jobs at once"
      >
        <input
          type="checkbox"
          checked={!!selected[key]}
          onChange={() => onToggle(job)}
          aria-label={`Select ${job.title} at ${job.company_name}`}
          className="h-[18px] w-[18px] cursor-pointer accent-[var(--color-accent)]"
        />
      </label>

      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex min-w-0 items-center gap-2">
          {jobUrl ? (
            <a
              href={jobUrl}
              target="_blank"
              rel="noopener noreferrer"
              title={job.apply_url ? `${job.title} (open apply page)` : job.title}
              className="truncate text-[14px] font-medium text-ink hover:text-accent-ink hover:underline"
            >
              {job.title}
            </a>
          ) : (
            <span className="truncate text-[14px] font-medium text-ink" title={job.title}>
              {job.title}
            </span>
          )}
          {closed}
        </span>
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[13px] text-muted">
            {job.company_name}
            {job.location ? ` · ${job.location}` : ""}
          </span>
          {/* Phones: the board sits here, where it always fits. */}
          {narrow && <BoardBadge board={job.board} ready={job.autopilot_ready} />}
          {narrow && dueChip}
        </span>
        {narrow && (
          <span className="flex min-w-0 items-center gap-2 pt-1">
            <span className="flex min-w-0 items-center gap-2 overflow-hidden">
              {signal}
              {/* No room for the age next to a run status on phones. */}
              {!job.run && age}
            </span>
            <span className="ml-auto flex shrink-0 items-center gap-1">{actions}</span>
          </span>
        )}
      </div>

      {!narrow && (
        <>
          <span className="flex max-w-[220px] shrink-0 items-center gap-1 overflow-hidden">{signal}</span>
          <span className="flex shrink-0 items-center justify-end gap-2">
            <BoardBadge board={job.board} ready={job.autopilot_ready} />
            {age}
          </span>
          {actions}
        </>
      )}
    </div>
  );
}
