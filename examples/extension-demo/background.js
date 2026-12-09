// The service worker: autopilot's loop. It asks Jobarr for the next job, opens the demo form
// (form.html, a page inside this extension), and claims, then reports, on the form's behalf.
//
// The rules every Jobarr extension keeps (PRODUCT.md, docs/plugins.md). Do not weaken them.
// 1. Nothing runs on a timer while autopilot is off. The alarm exists only while the user has
//    switched autopilot on, and every tick checks the switch again.
// 2. Submit is pressed once per job, and only after Jobarr accepted the claim. The job is
//    remembered as submitted before the form is told to submit, so a restart cannot repeat it.
// 3. A submit is never retried. If confirmation does not come, the job is reported held up at
//    "submit-unconfirmed" and waits for the person.
// 4. No bot-protection evasion: fill with plain DOM events, never fake a user agent or solve a
//    captcha. A page that asks "are you human" is a hold for the person.
// 5. Never keep a session alive: no background refreshes, no pings to the job site.
//
// This skeleton never opens a real job site. A real add-on would open `next.url` and fill it
// with a content script limited to that site's pages.

import {api, checkContract, JobarrError} from "./jobarr.js";

const ALARM = "jobarr-autopilot";
const DEFAULTS = {baseUrl: "http://localhost:5050", key: "", autopilot: false};

async function getConfig() {
  return {...DEFAULTS, ...(await chrome.storage.local.get(["baseUrl", "key", "autopilot"]))};
}

async function setStatus(text) {
  await chrome.storage.local.set({status: text, statusAt: new Date().toISOString()});
}

// ---------------------------------------------------------------- the switch and the timer
// Rule 1: the alarm is created when the user turns autopilot on and cleared when they turn it
// off. Nothing else creates it.
async function syncAlarm() {
  const cfg = await getConfig();
  if (cfg.autopilot) {
    await chrome.alarms.create(ALARM, {periodInMinutes: 1});
  } else {
    await chrome.alarms.clear(ALARM);
  }
}

chrome.runtime.onInstalled.addListener(syncAlarm);
chrome.runtime.onStartup.addListener(syncAlarm);
chrome.storage.onChanged.addListener((changes) => {
  if ("autopilot" in changes) syncAlarm();
});
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM) tick();
});

// ---------------------------------------------------------------- one tick
async function tick() {
  const cfg = await getConfig();
  if (!cfg.autopilot) return; // rule 1, checked again: the switch may have just changed
  const {current} = await chrome.storage.local.get("current");
  if (current) return; // one job at a time: the open form is still working
  await resendReports(cfg);
  try {
    const contract = await checkContract(cfg);
    if (!contract.ok) {
      await setStatus(contract.problem);
      return;
    }
    const queue = await api.queue(cfg);
    const next = queue.next;
    if (!next) {
      await setStatus(queue.limit.reached
        ? `Daily limit reached (${queue.limit.applied_24h}/${queue.limit.max}).`
        : "Nothing ready to apply.");
      return;
    }
    if (await alreadySubmitted(next)) return; // never a second submit, whatever Jobarr says
    const mode = contract.ping.autopilot_settings.submit_when_ready;
    await chrome.storage.local.set({current: {job: next, mode}});
    await api.progress(cfg, next.job_id, "open", "Opening the form");
    // Opened in the background; in "visible" mode the form waits until the user looks at it.
    const page = `form.html?job=${encodeURIComponent(next.job_id)}`;
    const tab = await chrome.tabs.create({url: chrome.runtime.getURL(page), active: false});
    await chrome.storage.local.set({current: {job: next, mode, tabId: tab.id}});
    await setStatus(`Applying: ${next.title} at ${next.organization}`);
  } catch (e) {
    await setStatus(e instanceof JobarrError ? e.message : String(e));
  }
}

// The person closed the form before it finished: hold the job for them. If Submit may have
// been pressed (the claim went through), it is held at "submit-unconfirmed", never retried.
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const {current} = await chrome.storage.local.get("current");
  if (!current || current.tabId !== tabId) return;
  const cfg = await getConfig();
  const job = current.job;
  await finish(cfg, job, (await alreadySubmitted(job))
    ? {result: "held_up", step: "submit-unconfirmed", requested_at: job.requested_at,
      error: "The tab was closed after Submit"}
    : {result: "held_up", step: "fill", requested_at: job.requested_at,
      error: "The tab was closed before Submit"});
});

