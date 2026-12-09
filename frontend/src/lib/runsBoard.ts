// The Runs page as one board: every item the API returns lands in exactly one section.
// Pure (no React): RunsPage feeds it the /api/runs reply, RunsBoard draws the result.
import type { AppConfig, AutoapplyProgress, AutopilotAttention, HeldQuestion, Run, RunHistory, RunsResponse } from "./types";

export type Kind = "Tailoring" | "Revision" | "Autopilot";

// What a row button or menu item does. RunsPage runs these against the existing API calls.
export type Act =
  | { t: "open"; runId: number }
  | { t: "stop"; source: string; jobId: string }
  | { t: "autopilot"; source: string; jobId: string }
  | { t: "requeue"; source: string; jobId: string }
  | { t: "rerun"; runId: number }
  | { t: "archive"; runId: number; name: string }
  | { t: "looksFine"; runId: number }
  | { t: "markApplied"; source: string; company: string; jobId: string }
  | { t: "remove"; source: string; company: string; jobId: string; name: string }
  | { t: "posting"; url: string };

export interface BoardRow {
  key: string;
  title: string;
  company: string;
  kind: Kind;
  status: string;
  progress?: AutoapplyProgress | null; // autopilot applying: replaces the status text, live
  questions?: string[]; // open questions, shown behind a toggle
  runId: number | null; // the title opens this run
  action: { label: "Answer" | "Check" | "Apply" | "Stop" | "Open" | "Retry"; act: Act; primary?: boolean };
  menu: { label: string; act: Act }[];
}

export interface Board {
  needs: BoardRow[];
  ready: BoardRow[];
  applying: BoardRow[];
  tailoring: BoardRow[];
  done: BoardRow[];
  // Apply all with autopilot: the jobs it will send, how many the limits allow, and why not all.
  bulk: { jobs: { source: string; jobId: string }[]; send: number; note: string | null };
}

export const SELECT_CAP = 25;

// Runs the user can remove from Runs (the API refuses the rest, and a run whose job autopilot is
// still working: stop autopilot first).
const ARCHIVABLE: string[] = ["failed", "canceled", "skipped"];
export const canRemoveRun = (r: { status: string; autopilot_tracked?: boolean }) =>
  ARCHIVABLE.includes(r.status) && !r.autopilot_tracked;

const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

// A held-up reason that lists the questions Jobarr has no answer for ("a; b; c"): returns them.
const MISSING_Q = /Required questions Jobarr has no answer for:\s*(.+)/i;
export function missingQuestions(text: string | null | undefined): string[] | null {
  const m = text ? MISSING_Q.exec(text) : null;
  if (!m) return null;
  const qs = m[1].split(/;\s*/).map((q) => q.trim().replace(/\.$/, "")).filter(Boolean);
  return qs.length > 0 ? qs : null;
}

// The held-up reason's questions without the file ones: a file is attached on the site, so it is
// not a question to answer here. `held` (the form's open questions) says which ones are files.
export function questionsToAnswer(text: string | null | undefined, held?: HeldQuestion[]): string[] | null {
  const all = missingQuestions(text);
  if (!all) return null;
  const files = new Set((held ?? []).filter((h) => h.type === "file").map((h) => h.question.trim().toLowerCase()));
  const qs = all.filter((q) => !files.has(q.toLowerCase()));
  return qs.length > 0 ? qs : null;
}

const questionsText = (n: number) => `${n} ${n === 1 ? "question" : "questions"} to answer`;
const withRef = (title: string, ref: string | null) => (ref && !title.trim().endsWith(ref) ? `${title} · ${ref}` : title);

const HISTORY_LABEL: Record<RunHistory, string> = {
  applied: "Applied",
  removed: "Removed",
  older: "Older run",
  skipped: "Skipped",
  canceled: "Canceled",
};

export function historyTag(r: Run): string {
  const base = HISTORY_LABEL[r.history as RunHistory];
  return r.history === "skipped" && r.fit !== null ? `${base}, fit ${r.fit}/10` : base;
}

