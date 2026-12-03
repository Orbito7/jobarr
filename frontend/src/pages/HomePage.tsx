// Home: where applications stand, who hasn't replied (mark a reply in a few taps),
// what needs the user now, and applications per week. All numbers come from
// /api/home; the range switch lives in the URL (?range=).
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useNarrow } from "../lib/useNarrow";
import { useQuery, type Navigate } from "../lib/router";
import { daysAgo } from "../lib/format";
import type { AppConfig, Application, HomeRange, HomeSummary } from "../lib/types";
import { HalfRing, type RingPart } from "../components/HalfRing";
import { SetupChecklist } from "../components/SetupChecklist";
import { ErrorState, Loading, PageHeader, UndoToast } from "../components/ui";
import { ChevronRight, Search } from "../components/icons";

const RANGE_LABEL: Record<HomeRange, string> = { week: "Week", month: "Month", all: "All time" };
const STATUS: Record<string, { label: string; color: string }> = {
  applied: { label: "No reply yet", color: "#4a505b" },
  rejected: { label: "Rejected", color: "var(--color-flag)" },
  OA: { label: "OA", color: "var(--color-accent)" },
  interview: { label: "Interview", color: "var(--color-warn)" },
  offer: { label: "Offer", color: "var(--color-good)" },
  ghosted: { label: "Ghosted", color: "#33373f" },
  withdrew: { label: "Withdrew", color: "color-mix(in srgb, var(--color-muted) 70%, var(--color-line))" },
  declined: { label: "Declined offer", color: "color-mix(in srgb, var(--color-good) 55%, var(--color-line))" },
  closed: { label: "Posting closed", color: "color-mix(in srgb, var(--color-faint) 30%, var(--color-line))" },
};
const OPTIONAL_STATUSES = new Set(["ghosted", "withdrew", "declined", "closed"]);
const REPLIES = [
  { status: "rejected", label: "Rejected", hover: "hover:border-flag/45 hover:bg-flag-soft hover:text-flag-ink" },
  { status: "OA", label: "OA", hover: "hover:border-accent/45 hover:bg-accent-soft hover:text-accent-ink" },
  { status: "interview", label: "Interview", hover: "hover:border-warn/45 hover:bg-warn-soft hover:text-warn-ink" },
  { status: "offer", label: "Offer", hover: "hover:border-good/45 hover:bg-good-soft hover:text-good-ink" },
  { status: "ghosted", label: "Ghosted", hover: "hover:border-muted/45 hover:bg-elevated hover:text-ink" },
];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function parseRange(v: string | null): HomeRange {
  return v === "week" || v === "month" ? v : "all";
}

function rangePhrase(s: HomeSummary): string {
  if (s.range === "week") return "in the last 7 days";
  if (s.range === "month") return "in the last 30 days";
  if (!s.since) return "so far";
  const [y, m] = s.since.split("-").map(Number);
  return `since ${MONTHS[m - 1]} ${y}`;
}

interface Toast {
  text: string;
  eventId: number | null;
  error?: boolean;
}

