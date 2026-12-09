// Settings and the autopilot switch. Turning the switch on is the only thing that lets the
// background loop run (background.js, rule 1).
import {checkContract} from "./jobarr.js";

const $ = (id) => document.getElementById(id);

async function load() {
  const s = await chrome.storage.local.get(["baseUrl", "key", "autopilot", "status"]);
  $("baseUrl").value = s.baseUrl || "http://localhost:5050";
  $("key").value = s.key || "";
  $("autopilot").checked = Boolean(s.autopilot);
  $("status").textContent = s.status || "";
}

$("save").addEventListener("click", async () => {
  const cfg = {baseUrl: $("baseUrl").value.trim(), key: $("key").value.trim()};
  await chrome.storage.local.set(cfg);
  try {
    const c = await checkContract(cfg);
    $("status").textContent = c.ok ? `Connected. Sources: ${c.ping.sources.join(", ")}` : c.problem;
  } catch (e) {
    $("status").textContent = e.message;
  }
});

$("autopilot").addEventListener("change", async () => {
  await chrome.storage.local.set({autopilot: $("autopilot").checked});
});

load();
