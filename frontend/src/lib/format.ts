// Small display helpers. No date library — the timestamps are ISO strings and
// we only need the date portion plus a coarse "days ago".

export function isoDate(ts: string | null): string {
  if (!ts) return "";
  return ts.slice(0, 10);
}

export function daysAgo(ts: string | null): number | null {
  if (!ts) return null;
  const then = Date.parse(ts);
  if (Number.isNaN(then)) return null;
  return Math.floor((Date.now() - then) / 86_400_000);
}

export function relativeDays(ts: string | null): string {
  const d = daysAgo(ts);
  if (d === null) return "";
  if (d <= 0) return "today";
  if (d === 1) return "1d";
  return `${d}d`;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

/** "Due Nov 3" from an ISO deadline ("2026-11-03", or a longer ISO timestamp: only the date
 *  counts). `soon` = due within 3 days. Null for anything that isn't a real date. */
export function deadlineLabel(deadline: string | null): { text: string; soon: boolean } | null {
  const m = deadline?.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return null;
  const month = Number(m[2]) - 1;
  const day = Number(m[3]);
  const due = new Date(Number(m[1]), month, day);
  if (month < 0 || month > 11 || due.getMonth() !== month) return null;
  const days = Math.ceil((due.getTime() - Date.now()) / 86_400_000);
  return { text: `Due ${MONTHS[month][0].toUpperCase()}${MONTHS[month].slice(1)} ${day}`, soon: days >= 0 && days <= 3 };
}

/** "Tue, Nov 3, 2026" for an ISO deadline, for a tooltip; the text unchanged when it isn't one. */
export function deadlineLong(deadline: string): string {
  const m = deadline.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return deadline;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (d.getMonth() !== Number(m[2]) - 1) return deadline;
  return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

/** "Mon 2:15 PM" for a recent ISO timestamp. */
export function shortWhen(ts: string | null): string {
  if (!ts) return "";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
}

/** "2026-11-04" in the viewer's local time zone (isoDate slices UTC). */
export function localDate(ts: string | null): string {
  if (!ts) return "";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-CA");
}

/** "Nov 12, 4:10 pm" in the viewer's time zone. */
export function shortDateTime(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d
    .toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    .replace(" AM", " am")
    .replace(" PM", " pm");
}

/** "4:10 pm" in the viewer's time zone. */
export function shortTime(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).replace(" AM", " am").replace(" PM", " pm");
}

// A posting address from outside (job boards, pasted text, tracker rows) is only
// linked when it is plain http(s). Anything else (javascript:, data:, a bare id) is no link.
export function safeHttpUrl(url: unknown): string | null {
  return typeof url === "string" && /^https?:\/\//i.test(url.trim()) ? url.trim() : null;
}