export function HomePage({ config, onNavigate }: { config: AppConfig; onNavigate: Navigate }) {
  const range = parseRange(useQuery().get("range"));
  const res = useAsync((signal) => api.home(range, signal), [range]);
  const setup = useAsync((signal) => api.setup(signal), []);
  const narrow = useNarrow(1023);
  const [toast, setToast] = useState<Toast | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(toastTimer.current), []);

  function showToast(t: Toast) {
    window.clearTimeout(toastTimer.current);
    setToast(t);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  }

  async function undo() {
    if (!toast?.eventId) return;
    const id = toast.eventId;
    setToast(null);
    try {
      await api.undoEvent(id);
      res.reload();
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "Undo failed.", eventId: null, error: true });
    }
  }

  const s = res.data;
  if (!s) {
    return (
      <div className="flex flex-1 flex-col">
        {res.loading && <Loading label="Loading Home" />}
        {res.error && <ErrorState message={res.error} onRetry={res.reload} />}
      </div>
    );
  }

  const header = (
    <PageHeader
      title="Home"
      aside={
      <div role="group" aria-label="Time range" className="inline-flex gap-0.5 rounded-md border border-line bg-elevated p-0.5">
        {(["week", "month", "all"] as HomeRange[]).map((r) => (
          <button
            key={r}
            type="button"
            aria-pressed={r === range}
            onClick={() => onNavigate({ name: "home" }, r === "all" ? undefined : { query: { range: r } })}
            className={
              "h-8 rounded px-3 text-[13px] font-medium transition-colors lg:h-[26px] lg:px-2.5 lg:text-[12px] " +
              (r === range ? "bg-raised text-ink shadow-[0_1px_2px_rgba(0,0,0,0.35)]" : "text-muted hover:text-ink")
            }
          >
            {RANGE_LABEL[r]}
          </button>
        ))}
      </div>
      }
    />
  );

  const h = s.headline;
  const pct = h.applications ? Math.round((h.heard_back / h.applications) * 100) : 0;
  const lede = (
    <p className="tnum max-w-[62ch] text-pretty text-[15px] leading-relaxed text-muted">
      {h.applications === 0 ? (
        s.range === "all" ? "No applications sent yet." : `No applications sent ${rangePhrase(s)}.`
      ) : (
        <>
          <b className="font-semibold text-ink">{h.applications}</b> application{h.applications === 1 ? "" : "s"}{" "}
          {rangePhrase(s)}. <b className="font-semibold text-ink">{h.heard_back}</b> heard back ({pct}%), and{" "}
          <b className="font-semibold text-ink">{h.interviews}</b> reached an interview.
        </>
      )}
      {s.range !== "week" && h.this_week > 0 && (
        <span className="whitespace-nowrap font-medium text-good-ink"> +{h.this_week} this week</span>
      )}
    </p>
  );

  const stand = <WhereTheyStand s={s} onNavigate={onNavigate} />;
  const heard = (
    <HeardBack
      waiting={s.waiting}
      onNavigate={onNavigate}
      onMarked={(a, status, eventId) => {
        res.reload();
        showToast({ text: `${a.company || a.role} marked ${status.toLowerCase()}`, eventId });
      }}
      onError={(msg) => showToast({ text: msg, eventId: null, error: true })}
    />
  );
  // the setup card asks for the details itself: no second row for the same thing
  const showingSetup = !!setup.data && !setup.data.complete;
  const todo = <ToDo s={s} errors={config.plugin_errors} needsDetails={!config.profile_complete && !showingSetup} onNavigate={onNavigate} />;
  const weeks = <Weeks weeks={s.weeks} />;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-4 px-4 py-5 sm:py-8">
      {header}
      <SetupChecklist onNavigate={onNavigate} setup={setup.data} />
      {lede}
      {narrow ? (
        <>
          {stand}
          {heard}
          {todo}
          {weeks}
        </>
      ) : (
        <div className="grid grid-cols-2 items-start gap-4">
          <div className="flex min-w-0 flex-col gap-4">
            {stand}
            {weeks}
          </div>
          <div className="flex min-w-0 flex-col gap-4">
            {todo}
            {heard}
          </div>
        </div>
      )}
      {toast && <UndoToast text={toast.text} error={toast.error} onUndo={toast.eventId ? undo : undefined} />}
    </div>
  );
}

function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-lg border border-line bg-surface p-4">
      <h2 className="mb-3 flex items-baseline gap-2 text-[14px] font-semibold text-ink">
        {title}
        {aside !== undefined && <span className="tnum text-[12px] font-normal text-faint">{aside}</span>}
      </h2>
      {children}
    </section>
  );
}

