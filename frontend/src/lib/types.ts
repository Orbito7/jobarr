// Shapes mirror Jobarr's JSON API (see jobarr/api.py). Kept deliberately
// close to the server payloads so there is no translation layer to drift.

export type UserStatus = "" | "interested" | "applied" | "ignored";

export interface RedFlag {
  field: "title" | "location" | "company";
  phrase: string;
}

export interface Badges {
  skill_match: string[];
  red_flags: RedFlag[];
}

export interface Job {
  ats: string;
  company: string;
  company_name: string;
  job_id: string;
  title: string;
  location: string;
  url: string | null;
  /** Adapter jobs: where to apply, when it differs from `url`. */
  apply_url?: string | null;
  posted_at: string | null;
  first_seen: string | null;
  last_seen: string | null;
  status: string;
  user_status: UserStatus;
  badges: Badges;
  run: { id: number; status: RunStatus; fit: number | null } | null;
  /** From cached data only; null = a Workday JD not fetched yet. */
  has_description: boolean | null;
  /** The source (the row's ats), and for a job of a loaded adapter: its short reference
   *  and application deadline (an ISO date). */
  source?: string;
  ref?: string | null;
  deadline?: string | null;
  /** Adapter jobs only: the extension autopilot's status for it, if it was sent. */
  autoapply?: AutoapplyStatus | null;
  /** Adapter jobs only: where autopilot stopped ("submit-unconfirmed" = Submit was claimed). */
  autoapply_step?: string | null;
  /** The board you apply on. */
  board?: JobBoard;
  /** Autopilot can apply to this job. */
  autopilot_ready?: boolean;
}

export type JobBoard = "greenhouse" | "lever" | "ashby" | "workday" | "other";

export interface SavedJob extends Job {
  needs_description: boolean;
}

export interface SavedResponse {
  rows: SavedJob[];
}

export interface Counts {
  saved: number;
  runs_active: number;
}

export interface JobsState {
  status: string;
  q: string;
  loc: string;
  company: string;
  within: string;
  use_filters: boolean;
  hide_red: boolean;
  us_selected: string[];
  us_all: boolean;
  src: JobSource;
  src_selected?: JobSource[];
  src_all?: boolean;
  board_selected?: string[];
  board_all?: boolean;
  ready?: boolean;
}

/** "all", "boards" or a source key. */
export type JobSource = string;

export interface JobsResponse {
  rows: Job[];
  shown: number;
  total: number;
  red_flagged: number;
  companies: string[];
  state: JobsState;
}

export interface SourceInfo {
  key: string;
  label: string;
  hints: { ref_label?: string; needs_answers?: string; after_apply?: string; resend?: string };
  autopilot: boolean;
}

export type PluginAbility = "board" | "extension" | "apply";

export interface PluginInfo {
  key: string;
  label: string;
  builtin: boolean;
  enabled: boolean;
  abilities: PluginAbility[];
  /** What still needs setting up, from the plug-in's own `setup_issues`. */
  issues?: PluginIssue[];
}

export interface PluginIssue {
  message: string;
  link: string; // a Jobarr page like "/profile", or ""
  action: string; // the link text
}

export interface AppConfig {
  location_chips: string[];
  within_choices: string[];
  user_status_values: string[];
  jobs_defaults: {
    status: string;
    user_status: string[];
    within: string;
    use_filters: boolean;
  };
  tracker: {
    status_values: string[];
  };
  repo_launch: string;
  filters_yml_present: boolean;
  plugins: PluginInfo[];
  sources: SourceInfo[];
  autopilot: boolean;
  plugin_errors: { name: string; reason: string }[];
  feed_enabled: boolean;
  profile_complete: boolean;
  footer_image: boolean;
}

export interface ProfileData {
  full_name: string;
  short_name: string;
  email: string;
  phone: string;
  signoff: string;
  links: string[];
  // Application form details (all optional; "" = not set).
  city?: string;
  state?: string;
  country?: string;
  postal_code?: string;
  school?: string;
  degree?: string;
  school_start?: string;
  grad_date?: string;
  major?: string;
  education_level?: string;
  gpa?: string;
  start_date?: string;
  hear_about?: string;
  current_employer?: string;
  current_title?: string;
  salary_expectation?: string;
  years_experience?: string;
  notice_period?: string;
  pronouns?: string;
  onsite_ok?: YesNoCap;
  relocate?: YesNoCap;
  previously_employed?: YesNoCap;
  age_18?: YesNoCap;
  non_compete?: YesNoCap;
  ai_policy_ack?: YesNoCap;
  consent_ack?: YesNoCap;
  work_auth_ca?: YesNo;
  sponsorship_ca?: YesNo;
  work_auth_us?: YesNo;
  sponsorship_us?: YesNo;
  eeo_default?: "" | "decline";
}

