// Minimal path router — no routing dependency. Flask serves index.html for any
// non-/api path, so deep links and refresh on /jobs, /tracker, /intake or /runs/12
// resolve to the SPA shell and this hook picks the route back up.
import { useEffect, useState } from "react";

export type Route =
  | {
      name:
        | "home"
        | "jobs"
        | "saved"
        | "tracker"
        | "intake"
        | "runs"
        | "profile"
        | "profile-details"
        | "profile-memory"
        | "resume-edit"
        | "settings";
    }
  | { name: "run"; id: number };

export interface NavigateOptions {
  query?: Record<string, string>;
  state?: unknown;
  /** Replace the current history entry instead of adding one (a redirect). */
  replace?: boolean;
}

export type Navigate = (r: Route, opts?: NavigateOptions) => void;

export function routePath(r: Route): string {
  switch (r.name) {
    case "home":
      return "/";
    case "run":
      return `/runs/${r.id}`;
    case "profile-details":
      return "/profile/details";
    case "profile-memory":
      return "/profile/memory";
    case "resume-edit":
      return "/profile/resume/edit";
    default:
      return `/${r.name}`;
  }
}

export function routesEqual(a: Route, b: Route): boolean {
  return a.name === b.name && (a.name !== "run" || (b.name === "run" && a.id === b.id));
}

function toRoute(pathname: string): Route {
  const m = /^\/runs\/(\d+)\/?$/.exec(pathname);
  if (m) return { name: "run", id: Number(m[1]) };
  if (pathname.startsWith("/runs")) return { name: "runs" };
  if (pathname.startsWith("/saved")) return { name: "saved" };
  if (pathname.startsWith("/tracker")) return { name: "tracker" };
  if (pathname.startsWith("/profile/resume/edit")) return { name: "resume-edit" };
  if (pathname.startsWith("/profile/details")) return { name: "profile-details" };
  if (pathname.startsWith("/profile/memory") || pathname.startsWith("/memory")) return { name: "profile-memory" };
  if (pathname.startsWith("/profile")) return { name: "profile" };
  if (pathname.startsWith("/settings")) return { name: "settings" };
  if (pathname.startsWith("/intake")) return { name: "intake" };
  if (pathname.startsWith("/jobs")) return { name: "jobs" };
  return { name: "home" };
}

interface Loc {
  route: Route;
  search: string;
  state: unknown;
}

function readLoc(): Loc {
  return {
    route: toRoute(window.location.pathname),
    search: window.location.search,
    state: window.history.state,
  };
}

const NAV_EVENT = "jobhub:navigate";

function useLoc(): Loc {
  const [loc, setLoc] = useState<Loc>(readLoc);

  // Every hook instance re-reads the location on popstate and on navigate(),
  // so components calling useQuery() stay in sync with App's useRoute().
  useEffect(() => {
    const sync = () => setLoc(readLoc());
    window.addEventListener("popstate", sync);
    window.addEventListener(NAV_EVENT, sync);
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener(NAV_EVENT, sync);
    };
  }, []);

  return loc;
}

const navigate: Navigate = (r, opts) => {
  const params = new URLSearchParams(opts?.query ?? {}).toString();
  const url = routePath(r) + (params ? `?${params}` : "");
  if (url === window.location.pathname + window.location.search && opts?.state === undefined) {
    return;
  }
  if (opts?.replace) window.history.replaceState(opts?.state ?? null, "", url);
  else window.history.pushState(opts?.state ?? null, "", url);
  window.dispatchEvent(new Event(NAV_EVENT));
};

/** [route, navigate, query]. `query` is the current URLSearchParams, so
 *  `/runs?batch=x` gives `query.get("batch") === "x"`. */
export function useRoute(): [Route, Navigate, URLSearchParams] {
  const loc = useLoc();
  return [loc.route, navigate, new URLSearchParams(loc.search)];
}

/** Current search params (same as useRoute()[2]). */
export function useQuery(): URLSearchParams {
  return useRoute()[2];
}

/** The `state` given to the last navigate() (null if none). */
export function useRouteState<T = unknown>(): T | null {
  return (useLoc().state as T | null) ?? null;
}
