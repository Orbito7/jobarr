import { useId, useMemo, useState, useEffect, useRef } from "react";
import type { AppConfig, Application } from "../lib/types";
import { api, ApiError, applicationsCsvUrl } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { useNarrow } from "../lib/useNarrow";
import { useQuery, type Navigate } from "../lib/router";
import { localDate, safeHttpUrl } from "../lib/format";
import { Chip, Loading, EmptyState, ErrorState, Notice, PageHeader, RowMenu, UndoToast } from "../components/ui";
import { Sort, External, Rows, ChevronRight } from "../components/icons";

type SortDir = "asc" | "desc";
type Col = "date" | "company" | "role" | "source" | "status" | "notes" | "fit_notes";

const COLS: { key: Col; label: string }[] = [
  { key: "date", label: "date" },
  { key: "company", label: "company" },
  { key: "role", label: "role" },
  { key: "source", label: "source" },
  { key: "status", label: "status" },
  { key: "notes", label: "notes" },
  { key: "fit_notes", label: "fit" },
];

/** The date a row shows and sorts by: when it was sent, else when it was made. */
const rowDate = (a: Application) => a.applied_at ?? a.created_at;

function cell(a: Application, col: Col): string {
  return col === "date" ? localDate(rowDate(a)) : String(a[col] ?? "");
}

export function TrackerPage({ config, onNavigate }: { config: AppConfig; onNavigate: Navigate }) {
  const query = useQuery();
  const status = query.get("status");
  const res = useAsync((signal) => api.applications(status, signal), [status]);

  const setStatus = (s: string | null) =>
    onNavigate({ name: "tracker" }, s === null ? undefined : { query: { status: s } });

  return (
    <div className="flex flex-1 flex-col">
      <div className="px-4 pt-5 pb-1 sm:pt-6">
        <PageHeader title="Tracker">Every application, from prepared to offer. Edit a status or note right in the table.</PageHeader>
      </div>
      {res.loading && !res.data && <Loading label="Reading tracker" />}
      {res.error && <ErrorState message={res.error} onRetry={res.reload} />}
      {res.data && (
        <TrackerTable
          rows={res.data.applications}
          statusValues={config.tracker.status_values}
          status={status}
          onStatus={setStatus}
          onNavigate={onNavigate}
        />
      )}
    </div>
  );
}