export type YesNo = "" | "yes" | "no";
export type YesNoCap = "" | "Yes" | "No";

export interface ProfileResponse {
  ok: boolean;
  profile: ProfileData | null;
  complete: boolean;
  footer_image: boolean;
  /** Only on a save: the values before it (null on the first save). */
  previous?: ProfileData | null;
}

export interface SettingsData {
  ok: boolean;
  tailor_at_once: number;
  footer_default: boolean;
  feed_enabled: boolean;
  autopilot_submit_when_ready: "visible" | "hidden";
  autopilot_daily_limit: number;
}

export interface IntakeResult {
  path: string;
  slug: string;
  relpath: string;
  needs_paste: boolean;
}

export interface IntakeResponse {
  ok: boolean;
  result: IntakeResult;
  job_url: string;
  source?: string;
  warning: string | null;
}

// One row of the applications table (the tracker).
export interface Application {
  id: number;
  company: string;
  role: string;
  source: string;
  posting_key: string | null;
  posting_url: string | null;
  status: string;
  notes: string;
  fit_notes: string;
  run_id: number | null;
  created_at: string;
  applied_at: string | null;
  status_changed_at: string;
  archived: number;
}

export interface ApplicationsResponse {
  applications: Application[];
  status_values: string[];
}

export interface ApplicationUpdate {
  ok: boolean;
  application: Application;
  event_id: number | null;
}

export type HomeRange = "week" | "month" | "all";

export interface HomeSummary {
  range: HomeRange;
  since: string | null;
  headline: { applications: number; heard_back: number; interviews: number; this_week: number };
  statuses: { status: string; count: number }[];
  waiting: { total: number; rows: Application[] };
  weeks: { start: string; count: number }[];
  todo: {
    needs_answers: NeedsAnswers[];
    ready: number;
    oa: { id: number; company: string; role: string }[];
    interview: { id: number; company: string; role: string }[];
    low_fit: number;
    held_up?: number;
  };
}

// Filters that map 1:1 to /api/jobs query params.
export interface JobFilters {
  q: string;
  loc: string;
  company: string;
  status: "active" | "closed" | "all";
  within: string;
  use_filters: boolean;
  hide_red: boolean;
  us: string[]; // ["all"] or explicit user_status values
  src: JobSource[]; // ["all"] or explicit source keys / "boards"
  board: string[]; // ["all"] or explicit boards
  ready: boolean; // autopilot-ready jobs only
}

// ---- Runs (mirrors jobarr/api_runs.py, runs.py, results.py, auth.py) ----

export type RunStatus = "queued" | "running" | "done" | "skipped" | "failed" | "canceled";

export interface RunAnswer {
  question: string;
  answer: string;
}

// run_dict(): the runs row minus answers_json, plus answers and result_available.
export interface Run {
  id: number;
  batch_id: string | null;
  kind: "apply" | "revise";
  inbox_relpath: string;
  out_folder: string;
  company: string;
  title: string;
  job_ats: string | null;
  job_company: string | null;
  job_id: string | null;
  force: number; // 0 | 1 (sqlite integer)
  parent_id: number | null;
  change_request: string | null;
  status: RunStatus;
  fit: number | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  cancel_requested_at?: string | null; // set while running: the worker is stopping it
  archived_at?: string | null; // set when the user removed the run from Runs
  answers: RunAnswer[] | null;
  result_available: boolean;
  posting_url: string | null; // the job posting, when the run has one
  source?: string | null; // run detail: the job's source, and its reference when that is a loaded adapter
  apply_source?: string | null; // run detail: the source autopilot applies on (a feed job on a board: that board)
  ref?: string | null;
  apply_url?: string | null; // run detail, adapter jobs: the adapter's own apply link
  user_status?: UserStatus | null; // run detail, adapter jobs: the job's mark (applied, ignored, ...)
  autoapply?: AutoapplyStatus | null; // run detail, apply sources: autopilot's status for the job
  autoapply_step?: string | null; // run detail, apply sources: where autopilot stopped
  held_questions?: HeldQuestion[]; // run detail: what the live form still needs (held-up jobs)
  autoapply_state?: string | null; // run detail, apply sources: autopilot's queue state (answering, queued, retry_wait, held_up, applied, ...)
  autoapply_label?: string | null; // run detail: that state in words
  autoapply_retry_at?: string | null;
  autoapply_progress?: AutoapplyProgress | null; // run detail: the extension's live progress while applying
  applied_at?: string | null; // run detail: when autopilot applied
  autopilot_tracked?: boolean; // autopilot is working this run's job (Sent or held up): Remove from Runs waits until it is stopped
  history?: RunHistory | null; // set on /api/runs: why the run left In progress
}

