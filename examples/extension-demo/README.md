# Demo browser extension

A small Manifest V3 extension that shows how a Jobarr add-on's extension talks to Jobarr. It
pairs with the demo adapter in `examples/adapter-demo` (key `demo`). It is a skeleton to copy,
not a product: it fills a demo form that lives inside the extension, and it never opens or
acts on a real job site.

| File | What it does |
|---|---|
| `manifest.json` | Permissions: `storage`, `alarms`, and Jobarr's address only. No content scripts |
| `jobarr.js` | The API client: the bearer key, the calls, and the contract check against the ping |
| `background.js` | Autopilot's loop: queue, open the form, claim, report. The safety rules are at the top |
| `form.html`, `form.js` | The demo form: fill, hold with questions, countdown, Submit once, confirmation |
| `popup.html`, `popup.js` | Jobarr's address, the extension key, and the autopilot switch |

## Try it

1. Set `JOBARR_EXTENSION_KEY` in Jobarr's `.env`, point `adapters_dir` at `examples/adapter-demo`
   (or mount it, see `docs/plugins.md`), and restart Jobarr. Save your Profile.
2. In Chrome, open `chrome://extensions`, turn on Developer mode, and Load unpacked this folder.
   If Jobarr is not at `http://localhost:5050`, add its address to `host_permissions`.
3. Open the extension's popup, enter Jobarr's address and the key, and press Save and test.
   It says "Connected" when the contract matches.
4. Send a job to the demo adapter (the `curl` in `docs/plugins.md`). When its run is ready,
   turn Autopilot on in the popup. Within a minute a demo form tab opens in the background.

Tick the boxes on the form to see a hold with questions, or a submit with no confirmation.
Turn Autopilot off and the alarm is cleared: nothing more happens until you turn it on.

## Building a real one

Keep the flow and the rules in `background.js`. Change three things:

- `SOURCE` in `jobarr.js` to your add-on's key (or a built-in key your companion `extends`).
- Open `next.url` instead of `form.html`, and fill with a content script that matches only your
  site's pages. The content script talks to the service worker with messages; it never calls
  Jobarr or sees the key.
- Read the site's own confirmation before you report `applied`. No confirmation means
  `held_up` at `submit-unconfirmed`, never a second Submit.
