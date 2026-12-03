// Skill-match (green) and red-flag (red) badges — the visually prominent
// heuristic signals on each job row. Red-flag shows the matched phrase(s) on
// hover via a lightweight CSS tooltip (no library) plus a title fallback.
import type { Badges } from "../lib/types";

export function SkillMatchBadge({ terms, compact }: { terms: string[]; compact?: boolean }) {
  if (!terms.length) return null;
  // Phone rows have one line for meta, so compact shows the count only.
  const label = compact
    ? `match${terms.length > 1 ? ` ×${terms.length}` : ""}`
    : terms[0] + (terms.length > 1 ? ` +${terms.length - 1}` : "");
  return (
    <span
      title={`skill match: ${terms.join(", ")}`}
      className="inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded border border-good/35 bg-good-soft px-1.5 text-[11px] font-semibold text-good-ink"
    >
      <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-good" />
      {label}
    </span>
  );
}

export function RedFlagBadge({ flags }: { flags: Badges["red_flags"] }) {
  if (!flags.length) return null;
  const summary = flags.map((f) => `${f.field}: "${f.phrase}"`).join("\n");
  return (
    <span className="group relative inline-flex shrink-0">
      <span
        title={summary}
        className="inline-flex h-5 cursor-help items-center gap-1 whitespace-nowrap rounded border border-flag/40 bg-flag-soft px-1.5 text-[11px] font-semibold text-flag-ink"
      >
        <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-flag" />
        flag{flags.length > 1 ? ` ×${flags.length}` : ""}
      </span>
      {/* Hover card: shows the exact matched phrase(s). */}
      <span
        role="tooltip"
        className="pointer-events-none absolute left-0 top-[calc(100%+6px)] z-30 hidden w-max max-w-[240px] rounded-md border border-line bg-raised px-2.5 py-1.5 text-left text-[11px] font-normal normal-case tracking-normal text-ink shadow-lg shadow-black/40 group-hover:block"
      >
        <span className="mb-0.5 block text-[11px] font-semibold text-flag-ink">
          matched filters.yml excludes
        </span>
        {flags.map((f, i) => (
          <span key={i} className="block text-muted">
            <span className="text-faint">{f.field}</span> ·{" "}
            <span className="text-flag-ink">“{f.phrase}”</span>
          </span>
        ))}
      </span>
    </span>
  );
}