export type RunHistory = "applied" | "removed" | "older" | "skipped" | "canceled";

// Validated result.json (see jobarr/results.py). `questions` is always an array.
export interface RunResult {
  status: "done" | "skipped" | "failed";
  fit: number | null; // null only for a failed result
  folder: string;
  resume_pdf: string | null;
  cover_pdf: string | null;
  verdict: string | null;
  questions: string[];
  tracker_row: Record<string, unknown> | null;
  error?: string;
  warnings?: string[]; // problems Jobarr's post-run check found; they hold autopilot
  warnings_ok?: boolean; // the user pressed Looks fine
  [key: string]: unknown; // the headless run (/apply-auto) may add extra fields
}

export interface WorkerState {
  state: string; // "offline" when the worker never reported
  run_id: number | null;
  updated_at: string | null;
  stale: boolean;
  active?: number[]; // every run tailoring now
  limit_until?: string | null; // waiting for the Claude usage limit to reset
  concurrency?: number; // Tailor at once (Settings)
}

// A job of an adapter source whose ready run has open questions: the extension's autopilot won't
// apply it until they're answered (which makes a revise run).
export type AutoapplyStatus = "pending" | "applied" | "cancelled" | "held_up" | "failed";

export interface NeedsAnswers {
  source: string;
  job_id: string;
  company: string;
  ref: string | null;
  run_id: number;
  title: string;
  organization: string;
  autoapply: AutoapplyStatus | null;
  reason?: string; // "answer questions"
}

// An adapter job autopilot stopped on: held up (set aside until the user acts, including a
// ready run whose check found problems), failed for good, or Sent but skipped for low fit /
// failed tailoring.
export interface AutopilotAttention {
  source: string;
  job_id: string;
  ref: string | null;
  status: "held_up" | "failed" | "low_fit" | "tailor_failed" | "tailor_canceled";
  warnings?: boolean; // held up only for check warnings: Looks fine releases it
  step?: string | null; // where autopilot stopped
  held_questions?: HeldQuestion[];
  last_error: string | null;
  attempts: number;
  run_id: number | null;
  fit: number | null;
  label: string;
  company: string;
  title: string;
  organization: string;
}

// The extension's last live progress report for a job it is applying to.
export interface AutoapplyProgress {
  step: string;
  detail: string;
  at: string | null;
}

// A Sent job autopilot will apply to on its own: ready and queued, still tailoring, writing answers, or waiting to retry.
export interface AutopilotQueued {
  source: string;
  job_id: string;
  ref: string | null;
  company: string;
  run_id: number | null;
  title: string;
  organization: string;
  state: "queued" | "tailoring" | "answering" | "retry_wait" | "applying"; // applying: the extension claimed the submit
  label: string;
  retry_at: string | null;
  url: string;
  progress?: AutoapplyProgress | null; // set while the extension is filling the form
}

// A job with finished PDFs the user still applies to by hand (autopilot won't).
export interface ReadyToApply {
  run_id: number;
  ats: string;
  company: string;
  job_id: string;
  title: string;
  company_name: string;
  url: string | null;
  source: string;
  ref: string | null;
  fit: number | null;
  finished_at: string | null;
  open_questions: boolean;
  autoapply: AutoapplyStatus | null;
  last_error: string | null;
  autopilot_ready?: boolean; // the job's board takes autopilot
  held_questions?: HeldQuestion[];
}

export interface RunsResponse {
  runs: Run[];
  has_more?: boolean;
  worker: WorkerState;
  needs_answers?: NeedsAnswers[];
  autopilot_queued?: AutopilotQueued[];
  autopilot_attention?: AutopilotAttention[];
  ready_to_apply?: ReadyToApply[];
  autopilot_limit?: { applied_24h: number; max: number; reached: boolean };
}

export interface RunDetailResponse {
  run: Run;
  result: RunResult | null;
  can_rerun: boolean;
  can_answer: boolean;
  can_change: boolean;
  superseded_by: number | null; // newer queued/running/done run for this out folder
}

export interface HeldQuestion {
  question: string;
  type: "text" | "textarea" | "select" | "radio" | "checkbox" | "file" | "other";
  options?: string[];
}

export interface ApplicationAnswer {
  question: string;
  answer: string;
  needs_user: boolean;
  edited: boolean;
}

export interface RunLogResponse {
  lines: string[];
  next: number;
  done: boolean;
}

export interface JobRef {
  ats: string;
  company: string;
  job_id: string;
}

export interface CreateRunBody {
  job?: JobRef;
  intake?: { company: string; title: string; url: string; description: string };
  inbox?: string;
  force?: boolean;
  /** With `intake`: put the footer image on this resume (omit to use the Settings value). */
  footer?: boolean;
  /** With `job`: a pasted JD for a job that has none. */
  description?: string;
}

