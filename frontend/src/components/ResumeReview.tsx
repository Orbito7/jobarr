// The review half of the Edit page: the request, the check pills, the changes in plain words
// (LaTeX behind "Show LaTeX"), skipped facts, and "How it looks" (the changed page first).
// Desktop: changes left, the PDF page right and sticky. Phone: stacked.
import { useEffect, useMemo, useState } from "react";
import type { ResumeChange, ResumeDraft } from "../lib/types";
import { Notice } from "./ui";
import { External } from "./icons";
import { ResumePage } from "./ResumePanel";

type PillState = true | false | null | "warn";

function Pill({ label, state }: { label: string; state: PillState }) {
  const cls =
    state === true
      ? "border-good/30 bg-good-soft text-good-ink"
      : state === false
        ? "border-flag/30 bg-flag-soft text-flag-ink"
        : state === "warn"
          ? "border-warn/30 bg-warn-soft text-warn-ink"
          : "border-line bg-elevated text-muted";
  const mark = state === true ? "✓" : state === false ? "✕" : state === "warn" ? "!" : "–";
  return (
    <span className={"inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[12px] font-medium " + cls}>
      <span aria-hidden>{mark}</span>
      {label}
    </span>
  );
}

function groupBySection(changes: ResumeChange[]): [string, ResumeChange[]][] {
  const out: [string, ResumeChange[]][] = [];
  for (const c of changes) {
    const last = out[out.length - 1];
    if (last && last[0] === c.section) last[1].push(c);
    else out.push([c.section, [c]]);
  }
  return out;
}