function WhereTheyStand({ s, onNavigate }: { s: HomeSummary; onNavigate: Navigate }) {
  const total = s.headline.applications;
  const parts: RingPart[] = s.statuses
    .filter((x) => !(OPTIONAL_STATUSES.has(x.status) && x.count === 0))
    .map((x) => ({
      key: x.status,
      label: STATUS[x.status]?.label ?? x.status,
      count: x.count,
      color: STATUS[x.status]?.color ?? "#4a505b",
    }));
  return (
    <Section title="Where they stand" aside={rangePhrase(s)}>
      <div className="mb-3 mt-0.5">
        <HalfRing parts={parts} total={total} label="applied" />
      </div>
      <div className="flex flex-col">
        {parts.map((p) => (
          <button
            key={p.key}
            type="button"
            onClick={() => onNavigate({ name: "tracker" }, { query: { status: p.key } })}
            title={`Open Tracker: ${p.label}`}
            className={
              "tnum -mx-2 flex min-h-10 items-center gap-2.5 rounded-md px-2 text-[13px] text-muted transition-colors hover:bg-elevated hover:text-ink lg:min-h-[34px] " +
              (p.count ? "" : "opacity-55")
            }
          >
            <i className="h-2 w-2 shrink-0 rounded-[2px]" style={{ background: p.color }} />
            <span className="flex-1 text-left">{p.label}</span>
            <span className="min-w-[2ch] text-right font-medium text-ink">{p.count}</span>
            <span className="w-[4ch] text-right text-faint">{total ? Math.round((p.count / total) * 100) : 0}%</span>
          </button>
        ))}
      </div>
    </Section>
  );
}

