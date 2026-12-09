import { useCallback, useEffect, useState } from "react";
import type { AppConfig, RunDetailResponse } from "../lib/types";
import { api, ApiError, runFileUrl } from "../lib/api";
import type { Navigate } from "../lib/router";
import { Loading, ErrorState, Notice, CopyButton, UndoToast, quietBtn } from "../components/ui";
import { RunStatusPill } from "../components/RunStatusPill";
import { Blocks, parseSections } from "../components/Markdown";
import { ChevronLeft, FileDoc } from "../components/icons";
import { safeHttpUrl } from "../lib/format";
import { bumpCounts } from "../lib/useCounts";
import { runPollMs } from "../lib/progress";
import { canRemoveRun } from "../lib/runsBoard";
import { usePolling } from "../lib/usePolling";
import { NextCard } from "../components/RunNextCard";
import { RunJdEditor } from "../components/RunJdEditor";
import {
  ApplicationAnswersFold,
  btn,
  FinishedLog,
  Fold,
  LiveLog,
  fieldCls,
  primaryBtn,
  useApplicationAnswers,
} from "../components/RunParts";

function formatWhen(ts: string): string {
  const t = Date.parse(ts);
  if (Number.isNaN(t)) return ts.slice(0, 16);
  const mins = Math.floor((Date.now() - t) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const LOG_MS = 3000;
const REPREPARE_CONFIRM =
  "Prepare this job again from scratch? That's another ~15 minute run, and it adds a new tracker row.";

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
  const [requested, setRequested] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retried, setRetried] = useState(false);
  const [heldError, setHeldError] = useState<string | null>(null);
  const [editingJd, setEditingJd] = useState(false);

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
    setRequested(false);
    setRetried(false);
    setHeldError(null);
    setEditingJd(false);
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

  // Live: refetch every 3 s while the run or autopilot's apply is moving (writing answers, queued,
  // applying), slowly while autopilot waits, and not at all once everything is terminal. Pauses
  // while the tab is hidden. Quiet: a failed fetch backs off and keeps what is on screen, and an
  // unchanged reply keeps the same object, so open editors and forms are left alone.
  const pollDelay = runPollMs(data?.run);
  const [, setTick] = useState(0); // an unchanged reply still re-renders, so "3 s ago" and "stuck" stay true
  usePolling(
    async (signal) => {
      const d = await api.run(id, signal);
      if (signal.aborted) return;
      setData((prev) => (prev && JSON.stringify(prev) === JSON.stringify(d) ? prev : d));
      setTick((t) => t + 1);
    },
    pollDelay,
    [id],
  );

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

  const [toast, setToast] = useState<{ text: string; undo?: boolean } | null>(null);
  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 5000);
    return () => window.clearTimeout(t);
  }, [toast]);

  async function setRemoved(remove: boolean) {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await (remove ? api.archiveRun(id) : api.unarchiveRun(id));
      bumpCounts();
      setToast(remove ? { text: "Removed from Runs.", undo: true } : { text: "Back in Runs." });
      await load();
    } catch (e) {
      setNotice({ text: e instanceof ApiError ? e.message : "Something went wrong.", tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (busy) return;
    if (
      data?.run.status === "running" &&
      !window.confirm("Stop this run? Claude's work so far is discarded.")
    ) {
      return;
    }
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
      await load();
    } catch (e) {
      setNotice({ text: e instanceof ApiError ? e.message : "Couldn't mark it applied.", tone: "error" });
    }
  }

  async function requestAutopilot() {
    const r = data?.run;
    if (!r?.job_ats || !r.job_id || busy) return;
    setNotice(null);
    try {
      await api.requestAutopilot(r.job_ats, r.job_id);
      setRequested(true);
      await load();
    } catch (e) {
      setNotice({
        text: e instanceof ApiError ? e.message : "Couldn't ask autopilot to apply.",
        tone: "error",
      });
    }
  }

  const answerState = useApplicationAnswers(
    id,
    !!data && (data.result?.status === "done" || (data.run.held_questions?.length ?? 0) > 0),
    data?.run.autoapply_state ?? "", // reload the written answers when autopilot's state moves on
  );

  if (error && !data) return <ErrorState message={error} onRetry={() => load()} />;
  if (!data) return <Loading label="Loading run" />;

  const { run, result, can_rerun, can_answer, can_change, superseded_by } = data;
  // A failed revise keeps the previous result.json fields (so a retry can
  // reuse them), so its report_md is the earlier run's report, not its own.
  const previousReport = run.kind === "revise" && result?.status === "failed";
  const asking = can_answer && questions.length > 0;
  const runSource = config.sources.find((s) => s.key === (run.apply_source ?? run.source));
  const fromJob = !!(run.job_ats && run.job_company && run.job_id);
  const autoSource = run.apply_source ?? run.job_ats ?? "";
  // offered for a source that autopilots, a job not applied or ignored, and not already queued
  const canAutopilot =
    fromJob &&
    !!runSource?.autopilot &&
    run.user_status !== "applied" &&
    run.user_status !== "ignored" &&
    run.autoapply !== "pending" &&
    run.autoapply !== "applied" &&
    run.autoapply_step !== "submit-unconfirmed";
  const applyUrl = safeHttpUrl(run.apply_url);
  const postingUrl = applyUrl ?? safeHttpUrl(result?.tracker_row?.["posting_id_or_url"]) ?? safeHttpUrl(run.posting_url);

  const sections =
    typeof result?.report_md === "string" && result.report_md ? parseSections(result.report_md) : [];
  const honest = previousReport ? [] : sections.filter((s) => s.title && /honest/i.test(s.title));
  // the report's own question list is dropped when the answer form already shows the questions in full
  const rest = sections.filter(
    (s) => !honest.includes(s) && !(asking && s.title && /confirm/i.test(s.title)),
  );

  const done = run.status === "done" && result?.status === "done";
  const warnings =
    done && Array.isArray(result?.warnings) && !result?.warnings_ok ? (result?.warnings ?? []) : [];
  const applied = run.user_status === "applied" || run.autoapply === "applied" || marked;
  const locked = run.autoapply_step === "submit-unconfirmed" && run.autoapply !== "applied";
  const held = run.autoapply === "held_up" && !locked ? (run.held_questions ?? []) : [];
  const heldUp = run.autoapply === "held_up" && !locked;
  const autoState = run.autoapply_state ?? "";
  const fit = result?.fit ?? run.fit;
  const tailoring = run.status === "queued" || run.status === "running";

  async function stopAutopilot() {
    if (busy || !autoSource || !run.job_id) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.stopAutoapply(autoSource, run.job_id);
      await load();
    } catch (e) {
      setNotice({ text: e instanceof ApiError ? e.message : "Couldn't stop autopilot.", tone: "error" });
    } finally {
      setBusy(false);
    }
  }

  // Held with questions: save every answer, then ask autopilot to try again.
  const needsInput = held.filter((h) => h.type !== "file" && !(answerState.drafts[h.question] ?? answerState.savedAnswer(h.question)).trim());
  async function saveAndRetry() {
    if (!fromJob || !run.job_id || retrying) return;
    setRetrying(true);
    setHeldError(null);
    try {
      for (const h of held) {
        if (h.type === "file") continue;
        const value = answerState.drafts[h.question];
        if (value !== undefined && value.trim() !== answerState.savedAnswer(h.question).trim()) {
          if (!(await answerState.save(h.question, value))) return;
        }
      }
      await api.requeueAutoapply(autoSource, run.job_id);
      setRetried(true);
      await load();
    } catch (e) {
      setHeldError(e instanceof ApiError ? e.message : "Could not requeue.");
    } finally {
      setRetrying(false);
    }
  }

  const heldReason = (run.autoapply_label ?? "").replace(/^Held up:\s*/, "") || null;
  const lastLine = [...lines].reverse().find((l) => l.trim()) ?? null;

  const common = {
    busy,
    postingUrl,
    applyPage: !!applyUrl,
    fromJob,
    onMark: markApplied,
  };
  let card: React.ReactNode;
  if (tailoring) {
    card = <NextCard {...common} kind="tailoring" queued={run.status === "queued"} stopping={run.status === "running" && !!run.cancel_requested_at} progress={lastLine} onCancel={cancel} />;
  } else if (!done) {
    card = (
      <NextCard
        {...common}
        kind="stopped"
        status={run.status}
        error={run.error ?? result?.error ?? null}
        verdict={result?.verdict ?? null}
        canRerun={can_rerun}
        onRerun={() => act(() => api.rerun(id))}
        onEditJd={() => setEditingJd(true)}
        supersededBy={superseded_by}
      />
    );
  } else if (applied) {
    const when = run.applied_at ? new Date(run.applied_at) : marked ? new Date() : null;
    const date = when && !Number.isNaN(+when) ? when.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : null;
    card = (
      <NextCard
        {...common}
        kind="applied"
        onTracker={() => onNavigate({ name: "tracker" })}
        appliedText={
          (run.autoapply === "applied"
            ? `Autopilot sent this application${date ? ` on ${date}` : ""}.`
            : `Marked applied${date ? ` on ${date}` : ""}.`) + " It is in your tracker; update it when you hear back."
        }
      />
    );
  } else if (asking) {
    card = (
      <NextCard
        {...common}
        kind="asking"
        questions={questions}
        answers={answers}
        setAnswer={setAnswer}
        formError={formError}
        onSubmit={submitAnswers}
      />
    );
  } else if (warnings.length > 0) {
    card = (
      <NextCard {...common} kind="warnings" warnings={warnings} hasSource={!!runSource} onLooksFine={looksFine} />
    );
  } else if (locked) {
    card = <NextCard {...common} kind="applying" autoProgress={run.autoapply_progress} />;
  } else if (heldUp) {
    card = (
      <NextCard
        {...common}
        kind="held"
        held={held}
        heldReason={heldReason}
        answerState={answerState}
        canRetry={fromJob && needsInput.length === 0}
        onSaveRetry={saveAndRetry}
        retrying={retrying}
        retried={retried}
        heldError={heldError ?? answerState.error}
      />
    );
  } else if (autoState === "answering" || autoState === "queued" || autoState === "retry_wait") {
    card = (
      <NextCard
        {...common}
        kind="autopilot"
        autoProgress={autoState === "queued" ? run.autoapply_progress : null}
        autopilotTitle={
          autoState === "answering"
            ? "Writing application answers"
            : autoState === "retry_wait"
              ? "Autopilot will try again"
              : autoState === "queued" && run.autoapply_progress
                ? "Autopilot is applying"
                : "Queued for autopilot"
        }
        autopilotBody={
          autoState === "queued"
            ? run.autoapply_progress
              ? null
              : "Autopilot applies the next time the browser extension runs. Stop it to apply yourself."
            : run.autoapply_label
        }
        onStop={stopAutopilot}
      />
    );
  } else if (fromJob || postingUrl) {
    card = (
      <NextCard
        {...common}
        kind="ready"
        hint={runSource?.hints.after_apply ?? null}
        note={autoState === "stopped" ? run.autoapply_label : null}
        canAutopilot={canAutopilot}
        requested={requested}
        onAutopilot={requestAutopilot}
      />
    );
  } else {
    card = <NextCard {...common} kind="plain" plainTitle="Documents ready" plainBody="Check both PDFs, then submit on the posting yourself." />;
  }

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

      <header className="flex flex-col gap-3">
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
        <div className="flex flex-wrap items-center gap-2">
          <span aria-live="polite">
            <RunStatusPill status={run.status} fit={null} stopping={!!run.cancel_requested_at} />
          </span>
          {!run.archived_at && canRemoveRun(run) && (
            <button type="button" onClick={() => void setRemoved(true)} disabled={busy} className={quietBtn}>
              Remove from Runs
            </button>
          )}
          {fit !== null && (
            <span className="tnum inline-flex h-[20px] items-center rounded border border-line bg-elevated px-1.5 text-[11px] font-semibold text-muted">
              <span className="sr-only">Fit rating </span>
              Fit {fit}/10
            </span>
          )}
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

      {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}
      {run.archived_at && (
        <Notice tone="info">
          This run is removed from Runs.{" "}
          <button type="button" onClick={() => void setRemoved(false)} className="font-semibold text-accent-ink hover:underline">
            Restore
          </button>
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {run.error && run.status !== "failed" && !tailoring && run.status !== "skipped" && run.status !== "canceled" && (
        <Notice tone="error">{run.error}</Notice>
      )}

      {card}

      {editingJd && !tailoring && (
        <RunJdEditor
          id={id}
          canRetry={run.status === "failed" && can_rerun}
          onClose={() => setEditingJd(false)}
          onRetry={() => void act(() => api.rerun(id))}
        />
      )}

      {run.change_request && (
        <section className="flex flex-col gap-1 rounded-lg border border-line bg-surface px-4 py-3">
          <h2 className="text-[13px] font-semibold text-ink">You asked:</h2>
          <p className="whitespace-pre-wrap break-words text-[14px] leading-relaxed text-muted">
            {run.change_request}
          </p>
        </section>
      )}

      {result?.status === "done" && (
        <section className="flex flex-col gap-3">
          <h2 className="text-[16px] font-semibold text-ink">Documents</h2>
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
          {run.ref && (
            <div>
              <CopyButton text={run.ref} label={`Copy ${runSource?.hints.ref_label ?? "reference"}`} />
            </div>
          )}
        </section>
      )}

      <div className="flex flex-col gap-2">
        {(result?.status === "done" || (run.held_questions?.length ?? 0) > 0) && (
          <ApplicationAnswersFold state={answerState} />
        )}
        {can_change && (
          <Fold title="Ask for changes">
            <form onSubmit={submitAnswers} className="flex flex-col gap-3">
              <p className="text-pretty">
                Tell Claude what to change in this resume or cover letter, in your own words. A revision run
                (~15 min) updates both PDFs. If you already applied, the application you sent doesn't change.
              </p>
              {asking && applied &&
                questions.map((q, i) => (
                  <label key={i} className="flex flex-col gap-2">
                    <span className="text-pretty text-[14px] leading-relaxed text-ink">{q}</span>
                    <textarea
                      rows={3}
                      value={answers[i] ?? ""}
                      onChange={(e) => setAnswer(i, e.target.value)}
                      className={fieldCls}
                    />
                  </label>
                ))}
              <textarea
                rows={3}
                maxLength={4000}
                value={change}
                aria-label="What to change"
                placeholder="What should change in the resume or cover letter? e.g. Too much empty space at the bottom; add more from my projects."
                onChange={(e) => setChangeText(e.target.value)}
                className={fieldCls}
              />
              {formError && !(asking && !applied) && (
                <p role="alert" className="text-flag-ink">
                  {formError}
                </p>
              )}
              <div>
                <button type="submit" className={primaryBtn} disabled={busy}>
                  {busy ? "Queuing revision..." : asking && applied ? "Update documents" : "Revise"}
                </button>
              </div>
            </form>
          </Fold>
        )}
        {(rest.length > 0 || honest.length > 0 || result?.verdict) && (
          <Fold title={previousReport ? "Previous report" : "Report"}>
            <div className="flex flex-col gap-5 text-[14px] leading-relaxed">
              {result?.verdict && !previousReport && <p className="text-ink">{result.verdict}</p>}
              {honest.map((s, i) => (
                <div
                  key={i}
                  className="flex flex-col gap-2 rounded-md border border-warn/30 bg-warn-soft px-4 py-3 text-warn-ink"
                >
                  <h3 className="text-[13px] font-semibold">{s.title}</h3>
                  <Blocks blocks={s.blocks} />
                </div>
              ))}
              {rest.map((s, i) => (
                <div key={i} className="flex flex-col gap-2">
                  {s.title && <h3 className="text-[14px] font-semibold text-ink">{s.title}</h3>}
                  <Blocks blocks={s.blocks} />
                </div>
              ))}
            </div>
          </Fold>
        )}
        {tailoring ? <LiveLog lines={lines} /> : <FinishedLog key={id} id={id} />}
      </div>

      {!tailoring && !editingJd && (
        <button
          type="button"
          disabled={busy}
          onClick={() => setEditingJd(true)}
          className="self-center px-2 py-2 text-[13px] text-muted underline-offset-4 hover:text-ink hover:underline"
        >
          Edit description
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
      {toast && <UndoToast text={toast.text} onUndo={toast.undo ? () => void setRemoved(false) : undefined} />}
    </div>
  );
}
