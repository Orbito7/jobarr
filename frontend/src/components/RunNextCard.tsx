// The "What's next" card at the top of the run detail page. Its tone and content follow
// the run's real state; every action a run offers lives here or in a section below it.
import { useState, type FormEvent, type ReactNode } from "react";
import type { AutoapplyProgress, HeldQuestion } from "../lib/types";
import { PROGRESS_STEPS, isStuck, progressText, stepIndex } from "../lib/progress";
import { Bolt, Check, External, FileDoc } from "./icons";
import { Notice } from "./ui";
import { isJdProblem } from "./RunJdEditor";
import { btn, fieldCls, primaryBtn, quietActionBtn, type AnswersState } from "./RunParts";

type Tone = "neutral" | "warn" | "good" | "flag";
const TONE: Record<Tone, { box: string; kicker: string; title: string; body: string }> = {
  neutral: { box: "border-line bg-surface", kicker: "text-faint", title: "text-ink", body: "text-muted" },
  warn: { box: "border-warn/30 bg-surface", kicker: "text-warn-ink", title: "text-ink", body: "text-muted" },
  good: { box: "border-good/30 bg-good-soft", kicker: "text-good-ink", title: "text-good-ink", body: "text-good-ink/90" },
  flag: { box: "border-flag/30 bg-flag-soft", kicker: "text-flag-ink", title: "text-flag-ink", body: "text-flag-ink/90" },
};

function Card({
  tone,
  title,
  body,
  icon,
  children,
}: {
  tone: Tone;
  title: string;
  body?: ReactNode;
  icon?: ReactNode;
  children?: ReactNode;
}) {
  const t = TONE[tone];
  const head = (
    <div className="flex flex-col gap-1">
      <p className={"text-[11px] font-semibold uppercase tracking-[0.08em] " + t.kicker}>What's next</p>
      <h2 className={"text-pretty text-[16px] font-semibold " + t.title}>{title}</h2>
      {body && <div className={"text-pretty text-[13px] leading-relaxed " + t.body}>{body}</div>}
    </div>
  );
  return (
    <section className={"flex flex-col gap-4 rounded-lg border p-4 sm:p-5 " + t.box}>
      {icon ? (
        <div className="flex items-start gap-3">
          {icon}
          {head}
        </div>
      ) : (
        head
      )}
      {children}
    </section>
  );
}

const Actions = ({ children }: { children: ReactNode }) => (
  <div className="flex flex-col gap-2 sm:flex-row sm:items-center">{children}</div>
);

/** Open · Answers · Fill · Check · Submit, the current step marked, with the extension's detail
 * and how long ago it last reported (the page polls, so the time stays fresh). */
function ProgressSteps({ progress }: { progress: AutoapplyProgress }) {
  const at = stepIndex(progress.step);
  const stuck = isStuck(progress);
  return (
    <div className="flex flex-col gap-2" aria-live="polite">
      <ol className="flex flex-wrap items-center gap-1.5 text-[12px]">
        {PROGRESS_STEPS.map((name, i) => (
          <li
            key={name}
            aria-current={i === at ? "step" : undefined}
            className={
              "rounded-full px-2.5 py-0.5 " +
              (i === at ? "bg-accent font-medium text-white" : i < at ? "bg-elevated text-ink" : "bg-elevated text-faint")
            }
          >
            {name}
          </li>
        ))}
      </ol>
      <p className="break-words text-[13px] text-muted">
        {at < 0 && <span className="text-ink">{progress.step}: </span>}
        {progressText(progress)}
      </p>
      {stuck && <p className="text-[13px] font-medium text-warn-ink">Looks stuck. No update for over 90 s.</p>}
    </div>
  );
}