// ---------------------------------------------------------------- messages from the form
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  handle(msg).then(reply, (e) => reply({ok: false, error: String(e && e.message || e)}));
  return true; // reply asynchronously
});

async function handle(msg) {
  const cfg = await getConfig();
  const {current} = await chrome.storage.local.get("current");
  if (!current || current.job.job_id !== msg.jobId) {
    return {ok: false, error: "This job is not the one autopilot is applying."};
  }
  const job = current.job;
  switch (msg.type) {
    case "start": {
      const {answers} = await api.answers(cfg, job.job_id);
      return {ok: true, job, mode: current.mode, answers};
    }
    case "progress":
      await api.progress(cfg, job.job_id, msg.step, msg.detail || "").catch(() => {});
      return {ok: true};
    case "hold": // the form needs the person: say why, and which questions are open
      await finish(cfg, job, {result: "held_up", step: "fill", error: msg.reason,
        questions: msg.questions || [], requested_at: job.requested_at});
      return {ok: true};
    case "cancel": // the person pressed Cancel during the countdown
      await finish(cfg, job, {result: "cancelled", requested_at: job.requested_at});
      return {ok: true};
    case "claim":
      return claimThenSubmit(cfg, job);
    case "result":
      // Rule 3: confirmed or not, this is the end of the job here. Nothing is retried.
      await finish(cfg, job, msg.confirmed
        ? {result: "applied", requested_at: job.requested_at}
        : {result: "held_up", step: "submit-unconfirmed", requested_at: job.requested_at,
          error: "No confirmation after Submit"});
      return {ok: true};
    default:
      return {ok: false, error: "Unknown message."};
  }
}

// Rule 2: claim first; remember the submit; only then tell the form to press Submit.
async function claimThenSubmit(cfg, job) {
  if (await alreadySubmitted(job)) {
    return {ok: false, error: "Already submitted once."};
  }
  if (!(await getConfig()).autopilot) {
    return {ok: false, error: "Autopilot was switched off."};
  }
  try {
    await api.claim(cfg, job.job_id, job.run_id, job.requested_at); // POST .../claim
  } catch (e) {
    // 409: the daily limit, a stale request, a changed run, open questions... Do not submit.
    await chrome.storage.local.remove("current");
    return {ok: false, error: e.message};
  }
  await markSubmitted(job);
  return {ok: true, action: "submit"};
}

async function finish(cfg, job, payload) {
  await chrome.storage.local.remove("current");
  await sendReport(cfg, job.job_id, payload);
}

// ---------------------------------------------------------------- submitted jobs
const submittedKey = (job) => `${job.source}/${job.job_id}/${job.requested_at}`;

async function alreadySubmitted(job) {
  const {submitted = {}} = await chrome.storage.local.get("submitted");
  return Boolean(submitted[submittedKey(job)]);
}

async function markSubmitted(job) {
  const {submitted = {}} = await chrome.storage.local.get("submitted");
  submitted[submittedKey(job)] = new Date().toISOString();
  await chrome.storage.local.set({submitted});
}

// ---------------------------------------------------------------- reports that must arrive
// A report is resent after a 503 (the add-on is not loaded right now) or a network error, so
// an "applied" is never lost. This resends the report to Jobarr, never the submit to the site.
async function sendReport(cfg, jobId, payload) {
  try {
    await api.report(cfg, jobId, payload);
  } catch (e) {
    if (e instanceof JobarrError && (e.status === 503 || e.status === 0)) {
      const {outbox = []} = await chrome.storage.local.get("outbox");
      outbox.push({jobId, payload});
      await chrome.storage.local.set({outbox});
    }
    await setStatus(`Report not accepted: ${e.message}`);
  }
}

async function resendReports(cfg) {
  const {outbox = []} = await chrome.storage.local.get("outbox");
  if (!outbox.length) return;
  await chrome.storage.local.set({outbox: []});
  for (const item of outbox) await sendReport(cfg, item.jobId, item.payload);
}
