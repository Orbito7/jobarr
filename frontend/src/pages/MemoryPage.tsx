// Memory: the facts Claude uses on every application. Answers given on runs
// are cleaned into facts here; the user edits them when they change.
import { useEffect, useMemo, useRef, useState } from "react";
import type { MemoryFact, MemoryTidyStatus } from "../lib/types";
import type { Navigate } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { Loading, EmptyState, ErrorState, Notice } from "../components/ui";
import { Brain, Plus, Search } from "../components/icons";

const TOPIC_LABEL: Record<string, string> = {
  eligibility: "Eligibility & logistics",
  languages: "Languages & frameworks",
  cloud: "Cloud & DevOps",
  testing: "Testing & process",
  ai: "AI & ML",
  data: "Data & analytics",
  it: "IT support & hardware",
  answers: "Application answers",
  other: "Other",
  "letter-prefs": "Cover-letter preferences",
};
const TIDY_CONFIRM =
  "Tidy memory now?\n\n" +
  "Claude reads your facts and merges duplicates, shortens long ones, and archives outdated ones. " +
  "Nothing is deleted, and Undo puts everything back.\n\n" +
  "It uses a little of your Claude usage (one small call) and runs when no applications are running. " +
  "Facts you edited in the last 7 days are left alone.";
const topicLabel = (t: string) => TOPIC_LABEL[t] ?? t;
const day = (iso: string) => iso.slice(0, 10);
const errMsg = (e: unknown) => (e instanceof ApiError ? e.message : "Couldn't save. Check your connection and try again.");

type Sort = "topic" | "oldest";

const inputCls =
  "w-full rounded-md border border-line bg-surface p-3 text-[16px] leading-relaxed text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:text-[13px]";
const primaryBtn =
  "inline-flex h-10 items-center gap-1.5 rounded-md bg-accent px-4 text-[14px] font-semibold text-app transition-[filter] hover:brightness-110 disabled:opacity-60 sm:h-8 sm:text-[13px]";
const quietBtn =
  "inline-flex h-10 items-center rounded-md px-2.5 text-[13px] text-muted transition-colors hover:bg-elevated hover:text-ink sm:h-8";

