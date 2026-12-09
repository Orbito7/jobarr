// The Jobarr extension API client: the only file that knows the URL scheme and sends the key.
// Contract: docs/plugins.md, "The extension API contract". Print it as JSON with
// `python -m jobarr.ext_contract`.

// The major version this extension speaks. Jobarr's ping says which one it serves; another
// number means a breaking change, so the extension stops instead of guessing.
export const EXPECTED_API = 1;
// The features (ping.features) this extension uses. Missing ones mean Jobarr is older.
export const NEEDED_FEATURES = ["autopilot_settings", "claim", "progress", "held_questions",
  "answers", "next_run_id"];
// The add-on's key: the routes are /api/ext/<SOURCE>/... (examples/adapter-demo).
export const SOURCE = "demo";

export class JobarrError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status; // 0 for a network error
  }
}

// One call to Jobarr. Call it from the service worker or an extension page (the popup), never
// from a content script on a job site: Jobarr sends no CORS headers, and the extension's host
// permission for Jobarr is what lets the request through. It also keeps the key off the site.
export async function call(cfg, method, path, body) {
  let res;
  try {
    res = await fetch(cfg.baseUrl.replace(/\/+$/, "") + path, {
      method,
      headers: {"Authorization": `Bearer ${cfg.key}`, "Content-Type": "application/json"},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    throw new JobarrError(`Jobarr is not reachable: ${e.message}`, 0);
  }
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    data = null;
  }
  if (!res.ok || !data || data.ok !== true) {
    throw new JobarrError((data && data.error) || `HTTP ${res.status}`, res.status);
  }
  return data;
}

// Ping Jobarr and check the contract. {ok: true, ping} or {ok: false, problem}.
export async function checkContract(cfg) {
  const ping = await call(cfg, "GET", "/api/ext/ping");
  if (ping.api !== EXPECTED_API) {
    return {ok: false, problem: `Jobarr serves extension API ${ping.api}; this extension ` +
      `speaks ${EXPECTED_API}. Update the one that is older.`};
  }
  const have = Array.isArray(ping.features) ? ping.features : [];
  const missing = NEEDED_FEATURES.filter((f) => !have.includes(f));
  if (missing.length) {
    return {ok: false, problem: `Jobarr is older than this extension (missing: ` +
      `${missing.join(", ")}). Update Jobarr.`};
  }
  if (!ping.sources.includes(SOURCE)) {
    return {ok: false, problem: `The "${SOURCE}" add-on is not loaded, or it is turned off.`};
  }
  return {ok: true, ping};
}

const q = (id) => encodeURIComponent(id);
export const api = {
  queue: (cfg) => call(cfg, "GET", `/api/ext/${SOURCE}/queue`),
  answers: (cfg, id) => call(cfg, "GET", `/api/ext/${SOURCE}/answers/${q(id)}`),
  progress: (cfg, id, step, detail = "") =>
    call(cfg, "POST", `/api/ext/${SOURCE}/queue/${q(id)}/progress`, {step, detail}),
  claim: (cfg, id, runId, requestedAt) =>
    call(cfg, "POST", `/api/ext/${SOURCE}/queue/${q(id)}/claim`,
      {run_id: runId, requested_at: requestedAt}),
  report: (cfg, id, payload) => call(cfg, "POST", `/api/ext/${SOURCE}/queue/${q(id)}`, payload),
};