/** "Apply myself": opens the posting, then offers Mark applied. */
export function SelfApply({
  postingUrl,
  applyPage,
  canMark,
  busy,
  onMark,
  quiet,
}: {
  postingUrl: string | null;
  applyPage: boolean;
  canMark: boolean;
  busy: boolean;
  onMark: () => void;
  quiet?: boolean;
}) {
  const [opened, setOpened] = useState(false);
  const cls = quiet ? quietActionBtn : btn + " sm:!h-9";
  return (
    <>
      {postingUrl ? (
        <a
          href={postingUrl}
          target="_blank"
          rel="noopener noreferrer"
          className={cls}
          onClick={() => setOpened(true)}
          title={applyPage ? "Open the apply page" : "Open the posting"}
        >
          {quiet ? "Apply myself instead" : "Apply myself"}
          {!quiet && <External width={14} height={14} className="text-muted" />}
        </a>
      ) : null}
      {canMark && (opened || !postingUrl) && (
        <button type="button" className={btn + " sm:!h-9"} disabled={busy} onClick={onMark}>
          <Check width={15} height={15} className="text-good" />
          Mark applied
        </button>
      )}
    </>
  );
}

export type NextCardProps = {
  kind:
    | "tailoring"
    | "stopped" // failed, skipped, canceled
    | "asking"
    | "warnings"
    | "held"
    | "autopilot" // writing answers, queued, retrying
    | "applying"
    | "applied"
    | "ready"
    | "plain";
  busy: boolean;
  postingUrl: string | null;
  applyPage: boolean;
  fromJob: boolean;
  onMark: () => void;
  // tailoring
  queued?: boolean;
  stopping?: boolean; // running, and a stop was asked for
  progress?: string | null;
  onCancel?: () => void;
  // stopped
  status?: string;
  error?: string | null;
  verdict?: string | null;
  canRerun?: boolean;
  onRerun?: () => void;
  /** Opens the description editor; offered next to Retry when the failure is about the description. */
  onEditJd?: () => void;
  supersededBy?: number | null;
  // asking
  questions?: string[];
  answers?: string[];
  setAnswer?: (i: number, v: string) => void;
  formError?: string | null;
  onSubmit?: (e: FormEvent) => void;
  // warnings
  warnings?: string[];
  hasSource?: boolean;
  onLooksFine?: () => void;
  // held
  held?: HeldQuestion[];
  heldReason?: string | null;
  answerState?: AnswersState;
  canRetry?: boolean;
  onSaveRetry?: () => void;
  retrying?: boolean;
  retried?: boolean;
  heldError?: string | null;
  // autopilot / applying
  autopilotTitle?: string;
  autopilotBody?: string | null;
  autoProgress?: AutoapplyProgress | null; // the extension's live progress while it applies
  onStop?: () => void;
  // applied
  appliedText?: string;
  onTracker?: () => void;
  // ready
  hint?: string | null;
  note?: string | null;
  canAutopilot?: boolean;
  requested?: boolean;
  onAutopilot?: () => void;
  autopilotName?: string;
  // plain
  plainTitle?: string;
  plainBody?: string | null;
};

