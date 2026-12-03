// Home's "Get set up" card: the three first-run steps, until all are done. A done step shows a
// check and its title; the first open step shows its hint and action; later ones show titles only.
import type { SetupResponse } from "../lib/types";
import type { Navigate } from "../lib/router";
import { CopyButton, primaryBtn } from "./ui";
import { Check } from "./icons";

export function SetupChecklist({ onNavigate, setup }: { onNavigate: Navigate; setup: SetupResponse | null }) {
  // quiet while loading or when the call fails: Home works without it
  if (!setup || setup.complete) return null;
  const steps = setup.steps;
  const first = steps.findIndex((s) => !s.done);

  return (
    <section aria-labelledby="setup-title" className="min-w-0 rounded-lg border border-accent/30 bg-surface p-4">
      <h2 id="setup-title" className="mb-3 text-[15px] font-semibold text-ink">
        Get set up
      </h2>
      <ol className="flex flex-col gap-3">
        {steps.map((s, i) => (
          <li key={s.key} className="flex items-start gap-3">
            <span
              aria-hidden
              className={
                "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold " +
                (s.done ? "border-good/40 bg-good-soft text-good-ink" : i === first ? "border-accent/50 text-accent-ink" : "border-line text-faint")
              }
            >
              {s.done ? <Check width={12} height={12} /> : i + 1}
            </span>
            <div className="flex min-w-0 flex-1 flex-col gap-2">
              <p className={"text-[14px] " + (i === first ? "font-medium text-ink" : s.done ? "text-muted" : "text-muted")}>
                {s.done && <span className="sr-only">Done: </span>}
                {s.title}
              </p>
              {i === first && (
                <>
                  {s.hint && <p className="text-pretty text-[13px] leading-relaxed text-muted">{s.hint}</p>}
                  {s.command && (
                    <div className="flex items-start gap-2 rounded-md border border-line bg-app p-2">
                      <code className="min-w-0 flex-1 break-all font-mono text-[12px] leading-relaxed text-ink">{s.command}</code>
                      <CopyButton text={s.command} />
                    </div>
                  )}
                  {s.key === "resume" && (
                    <button
                      type="button"
                      className={primaryBtn + " w-full sm:w-fit"}
                      onClick={() => onNavigate({ name: "profile" }, { query: { tab: "resume" } })}
                    >
                      Add your resume
                    </button>
                  )}
                  {s.key === "try" && (
                    <button type="button" className={primaryBtn + " w-full sm:w-fit"} onClick={() => onNavigate({ name: "intake" })}>
                      Paste a job
                    </button>
                  )}
                </>
              )}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
