// Post-submit view shared by the Intake page and the Tailor slide-over. Keeps
// what was saved.
import type { IntakeResult } from "../lib/types";
import { safeHttpUrl } from "../lib/format";
import { Notice } from "./ui";
import { Check, External } from "./icons";

export function IntakeSuccess({
  result,
  jobUrl,
  warning,
  source,
}: {
  result: IntakeResult;
  jobUrl?: string | null;
  warning?: string | null;
  source?: string | null;
}) {
  const postingHref = safeHttpUrl(jobUrl);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <span className="grid h-6 w-6 place-items-center rounded-full bg-good-soft ring-1 ring-good/40">
          <Check width={14} height={14} className="text-good-ink" />
        </span>
        <h2 className="text-[14px] font-semibold tracking-tight text-ink">Intake file created</h2>
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[12px]">
        <dt className="text-faint">slug</dt>
        <dd className="tnum font-mono text-ink">{result.slug}</dd>
        <dt className="text-faint">file</dt>
        <dd className="break-all font-mono text-[11px] text-muted">{result.path}</dd>
        {source && (
          <>
            <dt className="text-faint">source</dt>
            <dd className="font-mono text-[11px] text-muted">{source}</dd>
          </>
        )}
        {postingHref && (
          <>
            <dt className="text-faint">posting</dt>
            <dd className="truncate">
              <a
                href={postingHref}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-accent-ink hover:underline"
              >
                open <External width={12} height={12} />
              </a>
            </dd>
          </>
        )}
      </dl>

      {warning && <Notice tone="warn">{warning}</Notice>}

      <p className="text-[12px] leading-relaxed text-faint">
        To tailor it, press Prepare in Jobarr. The run adds the tracker row itself (status{" "}
        <code className="font-mono text-muted">prepared</code>).
      </p>
    </div>
  );
}