function Changes({ changes }: { changes: ResumeChange[] }) {
  if (changes.length === 0) return <p className="text-[13px] text-muted">No changes to the text.</p>;
  return (
    <div className="flex flex-col gap-4">
      {groupBySection(changes).map(([section, items]) => (
        <section key={section} className="flex flex-col gap-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-faint">{section || "Resume"}</h3>
          {items.map((c, i) => (
            <div key={i} className="rounded-lg border border-line bg-surface p-3">
              <p className="mb-1.5 text-[13px] font-medium text-ink">{c.entry ?? "Section lines"}</p>
              {c.moved && <p className="text-[13px] text-muted">Reordered</p>}
              <ul className="flex flex-col gap-1">
                {c.removed.map((t, j) => (
                  <li key={"r" + j} className="flex gap-2 rounded bg-flag-soft px-2 py-1 text-[13px] leading-relaxed text-flag-ink">
                    <span aria-hidden className="select-none">−</span>
                    <span className="sr-only">Removed: </span>
                    <span className="line-through decoration-flag/60">{t}</span>
                  </li>
                ))}
                {c.added.map((t, j) => (
                  <li key={"a" + j} className="flex gap-2 rounded bg-good-soft px-2 py-1 text-[13px] leading-relaxed text-good-ink">
                    <span aria-hidden className="select-none">+</span>
                    <span className="sr-only">Added: </span>
                    <span>{t}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}

export function ResumeReview({ draft, checking = false }: { draft: ResumeDraft; checking?: boolean }) {
  const isImport = draft.mode === "import";
  const checks = draft.checks;
  const changed = useMemo(() => checks?.changed_pages ?? [], [checks]);
  const [page, setPage] = useState<number>(changed[0] ?? 1);
  const [showLatex, setShowLatex] = useState(false);
  useEffect(() => setPage(changed[0] ?? 1), [draft.id, changed]);

  const pageUrl = draft.page_urls[page - 1];
  // the gate stops before compiling when a text rule fails: then "Compiles" is unknown, not false
  const compileTried = !!checks?.problems.some((p) => p.startsWith("Doesn't compile") || p.startsWith("Compiling took"));

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-4">
        {draft.request && (
          <blockquote className="whitespace-pre-wrap border-l-2 border-accent/60 pl-3 text-[14px] leading-relaxed text-ink">
            {draft.request}
          </blockquote>
        )}
        {draft.title && <p className="text-[15px] font-medium text-ink">{draft.title}</p>}

        {checks && (
          <div className="flex flex-wrap gap-1.5" aria-label="Checks">
            <Pill label="Compiles" state={checks.compiles ? true : compileTried ? false : null} />
            <Pill label={checks.pages ? `${checks.pages} page${checks.pages === 1 ? "" : "s"}` : "Pages"} state={checks.pages ? true : null} />
            <Pill label="Footer ok" state={checks.compiles ? checks.footer : null} />
            <Pill label="Every bullet tagged" state={checks.tagged} />
            {checks.layout_changed && <Pill label="Layout changed" state="warn" />}
          </div>
        )}

        {draft.stale && <Notice tone="warn">The resume changed since this draft. Redraft.</Notice>}
        {draft.error && <Notice tone="error">{draft.error}</Notice>}
        {checks && checks.problems.length > 0 && (
          <Notice tone="error">
            <ul className="flex list-disc flex-col gap-0.5 pl-4">
              {checks.problems.map((p, i) => (
                <li key={i}>{p}</li>
              ))}
            </ul>
          </Notice>
        )}

        <Changes changes={draft.changes} />

        {draft.latex_diff && (
          <div className="flex flex-col gap-2">
            <button
              type="button"
              aria-expanded={showLatex}
              onClick={() => setShowLatex((v) => !v)}
              className="self-start text-[13px] font-medium text-accent-ink hover:underline"
            >
              {showLatex ? "Hide LaTeX" : "Show LaTeX"}
            </button>
            {showLatex && (
              <pre className="max-h-[60vh] overflow-auto rounded-lg border border-line bg-surface p-3 font-mono text-[12px] leading-relaxed text-muted">
                {draft.latex_diff.split("\n").map((ln, i) => (
                  <div
                    key={i}
                    className={ln.startsWith("+") && !ln.startsWith("+++") ? "text-good-ink" : ln.startsWith("-") && !ln.startsWith("---") ? "text-flag-ink" : ""}
                  >
                    {ln || " "}
                  </div>
                ))}
              </pre>
            )}
          </div>
        )}

        {draft.skipped.length > 0 && (
          <section className="flex flex-col gap-2">
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-faint">{isImport ? "Left out" : "Skipped"}</h3>
            <ul className="flex flex-col gap-1.5">
              {draft.skipped.map((s, i) => (
                <li key={s.fact_id ?? i} className="rounded-lg border border-line bg-surface p-3 text-[13px] leading-relaxed">
                  {s.text != null ? (
                    <p className="text-ink">&ldquo;{s.text}&rdquo;</p>
                  ) : (
                    <p className="text-ink">{s.fact ?? `Fact m${s.fact_id}`}</p>
                  )}
                  <p className="text-muted">{s.reason}</p>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>

      <div className="flex min-w-0 flex-col gap-3 self-start lg:sticky lg:top-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="mr-auto text-[13px] font-semibold text-ink">How it looks</h3>
          {draft.page_urls.length > 1 && (
            <div role="group" aria-label="Page" className="flex gap-1">
              {draft.page_urls.map((_, i) => {
                const n = i + 1;
                return (
                  <button
                    key={n}
                    type="button"
                    aria-pressed={page === n}
                    onClick={() => setPage(n)}
                    className={
                      "relative h-8 min-w-8 rounded-md px-2 text-[12px] font-medium transition-colors " +
                      (page === n ? "bg-elevated text-ink" : "text-muted hover:text-ink")
                    }
                  >
                    {n}
                    {changed.includes(n) && (
                      <span aria-label="changed" className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-accent" />
                    )}
                  </button>
                );
              })}
            </div>
          )}
          {draft.pdf_url && (
            <a href={draft.pdf_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[13px] text-accent-ink hover:underline">
              Open full PDF <External width={12} height={12} />
            </a>
          )}
        </div>
        {checking ? (
          <div className="flex items-center justify-center gap-2.5 rounded-lg border border-line bg-surface p-6 text-[13px] text-muted" aria-live="polite">
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-accent" />
            Checking the draft…
          </div>
        ) : pageUrl ? (
          <ResumePage url={pageUrl} n={page} highlight={changed.includes(page)} />
        ) : (
          <p className="rounded-lg border border-line bg-surface p-6 text-center text-[13px] text-muted">
            {compileTried
              ? "It didn't compile, so there's no preview."
              : checks && !checks.ok
                ? "No preview: the draft stopped at the checks above."
                : "No preview."}
          </p>
        )}
      </div>
    </div>
  );
}
