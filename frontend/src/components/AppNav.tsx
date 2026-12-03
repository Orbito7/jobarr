// App navigation: a left sidebar from md up (split-screen included), a bottom
// tab bar on phones. Counts come from /api/counts via useCounts().
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { Navigate, Route } from "../lib/router";
import { useCounts } from "../lib/useCounts";
import { Briefcase, Bookmark, Brain, Gear, House, LogoMark, More, Play, Rows, Plus } from "./icons";

type NavName = "home" | "jobs" | "saved" | "runs" | "profile" | "tracker" | "settings";

const ITEMS: { route: NavName; label: string; icon: (size: number) => ReactNode }[] = [
  { route: "home", label: "Home", icon: (s) => <House width={s} height={s} /> },
  { route: "jobs", label: "Jobs", icon: (s) => <Briefcase width={s} height={s} /> },
  { route: "saved", label: "Saved", icon: (s) => <Bookmark width={s} height={s} /> },
  { route: "runs", label: "Runs", icon: (s) => <Play width={s} height={s} /> },
  { route: "profile", label: "Profile", icon: (s) => <Brain width={s} height={s} /> },
  { route: "tracker", label: "Tracker", icon: (s) => <Rows width={s} height={s} /> },
];

const SETTINGS_ITEM = { route: "settings" as NavName, label: "Settings", icon: (s: number) => <Gear width={s} height={s} /> };
// Phone: the bar shows these; everything else lives in the More sheet.
const BAR: NavName[] = ["home", "jobs"];
const MORE: NavName[] = ["tracker", "saved", "profile", "settings"];

function isActive(item: NavName, route: Route): boolean {
  // A run detail page keeps Runs highlighted; every Profile page keeps Profile.
  return (
    item === route.name ||
    (item === "runs" && route.name === "run") ||
    (item === "profile" && (route.name === "profile-details" || route.name === "profile-memory" || route.name === "resume-edit"))
  );
}

function CountPill({ n, accent, label }: { n: number; accent?: boolean; label: string }) {
  if (n <= 0) return null;
  return (
    <span
      aria-label={label}
      className={
        "tnum grid h-5 min-w-5 place-items-center rounded-full px-1.5 text-[11px] font-semibold " +
        (accent ? "bg-accent-soft text-accent-ink" : "bg-raised text-muted")
      }
    >
      {n}
    </span>
  );
}