export function buildBoard(
  data: RunsResponse,
  config: AppConfig,
  formatWhen: (ts: string) => string,
): Board {
  const runs = data.runs;
  const byId = new Map(runs.map((r) => [r.id, r]));
  const kindOf = (runId: number | null): Kind => (runId !== null && byId.get(runId)?.kind === "revise" ? "Revision" : "Tailoring");
  const placed = new Set<number>(); // run ids already shown through an autopilot or ready item
  const claim = (id: number | null) => {
    if (id !== null) placed.add(id);
  };

  const needs: BoardRow[] = [];
  const ready: BoardRow[] = [];
  const applying: BoardRow[] = [];
  const tailoring: BoardRow[] = [];

  const removeAct = (source: string, company: string, jobId: string, name: string): { label: string; act: Act } => ({
    label: "Remove",
    act: { t: "remove", source, company, jobId, name },
  });
  const appliedAct = (source: string, company: string, jobId: string): { label: string; act: Act } => ({
    label: "Mark applied",
    act: { t: "markApplied", source, company, jobId },
  });

  // --- Needs you: jobs autopilot waits on or gave up on, then failed runs.
  for (const n of data.needs_answers ?? []) {
    claim(n.run_id);
    needs.push({
      key: `na|${n.source}|${n.job_id}`,
      title: withRef(n.title, n.ref),
      company: n.organization,
      kind: "Autopilot",
      status: "Open questions to answer",
      runId: n.run_id,
      action: { label: "Answer", act: { t: "open", runId: n.run_id }, primary: true },
      menu: n.autoapply === "pending" ? [{ label: "Stop autopilot for this job", act: { t: "stop", source: n.source, jobId: n.job_id } }] : [],
    });
  }

  for (const r of data.ready_to_apply ?? []) {
    claim(r.run_id);
    const base = {
      key: `rd|${r.run_id}`,
      title: withRef(r.title, r.ref),
      company: r.company_name,
      runId: r.run_id,
    };
    const menu: { label: string; act: Act }[] = [
      { label: "Open run", act: { t: "open", runId: r.run_id } },
      ...(r.url ? [{ label: "Open posting", act: { t: "posting", url: r.url } as Act }] : []),
      appliedAct(r.source, r.company, r.job_id),
      removeAct(r.source, r.company, r.job_id, r.company_name || r.title),
    ];
    const qs = questionsToAnswer(r.last_error, r.held_questions);
    if (r.autoapply === "held_up") {
      needs.push({
        ...base,
        kind: "Autopilot",
        status: qs ? questionsText(qs.length) : `Held up: ${r.last_error ?? "autopilot stopped"}`,
        questions: qs ?? undefined,
        action: { label: qs ? "Answer" : "Check", act: { t: "open", runId: r.run_id }, primary: !!qs },
        menu,
      });
    } else if (r.autoapply === "failed") {
      needs.push({
        ...base,
        kind: "Autopilot",
        status: `Autopilot failed${r.last_error ? `: ${r.last_error}` : ""}`,
        action: { label: "Retry", act: { t: "requeue", source: r.source, jobId: r.job_id } },
        menu,
      });
    } else if (r.open_questions) {
      needs.push({
        ...base,
        kind: kindOf(r.run_id),
        status: "Open questions to answer",
        action: { label: "Answer", act: { t: "open", runId: r.run_id } },
        menu,
      });
    } else {
      const apAble = config.autopilot && r.autopilot_ready === true && !r.autoapply;
      ready.push({
        ...base,
        kind: kindOf(r.run_id),
        status: "Resume and cover letter are done" + (r.fit !== null ? `, fit ${r.fit}/10` : ""),
        action: {
          label: "Apply",
          primary: ready.length === 0,
          act: apAble ? { t: "autopilot", source: r.source, jobId: r.job_id } : { t: "open", runId: r.run_id },
        },
        menu,
      });
    }
  }

  for (const a of data.autopilot_attention ?? []) {
    claim(a.run_id);
    needs.push(attentionRow(a, kindOf));
  }

  for (const r of runs) {
    if (r.history || r.status !== "failed" || placed.has(r.id)) continue;
    placed.add(r.id);
    needs.push({
      key: `fr|${r.id}`,
      title: r.title,
      company: r.company,
      kind: r.kind === "revise" ? "Revision" : "Tailoring",
      status: r.error ? `Failed: ${r.error}` : "Failed",
      runId: r.id,
      action: { label: "Retry", act: { t: "rerun", runId: r.id } },
      menu: [
        { label: "Open run", act: { t: "open", runId: r.id } },
        ...(canRemoveRun(r) ? [{ label: "Remove from Runs", act: { t: "archive", runId: r.id, name: r.title } as Act }] : []),
      ],
    });
  }

  // --- Autopilot is applying / Tailoring (autopilot's own jobs that are still tailoring)
  const limit = data.autopilot_limit;
  let ahead = 0;
  for (const q of data.autopilot_queued ?? []) {
    claim(q.run_id);
    const base = {
      key: `q|${q.source}|${q.job_id}`,
      title: withRef(q.title, q.ref),
      company: q.organization,
      kind: "Autopilot" as Kind,
      runId: q.run_id,
    };
    const stop: Act = { t: "stop", source: q.source, jobId: q.job_id };
    const menu: { label: string; act: Act }[] = [
      ...(q.run_id !== null ? [{ label: "Open run", act: { t: "open", runId: q.run_id } as Act }] : []),
      ...(q.url ? [{ label: "Open posting", act: { t: "posting", url: q.url } as Act }] : []),
    ];
    if (q.state === "tailoring") {
      tailoring.push({
        ...base,
        status: "Tailoring, then autopilot applies",
        action: q.run_id !== null ? { label: "Open", act: { t: "open", runId: q.run_id } } : { label: "Stop", act: stop },
        menu: q.run_id !== null ? [{ label: "Stop autopilot for this job", act: stop }, ...menu.slice(1)] : menu,
      });
      continue;
    }
    if (q.state === "applying") {
      // the extension claimed the submit: in flight, waiting for the site's confirmation
      applying.push({
        ...base,
        status: "Submitting, waiting for confirmation",
        progress: q.progress ?? null,
        action: q.run_id !== null ? { label: "Open", act: { t: "open", runId: q.run_id } } : { label: "Open", act: { t: "posting", url: q.url } },
        menu,
      });
      continue;
    }
    let status: string;
    if (q.state === "answering") status = "Writing answers";
    else if (q.state === "retry_wait") status = capitalize(q.label.replace(/^Ready · /, ""));
    else if (limit?.reached) status = "Waiting: daily limit reached";
    else {
      status = ahead === 0 ? "Queued, next in line" : `Queued, ${ahead} ahead`;
      ahead++;
    }
    applying.push({ ...base, status, progress: q.progress ?? null, action: { label: "Stop", act: stop }, menu });
  }

  // --- Tailoring: runs queued or running
  const active = new Set(data.worker.active ?? []);
  for (const r of runs) {
    if (r.history || placed.has(r.id) || (r.status !== "queued" && r.status !== "running")) continue;
    placed.add(r.id);
    tailoring.push({
      key: `tr|${r.id}`,
      title: r.title,
      company: r.company,
      kind: r.kind === "revise" ? "Revision" : "Tailoring",
      status: r.status === "running" || active.has(r.id) ? "Writing your resume and cover letter" : "Queued",
      runId: r.id,
      action: { label: "Open", act: { t: "open", runId: r.id } },
      menu: [],
    });
  }

  // --- Done and older: every remaining run
  const done: BoardRow[] = [];
  for (const r of runs) {
    if (placed.has(r.id)) continue;
    const when = formatWhen(r.finished_at ?? r.created_at);
    done.push({
      key: `dn|${r.id}`,
      title: r.title,
      company: r.company,
      kind: r.kind === "revise" ? "Revision" : "Tailoring",
      status: r.history ? `${historyTag(r)}, ${when}` : `${capitalize(r.status)}, ${when}`,
      runId: r.id,
      action: { label: "Open", act: { t: "open", runId: r.id } },
      menu: canRemoveRun(r)
        ? [
            { label: "Open run", act: { t: "open", runId: r.id } },
            { label: "Remove from Runs", act: { t: "archive", runId: r.id, name: r.title } },
          ]
        : [],
    });
  }

  // --- Apply all with autopilot: only autopilot-ready jobs not already sent, within the daily
  // limit (what autopilot already has queued counts) and the 25 cap.
  const jobs = (data.ready_to_apply ?? [])
    .filter((r) => config.autopilot && r.autopilot_ready === true && !r.autoapply && !r.open_questions)
    .map((r) => ({ source: r.source, jobId: r.job_id }));
  let room = SELECT_CAP;
  let note: string | null = null;
  if (limit) {
    const left = Math.max(0, limit.max - limit.applied_24h - (data.autopilot_queued ?? []).length);
    if (left < room) room = left;
    if (left === 0 && jobs.length > 0) note = `Daily limit reached (${limit.max} a day).`;
  }
  const send = Math.min(jobs.length, room);
  if (!note && send < jobs.length) {
    note = `Sends ${send} of ${jobs.length}: ${room === SELECT_CAP ? `${SELECT_CAP} at a time` : "the daily limit"}.`;
  }

  return { needs, ready, applying, tailoring, done, bulk: { jobs: jobs.slice(0, send), send, note } };
}

