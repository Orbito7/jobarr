// Settings: Jobarr's own knobs: how many jobs tailor at once, the footer default, the job feed.
import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import { useAsync } from "../lib/useAsync";
import type { AppConfig, PluginAbility, SettingsData } from "../lib/types";
import { bumpConfig } from "../lib/useConfig";
import { ErrorState, Loading, PageHeader, quietBtn, Switch, SwitchButton } from "../components/ui";

const CHOICES = [1, 2, 3, 4];

const SUBMIT_HELP = {
  visible: "When a job is filled, autopilot waits until you can see its tab, then counts down 5 seconds and submits.",
  hidden: "Autopilot submits in a background tab without showing you. You approve each job when you click Apply with autopilot.",
};

const ABILITY_LABEL: Record<PluginAbility, string> = {
  board: "Job board",
  extension: "Extension",
  apply: "Auto-apply",
};

export function SettingsPage({ config }: { config: AppConfig }) {
  const res = useAsync((signal) => api.settings(signal), []);
  const [n, setN] = useState<number | null>(null);
  const [footerDefault, setFooterDefault] = useState(false);
  const [feed, setFeed] = useState(false);
  const [submitMode, setSubmitMode] = useState<"visible" | "hidden">("visible");
  const [limit, setLimit] = useState("25");
  const [state, setState] = useState<{ kind: "idle" | "saving" | "saved" | "error"; text?: string }>({ kind: "idle" });

  useEffect(() => {
    if (res.data) {
      setN(res.data.tailor_at_once);
      setFooterDefault(res.data.footer_default);
      setFeed(res.data.feed_enabled);
      setSubmitMode(res.data.autopilot_submit_when_ready);
      setLimit(String(res.data.autopilot_daily_limit));
    }
  }, [res.data]);

  if (res.error) return <ErrorState message={res.error} onRetry={res.reload} />;
  if (n === null) return <Loading label="Loading settings" />;

  async function pick(v: number) {
    if (v === n || state.kind === "saving") return;
    const before = n;
    setN(v);
    setState({ kind: "saving" });
    try {
      const r = await api.saveSettings({ tailor_at_once: v });
      setN(r.tailor_at_once);
      setState({ kind: "saved" });
    } catch (e) {
      setN(before);
      setState({ kind: "error", text: e instanceof ApiError ? e.message : "Couldn't save. Check your connection and try again." });
    }
  }

  async function saveAutopilot(patch: Partial<Omit<SettingsData, "ok">>) {
    if (state.kind === "saving") return;
    setState({ kind: "saving" });
    try {
      const r = await api.saveSettings(patch);
      setSubmitMode(r.autopilot_submit_when_ready);
      setLimit(String(r.autopilot_daily_limit));
      setState({ kind: "saved" });
    } catch (e) {
      if (res.data) {
        setSubmitMode(res.data.autopilot_submit_when_ready);
        setLimit(String(res.data.autopilot_daily_limit));
      }
      setState({ kind: "error", text: e instanceof ApiError ? e.message : "Couldn't save. Check your connection and try again." });
    }
  }

  function commitLimit() {
    const v = Number(limit);
    if (!Number.isInteger(v) || v < 1 || v > 200) {
      setState({ kind: "error", text: "Daily limit must be a whole number from 1 to 200." });
      return;
    }
    if (res.data && v === res.data.autopilot_daily_limit) return;
    void saveAutopilot({ autopilot_daily_limit: v });
  }

  async function flip(key: "footer_default" | "feed_enabled", v: boolean) {
    if (state.kind === "saving") return;
    const set = key === "footer_default" ? setFooterDefault : setFeed;
    set(v);
    setState({ kind: "saving" });
    try {
      const r = await api.saveSettings({ [key]: v });
      set(key === "footer_default" ? r.footer_default : r.feed_enabled);
      setState({ kind: "saved" });
      bumpConfig();
    } catch (e) {
      set(!v);
      setState({ kind: "error", text: e instanceof ApiError ? e.message : "Couldn't save. Check your connection and try again." });
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-5 sm:py-8">
      <PageHeader title="Settings" />
      <section className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4">
        <div className="flex flex-col gap-1">
          <h2 id="tailor-label" className="text-[15px] font-semibold text-ink">Tailor at once</h2>
          <p className="text-pretty text-[13px] text-muted">
            How many jobs Jobarr tailors at the same time. Lower it if the server struggles. A change applies to the next job
            it starts; jobs already tailoring finish as they are.
          </p>
        </div>
        <div role="radiogroup" aria-labelledby="tailor-label" className="flex gap-2">
          {CHOICES.map((v) => (
            <button
              key={v}
              type="button"
              role="radio"
              aria-checked={v === n}
              onClick={() => pick(v)}
              className={
                "tnum h-11 w-14 rounded-md border text-[15px] font-semibold transition-colors sm:h-9 sm:w-12 sm:text-[14px] " +
                (v === n ? "border-accent bg-accent-soft text-accent-ink" : "border-line text-muted hover:bg-elevated hover:text-ink")
              }
            >
              {v}
            </button>
          ))}
        </div>
      </section>
      {config.footer_image && (
        <section className="rounded-lg border border-line bg-surface p-4">
          <Switch
            id="footer-label"
            label="Footer on applications"
            help="You can still change it for one application when you paste a job."
            checked={footerDefault}
            disabled={state.kind === "saving"}
            onChange={(v) => flip("footer_default", v)}
          />
        </section>
      )}
      {(config.plugins.length > 0 || config.plugin_errors.length > 0) && (
        <PluginsSection config={config} />
      )}
      <section className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4">
        <h2 className="text-[15px] font-semibold text-ink">Autopilot</h2>
        <div className="flex flex-col gap-2">
          <h3 id="submit-label" className="text-[14px] font-medium text-ink">Submit when ready</h3>
          <div role="radiogroup" aria-labelledby="submit-label" className="flex gap-2">
            {(["visible", "hidden"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={m === submitMode}
                disabled={state.kind === "saving"}
                onClick={() => {
                  if (m === submitMode) return;
                  setSubmitMode(m);
                  void saveAutopilot({ autopilot_submit_when_ready: m });
                }}
                className={
                  "h-11 rounded-md border px-4 text-[14px] font-semibold capitalize transition-colors sm:h-9 " +
                  (m === submitMode ? "border-accent bg-accent-soft text-accent-ink" : "border-line text-muted hover:bg-elevated hover:text-ink")
                }
              >
                {m}
              </button>
            ))}
          </div>
          <p className="text-pretty text-[13px] text-muted">{SUBMIT_HELP[submitMode]}</p>
        </div>
        <div className="flex flex-col gap-2">
          <label htmlFor="daily-limit" className="text-[14px] font-medium text-ink">Daily limit</label>
          <input
            id="daily-limit"
            type="number"
            inputMode="numeric"
            min={1}
            max={200}
            value={limit}
            onChange={(e) => setLimit(e.target.value)}
            onBlur={commitLimit}
            onKeyDown={(e) => { if (e.key === "Enter") commitLimit(); }}
            className="tnum h-11 w-24 rounded-md border border-line bg-surface px-3 text-[15px] text-ink sm:h-9"
          />
          <p className="text-pretty text-[13px] text-muted">
            Autopilot submits at most this many applications in any 24 hours (1 to 200).
          </p>
        </div>
      </section>
      <section className="rounded-lg border border-line bg-surface p-4">
        <Switch
          id="feed-label"
          label="Job feed"
          help="Shows the Jobs and Saved pages. The feed itself is started on the server."
          checked={feed}
          disabled={state.kind === "saving"}
          onChange={(v) => flip("feed_enabled", v)}
        />
      </section>
      <p role="status" className={"min-h-[18px] text-[12px] " + (state.kind === "error" ? "text-flag-ink" : "text-faint")}>
        {state.kind === "saving" ? "Saving…" : state.kind === "saved" ? "Saved." : state.kind === "error" ? state.text : ""}
      </p>
    </div>
  );
}

function PluginsSection({ config }: { config: AppConfig }) {
  const [on, setOn] = useState<Record<string, boolean>>({});
  const [removed, setRemoved] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setOn(Object.fromEntries(config.plugins.map((p) => [p.key, p.enabled])));
  }, [config.plugins]);

  async function flip(key: string, v: boolean) {
    if (busy) return;
    setBusy(key);
    setError(null);
    setOn((m) => ({ ...m, [key]: v }));
    try {
      await api.setPluginEnabled(key, v);
      bumpConfig();
    } catch (e) {
      setOn((m) => ({ ...m, [key]: !v }));
      setError(e instanceof ApiError ? e.message : "Couldn't save. Check your connection and try again.");
    } finally {
      setBusy(null);
    }
  }

  async function remove(key: string, label: string) {
    if (busy) return;
    if (!window.confirm(`Remove ${label}? Jobarr turns it off. Then you delete its folder yourself.`)) return;
    setBusy(key);
    setError(null);
    try {
      const r = await api.removePlugin(key);
      setRemoved((m) => ({ ...m, [key]: r.folder }));
      setOn((m) => ({ ...m, [key]: false }));
      bumpConfig();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't remove it. Check your connection and try again.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4">
      <h2 className="text-[15px] font-semibold text-ink">Plug-ins</h2>
      <ul className="flex flex-col gap-2">
        {config.plugins.map((p) => {
          const enabled = on[p.key] ?? p.enabled;
          const folder = removed[p.key];
          return (
            <li key={p.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[14px]">
              <span aria-hidden className={enabled ? "text-accent" : "text-faint"}>{enabled ? "●" : "○"}</span>
              <span className="font-medium text-ink">{p.label}</span>
              {p.abilities.length > 0 && (
                <span className="flex flex-wrap items-center gap-1.5">
                  {p.abilities.map((a) => (
                    <span
                      key={a}
                      className="inline-flex h-[22px] shrink-0 items-center whitespace-nowrap rounded border border-line px-2 text-[12px] text-muted"
                    >
                      {ABILITY_LABEL[a]}
                    </span>
                  ))}
                </span>
              )}
              <span className="text-[12px] text-faint">{p.builtin ? "built in" : "add-on"}</span>
              {folder !== undefined ? (
                <span className="basis-full text-[13px] text-muted sm:ml-auto sm:basis-auto">
                  Off. Delete the folder {folder} in your plug-ins folder, then restart Jobarr.
                </span>
              ) : (
                <span className="ml-auto flex items-center gap-2">
                  {!p.builtin && (
                    <button type="button" className={quietBtn} disabled={busy !== null} onClick={() => remove(p.key, p.label)}>
                      Remove
                    </button>
                  )}
                  <SwitchButton ariaLabel={`${p.label} on or off`} checked={enabled} disabled={busy !== null} onChange={(v) => flip(p.key, v)} />
                </span>
              )}
              {enabled && (p.issues ?? []).length > 0 && (
                <ul className="basis-full flex flex-col gap-1.5 pl-6">
                  {(p.issues ?? []).map((issue, i) => (
                    <li
                      key={i}
                      role="alert"
                      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-[13px] text-warn-ink"
                    >
                      <span aria-hidden>!</span>
                      <span className="min-w-0 flex-1">{issue.message}</span>
                      {issue.link && (
                        <a href={issue.link} className="font-medium underline underline-offset-2 hover:text-ink">
                          {issue.action || "Fix this"}
                        </a>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
        {config.plugin_errors.map((e) => (
          <li key={e.name} className="flex flex-wrap items-center gap-x-3 text-[14px] text-flag-ink">
            <span aria-hidden>!</span>
            <span className="font-medium">{e.name}</span>
            <span className="text-[12px]">add-on</span>
            <span className="text-[13px]">not loaded: {e.reason}</span>
          </li>
        ))}
      </ul>
      <p role="status" className="min-h-[18px] text-[12px] text-flag-ink">{error ?? ""}</p>
    </section>
  );
}
