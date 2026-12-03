// Profile: Details, the master resume and Memory behind one switch. /profile opens on Resume,
// unless the details aren't filled in yet, then on Details.
import type { AppConfig } from "../lib/types";
import { useQuery, type Navigate } from "../lib/router";
import { PageHeader } from "../components/ui";
import { DetailsPanel } from "../components/DetailsPanel";
import { ResumePanel } from "../components/ResumePanel";
import { MemoryPage } from "./MemoryPage";

type Tab = "details" | "resume" | "memory";
const LABEL: Record<Tab, string> = { details: "Details", resume: "Resume", memory: "Memory" };

// tab null = the bare /profile link. Resume's own tab button asks for it with ?tab=resume, so an
// incomplete Profile can still be left for Resume.
export function ProfilePage({
  tab: asked,
  config,
  onNavigate,
}: {
  tab: Tab | null;
  config: AppConfig;
  onNavigate: Navigate;
}) {
  const query = useQuery();
  const tab: Tab = asked ?? (query.get("tab") === "resume" || config.profile_complete ? "resume" : "details");
  const go = (t: Tab) =>
    t === "details"
      ? onNavigate({ name: "profile-details" })
      : t === "memory"
        ? onNavigate({ name: "profile-memory" })
        : onNavigate({ name: "profile" }, { query: { tab: "resume" } });

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:py-8">
      <PageHeader title="Profile" />
      <div role="group" aria-label="Profile section" className="flex w-full rounded-md border border-line p-0.5 sm:w-fit">
        {(["details", "resume", "memory"] as const).map((t) => (
          <button
            key={t}
            type="button"
            aria-pressed={tab === t}
            onClick={() => go(t)}
            className={
              "h-9 flex-1 rounded px-4 text-[14px] font-medium transition-colors sm:h-8 sm:flex-none sm:text-[13px] " +
              (tab === t ? "bg-elevated text-ink" : "text-muted hover:text-ink")
            }
          >
            {LABEL[t]}
          </button>
        ))}
      </div>
      {tab === "details" ? (
        <DetailsPanel />
      ) : tab === "resume" ? (
        <ResumePanel onNavigate={onNavigate} />
      ) : (
        <MemoryPage onNavigate={onNavigate} />
      )}
    </div>
  );
}