/** A run's job description (GET/PUT /api/runs/<id>/description). */
export interface RunDescription {
  ok: boolean;
  text: string;
  /** An earlier text is kept, so it can be restored. */
  has_prev: boolean;
  max_chars: number;
  can_edit: boolean;
}

export interface CreateRunResponse {
  ok: boolean;
  run: Run;
}

// 409 body of POST /api/runs when a job has no JD (carried on ApiError.body).
export interface NeedsPasteBody {
  ok: false;
  needs_paste: true;
  job_url: string | null;
  company: string;
  title: string;
  /** Why fetching the description from the link gave nothing, when it was tried. */
  reason?: string;
  /** True when the job was starred so it waits in Saved. */
  saved?: boolean;
}

// 409 body of POST /api/runs when the job already has a done run and force
// was not sent (carried on ApiError.body).
export interface AlreadyDoneBody {
  ok: false;
  already_done: true;
  run_id: number;
  error: string;
}

export interface BatchExcluded {
  job: unknown; // echoed from the request
  title: string;
  company: string;
  reason: string;
  /** Set for no-JD exclusions: whether the job now waits in Saved. */
  saved?: boolean;
}

export interface BatchResponse {
  ok: boolean;
  batch_id: string;
  runs: Run[];
  excluded: BatchExcluded[];
}

export interface SessionInfo {
  auth_required: boolean;
  authenticated: boolean;
}

// ---- memory ----
export interface MemoryFact {
  id: number;
  topic: string;
  fact: string;
  source: string;
  created_at: string;
  updated_at: string;
  archived: number;
}

export interface MemoryTidyStatus {
  ok: boolean;
  pending: boolean;
  error: string | null;
  last: { id: number; created_at: string; merged: number; rewritten: number; archived: number } | null;
}

export interface MemoryResponse {
  ok: boolean;
  facts: MemoryFact[];
  topics: string[];
}

// ---- resume (Profile › Resume) ----
export type ResumeSource = "import" | "dev" | "layout" | "editor" | "claude" | "undo" | "blocks" | "template";
export type DraftStatus = "drafting" | "checking" | "ready" | "failed" | "approved" | "discarded";

export interface ResumeLive {
  id: number;
  source: ResumeSource;
  note: string;
  created_at: string;
  pages: number;
  pdf_url: string | null;
  page_urls: string[];
}

export interface ResumeInfo {
  ok: boolean;
  live: ResumeLive | null;
  /** No resume yet, or only the starting template: the page asks for the person's own. */
  is_template: boolean;
  /** The live resume has no blocks yet: it needs the one-time update before it can be edited. */
  needs_blocks: boolean;
  can_undo: boolean;
  open_draft: { id: number; status: DraftStatus } | null;
  backup: { pending: boolean; error: string | null };
  unlock_until: string | null;
}

export interface ResumeChecks {
  ok: boolean;
  problems: string[];
  compiles: boolean;
  pages: number | null;
  footer: boolean | null;
  tagged: boolean;
  layout_changed: boolean;
  changed_pages: number[];
  page_images: number;
}

export interface ResumeChange {
  section: string;
  entry: string | null;
  added: string[];
  removed: string[];
  moved: boolean;
}

export interface ResumeDraft {
  id: number;
  mode: "claude" | "hand" | "import";
  status: DraftStatus;
  request: string;
  base_version_id: number;
  fact_ids: number[];
  error: string | null;
  retry_after: string | null;
  layout_unlocked: boolean;
  stale: boolean;
  checks: ResumeChecks | null;
  changes: ResumeChange[];
  latex_diff: string;
  /** A Claude draft skips facts (fact_id, fact); an import quotes the source text (text). */
  skipped: { fact_id?: number | null; fact?: string | null; text?: string | null; reason: string }[];
  title: string | null;
  page_urls: string[];
  pdf_url: string | null;
  text: string;
  /** An import draft: the person's details as proposed or last saved. */
  details: ProfileData | null;
}

export interface ResumeDraftBody {
  mode: "claude" | "hand";
  request?: string;
  text?: string;
  fact_ids?: number[];
  replace?: boolean;
  base_version_id?: number;
  unlocked?: boolean;
}

// ---- first-run setup ----
export interface SetupStep {
  key: "claude" | "resume" | "try";
  title: string;
  done: boolean;
  hint: string;
  /** Only the Claude step has one: the command to run on the server. */
  command?: string;
}

export interface SetupResponse {
  ok: boolean;
  steps: SetupStep[];
  complete: boolean;
  /** Why a run is refused right now, or null. */
  blocking: string | null;
}
