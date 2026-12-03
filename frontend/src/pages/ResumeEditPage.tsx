// Edit resume: write a request (With Claude) or edit the body (By hand), Make draft, then
// review it here and Approve or Discard. One open draft at a time; leaving and coming back
// shows it again. Unlock layout re-asks the password and opens the whole file for 15 min.
import { useCallback, useEffect, useRef, useState } from "react";
import type { ResumeDraft, ResumeInfo } from "../lib/types";
import type { Navigate } from "../lib/router";
import { useRouteState } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { shortTime } from "../lib/format";
import { ErrorState, Loading, Notice } from "../components/ui";
import { ChevronLeft } from "../components/icons";
import { ResumeReview } from "../components/ResumeReview";
import { ResumeImport, NO_TEXT } from "../components/ResumeImport";
import { ImportDetails, useImportDetails } from "../components/ImportDetails";
import { bumpConfig } from "../lib/useConfig";
import { primaryBtn, quietBtn } from "../components/ResumePanel";

type Mode = "claude" | "hand";
export interface FactsState {
  factIds: number[];
  facts: string[];
}

const POLL_MS = 3000;
const errMsg = (e: unknown) => (e instanceof ApiError ? e.message : "Couldn't reach Jobarr. Try again.");

function Spinner() {
  return <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />;
}

function BottomBar({ children }: { children: React.ReactNode }) {
  return (
    <div className="fixed inset-x-0 bottom-[var(--bottom-bar)] z-30 border-t border-line bg-surface/95 backdrop-blur-md md:left-[200px]">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-2 px-4 py-3" aria-live="polite">
        {children}
      </div>
    </div>
  );
}