export function NextCard(p: NextCardProps) {
  const self = (quiet?: boolean) => (
    <SelfApply
      postingUrl={p.postingUrl}
      applyPage={p.applyPage}
      canMark={p.fromJob}
      busy={p.busy}
      onMark={p.onMark}
      quiet={quiet}
    />
  );

  switch (p.kind) {
    case "tailoring":
      return (
        <Card
          tone="neutral"
          title={p.queued ? "Waiting in the queue" : "Tailoring your documents"}
          body={
            p.queued
              ? "Another run is using the worker. This one starts when it is free."
              : "Claude is reading the posting and tailoring your resume and cover letter. This takes about 15 minutes."
          }
        >
          {!p.queued && (
            <div className="flex flex-col gap-2" aria-live="polite">
              <div className="h-1.5 overflow-hidden rounded-full bg-elevated">
                <div className="h-full w-1/3 animate-pulse rounded-full bg-accent" />
              </div>
              {p.progress && <p className="truncate font-mono text-[11px] text-faint">{p.progress}</p>}
            </div>
          )}
          <Actions>
            <button type="button" className={btn} disabled={p.busy || p.stopping} onClick={p.onCancel}>
              {p.stopping ? "Stopping…" : p.busy ? "Canceling..." : "Cancel"}
            </button>
          </Actions>
        </Card>
      );

    case "stopped": {
      const failed = p.status === "failed";
      const skipped = p.status === "skipped";
      return (
        <Card
          tone={failed ? "flag" : skipped ? "warn" : "neutral"}
          title={
            failed
              ? "The run stopped before finishing"
              : skipped
                ? "Skipped: low fit"
                : p.status === "canceled"
                  ? "This run was canceled"
                  : "This run finished without documents"
          }
          body={
            <>
              {p.error && <span className="block break-words">{p.error}</span>}
              {skipped && p.verdict && <span className="block">{p.verdict}</span>}
              {skipped && (
                <span className="block">Jobarr thinks this one isn't worth the time. You can run it anyway.</span>
              )}
              {failed && (
                <span className="block">
                  Open the log below for details{p.canRerun ? ", then retry." : "."}
                </span>
              )}
              {failed && p.onEditJd && isJdProblem(p.error) && (
                <span className="block">
                  This looks like a problem with the job description. Use Edit description to fix it, then retry.
                </span>
              )}
              {p.supersededBy != null && !p.canRerun && (
                <span className="block">A newer run replaced this one (run {p.supersededBy}).</span>
              )}
            </>
          }
        >
          {p.canRerun && (
            <Actions>
              {failed && p.onEditJd && isJdProblem(p.error) && (
                <button type="button" className={primaryBtn} disabled={p.busy} onClick={p.onEditJd}>
                  Edit description
                </button>
              )}
              <button
                type="button"
                className={failed && p.onEditJd && isJdProblem(p.error) ? btn : primaryBtn}
                disabled={p.busy}
                onClick={p.onRerun}
              >
                {skipped ? "Run anyway" : "Retry"}
              </button>
            </Actions>
          )}
        </Card>
      );
    }

    case "asking":
      return (
        <Card
          tone="warn"
          title={`Answer ${p.questions!.length === 1 ? "this question" : `${p.questions!.length} questions`} before sending`}
          body="Answer what you can. Questions left blank stay as they are. Updating the documents is a revision run (~15 min)."
        >
          <form onSubmit={p.onSubmit} className="flex flex-col gap-4">
            {p.questions!.map((q, i) => (
              <label key={i} className="flex flex-col gap-2">
                <span className="text-pretty text-[14px] leading-relaxed text-ink">{q}</span>
                <textarea
                  rows={3}
                  value={p.answers![i] ?? ""}
                  onChange={(e) => p.setAnswer!(i, e.target.value)}
                  className={fieldCls}
                />
              </label>
            ))}
            {p.formError && (
              <p role="alert" className="text-[13px] text-flag-ink">
                {p.formError}
              </p>
            )}
            <Actions>
              <button type="submit" className={primaryBtn} disabled={p.busy}>
                {p.busy ? "Queuing revision..." : "Update documents"}
              </button>
            </Actions>
          </form>
        </Card>
      );

    case "warnings":
      return (
        <Card
          tone="warn"
          title="Check before sending"
          body={
            p.hasSource
              ? "Jobarr's check found problems. Autopilot won't apply this until you say it looks fine."
              : "Jobarr's check found problems with the documents."
          }
        >
          <ul className="list-disc pl-5 text-[13px] leading-relaxed text-ink">
            {p.warnings!.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
          <Actions>
            <button type="button" className={primaryBtn} disabled={p.busy} onClick={p.onLooksFine}>
              Looks fine
            </button>
            {self(true)}
          </Actions>
        </Card>
      );

    case "held": {
      const a = p.answerState!;
      const questions = p.held ?? [];
      // file questions are attached on the site, so they aren't counted as answers to give here
      const toAnswer = questions.filter((q) => q.type !== "file").length;
      // the reason names an upload that failed: say that, not the generic "answers" copy
      const uploadFailed = /\b(upload|attach)/i.test(p.heldReason ?? "");
      return (
        <Card
          tone="warn"
          title={
            toAnswer
              ? `Answer ${toAnswer === 1 ? "1 question" : `${toAnswer} questions`} so autopilot can finish`
              : questions.length
                ? "Attach a file on the site so autopilot can finish"
                : "Autopilot set this one aside"
          }
          body={
            toAnswer > 0 && !uploadFailed
              ? "The form asked things Jobarr has no answer for. Your answers are saved for later applications too."
              : (p.heldReason ??
                (questions.length ? "The form wants a file Jobarr can't attach for you." : "Autopilot couldn't finish this application."))
          }
        >
          {questions.map((h) => {
            const value = a.drafts[h.question] ?? a.savedAnswer(h.question);
            if (h.type === "file")
              return (
                <div
                  key={h.question}
                  className="flex items-start gap-2 rounded-md border border-line bg-elevated px-3 py-2.5 text-[13px] text-muted"
                >
                  <FileDoc width={16} height={16} className="mt-px shrink-0 text-faint" />
                  <span>
                    <span className="text-ink">{h.question}</span>. Attach this one on the site.
                  </span>
                </div>
              );
            return (
              <label key={h.question} className="flex flex-col gap-2">
                <span className="text-pretty text-[14px] leading-relaxed text-ink">{h.question}</span>
                {h.options && h.options.length > 0 ? (
                  <select value={value} onChange={(e) => a.setDraft(h.question, e.target.value)} className={fieldCls}>
                    <option value="">Choose...</option>
                    {h.options.map((o) => (
                      <option key={o} value={o}>
                        {o}
                      </option>
                    ))}
                  </select>
                ) : (
                  <textarea
                    rows={h.type === "text" ? 2 : 4}
                    maxLength={5000}
                    value={value}
                    onChange={(e) => a.setDraft(h.question, e.target.value)}
                    className={fieldCls}
                  />
                )}
              </label>
            );
          })}
          {p.heldError && <Notice tone="error">{p.heldError}</Notice>}
          <Actions>
            {p.canRetry !== undefined && (
              <button
                type="button"
                className={primaryBtn}
                disabled={p.retrying || p.retried || p.busy || !p.canRetry}
                onClick={p.onSaveRetry}
              >
                {p.retried
                  ? "Autopilot will retry"
                  : p.retrying
                    ? "Saving..."
                    : questions.length
                      ? "Save and retry autopilot"
                      : "Retry autopilot"}
              </button>
            )}
            {self(true)}
          </Actions>
        </Card>
      );
    }

    case "autopilot":
      return (
        <Card tone="neutral" title={p.autopilotTitle ?? "Autopilot has this"} body={p.autopilotBody}>
          {p.autoProgress && <ProgressSteps progress={p.autoProgress} />}
          <Actions>
            <button type="button" className={btn} disabled={p.busy} onClick={p.onStop}>
              Stop
            </button>
            {self(true)}
          </Actions>
        </Card>
      );

    case "applying":
      return (
        <Card
          tone="neutral"
          title="Autopilot is applying"
          body="It pressed Submit and is waiting for the site to confirm. Jobarr never submits twice, so check the site before applying by hand."
        >
          {p.autoProgress && <ProgressSteps progress={p.autoProgress} />}
          <Actions>{self(true)}</Actions>
        </Card>
      );

    case "applied":
      return (
        <Card
          tone="neutral"
          title="Applied. Nothing left to do."
          body={p.appliedText}
          icon={
            <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-good-soft text-good">
              <Check width={14} height={14} />
            </span>
          }
        >
          <Actions>
            {p.fromJob && (
              <button type="button" className={btn} onClick={p.onTracker}>
                Open in Tracker
              </button>
            )}
            {p.postingUrl && (
              <a href={p.postingUrl} target="_blank" rel="noopener noreferrer" className={btn}>
                {p.applyPage ? "Open apply page" : "Open posting"}
                <External width={14} height={14} className="text-muted" />
              </a>
            )}
          </Actions>
        </Card>
      );

    case "ready":
      return (
        <Card
          tone="good"
          title="Ready to apply"
          body={
            <>
              <span className="block">
                {p.hint ??
                  (p.canAutopilot
                    ? "Your resume and cover letter are done. Let autopilot fill and send the form, or apply on the site yourself."
                    : "Your resume and cover letter are done. Check both PDFs, then submit on the posting yourself.")}
              </span>
              {p.note && <span className="mt-1 block font-semibold">{p.note}</span>}
            </>
          }
        >
          <Actions>
            {p.canAutopilot && (
              <button type="button" className={primaryBtn} disabled={p.busy || p.requested} onClick={p.onAutopilot}>
                {p.requested ? <Check width={14} height={14} /> : <Bolt width={14} height={14} />}
                {p.requested ? "Autopilot will apply" : "Apply with autopilot"}
              </button>
            )}
            {self(false)}
          </Actions>
        </Card>
      );

    default:
      return <Card tone="neutral" title={p.plainTitle ?? "Done"} body={p.plainBody} />;
  }
}