function attentionRow(a: AutopilotAttention, kindOf: (id: number | null) => Kind): BoardRow {
  const base = {
    key: `at|${a.source}|${a.job_id}`,
    title: withRef(a.title, a.ref),
    company: a.organization,
    runId: a.run_id,
  };
  const open: Act | null = a.run_id !== null ? { t: "open", runId: a.run_id } : null;
  const missing = questionsToAnswer(a.last_error, a.held_questions) ?? questionsToAnswer(a.label, a.held_questions);
  const tailorStop = a.status === "low_fit" || a.status === "tailor_failed" || a.status === "tailor_canceled";
  const menu: { label: string; act: Act }[] = [];
  if (a.status === "low_fit" && a.run_id !== null) menu.push({ label: "Tailor anyway", act: { t: "rerun", runId: a.run_id } });
  if (a.warnings && a.run_id !== null) menu.push({ label: "Looks fine", act: { t: "looksFine", runId: a.run_id } });
  if (!tailorStop && !a.warnings && a.step !== "submit-unconfirmed") {
    menu.push({ label: "Apply now", act: { t: "requeue", source: a.source, jobId: a.job_id } });
  }
  if (!tailorStop && !a.warnings && a.company) menu.push({ label: "Mark applied", act: { t: "markApplied", source: a.source, company: a.company, jobId: a.job_id } });
  if (a.company) menu.push({ label: "Remove", act: { t: "remove", source: a.source, company: a.company, jobId: a.job_id, name: a.organization || a.ref || a.job_id } });
  const checkAct: Act = open ?? { t: "requeue", source: a.source, jobId: a.job_id };

  if (a.status === "tailor_failed" || a.status === "tailor_canceled") {
    return {
      ...base,
      kind: kindOf(a.run_id),
      status: a.status === "tailor_canceled" ? "Tailoring canceled" : "Tailoring failed",
      action: a.run_id !== null ? { label: "Retry", act: { t: "rerun", runId: a.run_id } } : { label: "Check", act: checkAct },
      menu,
    };
  }
  if (a.status === "low_fit") {
    return { ...base, kind: kindOf(a.run_id), status: a.label, action: { label: "Check", act: checkAct }, menu };
  }
  if (a.status === "failed") {
    const canRetry = a.step !== "submit-unconfirmed";
    return {
      ...base,
      kind: "Autopilot",
      status: `${a.label}${a.attempts > 0 ? ` (tried ${a.attempts}×)` : ""}`,
      action: canRetry
        ? { label: "Retry", act: { t: "requeue", source: a.source, jobId: a.job_id } }
        : { label: "Check", act: checkAct },
      menu: canRetry ? menu.filter((m) => m.label !== "Apply now") : menu,
    };
  }
  // held_up
  return {
    ...base,
    kind: "Autopilot",
    status: missing ? questionsText(missing.length) : a.label,
    questions: missing ?? undefined,
    action: { label: missing ? "Answer" : "Check", act: checkAct, primary: !!missing },
    menu,
  };
}