export function AppNav({ route, onNavigate, feedEnabled }: { route: Route; onNavigate: Navigate; feedEnabled: boolean }) {
  const { counts } = useCounts();
  const countFor = (r: NavName) =>
    r === "saved" ? (
      <CountPill n={counts?.saved ?? 0} label={`${counts?.saved} saved`} />
    ) : r === "runs" ? (
      <CountPill n={counts?.runs_active ?? 0} accent label={`${counts?.runs_active} queued or running`} />
    ) : null;
  const items = feedEnabled ? ITEMS : ITEMS.filter((i) => i.route !== "jobs" && i.route !== "saved");
  const moreItems = [...ITEMS, SETTINGS_ITEM].filter((i) => MORE.includes(i.route) && (feedEnabled || i.route !== "saved"))
    .sort((a, b) => MORE.indexOf(a.route) - MORE.indexOf(b.route));
  const pasteActive = route.name === "intake";

  return (
    <>
      {/* desktop / split screen */}
      <nav
        aria-label="Main"
        className="fixed inset-y-0 left-0 z-40 hidden w-[200px] flex-col gap-1 border-r border-line bg-surface px-3 py-4 md:flex"
      >
        <span className="flex items-center gap-2 px-3 pb-4 text-[15px] font-semibold tracking-tight text-ink">
          <LogoMark width={16} height={21} />
          Jobarr
        </span>
        {items.map((item) => {
          const active = isActive(item.route, route);
          return (
            <button
              key={item.route}
              type="button"
              onClick={() => onNavigate({ name: item.route })}
              aria-current={active ? "page" : undefined}
              className={
                "flex h-9 items-center gap-2.5 rounded-md px-3 text-[14px] font-medium transition-colors " +
                (active ? "bg-elevated text-ink" : "text-muted hover:bg-elevated/60 hover:text-ink")
              }
            >
              <span className={active ? "text-accent-ink" : "text-faint"}>{item.icon(16)}</span>
              <span className="flex-1 text-left">{item.label}</span>
              {countFor(item.route)}
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => onNavigate({ name: "intake" })}
          aria-current={pasteActive ? "page" : undefined}
          className={
            "mt-4 flex h-9 items-center justify-center gap-1.5 rounded-md bg-accent px-3 text-[14px] font-semibold text-app transition-[filter] hover:brightness-110 " +
            (pasteActive ? "ring-2 ring-accent-ink/50 ring-offset-2 ring-offset-surface" : "")
          }
        >
          <Plus width={15} height={15} />
          Paste a job
        </button>
        <button
          type="button"
          onClick={() => onNavigate({ name: "settings" })}
          aria-current={route.name === "settings" ? "page" : undefined}
          className={
            "mt-auto flex h-9 items-center gap-2.5 rounded-md px-3 text-[14px] font-medium transition-colors " +
            (route.name === "settings" ? "bg-elevated text-ink" : "text-muted hover:bg-elevated/60 hover:text-ink")
          }
        >
          <span className={route.name === "settings" ? "text-accent-ink" : "text-faint"}><Gear width={16} height={16} /></span>
          <span className="flex-1 text-left">Settings</span>
        </button>
      </nav>

      {/* phone */}
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-40 flex border-t border-line bg-surface/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-md md:hidden"
      >
        {items.filter((i) => BAR.includes(i.route)).map((item) => (
          <BarTab key={item.route} item={item} active={isActive(item.route, route)} onClick={() => onNavigate({ name: item.route })} count={countFor(item.route)} />
        ))}
        <button
          type="button"
          onClick={() => onNavigate({ name: "intake" })}
          aria-current={pasteActive ? "page" : undefined}
          className="flex h-[60px] flex-1 flex-col items-center justify-start gap-1 text-[11px] font-medium text-accent-ink"
        >
          <span
            className={
              "-mt-2 grid h-11 w-11 place-items-center rounded-full bg-accent text-app ring-2 ring-app " +
              (pasteActive ? "outline outline-2 outline-offset-2 outline-accent-ink/50" : "")
            }
          >
            <Plus width={20} height={20} />
          </span>
          Paste
        </button>
        {items.filter((i) => i.route === "runs").map((item) => (
          <BarTab key={item.route} item={item} active={isActive(item.route, route)} onClick={() => onNavigate({ name: item.route })} count={countFor(item.route)} />
        ))}
        <MoreMenu route={route} onNavigate={onNavigate} items={moreItems} countFor={countFor} savedCount={feedEnabled ? (counts?.saved ?? 0) : 0} />
      </nav>
    </>
  );
}

function BarTab({ item, active, onClick, count }: { item: { label: string; icon: (size: number) => ReactNode }; active: boolean; onClick: () => void; count: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={
        "relative flex h-[60px] flex-1 flex-col items-center justify-center gap-1 text-[11px] font-medium " +
        (active ? "text-accent-ink" : "text-muted")
      }
    >
      {item.icon(20)}
      {item.label}
      <span className="absolute left-1/2 top-1.5 ml-2">{count}</span>
    </button>
  );
}

function MoreMenu({
  route,
  onNavigate,
  items,
  countFor,
  savedCount,
}: {
  route: Route;
  onNavigate: Navigate;
  items: { route: NavName; label: string; icon: (size: number) => ReactNode }[];
  countFor: (r: NavName) => ReactNode;
  savedCount: number;
}) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(false); // drives the slide transition
  const btnRef = useRef<HTMLButtonElement>(null);
  const sheetRef = useRef<HTMLDivElement>(null);
  const restoreFocus = useRef(false); // true when closed by Escape or the scrim
  const active = items.some((i) => isActive(i.route, route));
  const routeKey = JSON.stringify(route);

  // Close on route change.
  useEffect(() => setOpen(false), [routeKey]);

  function close(returnFocus: boolean) {
    restoreFocus.current = returnFocus;
    setShown(false);
    // Let the slide-out play, then unmount.
    window.setTimeout(() => setOpen(false), window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 180);
  }

  useEffect(() => {
    if (!open) return;
    const main = document.querySelector<HTMLElement>("main");
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    main?.setAttribute("inert", "");
    sheetRef.current?.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
    const raf = requestAnimationFrame(() => setShown(true));

    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        close(true);
      } else if (e.key === "Tab") {
        const els = Array.from(sheetRef.current?.querySelectorAll<HTMLElement>("button") ?? []);
        if (!els.length) return;
        const first = els[0];
        const last = els[els.length - 1];
        const cur = document.activeElement;
        const inside = !!cur && !!sheetRef.current?.contains(cur);
        if (e.shiftKey && (cur === first || !inside)) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (cur === last || !inside)) {
          e.preventDefault();
          first.focus();
        }
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      main?.removeAttribute("inert");
      if (restoreFocus.current) btnRef.current?.focus({ preventScroll: true });
      else main?.focus({ preventScroll: true });
      restoreFocus.current = false;
    };
  }, [open]);

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        onClick={() => (open ? close(true) : setOpen(true))}
        aria-expanded={open}
        aria-controls={open ? "more-sheet" : undefined}
        className={
          "relative flex h-[60px] flex-1 flex-col items-center justify-center gap-1 text-[11px] font-medium " +
          (active ? "text-accent-ink" : "text-muted")
        }
      >
        <span className="relative">
          <More width={20} height={20} />
          {savedCount > 0 && <span aria-hidden className="absolute -right-1 -top-0.5 h-2 w-2 rounded-full bg-accent" />}
        </span>
        More
        {savedCount > 0 && <span className="sr-only">, {savedCount} saved</span>}
      </button>
      {open &&
        createPortal(
          <div className="fixed inset-0 z-[60] md:hidden">
            <div
              aria-hidden
              onClick={() => close(true)}
              className={"absolute inset-0 bg-black/60 transition-opacity duration-200 motion-reduce:transition-none " + (shown ? "opacity-100" : "opacity-0")}
            />
            <div
              ref={sheetRef}
              id="more-sheet"
              role="dialog"
              aria-modal="true"
              aria-label="More"
              className={
                "absolute inset-x-0 bottom-0 overscroll-contain rounded-t-2xl border-t border-line bg-elevated px-3 pb-[calc(env(safe-area-inset-bottom)+0.75rem)] pt-2 transition-transform duration-200 ease-out motion-reduce:transition-none " +
                (shown ? "translate-y-0" : "translate-y-full")
              }
            >
              <div aria-hidden className="mx-auto mb-2 h-1 w-9 rounded-full bg-line" />
              {items.map((item) => {
                const a = isActive(item.route, route);
                return (
                  <button
                    key={item.route}
                    type="button"
                    onClick={() => {
                      restoreFocus.current = false;
                      setOpen(false);
                      onNavigate({ name: item.route });
                    }}
                    aria-current={a ? "page" : undefined}
                    className={
                      "flex min-h-12 w-full items-center gap-3 rounded-md px-3 text-[15px] font-medium " +
                      (a ? "text-accent-ink" : "text-ink")
                    }
                  >
                    <span className={a ? "text-accent-ink" : "text-faint"}>{item.icon(20)}</span>
                    <span className="flex-1 text-left">{item.label}</span>
                    {countFor(item.route)}
                  </button>
                );
              })}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
