import { useCallback, useEffect, useRef, useState } from "react";
import type { AppConfig, RunDetailResponse } from "../lib/types";
import { api, ApiError, runFileUrl } from "../lib/api";
import type { Navigate } from "../lib/router";
import { Loading, ErrorState, Notice, CopyButton } from "../components/ui";
import { RunStatusPill } from "../components/RunStatusPill";
import { Blocks, parseSections } from "../components/Markdown";
import { Check, ChevronLeft, External, FileDoc } from "../components/icons";
import { safeHttpUrl } from "../lib/format";
import { formatWhen } from "./RunsPage";

const LOG_MS = 3000;
const REPREPARE_CONFIRM =
  "Prepare this job again from scratch? That's another ~15 minute run, and it adds a new tracker row.";

const btn =
  "inline-flex h-11 items-center justify-center gap-2 rounded-md border border-line bg-elevated px-4 text-[14px] font-medium text-ink transition-colors " +
  "hover:border-raised hover:bg-raised active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 sm:h-10 sm:text-[13px]";
const primaryBtn =
  "inline-flex h-11 items-center justify-center gap-2 rounded-md bg-accent px-4 text-[14px] font-semibold text-app transition-[filter,transform] " +
  "hover:brightness-110 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60 sm:h-10 sm:text-[13px]";

// Unsent answers and change request survive navigation and app switches;
// per-device only. Older drafts were a bare array of answers.
const draftKey = (id: number) => `jobhub:answers:${id}`;
type Draft = { answers: string[]; change: string };
function readDraft(id: number, n: number): Draft {
  const empty = Array.from({ length: n }, () => "");
  try {
    const v = JSON.parse(localStorage.getItem(draftKey(id)) ?? "null");
    const raw = Array.isArray(v) ? v : v && Array.isArray(v.answers) ? v.answers : [];
    const answers = raw.length === n ? raw.map((x: unknown) => (typeof x === "string" ? x : "")) : empty;
    const change = v && !Array.isArray(v) && typeof v.change === "string" ? v.change : "";
    return { answers, change };
  } catch {
    // storage unavailable or corrupt: start empty
  }
  return { answers: empty, change: "" };
}
function writeDraft(id: number, d: Draft) {
  try {
    if (d.answers.some((a) => a.trim()) || d.change.trim())
      localStorage.setItem(draftKey(id), JSON.stringify(d));
    else localStorage.removeItem(draftKey(id));
  } catch {
    // ignore: the draft is a convenience
  }
}

