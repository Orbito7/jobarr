import { useEffect, useRef, useState } from "react";
import type { AppConfig, IntakeResponse } from "../lib/types";
import { useQuery, useRouteState, type Navigate } from "../lib/router";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import { Notice } from "../components/ui";
import { IntakeSuccess } from "../components/IntakeSuccess";

export function IntakePage({
  config,
  onNavigate,
}: {
  config: AppConfig;
  onNavigate: Navigate;
}) {
  // Prefill from ?company=&title=&url= on first mount only.
  const query = useQuery();
  const notice = useRouteState<{ notice?: string }>()?.notice ?? null;
  const [company, setCompany] = useState(() => query.get("company") ?? "");
  const [title, setTitle] = useState(() => query.get("title") ?? "");
  const [url, setUrl] = useState(() => query.get("url") ?? "");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const [descMissing, setDescMissing] = useState(false);
  const [applying, setApplying] = useState(false);
  const applyingRef = useRef(false);
  const [done, setDone] = useState<IntakeResponse | null>(null);
  // "Footer on this resume" starts at the Settings value; null until that has loaded, and
  // stays null if the fetch failed and the box was not touched (then no footer is sent).
  const [footer, setFooter] = useState<boolean | null>(null);
  useEffect(() => {
    if (!config.footer_image) return;
    api.settings().then(
      (s) => setFooter((cur) => cur ?? s.footer_default),
      () => {},
    );
  }, [config.footer_image]);

  // First-run setup: until Claude is signed in and the resume is added, a run is refused.
  const setup = useAsync((signal) => api.setup(signal), []);
  const blocked = setup.data?.blocking ?? null;

  const companyMissing = touched && !company.trim();
  const titleMissing = touched && !title.trim();

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setTouched(true);
    if (!company.trim() || !title.trim()) return;
    if (applyingRef.current) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.intake({
        company: company.trim(),
        title: title.trim(),
        url: url.trim(),
        description,
      });
      setDone(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't create the intake file.");
    } finally {
      setSubmitting(false);
    }
  }

  async function applyNow() {
    if (applyingRef.current || submitting) return;
    setTouched(true);
    setError(null);
    if (!company.trim() || !title.trim()) return;
    if (!description.trim()) {
      setDescMissing(true);
      return;
    }
    applyingRef.current = true;
    setApplying(true);
    try {
      const res = await api.createRun({
        intake: { company: company.trim(), title: title.trim(), url: url.trim(), description },
        ...(config.footer_image && footer !== null ? { footer } : {}),
      });
      onNavigate({ name: "run", id: res.run.id });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't queue the run.");
    } finally {
      applyingRef.current = false;
      setApplying(false);
    }
  }

  function reset() {
    setCompany("");
    setTitle("");
    setUrl("");
    setDescription("");
    setTouched(false);
    setDescMissing(false);
    setError(null);
    setDone(null);
  }

  if (done) {
    return (
      <div className="mx-auto w-full max-w-2xl px-4 py-6 sm:px-6 sm:py-10">
        <div className="rounded-xl border border-line bg-surface p-6">
          <IntakeSuccess
            result={done.result}
            jobUrl={done.job_url}
            warning={done.warning}
          />
        </div>
        <div className="mt-4 flex items-center gap-3 text-[12px]">
          <button
            type="button"
            onClick={reset}
            className="h-8 rounded-md bg-accent px-3 font-medium text-app transition-colors hover:brightness-110 active:scale-[0.98]"
          >
            Create another
          </button>
          <button
            type="button"
            onClick={() => onNavigate({ name: "tracker" })}
            className="h-8 rounded-md border border-line bg-elevated px-3 font-medium text-ink transition-colors hover:border-raised hover:bg-raised active:scale-[0.98]"
          >
            View tracker
          </button>
        </div>
      </div>
    );
  }

  const inputCls =
    "h-11 w-full rounded-md border border-line bg-surface px-3 text-[16px] text-ink sm:h-9 sm:text-[13px] " +
    "placeholder:text-faint transition-colors focus:border-accent/60 focus:outline-none";

  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-6 sm:px-6 sm:py-10">
      <div className="mb-6">
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">Paste a job description</h1>
        <p className="mt-2 text-pretty text-[14px] leading-relaxed text-muted">
          <strong className="font-semibold text-ink">Prepare</strong> queues a run that tailors your
          resume and cover letter, then opens its progress.{" "}
          <strong className="font-semibold text-ink">Save intake file only</strong> writes the file
          so you can press Prepare on it later. Existing files are never overwritten.
        </p>
      </div>

      {notice && (
        <div className="mb-4">
          <Notice tone="info">{notice}</Notice>
        </div>
      )}

      {blocked && (
        <div className="mb-4">
          <Notice tone="warn">
            {blocked}{" "}
            <button type="button" onClick={() => onNavigate({ name: "home" })} className="font-semibold hover:underline">
              Go to Home →
            </button>
          </Notice>
        </div>
      )}

      {error && (
        <div className="mb-4">
          <Notice tone="error">{error}</Notice>
        </div>
      )}

      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <fieldset disabled={blocked !== null} className="m-0 flex min-w-0 flex-col gap-4 border-0 p-0 disabled:opacity-60">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <label className="flex flex-col gap-1.5">
              <span className="text-[13px] font-medium text-muted">
                Company name <span className="text-flag-ink">*</span>
              </span>
              <input
                className={inputCls + (companyMissing ? " border-flag/60" : "")}
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                placeholder="e.g. Ramp"
                autoFocus
              />
              {companyMissing && <span className="text-[13px] text-flag-ink">Company is required.</span>}
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-[13px] font-medium text-muted">
                Role title <span className="text-flag-ink">*</span>
              </span>
              <input
                className={inputCls + (titleMissing ? " border-flag/60" : "")}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Software Engineer Intern"
              />
              {titleMissing && <span className="text-[13px] text-flag-ink">Role title is required.</span>}
            </label>
          </div>

          <label className="flex flex-col gap-1.5">
            <span className="text-[13px] font-medium text-muted">
              Apply URL <span className="text-faint">(optional)</span>
            </span>
            <input
              className={inputCls}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://…"
              inputMode="url"
            />
          </label>

          <label className="flex flex-col gap-1.5">
            <span className="text-[13px] font-medium text-muted">
              Job description <span className="text-faint">(leave blank to write a placeholder)</span>
            </span>
            <textarea
              className="min-h-[220px] w-full resize-y rounded-md border border-line bg-surface px-3 py-2.5 font-mono text-[16px] sm:text-[13px] leading-relaxed text-ink placeholder:text-faint transition-colors focus:border-accent/60 focus:outline-none"
              value={description}
              onChange={(e) => {
                setDescription(e.target.value);
                if (descMissing) setDescMissing(false);
              }}
              placeholder="Paste the full JD here…"
            />
            {descMissing && (
              <span className="text-[13px] text-flag-ink">Paste the job description to prepare documents.</span>
            )}
          </label>

          {config.footer_image && (
            <label className="flex w-fit cursor-pointer items-center gap-2.5 text-[14px] text-ink sm:text-[13px]">
              <input
                type="checkbox"
                checked={footer ?? false}
                onChange={(e) => setFooter(e.target.checked)}
                className="h-4 w-4 accent-[var(--color-accent)]"
              />
              Footer on this resume
            </label>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={applyNow}
              disabled={applying || submitting || !config.profile_complete}
              className="inline-flex h-11 items-center gap-2 rounded-md bg-accent px-5 text-[14px] font-semibold text-app transition-[filter,transform] hover:brightness-110 active:scale-[0.98] disabled:opacity-60 sm:h-9 sm:text-[13px]"
            >
              {applying && (
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />
              )}
              Prepare
            </button>
            <button
              type="submit"
              disabled={submitting || applying}
              className="inline-flex h-11 items-center gap-2 rounded-md border border-line bg-elevated px-4 text-[13px] font-medium text-ink transition-colors hover:border-raised hover:bg-raised active:scale-[0.98] disabled:opacity-60 sm:h-9"
            >
              {submitting && (
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-muted/40 border-t-ink" />
              )}
              Save intake file only
            </button>
          </div>
        </fieldset>
      </form>
    </div>
  );
}
