// The demo form's "fill". It runs in the extension's own page, so it only touches this page.
// It never sends anything anywhere itself: Submit here does nothing but show a line. All talk
// with Jobarr goes through the background service worker.

const jobId = new URLSearchParams(location.search).get("job");
const $ = (id) => document.getElementById(id);
const send = (type, extra = {}) => chrome.runtime.sendMessage({type, jobId, ...extra});
const status = (text) => { $("status").textContent = text; };
let stopped = false;

async function main() {
  const start = await send("start");
  if (!start || !start.ok) return status((start && start.error) || "Not started.");
  const {job, mode, answers} = start;
  $("title").textContent = `${job.title} at ${job.organization}`;
  $("posting").href = job.url;

  // Fill: one field per answer Jobarr wrote for this job. Plain value + input event, nothing
  // that pretends to be a person (no fake key timings, no hidden fields).
  for (const a of answers) {
    const label = document.createElement("label");
    label.textContent = a.question;
    const box = document.createElement("textarea");
    box.value = a.answer;
    box.dispatchEvent(new Event("input", {bubbles: true}));
    label.appendChild(box);
    $("answers").appendChild(label);
  }
  await send("progress", {step: "fill", detail: `Filled ${answers.length + 1} fields`});

  // A question it cannot answer: hold the job and tell Jobarr which questions are open.
  if ($("unknown").checked) {
    await send("hold", {reason: "A question needs you", questions: [
      {question: "Notice period?", type: "select", options: ["None", "2 weeks", "1 month"]}]});
    return status("Held for you: a question needs an answer. See the run page in Jobarr.");
  }

  // "visible": wait until the person can see this tab, then count down 5 seconds with Cancel.
  // "hidden": the person approved this job when they asked for it; no wait.
  if (mode === "visible") {
    await whenVisible();
    for (let n = 5; n > 0; n--) {
      if (stopped) return;
      status(`Submitting in ${n}... (Cancel stops it)`);
      await send("progress", {step: "countdown", detail: `${n}s`});
      await sleep(1000);
    }
  }
  if (stopped) return;
  $("cancel").disabled = true;

  const claim = await send("claim");
  if (!claim || !claim.ok || claim.action !== "submit") {
    return status(`Not submitted: ${(claim && claim.error) || "the claim was refused"}.`);
  }
  pressSubmitOnce();
  const confirmed = !$("noconfirm").checked; // a real add-on reads the site's confirmation
  await send("result", {confirmed});
  status(confirmed ? "Submitted (demo: nothing was sent). Reported as applied."
    : "No confirmation. Held at submit-unconfirmed; it will not be retried.");
}

let pressed = false;
function pressSubmitOnce() {
  if (pressed) return; // once, even if called twice
  pressed = true;
  $("submit").textContent = "Submitted";
}

$("cancel").addEventListener("click", async () => {
  if (stopped) return;
  stopped = true;
  $("cancel").disabled = true;
  await send("cancel");
  status("Cancelled. Autopilot leaves this job alone until you send it again.");
});

function sleep(ms) {
  return new Promise((done) => setTimeout(done, ms));
}

function whenVisible() {
  if (document.visibilityState === "visible") return Promise.resolve();
  status("Waiting until you look at this tab.");
  return new Promise((done) => {
    document.addEventListener("visibilitychange", function on() {
      if (document.visibilityState === "visible") {
        document.removeEventListener("visibilitychange", on);
        done();
      }
    });
  });
}

main().catch((e) => status(String(e)));