export function RunDetailPage({ id, config, onNavigate }: { id: number; config: AppConfig; onNavigate: Navigate }) {
  const [data, setData] = useState<RunDetailResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lines, setLines] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone: "info" | "error" } | null>(null);
  const [answers, setAnswers] = useState<string[]>([]);
  const [change, setChange] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [marked, setMarked] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const d = await api.run(id, signal);
        if (signal?.aborted) return;
        setData(d);
        setError(null);
      } catch (e) {
        if (signal?.aborted) return;
        setError(e instanceof ApiError ? e.message : "Something went wrong.");
      }
    },
    [id],
  );

  // Initial load + reset on route change.
  useEffect(() => {
    const ctrl = new AbortController();
    setData(null);
    setError(null);
    setLines([]);
    setNotice(null);
    setFormError(null);
    setBusy(false);
    setMarked(false);
    load(ctrl.signal);
    return () => ctrl.abort();
  }, [id, load]);

  const active = data?.run.status === "queued" || data?.run.status === "running";
  const questions = data?.result?.questions ?? [];
  useEffect(() => {
    const d = readDraft(id, questions.length);
    setAnswers(d.answers);
    setChange(d.change);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, questions.length]);

  // Live log while queued/running.
  useEffect(() => {
    if (!active) return;
    let live = true;
    let after = 0;
    let timer: number | undefined;
    const ctrl = new AbortController();
    const tick = async () => {
      try {
        const res = await api.runLog(id, after, ctrl.signal);
        if (!live) return;
        after = res.next;
        if (res.lines.length) setLines((l) => [...l, ...res.lines]);
        if (res.done) {
          // Refetch so the result appears; retry briefly if the worker's DB
          // write hasn't landed yet.
          for (let n = 0; n < 5 && live; n++) {
            const d = await api.run(id, ctrl.signal).catch(() => null);
            if (!live) return;
            if (d) {
              setData(d);
              if (d.run.status !== "queued" && d.run.status !== "running") return;
            }
            await new Promise((r) => window.setTimeout(r, 2000));
          }
          return;
        }
      } catch {
        if (!live) return;
      }
      timer = window.setTimeout(tick, LOG_MS);
    };
    tick();
    return () => {
      live = false;
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [id, active, load]);

  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);

  async function act(fn: () => Promise<{ run: { id: number } }>): Promise<boolean> {
    if (busy) return false;
    setBusy(true);
    setNotice(null);
    try {
      const res = await fn();
      onNavigate({ name: "run", id: res.run.id });
      return true;
    } catch (e) {
      setNotice(
        e instanceof ApiError
          ? { text: e.message, tone: e.status === 409 ? "info" : "error" }
          : { text: "Something went wrong.", tone: "error" },
      );
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.cancel(id);
      await load();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) await load();
      setNotice(
        e instanceof ApiError
          ? { text: e.message, tone: e.status === 409 ? "info" : "error" }
          : { text: "Something went wrong.", tone: "error" },
      );
    } finally {
      setBusy(false);
    }
  }

  function submitAnswers(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    if (!change.trim() && !answers.some((a) => a.trim())) {
      setFormError("Write what to change, or answer at least one question.");
      return;
    }
    setFormError(null);
    act(() => api.answer(id, answers, change)).then(
      (ok) => ok && writeDraft(id, { answers: [], change: "" }),
    );
  }

  function setAnswer(i: number, value: string) {
    const next = answers.map((v, j) => (j === i ? value : v));
    setAnswers(next);
    writeDraft(id, { answers: next, change });
  }

  function setChangeText(value: string) {
    setChange(value);
    writeDraft(id, { answers, change: value });
  }

  async function looksFine() {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.warningsOk(id);
      await load();
    } catch (e) {
      setNotice({ text: e instanceof ApiError ? e.message : "Couldn't mark it fine.", tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  async function markApplied() {
    const r = data?.run;
    if (!r?.job_ats || !r.job_company || !r.job_id || busy) return;
    setNotice(null);
    try {
      await api.setStatus(r.job_ats, r.job_company, r.job_id, "applied");
      setMarked(true);
    } catch (e) {
      setNotice({ text: e instanceof ApiError ? e.message : "Couldn't mark it applied.", tone: "error" });
    }
  }

  if (error && !data) return <ErrorState message={error} onRetry={() => load()} />;
  if (!data) return <Loading label="Loading run" />;

  const { run, result, can_rerun, can_answer, can_change, superseded_by } = data;
  // A failed revise keeps the previous result.json fields (so a retry can
  // reuse them), so its report_md is the earlier run's report, not its own.
  const previousReport = run.kind === "revise" && result?.status === "failed";
  const asking = can_answer && questions.length > 0;
  const runSource = config.sources.find((s) => s.key === run.source);
  const fromJob = !!(run.job_ats && run.job_company && run.job_id);
  const postingUrl = safeHttpUrl(result?.tracker_row?.["posting_id_or_url"]) ?? safeHttpUrl(run.posting_url);

  // Honest notes lead the result; the report's own question list is dropped
  // when the answer form below already shows the questions in full.
  const sections =
    typeof result?.report_md === "string" && result.report_md ? parseSections(result.report_md) : [];
  const honest = previousReport ? [] : sections.filter((s) => s.title && /honest/i.test(s.title));
  const rest = sections.filter(
    (s) => !honest.includes(s) && !(asking && s.title && /confirm/i.test(s.title)),
  );

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-4 py-5 sm:py-8">
      <button
        type="button"
        onClick={() => onNavigate({ name: "runs" })}
        className="-my-2 -ml-1 inline-flex h-10 items-center gap-1 self-start pr-2 text-[13px] text-muted hover:text-ink"
      >
        <ChevronLeft width={16} height={16} />
        Runs
      </button>

      <header className="flex flex-col gap-2">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-balance break-words text-[20px] font-semibold leading-snug tracking-tight text-ink">
              {run.title}
            </h1>
            <p className="mt-1 break-words text-[14px] text-muted">
              {run.company}
              <span className="text-faint">
                {" · "}
                {run.kind === "revise" ? "Revision, " : ""}
                {formatWhen(run.created_at)}
              </span>
            </p>
          </div>
          <span aria-live="polite">
            <RunStatusPill status={run.status} fit={run.fit} />
          </span>
        </div>
        {run.parent_id !== null && (
          <button
            type="button"
            onClick={() => onNavigate({ name: "run", id: run.parent_id as number })}
            className="self-start py-1 text-[13px] text-accent-ink hover:underline"
          >
            Revision of run {run.parent_id}
          </button>
        )}
        {superseded_by !== null && (
          <button
            type="button"
            onClick={() => onNavigate({ name: "run", id: superseded_by })}
            className="self-start py-1 text-[13px] text-accent-ink hover:underline"
          >
            Revised in run {superseded_by}
          </button>
        )}
      </header>

      {run.error && (
        <Notice tone="error">
          <span className="block font-semibold">The run stopped before finishing.</span>
          <span className="block">{run.error}</span>
          <span className="mt-1 block text-flag-ink/80">
            Open the log below for details{can_rerun ? ", then retry." : "."}
          </span>
        </Notice>
      )}
      {run.change_request && (
        <section className="flex flex-col gap-1 rounded-lg border border-line bg-surface px-4 py-3">
          <h2 className="text-[13px] font-semibold text-ink">You asked:</h2>
          <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed text-muted">
            {run.change_request}
          </p>
        </section>
      )}
      {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}
      {error && <Notice tone="error">{error}</Notice>}

      {active && (
        <section className="flex flex-col gap-3">
          <pre
            ref={logRef}
            className="h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-surface p-4 font-mono text-[12px] leading-relaxed text-muted"
          >
            {lines.length ? lines.join("\n") : "Waiting for output..."}
          </pre>
          {run.status === "queued" && (
            <button type="button" className={btn} disabled={busy} onClick={cancel}>
              {busy ? "Canceling..." : "Cancel"}
            </button>
          )}
        </section>
      )}

      {result?.status === "done" && Array.isArray(result.warnings) && result.warnings.length > 0 && (
        <Notice tone="warn">
          <span className="block text-[13px] font-semibold">Check before sending</span>
          <ul className="mt-1 list-disc pl-4">
            {result.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
          <span className="mt-2 flex items-center gap-3">
            {result.warnings_ok ? (
              <span className="font-semibold">Marked fine</span>
            ) : (
              <>
                <button type="button" className={btn} disabled={busy} onClick={looksFine}>
                  Looks fine
                </button>
                {runSource && <span>Autopilot won't apply this until you do.</span>}
              </>
            )}
          </span>
        </Notice>
      )}

      {result && (result.fit !== null || result.status === "done" || honest.length > 0) && (
        <section className="flex flex-col gap-5">
          {result.fit !== null && (
            <div className="flex items-baseline gap-3">
              <p className="tnum text-[28px] font-semibold leading-none tracking-tight text-ink">
                {result.fit}
                <span className="text-[16px] font-medium text-muted">/10</span>
              </p>
              <p className="text-[14px] text-muted">
                <span className="sr-only">Fit rating. </span>
                {result.verdict ?? "Fit"}
              </p>
            </div>
          )}

          {honest.map((s, i) => (
            <div
              key={i}
              className="flex flex-col gap-2 rounded-md border border-warn/30 bg-warn-soft px-4 py-3 text-[14px] leading-relaxed text-warn-ink"
            >
              <h2 className="text-[13px] font-semibold">{s.title}</h2>
              <Blocks blocks={s.blocks} />
            </div>
          ))}

          {result.status === "done" && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <a href={runFileUrl(id, "resume")} target="_blank" rel="noopener" className={btn}>
                <FileDoc width={16} height={16} className="text-muted" />
                Resume PDF
              </a>
              <a href={runFileUrl(id, "cover")} target="_blank" rel="noopener" className={btn}>
                <FileDoc width={16} height={16} className="text-muted" />
                Cover letter PDF
              </a>
            </div>
          )}
        </section>
      )}

      {can_change && (
        <form
          onSubmit={submitAnswers}
          className="flex flex-col gap-5 rounded-lg border border-line bg-surface p-4 sm:p-5"
        >
          <div className="flex flex-col gap-1">
            <h2 className="text-[16px] font-semibold text-ink">
              {asking ? "Confirm before sending" : "Ask for changes"}
            </h2>
            {asking && (
              <p className="text-pretty text-[13px] leading-relaxed text-muted">
                Answer what you can. Questions left blank stay as they are.
              </p>
            )}
            <p className="text-pretty text-[13px] leading-relaxed text-muted">
              Tell Claude what to change in this resume or cover letter, in your own words. A
              revision run (~15 min) updates both PDFs. If you already applied, the application
              you sent doesn't change.
            </p>
          </div>
          {asking &&
            questions.map((q, i) => (
              <label key={i} className="flex flex-col gap-2">
                <span className="text-pretty text-[14px] leading-relaxed text-ink">{q}</span>
                <textarea
                  rows={3}
                  value={answers[i] ?? ""}
                  onChange={(e) => setAnswer(i, e.target.value)}
                  className="w-full rounded-md border border-line bg-elevated p-3 text-[16px] text-ink focus:border-accent/60 focus:outline-none sm:text-[14px]"
                />
              </label>
            ))}
          <label className="flex flex-col gap-2">
            <span className="text-pretty text-[14px] leading-relaxed text-ink">What to change</span>
            <textarea
              rows={3}
              maxLength={4000}
              value={change}
              placeholder="e.g. Too much empty space at the bottom; add more from my projects."
              onChange={(e) => setChangeText(e.target.value)}
              className="w-full rounded-md border border-line bg-elevated p-3 text-[16px] text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:text-[14px]"
            />
          </label>
          {formError && (
            <p role="alert" className="text-[13px] text-flag-ink">
              {formError}
            </p>
          )}
          <button type="submit" className={primaryBtn} disabled={busy}>
            {busy ? "Queuing revision..." : "Update documents"}
          </button>
        </form>
      )}

      {result?.status === "done" && fromJob && (
        <section className="flex flex-col gap-3">
          <h2 className="text-[16px] font-semibold text-ink">
            {runSource?.hints.after_apply ? "After you apply" : "When you're ready"}
          </h2>
          <p className="text-pretty text-[13px] leading-relaxed text-muted">
            {runSource?.hints.after_apply ?? "Check both PDFs, then submit on the posting yourself."}
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {postingUrl && (
              <a href={postingUrl} target="_blank" rel="noopener noreferrer" className={btn}>
                Open posting
                <External width={15} height={15} className="text-muted" />
              </a>
            )}
            <button type="button" className={btn} onClick={markApplied} disabled={busy || marked}>
              {marked && <Check width={16} height={16} className="text-good" />}
              {marked ? "Marked applied" : "Mark applied"}
            </button>
          </div>
          {run.ref && (
            <div>
              <CopyButton text={run.ref} label={`Copy ${runSource?.hints.ref_label ?? "reference"}`} />
            </div>
          )}
        </section>
      )}

      {rest.length > 0 && (
        <section className="flex flex-col gap-4">
          <h2 className="text-[16px] font-semibold text-ink">
            {previousReport ? "Previous report" : "Report"}
          </h2>
          <div className="flex flex-col gap-5 text-[14px] leading-relaxed text-muted">
            {rest.map((s, i) => (
              <div key={i} className="flex flex-col gap-2">
                {s.title && <h3 className="text-[14px] font-semibold text-ink">{s.title}</h3>}
                <Blocks blocks={s.blocks} />
              </div>
            ))}
          </div>
        </section>
      )}

      {!active && <FinishedLog key={id} id={id} />}

      {can_rerun && (
        <button type="button" className={btn} disabled={busy} onClick={() => act(() => api.rerun(id))}>
          {run.status === "skipped" ? "Run anyway" : "Retry"}
        </button>
      )}
      {run.status === "done" && fromJob && run.kind === "apply" && superseded_by === null && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (!window.confirm(REPREPARE_CONFIRM)) return;
            act(() =>
              api.createRun({
                job: { ats: run.job_ats!, company: run.job_company!, job_id: run.job_id! },
                force: true,
              }),
            );
          }}
          className="self-center px-2 py-2 text-[13px] text-muted underline-offset-4 hover:text-ink hover:underline"
        >
          Prepare again from scratch
        </button>
      )}
    </div>
  );
}

// Log of a finished run, collapsed by default. Fetched once, on first expand;
// it's the main debugging aid for a failed run.
function FinishedLog({ id }: { id: number }) {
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
    <details onToggle={onToggle} className="rounded-lg border border-line bg-surface">
      <summary className="cursor-pointer select-none px-4 py-3 text-[14px] font-medium text-ink">
        Log
      </summary>
      <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words border-t border-line p-4 font-mono text-[11px] leading-relaxed text-muted">
        {error ?? (lines === null ? "Loading..." : lines.length ? lines.join("\n") : "No output.")}
      </pre>
    </details>
  );
}
