// Thin typed wrapper over fetch — no data-fetching dependency. Every call hits
// the same-origin /api (Flask directly in prod, Vite proxy in dev), so there
// are never external network calls from the frontend.

import type {
  AppConfig,
  BatchResponse,
  CreateRunBody,
  CreateRunResponse,
  RunDescription,
  Counts,
  JobRef,
  SavedResponse,
  RunDetailResponse,
  ApplicationAnswer,
  RunLogResponse,
  RunsResponse,
  SessionInfo,
  JobFilters,
  JobsResponse,
  MemoryFact,
  MemoryResponse,
  MemoryTidyStatus,
  IntakeResponse,
  UserStatus,
  Application,
  ApplicationsResponse,
  ApplicationUpdate,
  HomeRange,
  HomeSummary,
  ResumeInfo,
  ResumeDraft,
  ResumeDraftBody,
  ProfileData,
  SetupResponse,
  ProfileResponse,
  SettingsData,
} from "./types";

export const applicationsCsvUrl = "/api/applications.csv";

export class ApiError extends Error {
  status: number;
  /** Parsed JSON error body (e.g. the 409 needs_paste payload), if any. */
  body?: unknown;
  constructor(message: string, status: number, body?: unknown) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      headers: init?.body ? { "Content-Type": "application/json" } : undefined,
      ...init,
    });
  } catch {
    throw new ApiError("Can't reach the Jobarr server.", 0);
  }
  const isJson = res.headers.get("content-type")?.includes("application/json");
  const body = isJson ? await res.json().catch(() => null) : null;
  if (!res.ok) {
    const msg = (body && (body.error as string)) || `Request failed (${res.status}).`;
    // A wrong password at /api/login is a normal 401, not an expired session.
    if (res.status === 401 && path !== "/api/login") {
      window.dispatchEvent(new Event("jobhub:unauthorized"));
    }
    throw new ApiError(msg, res.status, body ?? undefined);
  }
  return body as T;
}

function buildJobsQuery(f: JobFilters): string {
  const p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  if (f.loc) p.set("loc", f.loc);
  if (f.company) p.set("company", f.company);
  p.set("status", f.status);
  p.set("within", f.within);
  p.set("use_filters", f.use_filters ? "1" : "0");
  if (f.hide_red) p.set("hide_red", "1");
  for (const v of f.us) p.append("us", v);
  if (!f.src.includes("all")) {
    for (const v of f.src) p.append("src", v);
  }
  if (!f.board.includes("all")) {
    for (const v of f.board) p.append("board", v);
  }
  if (f.ready) p.set("ready", "1");
  return p.toString();
}