function TrackerTable({
  rows: initial,
  statusValues,
  status,
  onStatus,
  onNavigate,
}: {
  rows: Application[];
  statusValues: string[];
  status: string | null;
  onStatus: (s: string | null) => void;
  onNavigate: Navigate;
}) {
  // Local copy so inline edits can be optimistic. Edits go by row id.
  const [rows, setRows] = useState(initial);
  useEffect(() => setRows(initial), [initial]);

  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ col: Col; dir: SortDir }>({ col: "date", dir: "desc" });
  const [editing, setEditing] = useState<{ id: number; col: "status" | "notes" } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<{ text: string; eventId: number | null; error?: boolean } | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);
  // Removed rows by id, so Undo can put back the computed run_id and posting_url.
  const removedRef = useRef<Record<number, Application>>({});
  useEffect(() => () => window.clearTimeout(toastTimer.current), []);

  function showToast(t: { text: string; eventId: number | null; error?: boolean }) {
    window.clearTimeout(toastTimer.current);
    setToast(t);
    toastTimer.current = window.setTimeout(() => setToast(null), 5000);
  }

  async function remove(a: Application) {
    removedRef.current[a.id] = a;
    setRows((rs) => rs.filter((r) => r.id !== a.id));
    setError(null);
    try {
      const res = await api.removeApplication(a.id);
      showToast({ text: `Removed ${a.company || a.role || "application"}`, eventId: res.event_id });
    } catch (err) {
      setRows((rs) => [...rs, a]);
      setError(err instanceof ApiError ? err.message : "Remove failed.");
    }
  }

  async function undoRemove() {
    if (!toast?.eventId) return;
    const id = toast.eventId;
    setToast(null);
    try {
      const res = await api.undoEvent(id);
      const back = removedRef.current[res.application.id];
      setRows((rs) => [
        ...rs.filter((r) => r.id !== res.application.id),
        back
          ? { ...res.application, run_id: res.application.run_id ?? back.run_id, posting_url: res.application.posting_url ?? back.posting_url }
          : res.application,
      ]);
    } catch (err) {
      showToast({ text: err instanceof ApiError ? err.message : "Undo failed.", eventId: null, error: true });
    }
  }

  // The table needs ~1100px once the sidebar takes its share; below that the
  // compact rows keep status in view.
  const narrow = useNarrow(1099);

  const view = useMemo(() => {
    let out = rows;
    const q = query.trim().toLowerCase();
    if (q) {
      out = out.filter((a) =>
        [a.company, a.role, a.source, a.status, a.notes, a.fit_notes, a.posting_key ?? ""].some((v) =>
          v.toLowerCase().includes(q),
        ),
      );
    }
    const { col, dir } = sort;
    const key = (a: Application) => (col === "date" ? rowDate(a) : cell(a, col));
    return [...out].sort((a, b) => {
      const cmp = key(a).localeCompare(key(b), undefined, { numeric: true });
      return dir === "asc" ? cmp : -cmp;
    });
  }, [rows, query, sort]);

  function toggleSort(col: Col) {
    setSort((s) => (s.col === col ? { col, dir: s.dir === "asc" ? "desc" : "asc" } : { col, dir: "asc" }));
  }

  async function commit(id: number, col: "status" | "notes", value: string) {
    const prev = rows.find((r) => r.id === id);
    setEditing(null);
    if (!prev || value === prev[col]) return;
    setRows((rs) => rs.map((r) => (r.id === id ? { ...r, [col]: value } : r)));
    setError(null);
    try {
      const res = await api.updateApplication(id, { [col]: value });
      setRows((rs) =>
        rs.map((r) =>
          r.id === id
            ? { ...res.application, run_id: res.application.run_id ?? r.run_id, posting_url: res.application.posting_url ?? r.posting_url }
            : r,
        ),
      );
    } catch (err) {
      setRows((rs) => rs.map((r) => (r.id === id ? prev : r)));
      setError(err instanceof ApiError ? err.message : "Save failed.");
    }
  }

  const filters = (
    <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Status">
      <Chip active={status === null} onClick={() => onStatus(null)}>
        All
      </Chip>
      {statusValues.filter(Boolean).map((s) => (
        <Chip key={s} active={status === s} onClick={() => onStatus(status === s ? null : s)}>
          {s}
        </Chip>
      ))}
    </div>
  );

  return (
    <div className="flex flex-1 flex-col">
      <div className="sticky top-0 z-30 flex flex-col gap-3 border-b border-line bg-app/85 px-4 py-3 backdrop-blur-md">
        <div className="flex flex-wrap items-center gap-3">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter applications"
            aria-label="Filter applications"
            className="h-10 w-full min-w-0 rounded-md border border-line bg-surface px-3 text-[16px] text-ink sm:h-8 sm:w-64 sm:text-[13px] placeholder:text-faint focus:border-accent/60 focus:outline-none"
          />
          <span className="tnum whitespace-nowrap text-[13px] text-muted">
            {view.length === rows.length ? `${rows.length} applications` : `${view.length} of ${rows.length}`}
          </span>
          <a
            href={applicationsCsvUrl}
            download
            className="ml-auto inline-flex h-10 items-center rounded-md border border-line bg-elevated px-3 text-[13px] font-medium text-ink hover:border-raised hover:bg-raised sm:h-8 sm:text-[12px]"
          >
            Download CSV
          </a>
        </div>
        {filters}
        {error && (
          <div role="alert">
            <Notice tone="error">{error}</Notice>
          </div>
        )}
      </div>

      {rows.length === 0 ? (
        <EmptyState
          icon={<Rows width={26} height={26} />}
          title={status === null ? "No applications yet" : `No applications marked ${status}`}
          hint={
            status === null
              ? "Tailoring a job adds it here as prepared; applying moves it to applied."
              : "Pick another status above, or All."
          }
        />
      ) : narrow ? (
        <ul className="flex flex-col divide-y divide-line-soft px-4 py-1">
          {view.map((a) => (
            <li key={a.id}>
              <TrackerCard
                app={a}
                statusValues={statusValues}
                editingNotes={editing?.id === a.id && editing.col === "notes"}
                onEditNotes={() => setEditing({ id: a.id, col: "notes" })}
                onCommit={(col, v) => commit(a.id, col, v)}
                onCancel={() => setEditing(null)}
                onRemove={() => remove(a)}
                onOpenRun={a.run_id !== null ? () => onNavigate({ name: "run", id: a.run_id! }) : undefined}
              />
            </li>
          ))}
        </ul>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[13px]">
            <thead>
              <tr className="border-b border-line text-left">
                {COLS.map(({ key, label }) => {
                  const active = sort.col === key;
                  return (
                    <th
                      key={key}
                      aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}
                      className="whitespace-nowrap px-1 py-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-faint"
                    >
                      <button
                        type="button"
                        onClick={() => toggleSort(key)}
                        className="group inline-flex h-8 items-center gap-1 rounded-md px-2 uppercase tracking-[0.08em] hover:text-muted"
                      >
                        {label}
                        <Sort
                          width={12}
                          height={12}
                          className={active ? "text-accent-ink" : "text-transparent group-hover:text-faint"}
                        />
                      </button>
                    </th>
                  );
                })}
                <th className="px-3 py-2 text-[11px] font-semibold uppercase tracking-[0.08em] text-faint">links</th>
              </tr>
            </thead>
            <tbody>
              {view.map((a) => (
                <tr key={a.id} className="border-b border-line-soft transition-colors hover:bg-elevated/40">
                  {COLS.map(({ key }) => {
                    if (key === "status" || key === "notes") {
                      const isEditing = editing?.id === a.id && editing.col === key;
                      return (
                        <td key={key} className="whitespace-nowrap px-1 py-1">
                          {isEditing ? (
                            <CellEditor
                              initial={a[key]}
                              label={key}
                              isStatus={key === "status"}
                              statusValues={statusValues}
                              onCommit={(v) => commit(a.id, key, v)}
                              onCancel={() => setEditing(null)}
                            />
                          ) : (
                            <button
                              type="button"
                              onClick={() => setEditing({ id: a.id, col: key })}
                              aria-label={`Edit ${key}: ${a[key] || "empty"}`}
                              className="flex h-8 w-full min-w-[5rem] max-w-[22rem] cursor-text items-center truncate rounded-md px-2 text-left text-ink decoration-dotted decoration-line underline-offset-4 hover:bg-raised/60 hover:underline"
                            >
                              {key === "status" && a.status ? (
                                <StatusPill value={a.status} />
                              ) : (
                                <span className="truncate">{a[key] || <span className="text-faint">—</span>}</span>
                              )}
                            </button>
                          )}
                        </td>
                      );
                    }
                    const v = cell(a, key);
                    return (
                      <td
                        key={key}
                        title={key === "fit_notes" ? v : undefined}
                        className={
                          "whitespace-nowrap px-3 py-2.5 text-muted " +
                          (key === "fit_notes" ? "max-w-[18rem] truncate" : "") +
                          (key === "date" ? " tnum" : "")
                        }
                      >
                        {v || <span className="text-faint">—</span>}
                      </td>
                    );
                  })}
                  <td className="whitespace-nowrap py-1 pl-3 pr-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-3">
                        {(safeHttpUrl(a.posting_url) || a.run_id === null) && <PostingLink url={a.posting_url} />}
                        {a.run_id !== null && (
                          <button
                            type="button"
                            onClick={() => onNavigate({ name: "run", id: a.run_id! })}
                            aria-label={`Open the run for ${a.role || a.company || "this application"}`}
                            className="inline-flex items-center gap-1 text-accent-ink hover:underline"
                          >
                            run
                          </button>
                        )}
                      </span>
                      <RowMenu
                        label={`More for ${a.company || a.role}`}
                        items={[{ label: "Remove from Tracker", onSelect: () => remove(a) }]}
                      />
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > 0 && view.length === 0 && (
        <EmptyState title="No applications match your filter" hint="Clear the filter box to see all applications." />
      )}
      {toast && <UndoToast text={toast.text} error={toast.error} onUndo={toast.eventId ? undoRemove : undefined} />}
    </div>
  );
}

function PostingLink({ url }: { url: string | null }) {
  const href = safeHttpUrl(url);
  if (!href) return <span className="text-faint">—</span>;
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1 text-accent-ink hover:underline"
    >
      posting <External width={12} height={12} />
    </a>
  );
}

// Phone layout: a compact row per application. Status is always editable;
// tapping the row reveals notes, the fit summary, the posting link and the run link.
function TrackerCard({
  app,
  statusValues,
  editingNotes,
  onEditNotes,
  onCommit,
  onCancel,
  onRemove,
  onOpenRun,
}: {
  app: Application;
  statusValues: string[];
  editingNotes: boolean;
  onEditNotes: () => void;
  onCommit: (col: "status" | "notes", value: string) => void;
  onCancel: () => void;
  onRemove: () => void;
  onOpenRun?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const title = app.role || app.company || "Untitled";
  const detailsId = useId();

  return (
    <div className="py-1">
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={detailsId}
          className="flex min-h-12 min-w-0 flex-1 items-center gap-2 rounded-md py-1.5 pr-1 text-left"
        >
          <ChevronRight
            width={14}
            height={14}
            className={"shrink-0 text-faint transition-transform duration-150 " + (open ? "rotate-90" : "")}
          />
          <span className="min-w-0">
            <span className="block truncate text-[14px] font-medium text-ink">{title}</span>
            <span className="block truncate text-[12px] text-muted">
              {app.role ? app.company : ""}
              <span className="tnum text-faint">
                {app.role ? " · " : ""}
                {localDate(rowDate(app))}
              </span>
              {app.notes && !open && <span className="text-faint"> · note</span>}
            </span>
          </span>
        </button>
        <select
          value={app.status}
          onChange={(e) => onCommit("status", e.target.value)}
          aria-label={`Status: ${title}`}
          className="h-10 w-[7.5rem] shrink-0 rounded-md border border-line bg-elevated px-2 text-[16px] text-ink focus:border-accent/60 focus:outline-none"
        >
          {statusValues.map((v) => (
            <option key={v} value={v}>
              {v || "—"}
            </option>
          ))}
        </select>
      </div>

      {open && (
        <div id={detailsId} className="flex flex-col gap-3 pb-3 pl-6 pt-1">
          <div className="flex flex-col gap-1">
            <span className="text-[12px] text-muted">Notes</span>
            {editingNotes ? (
              <CellEditor
                initial={app.notes}
                label="notes"
                large
                isStatus={false}
                statusValues={statusValues}
                onCommit={(v) => onCommit("notes", v)}
                onCancel={onCancel}
              />
            ) : (
              <button
                type="button"
                onClick={onEditNotes}
                className="min-h-10 break-words rounded-md border border-dashed border-line px-3 py-2 text-left text-[14px] text-ink"
              >
                {app.notes || <span className="text-faint">Add notes</span>}
              </button>
            )}
          </div>
          {app.fit_notes && (
            <div className="flex flex-col gap-1">
              <span className="text-[12px] text-muted">Fit</span>
              <p className="break-words text-[13px] text-muted">{app.fit_notes}</p>
            </div>
          )}
          {app.source && <span className="text-[13px] text-faint">{app.source}</span>}
          {(safeHttpUrl(app.posting_url) || onOpenRun) && (
            <div className="flex flex-wrap items-center gap-4 text-[13px]">
              {safeHttpUrl(app.posting_url) && <PostingLink url={app.posting_url} />}
              {onOpenRun && (
                <button
                  type="button"
                  onClick={onOpenRun}
                  aria-label={`Open the run for ${title}`}
                  className="inline-flex items-center gap-1 text-accent-ink hover:underline"
                >
                  Open run
                </button>
              )}
            </div>
          )}
          <button
            type="button"
            onClick={onRemove}
            className="self-start rounded-md border border-line px-3 py-2 text-[13px] font-medium text-flag-ink hover:bg-elevated"
          >
            Remove from Tracker
          </button>
        </div>
      )}
    </div>
  );
}

function StatusPill({ value }: { value: string }) {
  const tone: Record<string, string> = {
    prepared: "border-accent/40 bg-accent-soft text-accent-ink",
    applied: "border-good/40 bg-good-soft text-good-ink",
    OA: "border-warn/40 bg-warn-soft text-warn-ink",
    interview: "border-warn/40 bg-warn-soft text-warn-ink",
    offer: "border-good/40 bg-good-soft text-good-ink",
    rejected: "border-flag/40 bg-flag-soft text-flag-ink",
    ghosted: "border-line bg-elevated text-ink",
    withdrew: "border-line bg-elevated text-muted",
    closed: "border-line bg-elevated text-faint",
    declined: "border-good/25 bg-elevated text-good-ink",
  };
  return (
    <span
      className={
        "inline-flex h-5 items-center rounded border px-1.5 text-[11px] font-semibold " +
        (tone[value] || "border-line bg-elevated text-muted")
      }
    >
      {value}
    </span>
  );
}

function CellEditor({
  initial,
  label,
  large,
  isStatus,
  statusValues,
  onCommit,
  onCancel,
}: {
  initial: string;
  label: string;
  large?: boolean;
  isStatus: boolean;
  statusValues: string[];
  onCommit: (v: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(initial);
  const ref = useRef<HTMLInputElement>(null);

  useEffect(() => {
    ref.current?.focus();
    ref.current?.select();
  }, []);

  const cls =
    "w-full min-w-[7rem] rounded border border-accent/60 bg-app px-2 text-ink focus:outline-none " +
    (large ? "h-10 text-[16px]" : "h-8 text-[13px]");

  if (isStatus) {
    return (
      <select
        autoFocus
        aria-label={label}
        value={value}
        onChange={(e) => onCommit(e.target.value)}
        onBlur={() => onCommit(value)}
        onKeyDown={(e) => e.key === "Escape" && onCancel()}
        className={cls}
      >
        {statusValues.map((v) => (
          <option key={v} value={v}>
            {v || "—"}
          </option>
        ))}
      </select>
    );
  }

  return (
    <input
      ref={ref}
      aria-label={label}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => onCommit(value)}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          onCommit(value);
        } else if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      }}
      className={cls}
    />
  );
}