export function MemoryPage({ onNavigate }: { onNavigate: Navigate }) {
  const res = useAsync((signal) => api.memory(signal), []);
  const [facts, setFacts] = useState<MemoryFact[] | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("topic");
  const [adding, setAdding] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [tidy, setTidy] = useState<MemoryTidyStatus | null>(null);
  const [tidyBusy, setTidyBusy] = useState(false);
  const [tidyError, setTidyError] = useState<string | null>(null);
  const [toast, setToast] = useState<MemoryFact | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (res.data) setFacts(res.data.facts);
  }, [res.data]);
  useEffect(() => () => window.clearTimeout(toastTimer.current), []);
  useEffect(() => {
    const ctl = new AbortController();
    api.memoryTidy(ctl.signal).then(setTidy, () => undefined);
    return () => ctl.abort();
  }, []);
  // a requested tidy is done by the worker when it is idle: look again until it has
  useEffect(() => {
    if (!tidy?.pending) return;
    const t = window.setInterval(() => {
      api.memoryTidy().then((s) => {
        setTidy(s);
        if (!s.pending) res.reload();
      }, () => undefined);
    }, 8000);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tidy?.pending]);

  async function tidyNow() {
    if (tidyBusy) return;
    if (!window.confirm(TIDY_CONFIRM)) return;
    setTidyBusy(true);
    setTidyError(null);
    try {
      setTidy(await api.memoryTidyNow());
    } catch (e) {
      setTidyError(errMsg(e));
    } finally {
      setTidyBusy(false);
    }
  }

  async function tidyUndo() {
    if (!tidy?.last || tidyBusy) return;
    setTidyBusy(true);
    setTidyError(null);
    try {
      setTidy(await api.memoryTidyUndo(tidy.last.id));
      res.reload();
    } catch (e) {
      setTidyError(errMsg(e));
    } finally {
      setTidyBusy(false);
    }
  }

  const topics = res.data?.topics ?? Object.keys(TOPIC_LABEL);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const list = (facts ?? []).filter((f) => !needle || f.fact.toLowerCase().includes(needle));
    if (sort === "oldest") return [...list].sort((a, b) => a.updated_at.localeCompare(b.updated_at) || a.id - b.id);
    return list;
  }, [facts, q, sort]);

  function toggle(id: number) {
    setSelected((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function stopSelecting() {
    setSelecting(false);
    setSelected(new Set());
  }

  function addToResume() {
    const chosen = (facts ?? []).filter((f) => selected.has(f.id));
    onNavigate(
      { name: "resume-edit" },
      { state: { factIds: chosen.map((f) => f.id), facts: chosen.map((f) => f.fact) } },
    );
  }

  if (res.error) return <ErrorState message={res.error} onRetry={res.reload} />;
  if (!facts) return <Loading label="Loading memory" />;

  // a text edit comes back as a new fact (the old wording is archived), so swap by the id edited
  const replace = (oldId: number, f: MemoryFact) =>
    setFacts((all) => (all ?? []).map((x) => (x.id === oldId ? f : x)));

  function archived(f: MemoryFact) {
    setFacts((all) => (all ?? []).filter((x) => x.id !== f.id));
    setToast(f);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 6000);
  }

  async function undo() {
    if (!toast) return;
    const f = toast;
    setToast(null);
    try {
      const r = await api.memoryRestore(f.id);
      setFacts((all) => [...(all ?? []), r.fact].sort((a, b) => a.id - b.id));
    } catch {
      res.reload();
    }
  }

  const groups: [string, MemoryFact[]][] =
    sort === "topic"
      ? topics
          .map((t) => [t, shown.filter((f) => f.topic === t)] as [string, MemoryFact[]])
          .filter(([, fs]) => fs.length > 0)
      : [["", shown]];

  return (
    <div className={"flex flex-col gap-4 " + (selecting ? "pb-24" : "")}>
      <p className="text-pretty text-[14px] text-muted">Facts Claude uses on every application. Edit them when they change.</p>

      <div className="flex flex-wrap items-center gap-2">
        <label className="relative min-w-0 flex-1 basis-full sm:basis-auto">
          <span className="sr-only">Search facts</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-faint" />
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search facts"
            className="h-10 w-full rounded-md border border-line bg-surface pl-9 pr-3 text-[16px] text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:h-8 sm:text-[13px]"
          />
        </label>
        <div role="group" aria-label="Sort" className="flex rounded-md border border-line p-0.5">
          {(["topic", "oldest"] as Sort[]).map((s) => (
            <button
              key={s}
              type="button"
              aria-pressed={sort === s}
              onClick={() => setSort(s)}
              className={
                "h-9 rounded px-2.5 text-[13px] font-medium transition-colors sm:h-7 sm:text-[12px] " +
                (sort === s ? "bg-elevated text-ink" : "text-muted hover:text-ink")
              }
            >
              {s === "topic" ? "By topic" : "Oldest updated first"}
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-pressed={selecting}
          onClick={() => (selecting ? stopSelecting() : setSelecting(true))}
          disabled={facts.length === 0}
          className={quietBtn + " border border-line"}
        >
          {selecting ? "Done" : "Select"}
        </button>
        <button
          type="button"
          onClick={tidyNow}
          disabled={tidyBusy || tidy?.pending === true || facts.length < 2}
          className={quietBtn + " border border-line"}
        >
          {tidy?.pending ? "Tidy queued" : "Tidy now"}
        </button>
        <button type="button" onClick={() => setAdding(true)} disabled={adding || selecting} className={primaryBtn}>
          <Plus width={14} height={14} />
          Add fact
        </button>
      </div>

      {(tidy?.last || tidy?.pending || tidy?.error || tidyError) && (
        <div className="flex flex-col gap-1 text-[12px] text-muted" aria-live="polite">
          {tidy?.pending && <p>Tidy requested. It runs when no applications are running.</p>}
          {tidy?.last && (
            <p className="tnum">
              Last tidied {day(tidy.last.created_at)} ·{" "}
              {[
                `${tidy.last.merged} merged`,
                tidy.last.rewritten > 0 ? `${tidy.last.rewritten} shortened` : "",
                `${tidy.last.archived} archived`,
              ]
                .filter(Boolean)
                .join(", ")}{" "}
              ·{" "}
              <button type="button" onClick={tidyUndo} disabled={tidyBusy} className="font-semibold text-accent-ink hover:underline">
                Undo
              </button>
            </p>
          )}
          {tidy?.error && !tidy.pending && <p>The last tidy changed nothing: {tidy.error}</p>}
          {tidyError && <Notice tone="error">{tidyError}</Notice>}
        </div>
      )}

      {adding && (
        <AddForm
          topics={topics}
          onCancel={() => setAdding(false)}
          onAdded={(f) => {
            setFacts((all) => (all?.some((x) => x.id === f.id) ? all : [...(all ?? []), f]));
            setAdding(false);
          }}
        />
      )}

      {facts.length === 0 ? (
        <EmptyState
          icon={<Brain width={24} height={24} />}
          title="No facts yet"
          hint="Answers you give on runs are saved here."
        />
      ) : shown.length === 0 ? (
        <EmptyState title="No matching facts" hint="Try a different search." />
      ) : (
        groups.map(([topic, fs]) => (
          <section key={topic || "all"} className="flex flex-col gap-1">
            {topic && (
              <h2 className="text-[12px] font-semibold uppercase tracking-wide text-faint">{topicLabel(topic)}</h2>
            )}
            <ul className="flex flex-col divide-y divide-line-soft border-y border-line-soft">
              {fs.map((f) => (
                <FactRow
                  key={f.id}
                  fact={f}
                  topics={topics}
                  showTopic={sort === "oldest"}
                  onNavigate={onNavigate}
                  onSaved={(nf) => replace(f.id, nf)}
                  onArchived={() => archived(f)}
                  selecting={selecting}
                  checked={selected.has(f.id)}
                  onToggle={() => toggle(f.id)}
                />
              ))}
            </ul>
          </section>
        ))
      )}

      {selecting && (
        <div className="fixed inset-x-0 bottom-[var(--bottom-bar)] z-30 border-t border-line bg-surface/95 backdrop-blur-md md:left-[200px]">
          <div className="mx-auto flex max-w-3xl items-center gap-3 px-4 py-3" aria-live="polite">
            <p className="min-w-0 flex-1 text-[14px] text-ink">{selected.size} selected</p>
            <button
              type="button"
              onClick={addToResume}
              disabled={selected.size === 0}
              className="inline-flex h-11 items-center justify-center rounded-md bg-accent px-5 text-[14px] font-semibold text-app transition-[filter,transform] hover:brightness-110 active:scale-[0.98] disabled:opacity-50"
            >
              Add to resume
            </button>
          </div>
        </div>
      )}

      {toast && (
        <div
          role="status"
          className="fixed bottom-[calc(var(--bottom-nav)+12px)] left-1/2 z-50 flex -translate-x-1/2 items-center gap-3 rounded-lg border border-line bg-elevated px-4 py-2 text-[13px] text-ink shadow-lg md:bottom-6"
        >
          Archived
          <button type="button" onClick={undo} className="font-semibold text-accent-ink hover:underline">
            Undo
          </button>
        </div>
      )}
    </div>
  );
}

function SourceLabel({ source, onNavigate }: { source: string; onNavigate: Navigate }) {
  const m = /^answer:(\d+)$/.exec(source);
  if (!m) return <>{source}</>;
  const id = Number(m[1]);
  return (
    <button type="button" onClick={() => onNavigate({ name: "run", id })} className="text-accent-ink hover:underline">
      from run #{id}
    </button>
  );
}

function FactRow({
  fact,
  topics,
  showTopic,
  onNavigate,
  onSaved,
  onArchived,
  selecting,
  checked,
  onToggle,
}: {
  fact: MemoryFact;
  topics: string[];
  showTopic: boolean;
  onNavigate: Navigate;
  onSaved: (f: MemoryFact) => void;
  onArchived: () => void;
  selecting: boolean;
  checked: boolean;
  onToggle: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(fact.fact);
  const [topic, setTopic] = useState(fact.topic);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function startEdit() {
    setText(fact.fact);
    setTopic(fact.topic);
    setError(null);
    setEditing(true);
  }

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.memoryUpdate(fact.id, { fact: text, topic });
      onSaved(r.fact);
      setEditing(false);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  async function archive() {
    if (busy) return;
    setBusy(true);
    try {
      await api.memoryArchive(fact.id);
      onArchived();
    } catch (e) {
      setError(errMsg(e));
      setBusy(false);
    }
  }

  if (selecting) {
    return (
      <li className="py-1">
        <label className="flex cursor-pointer items-start gap-3 rounded-md px-1 py-2 hover:bg-elevated/50">
          <input
            type="checkbox"
            checked={checked}
            onChange={onToggle}
            className="mt-1 h-4 w-4 shrink-0 accent-[var(--color-accent)]"
          />
          <span className="text-pretty text-[15px] leading-relaxed text-ink sm:text-[14px]">{fact.fact}</span>
        </label>
      </li>
    );
  }

  return (
    <li className="flex flex-col gap-2 py-3">
      {editing ? (
        <div className="flex flex-col gap-2">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            maxLength={400}
            aria-label="Fact"
            className={inputCls + " resize-y"}
          />
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              aria-label="Topic"
              className="h-10 rounded-md border border-line bg-surface px-2 text-[14px] text-ink sm:h-8 sm:text-[13px]"
            >
              {topics.map((t) => (
                <option key={t} value={t}>
                  {topicLabel(t)}
                </option>
              ))}
            </select>
            <span className="flex-1" />
            <button type="button" onClick={() => setEditing(false)} className={quietBtn}>
              Cancel
            </button>
            <button type="button" onClick={save} disabled={busy} className={primaryBtn}>
              Save
            </button>
          </div>
          {error && <Notice tone="error">{error}</Notice>}
        </div>
      ) : (
        <div className="flex flex-col gap-1.5 sm:flex-row sm:items-start sm:gap-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <p className="text-pretty text-[15px] leading-relaxed text-ink sm:text-[14px]">{fact.fact}</p>
            <p className="tnum text-[12px] text-muted">
              {showTopic && <>{topicLabel(fact.topic)} · </>}
              Added {day(fact.created_at)} · Updated {day(fact.updated_at)} ·{" "}
              <SourceLabel source={fact.source} onNavigate={onNavigate} />
            </p>
            {error && <Notice tone="error">{error}</Notice>}
          </div>
          <div className="flex shrink-0 gap-1 self-end sm:self-start">
            <button type="button" onClick={startEdit} className={quietBtn}>
              Edit
            </button>
            <button type="button" onClick={archive} disabled={busy} className={quietBtn}>
              Archive
            </button>
          </div>
        </div>
      )}
    </li>
  );
}

function AddForm({
  topics,
  onCancel,
  onAdded,
}: {
  topics: string[];
  onCancel: () => void;
  onAdded: (f: MemoryFact) => void;
}) {
  const [topic, setTopic] = useState(topics[0] ?? "other");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.memoryAdd(topic, text);
      onAdded(r.fact);
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-3">
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={3}
        maxLength={400}
        autoFocus
        aria-label="New fact"
        placeholder="e.g. Eligible to work in this country; available from May."
        className={inputCls + " resize-y"}
      />
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
          aria-label="Topic"
          className="h-10 rounded-md border border-line bg-surface px-2 text-[14px] text-ink sm:h-8 sm:text-[13px]"
        >
          {topics.map((t) => (
            <option key={t} value={t}>
              {topicLabel(t)}
            </option>
          ))}
        </select>
        <span className="flex-1" />
        <button type="button" onClick={onCancel} className={quietBtn}>
          Cancel
        </button>
        <button type="button" onClick={save} disabled={busy} className={primaryBtn}>
          Save fact
        </button>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
    </div>
  );
}
