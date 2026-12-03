import { useCallback, useEffect, useState } from "react";
import { api } from "./lib/api";
import { useConfig } from "./lib/useConfig";
import { useRoute, type Navigate, type Route } from "./lib/router";
import type { AppConfig } from "./lib/types";
import { AppNav } from "./components/AppNav";
import { Loading, ErrorState } from "./components/ui";
import { HomePage } from "./pages/HomePage";
import { JobsPage } from "./pages/JobsPage";
import { TrackerPage } from "./pages/TrackerPage";
import { IntakePage } from "./pages/IntakePage";
import { RunsPage } from "./pages/RunsPage";
import { SavedPage } from "./pages/SavedPage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { ProfilePage } from "./pages/ProfilePage";
import { ResumeEditPage } from "./pages/ResumeEditPage";
import { SettingsPage } from "./pages/SettingsPage";
import { LoginPage } from "./pages/LoginPage";

type Gate = "checking" | "login" | "ok";

export function App() {
  const [route, navigate] = useRoute();
  const [gate, setGate] = useState<Gate>("checking");
  const [gateError, setGateError] = useState<string | null>(null);

  const check = useCallback(() => {
    setGate("checking");
    setGateError(null);
    api
      .session()
      .then((s) => setGate(s.auth_required && !s.authenticated ? "login" : "ok"))
      .catch((e) => setGateError(e instanceof Error ? e.message : "Could not check login."));
  }, []);

  useEffect(check, [check]);

  // Any 401 from the API (session expired) drops back to the login page.
  useEffect(() => {
    const onUnauthorized = () => setGate("login");
    window.addEventListener("jobhub:unauthorized", onUnauthorized);
    return () => window.removeEventListener("jobhub:unauthorized", onUnauthorized);
  }, []);

  return (
    <div className="relative z-10 flex min-h-[100dvh] flex-col">
      {gate !== "ok" ? (
        <main className="flex flex-1 flex-col">
          {gateError && <ErrorState message={gateError} onRetry={check} />}
          {!gateError && gate === "checking" && <Loading label="Starting Jobarr" />}
          {gate === "login" && <LoginPage onDone={() => setGate("ok")} />}
        </main>
      ) : (
        <Authed route={route} navigate={navigate} />
      )}
    </div>
  );
}

// Mounted only once authenticated, so config loads after login. The nav needs the config too
// (the job feed switch decides whether Jobs and Saved show).
function Authed({ route, navigate }: { route: Route; navigate: Navigate }) {
  const cfg = useConfig();
  const feedOff = !!cfg.data && !cfg.data.feed_enabled;
  const feedRoute = route.name === "jobs" || route.name === "saved";

  // With the feed off, the Jobs and Saved routes go to Home (the history entry is replaced).
  useEffect(() => {
    if (feedOff && feedRoute) {
      navigate({ name: "home" }, { replace: true });
    }
  }, [feedOff, feedRoute, navigate]);

  return (
    <>
      <AppNav route={route} onNavigate={navigate} feedEnabled={!!cfg.data && cfg.data.feed_enabled} />
      <main tabIndex={-1} className="flex flex-1 flex-col pb-[var(--bottom-nav)] outline-none md:pl-[200px]">
        {!cfg.data && !cfg.error && <Loading label="Starting Jobarr" />}
        {!cfg.data && cfg.error && <ErrorState message={cfg.error} onRetry={cfg.reload} />}
        {cfg.data && <Routes route={route} navigate={navigate} config={cfg.data} feedOff={feedOff} />}
      </main>
    </>
  );
}

function Routes({ route, navigate, config, feedOff }: { route: Route; navigate: Navigate; config: AppConfig; feedOff: boolean }) {
  return (
    <>
      {config && (
        <>
          {route.name === "home" && <HomePage config={config} onNavigate={navigate} />}
          {route.name === "jobs" && !feedOff && <JobsPage config={config} onNavigate={navigate} />}
          {route.name === "tracker" && <TrackerPage config={config} onNavigate={navigate} />}
          {route.name === "intake" && <IntakePage config={config} onNavigate={navigate} />}
          {route.name === "saved" && !feedOff && <SavedPage onNavigate={navigate} />}
          {route.name === "runs" && <RunsPage config={config} onNavigate={navigate} />}
          {route.name === "profile" && <ProfilePage tab={null} config={config} onNavigate={navigate} />}
          {route.name === "profile-details" && <ProfilePage tab="details" config={config} onNavigate={navigate} />}
          {route.name === "profile-memory" && <ProfilePage tab="memory" config={config} onNavigate={navigate} />}
          {route.name === "resume-edit" && <ResumeEditPage onNavigate={navigate} />}
          {route.name === "settings" && <SettingsPage config={config} />}
          {route.name === "run" && <RunDetailPage key={route.id} id={route.id} config={config} onNavigate={navigate} />}
        </>
      )}
    </>
  );
}