export const api = {
  config: (signal?: AbortSignal) => request<AppConfig>("/api/config", { signal }),

  jobs: (f: JobFilters, signal?: AbortSignal) =>
    request<JobsResponse>(`/api/jobs?${buildJobsQuery(f)}`, { signal }),

  setStatus: (ats: string, company: string, job_id: string, value: UserStatus) =>
    request<{ ok: boolean; user_status: UserStatus; previous?: UserStatus }>("/api/jobs/status", {
      method: "POST",
      body: JSON.stringify({ ats, company, job_id, value }),
    }),

  requestAutopilot: (source: string, jobId: string) =>
    request<{ ok: boolean; source: string; job_id: string; requested_at: string }>(
      `/api/autopilot/${encodeURIComponent(source)}/${encodeURIComponent(jobId)}/request`,
      { method: "POST" },
    ),

  stopAutoapply: (source: string, jobId: string) =>
    request<{ ok: boolean; status: string }>(
      `/api/autopilot/${encodeURIComponent(source)}/${encodeURIComponent(jobId)}/cancel`,
      { method: "POST" },
    ),

  requeueAutoapply: (source: string, jobId: string) =>
    request<{ ok: boolean; requested_at: string }>(
      `/api/autopilot/${encodeURIComponent(source)}/${encodeURIComponent(jobId)}/requeue`,
      { method: "POST" },
    ),

  saved: (signal?: AbortSignal) => request<SavedResponse>("/api/saved", { signal }),

  counts: (signal?: AbortSignal) => request<Counts>("/api/counts", { signal }),

  applications: (status?: string | null, signal?: AbortSignal) =>
    request<ApplicationsResponse>(
      "/api/applications" + (status != null ? `?status=${encodeURIComponent(status)}` : ""),
      { signal },
    ),

  updateApplication: (id: number, body: { status?: string; notes?: string; via?: "home" }) =>
    request<ApplicationUpdate>(`/api/applications/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  removeApplication: (id: number) =>
    request<{ ok: boolean; event_id: number }>(`/api/applications/${id}`, { method: "DELETE" }),

  undoEvent: (eventId: number) =>
    request<{ ok: boolean; application: Application }>(`/api/applications/events/${eventId}/undo`, {
      method: "POST",
    }),

  searchApplications: (q: string, signal?: AbortSignal) =>
    request<{ applications: Application[] }>(
      `/api/applications/search?q=${encodeURIComponent(q)}`,
      { signal },
    ),

  home: (range: HomeRange, signal?: AbortSignal) =>
    request<HomeSummary>(`/api/home?range=${range}`, { signal }),

  intake: (fields: {
    company: string;
    title: string;
    url: string;
    description: string;
  }) =>
    request<IntakeResponse>("/api/intake", {
      method: "POST",
      body: JSON.stringify(fields),
    }),

  // ---- settings ----
  settings: (signal?: AbortSignal) => request<SettingsData>("/api/settings", { signal }),

  saveSettings: (s: Partial<Omit<SettingsData, "ok">>) =>
    request<SettingsData>("/api/settings", { method: "PUT", body: JSON.stringify(s) }),

  // ---- plug-ins ----
  setPluginEnabled: (key: string, enabled: boolean) =>
    request<{ ok: boolean; enabled: boolean }>(`/api/plugins/${encodeURIComponent(key)}`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),

  removePlugin: (key: string) =>
    request<{ ok: boolean; folder: string }>(`/api/plugins/${encodeURIComponent(key)}/remove`, { method: "POST" }),

  // ---- profile ----
  profile: (signal?: AbortSignal) => request<ProfileResponse>("/api/profile", { signal }),

  saveProfile: (p: ProfileData) =>
    request<ProfileResponse>("/api/profile", { method: "PUT", body: JSON.stringify(p) }),

  /** The footer image goes up as the raw PNG body, not a form. */
  uploadFooter: (file: File) =>
    request<ProfileResponse>("/api/profile/footer", {
      method: "PUT",
      headers: { "Content-Type": "image/png" },
      body: file,
    }),

  restoreFooter: () => request<ProfileResponse>("/api/profile/footer/restore", { method: "POST" }),

  removeFooter: () => request<ProfileResponse>("/api/profile/footer", { method: "DELETE" }),

  // ---- first-run setup ----
  setup: (signal?: AbortSignal) => request<SetupResponse>("/api/setup", { signal }),

  // ---- resume ----
  resume: (signal?: AbortSignal) => request<ResumeInfo>("/api/resume", { signal }),

  resumeSource: (signal?: AbortSignal) =>
    request<{ ok: boolean; text: string; unlocked: boolean; version_id: number }>("/api/resume/source", { signal }),

  resumeDraftCreate: (body: ResumeDraftBody) =>
    request<{ ok: boolean; draft: ResumeDraft }>("/api/resume/drafts", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  resumeDraft: (id: number, signal?: AbortSignal) =>
    request<{ ok: boolean; draft: ResumeDraft }>(`/api/resume/drafts/${id}`, { signal }),

  /** details: an import draft's details as the form holds them (a Claude draft sends none). */
  resumeApprove: (id: number, details?: ProfileData) =>
    request<{ ok: boolean; version_id: number }>(`/api/resume/drafts/${id}/approve`, {
      method: "POST",
      ...(details ? { body: JSON.stringify({ details }) } : {}),
    }),

  /** Start the first-run import: a PDF, or pasted text. replace = drop the open draft first. */
  resumeImport: (src: { pdf: File } | { text: string }, replace = false) =>
    request<{ ok: boolean; draft_id: number }>(`/api/resume/import${replace ? "?replace=1" : ""}`, {
      method: "POST",
      ...("pdf" in src
        ? { headers: { "Content-Type": "application/pdf" }, body: src.pdf }
        : { body: JSON.stringify({ text: src.text }) }),
    }),

  resumeDetails: (id: number, details: ProfileData) =>
    request<{ ok: boolean; draft: ResumeDraft }>(`/api/resume/drafts/${id}/details`, {
      method: "PUT",
      body: JSON.stringify(details),
    }),

  resumeDiscard: (id: number) =>
    request<{ ok: boolean }>(`/api/resume/drafts/${id}/discard`, { method: "POST" }),

  resumeUndo: (expectedLiveId: number) =>
    request<{ ok: boolean; version_id: number }>("/api/resume/undo", {
      method: "POST",
      body: JSON.stringify({ expected_live_id: expectedLiveId }),
    }),

  resumeUnlock: (password: string) =>
    request<{ ok: boolean; unlock_until: string }>("/api/resume/unlock", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),

  resumeLock: () => request<{ ok: boolean }>("/api/resume/lock", { method: "POST" }),

  // ---- memory ----
  memory: (signal?: AbortSignal) => request<MemoryResponse>("/api/memory", { signal }),

  memoryArchived: (signal?: AbortSignal) =>
    request<MemoryResponse>("/api/memory?archived=1", { signal }),

  memoryAdd: (topic: string, fact: string) =>
    request<{ ok: boolean; fact: MemoryFact }>("/api/memory", {
      method: "POST",
      body: JSON.stringify({ topic, fact }),
    }),

  memoryUpdate: (id: number, change: { topic?: string; fact?: string }) =>
    request<{ ok: boolean; fact: MemoryFact; replaced_id: number | null }>(`/api/memory/${id}`, {
      method: "PATCH",
      body: JSON.stringify(change),
    }),

  memoryArchive: (id: number) =>
    request<{ ok: boolean }>(`/api/memory/${id}`, { method: "DELETE" }),

  memoryTidy: (signal?: AbortSignal) => request<MemoryTidyStatus>("/api/memory/tidy", { signal }),

  memoryTidyNow: () => request<MemoryTidyStatus>("/api/memory/tidy", { method: "POST" }),

  memoryTidyUndo: (id: number) =>
    request<MemoryTidyStatus>(`/api/memory/tidy/${id}/undo`, { method: "POST" }),

  memoryRestore: (id: number) =>
    request<{ ok: boolean; fact: MemoryFact }>(`/api/memory/${id}/restore`, { method: "POST" }),

  // ---- auth ----
  session: (signal?: AbortSignal) => request<SessionInfo>("/api/session", { signal }),

  login: (password: string) =>
    request<{ ok: boolean }>("/api/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),

  logout: () => request<{ ok: boolean }>("/api/logout", { method: "POST" }),

  // ---- runs ----
  createRun: (body: CreateRunBody) =>
    request<CreateRunResponse>("/api/runs", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  createBatch: (jobs: JobRef[], force?: boolean) =>
    request<BatchResponse>("/api/runs/batch", {
      method: "POST",
      body: JSON.stringify({ jobs, ...(force ? { force: true } : {}) }),
    }),

  runs: (batch?: string, signal?: AbortSignal, limit?: number, q?: string, archived?: boolean) => {
    const params = new URLSearchParams();
    if (batch) params.set("batch", batch);
    if (limit) params.set("limit", String(limit));
    if (q) params.set("q", q);
    if (archived) params.set("archived", "1");
    const qs = params.toString();
    return request<RunsResponse>(qs ? `/api/runs?${qs}` : "/api/runs", { signal });
  },

  run: (id: number, signal?: AbortSignal) =>
    request<RunDetailResponse>(`/api/runs/${id}`, { signal }),

  runLog: (id: number, after: number, signal?: AbortSignal) =>
    request<RunLogResponse>(`/api/runs/${id}/log?after=${after}`, { signal }),

  answer: (id: number, answers: string[] | null, change: string) =>
    request<CreateRunResponse>(`/api/runs/${id}/answers`, {
      method: "POST",
      body: JSON.stringify({
        ...(answers && answers.some((a) => a.trim()) ? { answers } : {}),
        ...(change.trim() ? { change: change.trim() } : {}),
      }),
    }),

  warningsOk: (id: number) =>
    request<{ ok: boolean }>(`/api/runs/${id}/warnings-ok`, { method: "POST" }),

  applicationAnswers: (id: number, signal?: AbortSignal) =>
    request<{ ok: boolean; answers: ApplicationAnswer[] }>(`/api/runs/${id}/application-answers`, { signal }),

  saveApplicationAnswer: (id: number, question: string, answer: string) =>
    request<{ ok: boolean; answers: ApplicationAnswer[] }>(`/api/runs/${id}/application-answers`, {
      method: "PUT",
      body: JSON.stringify({ answers: [{ question, answer }] }),
    }),

  rerun: (id: number) =>
    request<CreateRunResponse>(`/api/runs/${id}/rerun`, { method: "POST" }),

  archiveRun: (id: number) =>
    request<{ ok: true; run: unknown }>(`/api/runs/${id}/archive`, { method: "POST" }),

  unarchiveRun: (id: number) =>
    request<{ ok: true; run: unknown }>(`/api/runs/${id}/unarchive`, { method: "POST" }),

  cancel: (id: number) =>
    request<CreateRunResponse>(`/api/runs/${id}/cancel`, { method: "POST" }),

  runDescription: (id: number, signal?: AbortSignal) =>
    request<RunDescription>(`/api/runs/${id}/description`, { signal }),

  saveRunDescription: (id: number, text: string) =>
    request<RunDescription>(`/api/runs/${id}/description`, {
      method: "PUT",
      body: JSON.stringify({ text }),
    }),

  undoRunDescription: (id: number) =>
    request<RunDescription>(`/api/runs/${id}/description/undo`, { method: "POST" }),
};

/** href for a run's PDF (opened by the browser's own viewer). */
export function runFileUrl(id: number, which: "resume" | "cover"): string {
  return `/api/runs/${id}/files/${which}`;
}
