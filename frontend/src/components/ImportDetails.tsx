// The "Your details" block on the review of an imported resume. The form is filled from the
// draft's details; leaving a field saves them to the draft (the PDF is checked again), and
// Approve sends them along so the resume and the Profile are saved together.
import { useEffect, useRef, useState } from "react";
import type { ProfileData, ResumeDraft } from "../lib/types";
import { api, ApiError } from "../lib/api";
import { Field, LinkList, MAX_LINKS, formatPhone, inputCls, newLink, type LinkItem } from "./DetailsFields";

interface DetailsForm {
  full_name: string;
  short_name: string;
  email: string;
  phone: string;
  signoff: string;
  links: LinkItem[];
}

const SHOWN = ["full_name", "short_name", "email", "phone", "links"];

const toForm = (d: ProfileData | null): DetailsForm => ({
  full_name: d?.full_name ?? "",
  short_name: d?.short_name ?? "",
  email: d?.email ?? "",
  phone: d?.phone ?? "",
  signoff: d?.signoff ?? "",
  links: (d?.links ?? []).slice(0, MAX_LINKS).map(newLink),
});

/** What goes to the server. The file-name short name follows the full name unless it's untouched. */
function toBody(f: DetailsForm, original: ProfileData | null): ProfileData {
  const short = f.short_name.trim();
  // a changed name with an untouched file-name short form: let the server derive it again
  const stale = f.full_name.trim() !== (original?.full_name ?? "") && short === (original?.short_name ?? "");
  return {
    full_name: f.full_name.trim(),
    short_name: stale ? "" : short,
    email: f.email.trim(),
    phone: formatPhone(f.phone),
    signoff: f.signoff,
    links: f.links.map((l) => l.v.trim()).filter(Boolean),
  };
}

export interface ImportDetailsState {
  form: DetailsForm | null;
  setForm: (f: DetailsForm) => void;
  /** An error that belongs under one field ("" = the block as a whole). */
  error: { field: string; text: string } | null;
  setError: (e: { field: string; text: string } | null) => void;
  /** Leaving a field: save the details when they changed. */
  flush: () => void;
  /** The details as Approve should send them (always the latest typed). */
  body: () => ProfileData | null;
  /** A save is queued or running. */
  busy: () => boolean;
}

/** Holds the details form for an import draft. `active` is false when there is nothing to edit
 *  (not an import, or its drafting failed and left no content). */
export function useImportDetails(
  draft: ResumeDraft | null,
  active: boolean,
  setDraft: (d: ResumeDraft) => void,
): ImportDetailsState {
  const [form, setFormState] = useState<DetailsForm | null>(null);
  const [error, setError] = useState<{ field: string; text: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [putting, setPutting] = useState(false);
  const formRef = useRef<DetailsForm | null>(null);
  const original = useRef<ProfileData | null>(null); // the details as last stored on the draft
  const seen = useRef<number | null>(null); // the draft the form was filled from
  const synced = useRef(""); // JSON of what the draft holds
  const attempted = useRef(""); // JSON of the last thing sent, good or bad
  formRef.current = form;
  const busyRef = useRef(false);
  busyRef.current = pending || putting;

  const draftId = draft?.id ?? null;
  useEffect(() => {
    if (!draft || !active || seen.current === draft.id) return;
    seen.current = draft.id;
    original.current = draft.details;
    const f = toForm(draft.details);
    setFormState(f);
    synced.current = JSON.stringify(toBody(f, draft.details));
    attempted.current = synced.current;
    setError(null);
    setPending(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftId, active]);

  const status = draft?.status;
  useEffect(() => {
    if (!pending || putting || draftId == null || !formRef.current) return;
    if (status !== "ready" && status !== "failed") return; // wait for the check that is running
    const sentForm = formRef.current;
    const sent = toBody(sentForm, original.current);
    const key = JSON.stringify(sent);
    if (key === synced.current || key === attempted.current) {
      setPending(false);
      return;
    }
    attempted.current = key;
    setPutting(true);
    api
      .resumeDetails(draftId, sent)
      .then((r) => {
        setError(null);
        const before = original.current;
        original.current = r.draft.details;
        synced.current = JSON.stringify(toBody(toForm(r.draft.details), r.draft.details));
        // show the server's tidied values, unless more was typed meanwhile
        const cur = formRef.current;
        if (cur && JSON.stringify(toBody(cur, before)) === key) {
          const d = r.draft.details;
          setFormState({
            ...cur,
            full_name: d?.full_name ?? cur.full_name,
            short_name: d?.short_name ?? cur.short_name,
            email: d?.email ?? cur.email,
            phone: d?.phone ?? cur.phone,
            links: (d?.links ?? []).slice(0, MAX_LINKS).map((v, i) => ({ id: cur.links[i]?.id ?? newLink("").id, v })),
          });
        }
        setDraft(r.draft);
        setPending(JSON.stringify(toBody(formRef.current!, original.current)) !== synced.current);
      })
      .catch((e) => {
        const field = e instanceof ApiError ? ((e.body as { field?: string } | undefined)?.field ?? "") : "";
        setError({ field, text: e instanceof ApiError ? e.message : "Couldn't save your details. Check your connection and try again." });
        setPending(false);
      })
      .finally(() => setPutting(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, putting, status, draftId]);

  return {
    form,
    setForm: (f) => {
      setFormState(f);
      setError(null);
    },
    error,
    setError,
    flush: () => setPending(true),
    body: () => (formRef.current ? toBody(formRef.current, original.current) : null),
    busy: () => busyRef.current,
  };
}

export function ImportDetails({ state }: { state: ImportDetailsState }) {
  const { form, setForm, error, flush } = state;
  if (!form) return null;
  const err = (k: string) => (error?.field === k ? error.text : undefined);
  const set = (k: "full_name" | "short_name" | "email" | "phone", v: string) => setForm({ ...form, [k]: v });

  return (
    <section aria-labelledby="your-details" className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4">
      <div className="flex flex-col gap-1">
        <h2 id="your-details" className="text-[15px] font-semibold text-ink">
          Your details
        </h2>
        <p className="text-[13px] text-muted">Claude read these from your resume. They go on every resume and cover letter.</p>
      </div>
      {error && !SHOWN.includes(error.field) && <p className="text-[13px] text-flag-ink">{error.text}</p>}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Full name" error={err("full_name")}>
          <input className={inputCls} value={form.full_name} autoComplete="name" onChange={(e) => set("full_name", e.target.value)} onBlur={flush} />
        </Field>
        <Field label="Name in file names" help="Used in file names, like JordanResumeAcme" error={err("short_name")}>
          <input className={inputCls} value={form.short_name} onChange={(e) => set("short_name", e.target.value)} onBlur={flush} />
        </Field>
        <Field label="Email" error={err("email")}>
          <input className={inputCls} type="email" value={form.email} autoComplete="email" onChange={(e) => set("email", e.target.value)} onBlur={flush} />
        </Field>
        <Field label="Phone" error={err("phone")}>
          <input
            className={inputCls}
            type="tel"
            inputMode="tel"
            value={form.phone}
            autoComplete="tel"
            onChange={(e) => set("phone", e.target.value)}
            onBlur={() => {
              setForm({ ...form, phone: formatPhone(form.phone) });
              flush();
            }}
          />
        </Field>
      </div>
      <LinkList links={form.links} onChange={(links) => setForm({ ...form, links })} error={err("links")} onBlur={flush} />
    </section>
  );
}
