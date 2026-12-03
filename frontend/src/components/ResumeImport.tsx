// First-run resume import: upload a PDF or paste the text, then Start. Shown in place of the PDF
// on Profile › Resume while only the starting template is live, and again on the Edit page after
// a failed import ("Try again" replaces the draft).
import { useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { primaryBtn, quietBtn } from "./ui";

/** The worker's refusal when a PDF held no text (jobarr/resume_import.py NO_TEXT). */
export const NO_TEXT = "Couldn't read any text from that PDF. Paste the text instead.";

export function ResumeImport({
  onStarted,
  replaceId = null,
  startPasting = false,
}: {
  onStarted: (draftId: number) => void;
  /** Try again: the failed draft this one replaces. */
  replaceId?: number | null;
  startPasting?: boolean;
}) {
  const [pasting, setPasting] = useState(startPasting);
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const ready = pasting ? text.trim().length > 0 : file !== null;

  async function start() {
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.resumeImport(pasting ? { text } : { pdf: file! }, replaceId !== null);
      onStarted(r.draft_id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't reach Jobarr. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4 sm:p-5">
      <div className="flex flex-col gap-1.5">
        <h2 className="text-[18px] font-semibold tracking-tight text-ink">Add your resume</h2>
        <p className="text-pretty text-[14px] leading-relaxed text-muted">
          Upload a PDF or paste the text. Claude turns it into your resume bank, and you check it before it&apos;s saved.
        </p>
      </div>

      {pasting ? (
        <div className="flex flex-col gap-1.5">
          <textarea
            aria-label="Resume text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={12}
            placeholder="Paste your resume here…"
            className="min-h-[240px] w-full resize-y rounded-md border border-line bg-app p-3 text-[16px] leading-relaxed text-ink placeholder:text-faint focus:border-accent/60 focus:outline-none sm:text-[14px]"
          />
          {error && <p className="text-[13px] text-flag-ink">{error}</p>}
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          <input
            ref={fileRef}
            type="file"
            accept="application/pdf,.pdf"
            className="sr-only"
            aria-label="Resume PDF"
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null);
              setError(null);
            }}
          />
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={quietBtn + " border border-line"} onClick={() => fileRef.current?.click()}>
              {file ? "Choose another PDF" : "Choose a PDF"}
            </button>
            <span className="min-w-0 break-all text-[13px] text-muted">{file ? file.name : "No file chosen"}</span>
          </div>
          {error && <p className="text-[13px] text-flag-ink">{error}</p>}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={primaryBtn + " h-11 w-full sm:h-9 sm:w-auto"} disabled={!ready || busy} onClick={start}>
          {busy && <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-app/40 border-t-app" />}
          Start
        </button>
        <button
          type="button"
          aria-pressed={pasting}
          className={quietBtn}
          onClick={() => {
            setPasting((v) => !v);
            setError(null);
          }}
        >
          {pasting ? "Upload a PDF instead" : "Paste text instead"}
        </button>
      </div>

      <p className="text-[12px] leading-relaxed text-faint">
        Your resume will use this tool&apos;s layout, not the layout of the file you upload.
      </p>
    </section>
  );
}