function HeardBack({
  waiting,
  onNavigate,
  onMarked,
  onError,
}: {
  waiting: HomeSummary["waiting"];
  onNavigate: Navigate;
  onMarked: (a: Application, statusLabel: string, eventId: number | null) => void;
  onError: (msg: string) => void;
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Application[] | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const term = q.trim();

  useEffect(() => {
    if (!term) {
      setHits(null);
      return;
    }
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      api
        .searchApplications(term, ctrl.signal)
        .then((r) => {
          setHits(r.applications);
          setOpen(r.applications.length === 1 ? r.applications[0].id : null);
        })
        .catch(() => {
          if (!ctrl.signal.aborted) setHits([]);
        });
    }, 150);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [term]);

  async function mark(a: Application, status: string, label: string) {
    setBusy(true);
    try {
      const r = await api.updateApplication(a.id, { status, via: "home" });
      setQ("");
      setOpen(null);
      onMarked(a, label, r.event_id);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Couldn't save that.");
    } finally {
      setBusy(false);
    }
  }

  const list = hits ?? waiting.rows;
  const aside = term ? (hits === null ? "…" : `${hits.length} match${hits.length === 1 ? "" : "es"}`) : `${waiting.total} waiting`;

  return (
    <Section title="Heard back?" aside={aside}>
      <label className="flex h-11 items-center gap-2 rounded-lg border border-line bg-elevated px-3 transition-[border-color,box-shadow] focus-within:border-accent focus-within:shadow-[0_0_0_3px_rgba(75,144,214,0.15)] lg:h-10">
        <Search width={16} height={16} className="shrink-0 text-faint" />
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Company from the email"
          aria-label="Find an application"
          autoComplete="off"
          className="min-w-0 flex-1 bg-transparent text-[16px] text-ink placeholder:text-faint focus:outline-none lg:text-[14px]"
        />
      </label>
      {list.length === 0 ? (
        <p className="mb-0.5 mt-3 text-[13px] text-faint">
          {term ? (hits === null ? "Searching…" : `Nothing matches “${term}”.`) : "Nobody to hear back from yet."}
        </p>
      ) : (
        <ul className="mt-2.5">
          {list.map((a) => {
            const isOpen = open === a.id;
            const age = daysAgo(a.applied_at);
            const ago = age === null ? "" : age <= 0 ? "today" : age === 1 ? "yesterday" : `${age} days ago`;
            const label = STATUS[a.status]?.label.toLowerCase();
            return (
              <li key={a.id} className="border-t border-line-soft first:border-t-0">
                <button
                  type="button"
                  onClick={() => setOpen(isOpen ? null : a.id)}
                  aria-expanded={isOpen}
                  className="flex min-h-12 w-full items-center gap-2.5 py-1.5 text-left"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] text-ink">
                      {a.company} <span className="text-muted">· {a.role}</span>
                    </span>
                    <span className={"block text-[12px] " + (age !== null && age >= 45 && a.status === "applied" ? "text-warn-ink" : "text-faint")}>
                      Applied {ago}
                      {a.status !== "applied" && label ? ` · now ${label}` : ""}
                    </span>
                  </span>
                  <ChevronRight
                    width={16}
                    height={16}
                    className={"shrink-0 text-faint transition-transform duration-200 " + (isOpen ? "rotate-90" : "")}
                  />
                </button>
                {isOpen && (
                  <div className="grid grid-cols-3 gap-1.5 lg:grid-cols-5 pb-3">
                    {REPLIES.map((r) => (
                      <button
                        key={r.status}
                        type="button"
                        disabled={busy || a.status === r.status}
                        onClick={() => mark(a, r.status, r.label)}
                        className={
                          "h-10 rounded-md border border-line bg-elevated px-1 text-[14px] font-medium text-muted transition-colors disabled:opacity-50 lg:h-8 lg:text-[13px] " +
                          r.hover
                        }
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {!term && waiting.total > waiting.rows.length && (
        <button
          type="button"
          onClick={() => onNavigate({ name: "tracker" }, { query: { status: "applied" } })}
          className="mt-1.5 min-h-10 text-[12px] text-accent-ink hover:underline lg:min-h-0"
        >
          See all {waiting.total} waiting in Tracker
        </button>
      )}
    </Section>
  );
}

interface TodoRow {
  key: string;
  tag: string;
  tone: string;
  title: ReactNode;
  meta: string;
  go: () => void;
}

const TONE: Record<string, string> = {
  warn: "border-warn/40 bg-warn-soft text-warn-ink",
  good: "border-good/40 bg-good-soft text-good-ink",
  acc: "border-accent/40 bg-accent-soft text-accent-ink",
  idle: "border-line bg-elevated text-muted",
};

function ToDo({ s, errors, needsDetails, onNavigate }: { s: HomeSummary; errors: AppConfig["plugin_errors"]; needsDetails: boolean; onNavigate: Navigate }) {
  const t = s.todo;
  const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);
  const rows: TodoRow[] = [
    ...(needsDetails
      ? [
          {
            key: "details",
            tag: "Details",
            tone: "warn" as const,
            title: <span className="text-ink">Add your details</span>,
            meta: "",
            go: () => onNavigate({ name: "profile-details" }),
          },
        ]
      : []),
    ...errors.map((e) => ({
      key: `plugin-${e.name}`,
      tag: "Plug-in",
      tone: "warn" as const,
      title: <span className="text-ink">A plug-in didn't load: {e.name}. {e.reason}</span>,
      meta: "",
      go: () => onNavigate({ name: "settings" }),
    })),
    ...t.needs_answers.map((n) => ({
      key: `answer-${n.run_id}`,
      tag: "Answer",
      tone: "warn",
      title: (
        <>
          <span className="text-ink">{n.organization}</span> {n.title}
        </>
      ),
      meta: "Questions to answer before it can be sent",
      go: () => onNavigate({ name: "run", id: n.run_id }),
    })),
  ];
  if (t.ready)
    rows.push({
      key: "ready",
      tag: "Ready",
      tone: "good",
      title: (
        <>
          <span className="text-ink">
            {t.ready} {plural(t.ready, "application", "applications")}
          </span>{" "}
          ready
        </>
      ),
      meta: "On the Runs page",
      go: () => onNavigate({ name: "runs" }),
    });
  if (t.oa.length)
    rows.push({
      key: "oa",
      tag: "OA",
      tone: "acc",
      title: (
        <>
          <span className="text-ink">
            {t.oa.length} online {plural(t.oa.length, "assessment", "assessments")}
          </span>{" "}
          open
        </>
      ),
      meta: t.oa.map((x) => x.company).join(", "),
      go: () => onNavigate({ name: "tracker" }, { query: { status: "OA" } }),
    });
  if (t.interview.length)
    rows.push({
      key: "interview",
      tag: "Interview",
      tone: "warn",
      title: (
        <>
          <span className="text-ink">
            {t.interview.length} {plural(t.interview.length, "interview", "interviews")}
          </span>{" "}
          in progress
        </>
      ),
      meta: t.interview.map((x) => x.company).join(", "),
      go: () => onNavigate({ name: "tracker" }, { query: { status: "interview" } }),
    });
  if (t.held_up)
    rows.push({
      key: "held",
      tag: "Held up",
      tone: "warn",
      title: (
        <>
          <span className="text-ink">
            {t.held_up} {plural(t.held_up, "job", "jobs")}
          </span>{" "}
          held up
        </>
      ),
      meta: "Autopilot set them aside; the reason is on the Runs page",
      go: () => onNavigate({ name: "runs" }),
    });
  if (t.low_fit)
    rows.push({
      key: "low",
      tag: "Low fit",
      tone: "idle",
      title: (
        <>
          <span className="text-ink">
            {t.low_fit} {plural(t.low_fit, "skip", "skips")}
          </span>{" "}
          to look over
        </>
      ),
      meta: "Tailor anyway, or remove them",
      go: () => onNavigate({ name: "runs" }),
    });

  return (
    <Section title="To do" aside={rows.length || undefined}>
      {rows.length === 0 ? (
        <p className="mb-0.5 text-[13px] text-faint">Nothing needs you right now.</p>
      ) : (
        <ul>
          {rows.map((r) => (
            <li key={r.key} className="border-t border-line-soft first:border-t-0">
              <button type="button" onClick={r.go} className="group flex min-h-[52px] w-full items-center gap-3 py-1.5 text-left">
                <span
                  className={
                    "grid h-5 w-[72px] shrink-0 place-items-center rounded border text-[11px] font-semibold " + TONE[r.tone]
                  }
                >
                  {r.tag}
                </span>
                <span className="min-w-0 flex-1 text-[13px] text-muted group-hover:text-ink">
                  {r.title}
                  {r.meta && <span className="block truncate text-[12px] text-faint">{r.meta}</span>}
                </span>
                <ChevronRight width={16} height={16} className="shrink-0 text-faint" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function Weeks({ weeks }: { weeks: HomeSummary["weeks"] }) {
  const max = Math.max(1, ...weeks.map((w) => w.count));
  return (
    <Section title="Applied per week" aside="last 8 weeks">
      <div className="tnum flex h-[92px] items-end gap-1.5" role="img" aria-label={weeks.map((w) => `week of ${w.start}: ${w.count}`).join(", ")}>
        {weeks.map((w, i) => {
          const now = i === weeks.length - 1;
          return (
            <div key={w.start} className="flex h-full flex-1 flex-col items-center justify-end gap-1">
              <span className={"text-[11px] " + (now ? "font-semibold text-ink" : "text-faint")}>{w.count}</span>
              <div
                className={
                  "w-full max-w-[34px] rounded-t-[3px] rounded-b-[1px] border " +
                  (now ? "border-accent bg-accent" : "border-accent/35 bg-accent-soft")
                }
                style={{ height: `${Math.max(2, Math.round((w.count / max) * 64))}px` }}
              />
            </div>
          );
        })}
      </div>
      <div className="mt-1.5 flex gap-1.5">
        {weeks.map((w, i) => {
          const [, m, d] = w.start.split("-").map(Number);
          return (
            <span key={w.start} className="flex-1 whitespace-nowrap text-center text-[11px] text-faint">
              {i === weeks.length - 1 ? "this wk" : `${m}/${d}`}
            </span>
          );
        })}
      </div>
    </Section>
  );
}