function Unlock({ until, onChange }: { until: string | null; onChange: (until: string | null) => void }) {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (until) {
    return (
      <div className="flex items-center gap-2 text-[12px] text-warn-ink">
        <span>Layout unlocked until {shortTime(until)}</span>
        <button
          type="button"
          className={quietBtn}
          onClick={async () => {
            await api.resumeLock().catch(() => undefined);
            onChange(null);
          }}
        >
          Lock
        </button>
      </div>
    );
  }
  if (!open) {
    return (
      <button type="button" className={quietBtn} onClick={() => setOpen(true)}>
        Unlock layout
      </button>
    );
  }
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setErr(null);
        try {
          const r = await api.resumeUnlock(pw);
          setPw("");
          setOpen(false);
          onChange(r.unlock_until);
        } catch (e) {
          setErr(errMsg(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <label className="sr-only" htmlFor="unlock-pw">
        Jobarr password
      </label>
      <input
        id="unlock-pw"
        type="password"
        autoComplete="current-password"
        autoFocus
        value={pw}
        onChange={(e) => setPw(e.target.value)}
        placeholder="Jobarr password"
        className="h-10 w-44 rounded-md border border-line bg-surface px-3 text-[16px] text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:h-9 sm:text-[13px]"
      />
      <button type="submit" disabled={busy} className={primaryBtn}>
        {busy && <Spinner />}
        Unlock
      </button>
      <button type="button" className={quietBtn} onClick={() => setOpen(false)}>
        Cancel
      </button>
      {err && <span className="basis-full text-[12px] text-flag-ink">{err}</span>}
    </form>
  );
}

export function ResumeEditPage({ onNavigate }: { onNavigate: Navigate }) {
  const facts = useRouteState<FactsState>();
  const [info, setInfo] = useState<ResumeInfo | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [draft, setDraft] = useState<ResumeDraft | null>(null);
  const [mode, setMode] = useState<Mode>("claude");
  const [request, setRequest] = useState(facts?.factIds?.length ? "Add these facts where they fit." : "");
  const [handText, setHandText] = useState<string | null>(null);
  // what the by-hand text was loaded from: the version and the lock mode at that moment
  const [handBase, setHandBase] = useState<{ versionId: number; unlocked: boolean; original: string } | null>(null);
  const [replaceId, setReplaceId] = useState<number | null>(null);
  const [busy, setBusy] = useState<null | "make" | "approve" | "discard">(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [unlockUntil, setUnlockUntil] = useState<string | null>(null);
  const [pasteFirst, setPasteFirst] = useState(false);
  const factIds = facts?.factIds ?? [];
  // an import draft whose text was read has details to check; one that failed while reading has nothing
  const isImport = draft?.mode === "import";
  const hasContent = !!draft && draft.text.trim() !== "";
  const importEditable = isImport && hasContent && draft!.status !== "drafting";
  const details = useImportDetails(draft, importEditable, setDraft);

  const loadSource = useCallback(async () => {
    setHandText(null);
    try {
      const src = await api.resumeSource();
      setHandBase({ versionId: src.version_id, unlocked: src.unlocked, original: src.text });
      setHandText(src.text);
    } catch (e) {
      setActionErr(errMsg(e));
    }
  }, []);

  const load = useCallback(async () => {
    setLoadErr(null);
    try {
      const r = await api.resume();
      setInfo(r);
      setUnlockUntil(r.unlock_until);
      if (r.open_draft && !factIds.length) setDraft((await api.resumeDraft(r.open_draft.id)).draft);
    } catch (e) {
      setLoadErr(errMsg(e));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // poll while the worker is drafting or checking
  const inProgress = draft?.status === "drafting" || draft?.status === "checking";
  const draftId = draft?.id;
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (!inProgress || draftId == null) return;
    timer.current = window.setInterval(async () => {
      try {
        setDraft((await api.resumeDraft(draftId)).draft);
      } catch {
        /* keep polling */
      }
    }, POLL_MS);
    return () => window.clearInterval(timer.current);
  }, [inProgress, draftId]);

  useEffect(() => {
    if (mode === "hand" && handText === null && !draft) loadSource();
  }, [mode, handText, draft, loadSource]);

  function chooseMode(m: Mode) {
    if (factIds.length && m === "hand") return;
    setMode(m);
  }

  async function makeDraft(replace = replaceId !== null) {
    setBusy("make");
    setActionErr(null);
    const body =
      mode === "claude"
        ? { mode, request, fact_ids: factIds.length ? factIds : undefined, replace }
        : { mode, text: handText ?? "", replace, base_version_id: handBase?.versionId, unlocked: !!handBase?.unlocked };
    try {
      const r = await api.resumeDraftCreate(body);
      setDraft(r.draft);
      setReplaceId(null);
      // the facts from Memory are spent: a refresh or Back must show this draft, not the composer
      if (factIds.length) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && (e.body as { open_draft_id?: number })?.open_draft_id) {
        setBusy(null);
        // await it: returning the promise without await would run the finally below at once
        // and re-enable the button while the replace request is still in flight
        if (window.confirm("Replace the draft you haven't approved?")) return await makeDraft(true);
        return;
      }
      setActionErr(errMsg(e));
    } finally {
      setBusy(null);
    }
  }

  async function approve() {
    if (!draft) return;
    setBusy("approve");
    setActionErr(null);
    try {
      if (isImport) {
        // the blur that Save caused may have queued a details save, and the re-check follows it:
        // wait for both, then approve with whatever is typed now
        const until = Date.now() + 90_000;
        for (;;) {
          if (details.busy()) await new Promise((res) => setTimeout(res, 150));
          else {
            const cur = (await api.resumeDraft(draft.id)).draft;
            if (cur.status !== "checking") {
              setDraft(cur);
              if (cur.status !== "ready" || !cur.checks?.ok) {
                setActionErr("The draft didn't pass its checks. See above.");
                return;
              }
              break;
            }
            await new Promise((res) => setTimeout(res, 1000));
          }
          if (Date.now() > until) {
            setActionErr("The check is taking too long. Try Save again in a moment.");
            return;
          }
        }
      }
      const r = await api.resumeApprove(draft.id, isImport ? (details.body() ?? undefined) : undefined);
      if (isImport) bumpConfig(); // the Profile is complete now: Home's setup card and the paste page follow
      onNavigate({ name: "profile" }, { query: { tab: "resume" }, state: { approved: r.version_id } });
    } catch (e) {
      const field = e instanceof ApiError ? (e.body as { field?: string } | undefined)?.field : undefined;
      if (isImport && field) details.setError({ field, text: errMsg(e) });
      else setActionErr(errMsg(e));
      try {
        setDraft((await api.resumeDraft(draft.id)).draft);
      } catch {
        /* the error above is enough */
      }
    } finally {
      setBusy(null);
    }
  }

  async function discard() {
    if (!draft) return;
    setBusy("discard");
    setActionErr(null);
    try {
      await api.resumeDiscard(draft.id);
    } catch (e) {
      // 409 = the draft is no longer open (approved or discarded elsewhere): nothing to discard.
      // Anything else (no connection, server error): the draft is still there, so keep it.
      if (!(e instanceof ApiError && e.status === 409)) {
        setActionErr(errMsg(e));
        setBusy(null);
        return;
      }
    }
    setDraft(null);
    setRequest("");
    setHandText(null);
    setReplaceId(null);
    setBusy(null);
  }

  function tryAgain() {
    if (!draft) return;
    setPasteFirst(draft.error === NO_TEXT);
    setReplaceId(draft.id);
    setDraft(null);
  }

  async function importStarted(id: number) {
    try {
      setDraft((await api.resumeDraft(id)).draft);
      setReplaceId(null);
    } catch (e) {
      setActionErr(errMsg(e));
    }
  }

  function redraft() {
    if (!draft || draft.mode === "import") return;
    setMode(draft.mode);
    setRequest(draft.request);
    if (draft.mode === "hand") {
      setHandText(draft.text);
      setHandBase({ versionId: draft.base_version_id, unlocked: draft.layout_unlocked, original: draft.text });
    }
    setReplaceId(draft.status === "approved" || draft.status === "discarded" ? null : draft.id);
    setDraft(null);
  }

  // Unlock/Lock changes what By hand edits (body or whole file). Reload the text only when
  // it's untouched or the user agrees to drop their edits; otherwise it keeps its old mode.
  function onUnlock(until: string | null) {
    setUnlockUntil(until);
    if (draft || handText === null) return;
    // unlocking again after the 15 minutes ran out: the text is already whole-file, keep it
    if (handBase !== null && handBase.unlocked === (until !== null)) return;
    const edited = handBase !== null && handText !== handBase.original;
    if (!edited) {
      if (mode === "hand") loadSource();
      else setHandText(null);
    } else if (window.confirm("Reload the text for the new mode? Your edits so far will be lost.")) {
      loadSource();
    }
  }

  // the unlock ends on its own after 15 minutes
  useEffect(() => {
    if (!unlockUntil) return;
    const ms = Date.parse(unlockUntil) - Date.now();
    const t = window.setTimeout(() => setUnlockUntil(null), Math.max(0, ms));
    return () => window.clearTimeout(t);
  }, [unlockUntil]);

  if (loadErr) return <ErrorState message={loadErr} onRetry={load} />;
  if (!info) return <Loading label="Loading resume" />;

  const template = info.is_template;
  const importFailed = isImport && draft!.status === "failed" && !hasContent;
  const reviewing = draft && !importFailed && (draft.status === "ready" || draft.status === "failed");
  const showReview = !!draft && !importFailed && (reviewing || (importEditable && draft.status === "checking"));
  const closed = draft && (draft.status === "approved" || draft.status === "discarded");
  const canApprove =
    !!draft && !draft.stale && ((draft.status === "ready" && !!draft.checks?.ok) || (importEditable && draft.status === "checking"));
  const composeOk = mode === "claude" ? request.trim().length > 0 : (handText ?? "").trim().length > 0;

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-4 pb-32 pt-5 sm:pt-8">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <button
          type="button"
          onClick={() => onNavigate({ name: "profile" }, { query: { tab: "resume" } })}
          className="inline-flex h-9 items-center gap-1 rounded-md pr-2 text-[13px] text-muted hover:text-ink"
        >
          <ChevronLeft width={14} height={14} /> Profile
        </button>
        <h1 className="mr-auto text-[20px] font-semibold tracking-tight text-ink">{template ? "Add your resume" : "Edit resume"}</h1>
        {!draft && !template && <Unlock until={unlockUntil} onChange={onUnlock} />}
      </header>

      {actionErr && <Notice tone="error">{actionErr}</Notice>}

      {/* ---------- composer ---------- */}
      {(!draft || closed) && template && (
        <ResumeImport key={replaceId ?? "new"} replaceId={replaceId} startPasting={pasteFirst} onStarted={importStarted} />
      )}
      {(!draft || closed) && info.live && !template && (
        <div className="flex flex-col gap-3">
          {closed && <Notice tone="info">That draft was {draft!.status}. Start a new one.</Notice>}
          <div role="group" aria-label="How to edit" className="flex w-full rounded-md border border-line p-0.5">
            {(["claude", "hand"] as Mode[]).map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={mode === m}
                disabled={m === "hand" && factIds.length > 0}
                onClick={() => chooseMode(m)}
                className={
                  "h-10 flex-1 rounded text-[14px] font-medium transition-colors disabled:opacity-40 " +
                  (mode === m ? "bg-elevated text-ink" : "text-muted hover:text-ink")
                }
              >
                {m === "claude" ? "With Claude" : "By hand"}
              </button>
            ))}
          </div>

          {factIds.length > 0 && mode === "claude" && (
            <section className="flex flex-col gap-1.5 rounded-lg border border-line bg-surface p-3">
              <h2 className="text-[11px] font-semibold uppercase tracking-wider text-faint">Facts to add</h2>
              <ul className="flex list-disc flex-col gap-1 pl-4 text-[13px] leading-relaxed text-ink">
                {facts!.facts.map((f, i) => (
                  <li key={i}>{f}</li>
                ))}
              </ul>
            </section>
          )}

          {mode === "claude" ? (
            <textarea
              aria-label="What should change"
              value={request}
              onChange={(e) => setRequest(e.target.value)}
              placeholder="What should change? Paste notes if you like."
              rows={10}
              className="min-h-[40vh] w-full rounded-md border border-line bg-surface p-3 text-[16px] leading-relaxed text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:text-[14px]"
            />
          ) : handText === null ? (
            <Loading label="Loading the resume text" />
          ) : (
            <>
              <p className="text-[12px] text-muted">
                {handBase?.unlocked
                  ? "The whole file, preamble and header included."
                  : "From the first \\section on. The preamble and header stay as they are."}
              </p>
              <textarea
                aria-label="Resume LaTeX"
                value={handText}
                onChange={(e) => setHandText(e.target.value)}
                spellCheck={false}
                autoCapitalize="off"
                autoCorrect="off"
                className="min-h-[60vh] w-full rounded-md border border-line bg-surface p-3 font-mono text-[13px] leading-relaxed text-ink focus:border-accent/60 focus:outline-none"
              />
            </>
          )}

          <BottomBar>
            <button
              type="button"
              onClick={() => makeDraft()}
              disabled={busy !== null || !composeOk}
              className={primaryBtn + " h-11 flex-1 sm:h-11"}
            >
              {busy === "make" && <Spinner />}
              Make draft
            </button>
          </BottomBar>
        </div>
      )}

      {/* ---------- progress ---------- */}
      {draft && inProgress && !showReview && (
        <div className="flex flex-col items-center gap-3 rounded-lg border border-line bg-surface px-6 py-12 text-center">
          <span className="h-5 w-5 animate-spin rounded-full border-2 border-line border-t-accent" />
          <p className="text-[14px] text-ink">
            {draft.status === "checking"
              ? "Checking the draft…"
              : draft.mode === "import" && !draft.retry_after
                ? "Reading your resume…"
              : draft.retry_after
                ? `Claude's usage limit is reached. It tries again after ${shortTime(draft.retry_after)}.`
                : "Claude is editing… (about a minute)"}
          </p>
          <p className="max-w-sm text-[13px] text-muted">You can leave this page; Profile shows when it's ready.</p>
          {draft.request && (
            <blockquote className="mt-2 max-w-xl whitespace-pre-wrap border-l-2 border-accent/60 pl-3 text-left text-[13px] text-muted">
              {draft.request}
            </blockquote>
          )}
          <BottomBar>
            <button type="button" onClick={discard} disabled={busy !== null} className={quietBtn + " ml-auto"}>
              {busy === "discard" ? "Discarding…" : "Discard"}
            </button>
          </BottomBar>
        </div>
      )}

      {/* ---------- a failed import: nothing was read, so there is nothing to review ---------- */}
      {draft && importFailed && (
        <div className="flex flex-col gap-3">
          <Notice tone="error">{draft.error ?? "Couldn't read your resume. Try again."}</Notice>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={tryAgain} disabled={busy !== null} className={primaryBtn + " h-11 w-full sm:h-9 sm:w-auto"}>
              Try again
            </button>
            <button type="button" onClick={discard} disabled={busy !== null} className={quietBtn + " border border-line"}>
              {busy === "discard" ? "Discarding…" : "Discard"}
            </button>
          </div>
        </div>
      )}

      {/* ---------- review ---------- */}
      {draft && showReview && (
        <>
          {importEditable && <ImportDetails state={details} />}
          <ResumeReview draft={draft} checking={draft.status === "checking"} />
          <BottomBar>
            {!isImport && (
              <button
                type="button"
                onClick={redraft}
                className="mr-auto basis-full text-left text-[13px] font-medium text-accent-ink hover:underline sm:basis-auto"
              >
                ← Change the request and redraft
              </button>
            )}
            {isImport && draft.status === "failed" && (
              <>
                <p className="basis-full text-[13px] text-muted">The checks above failed. Try again, or discard it.</p>
                <button type="button" onClick={tryAgain} disabled={busy !== null} className={primaryBtn + " h-11 flex-1 sm:h-11 sm:flex-none sm:px-6"}>
                  Try again
                </button>
              </>
            )}
            <button type="button" onClick={discard} disabled={busy !== null} className={quietBtn + " h-11 flex-1 justify-center border border-line sm:ml-auto sm:flex-none sm:px-5"}>
              {busy === "discard" ? "Discarding…" : "Discard"}
            </button>
            <button
              type="button"
              onClick={approve}
              disabled={!canApprove || busy !== null}
              className={primaryBtn + " h-11 flex-1 sm:h-11 sm:flex-none sm:px-6"}
            >
              {busy === "approve" && <Spinner />}
              {isImport ? "Save resume and details" : "Approve"}
            </button>
          </BottomBar>
        </>
      )}
    </div>
  );
}
