// Profile › Details: the name, contact details and links that go on every resume and cover
// letter, and the footer image. A save keeps the previous values so Undo can put them back.
import { useEffect, useRef, useState } from "react";
import type { ProfileData, YesNo, YesNoCap } from "../lib/types";
import { api, ApiError } from "../lib/api";
import { bumpConfig } from "../lib/useConfig";
import { useAsync } from "../lib/useAsync";
import { ErrorState, Loading, Notice, UndoToast, primaryBtn, quietBtn } from "./ui";
import { Field, LinkList, MAX_LINKS, formatPhone, inputCls, newLink, type LinkItem } from "./DetailsFields";

const FOOTER_MAX = 1_000_000;
const FOOTER_REFUSED = "Upload a PNG under 1 MB.";
const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

async function looksLikePng(file: File): Promise<boolean> {
  if (file.size > FOOTER_MAX) return false;
  const head = new Uint8Array(await file.slice(0, 8).arrayBuffer());
  return PNG_SIGNATURE.every((b, i) => head[i] === b);
}

interface Form {
  full_name: string;
  short_name: string;
  email: string;
  phone: string;
  signoff: string;
  links: LinkItem[];
  city: string;
  state: string;
  country: string;
  postal_code: string;
  school: string;
  degree: string;
  school_start: string;
  grad_date: string;
  major: string;
  education_level: string;
  gpa: string;
  start_date: string;
  hear_about: string;
  current_employer: string;
  current_title: string;
  salary_expectation: string;
  years_experience: string;
  notice_period: string;
  pronouns: string;
  onsite_ok: YesNoCap;
  relocate: YesNoCap;
  previously_employed: YesNoCap;
  age_18: YesNoCap;
  non_compete: YesNoCap;
  ai_policy_ack: YesNoCap;
  consent_ack: YesNoCap;
  work_auth_ca: YesNo;
  sponsorship_ca: YesNo;
  work_auth_us: YesNo;
  sponsorship_us: YesNo;
  eeo_default: "" | "decline";
}

const toForm = (p: ProfileData | null): Form => ({
  full_name: p?.full_name ?? "",
  short_name: p?.short_name ?? "",
  email: p?.email ?? "",
  phone: p?.phone ?? "",
  signoff: p?.signoff ?? "",
  links: (p?.links ?? []).slice(0, MAX_LINKS).map(newLink),
  city: p?.city ?? "",
  state: p?.state ?? "",
  country: p?.country ?? "",
  postal_code: p?.postal_code ?? "",
  school: p?.school ?? "",
  degree: p?.degree ?? "",
  school_start: p?.school_start ?? "",
  grad_date: p?.grad_date ?? "",
  major: p?.major ?? "",
  education_level: p?.education_level ?? "",
  gpa: p?.gpa ?? "",
  start_date: p?.start_date ?? "",
  hear_about: p?.hear_about ?? "",
  current_employer: p?.current_employer ?? "",
  current_title: p?.current_title ?? "",
  salary_expectation: p?.salary_expectation ?? "",
  years_experience: p?.years_experience ?? "",
  notice_period: p?.notice_period ?? "",
  pronouns: p?.pronouns ?? "",
  onsite_ok: p?.onsite_ok ?? "",
  relocate: p?.relocate ?? "",
  previously_employed: p?.previously_employed ?? "",
  age_18: p?.age_18 ?? "",
  non_compete: p?.non_compete ?? "",
  ai_policy_ack: p?.ai_policy_ack ?? "",
  consent_ack: p?.consent_ack ?? "",
  work_auth_ca: p?.work_auth_ca ?? "",
  sponsorship_ca: p?.sponsorship_ca ?? "",
  work_auth_us: p?.work_auth_us ?? "",
  sponsorship_us: p?.sponsorship_us ?? "",
  eeo_default: p?.eeo_default ?? "",
});

// A plain <select> (not free text), so a browser's address autofill can never write into it.
function YesNoSelect({ value, onChange }: { value: YesNo; onChange: (v: YesNo) => void }) {
  return (
    <select className={inputCls} value={value} onChange={(e) => onChange(e.target.value as YesNo)} autoComplete="off">
      <option value="">—</option>
      <option value="yes">Yes</option>
      <option value="no">No</option>
    </select>
  );
}

function YesNoCapSelect({ value, onChange }: { value: YesNoCap; onChange: (v: YesNoCap) => void }) {
  return (
    <select className={inputCls} value={value} onChange={(e) => onChange(e.target.value as YesNoCap)} autoComplete="off">
      <option value="">—</option>
      <option value="Yes">Yes</option>
      <option value="No">No</option>
    </select>
  );
}

const subhead = "text-[13px] font-semibold text-ink";

const errMsg = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

export function DetailsPanel() {
  const res = useAsync((signal) => api.profile(signal), []);
  const [form, setForm] = useState<Form | null>(null);
  const [footer, setFooter] = useState(false);
  const [footerVer, setFooterVer] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<{ field: string; text: string } | null>(null);
  const [footerError, setFooterError] = useState<string | null>(null);
  const [footerBusy, setFooterBusy] = useState(false);
  const [toast, setToast] = useState<{ text: string; error?: boolean; undo?: ProfileData; footerUndo?: boolean } | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (res.data) {
      setForm(toForm(res.data.profile));
      setFooter(res.data.footer_image);
    }
  }, [res.data]);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  function show(t: { text: string; error?: boolean; undo?: ProfileData; footerUndo?: boolean }) {
    setToast(t);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast(null), 6000);
  }

  if (res.error) return <ErrorState message={res.error} onRetry={res.reload} />;
  if (!form) return <Loading label="Loading details" />;

  const set = <K extends Exclude<keyof Form, "links">>(k: K, v: Form[K]) => setForm((f) => (f ? { ...f, [k]: v } : f));
  const fieldError = (k: string) => (error?.field === k ? error.text : undefined);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!form || saving) return;
    setSaving(true);
    setError(null);
    try {
      const r = await api.saveProfile({ ...form, links: form.links.map((l) => l.v.trim()).filter(Boolean) });
      setForm(toForm(r.profile));
      bumpConfig();
      show({ text: "Details saved", undo: r.previous ?? undefined });
    } catch (err) {
      const field = err instanceof ApiError ? ((err.body as { field?: string } | undefined)?.field ?? "") : "";
      setError({ field, text: errMsg(err, "Couldn't save. Check your connection and try again.") });
    } finally {
      setSaving(false);
    }
  }

  async function undo() {
    const prev = toast?.undo;
    if (!prev) return;
    setToast(null);
    try {
      const r = await api.saveProfile(prev);
      setForm(toForm(r.profile));
      setError(null);
      bumpConfig();
      show({ text: "Details restored" });
    } catch (err) {
      show({ text: errMsg(err, "Couldn't undo. Try again."), error: true });
    }
  }

  async function footerCall(fn: () => Promise<{ footer_image: boolean }>, done?: string) {
    setFooterBusy(true);
    setFooterError(null);
    try {
      const r = await fn();
      setFooter(r.footer_image);
      setFooterVer((v) => v + 1);
      bumpConfig();
      if (done) show({ text: done, footerUndo: true });
      return true;
    } catch (err) {
      setFooterError(errMsg(err, "Couldn't change the footer image. Check your connection and try again."));
      return false;
    } finally {
      setFooterBusy(false);
    }
  }

  async function undoFooter() {
    setToast(null);
    if (await footerCall(() => api.restoreFooter())) show({ text: "Footer image restored", footerUndo: true });
  }

  async function picked(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!(await looksLikePng(file))) {
      setFooterError(FOOTER_REFUSED);
      return;
    }
    const replacing = footer;
    footerCall(() => api.uploadFooter(file), replacing ? "Footer image replaced" : undefined);
  }

  return (
    <div className="flex flex-col gap-6">
      <p className="text-pretty text-[14px] text-muted">
        Your name and contact details, put on every resume and cover letter.
      </p>

      <form onSubmit={save} noValidate className="flex flex-col gap-4">
        {error && error.field === "" && <Notice tone="error">{error.text}</Notice>}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Full name" error={fieldError("full_name")}>
            <input className={inputCls} value={form.full_name} onChange={(e) => set("full_name", e.target.value)} autoComplete="name" />
          </Field>
          <Field label="Name in file names" help="Used in file names, like JordanResumeAcme" error={fieldError("short_name")}>
            <input className={inputCls} value={form.short_name} onChange={(e) => set("short_name", e.target.value)} />
          </Field>
          <Field label="Email" error={fieldError("email")}>
            <input className={inputCls} type="email" value={form.email} onChange={(e) => set("email", e.target.value)} autoComplete="email" />
          </Field>
          <Field label="Phone" help="Shown on your resume as typed. North American numbers become 555-010-0199 style." error={fieldError("phone")}>
            <input
              className={inputCls}
              type="tel"
              inputMode="tel"
              value={form.phone}
              onChange={(e) => set("phone", e.target.value)}
              onBlur={() => set("phone", formatPhone(form.phone))}
              autoComplete="tel"
            />
          </Field>
        </div>
        <Field label="Line under your name on cover letters" error={fieldError("signoff")}>
          <input className={inputCls} value={form.signoff} onChange={(e) => set("signoff", e.target.value)} />
        </Field>
        <LinkList links={form.links} onChange={(links) => setForm({ ...form, links })} error={fieldError("links")} />
        <section className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4">
          <div className="flex flex-col gap-1">
            <h2 className="text-[15px] font-semibold text-ink">Application form details</h2>
            <p className="text-pretty text-[13px] text-muted">
              Optional. Used to fill application forms. Leave anything blank to answer it yourself.
            </p>
          </div>
          <h3 className={subhead}>Location</h3>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="City" error={fieldError("city")}>
              <input className={inputCls} value={form.city} onChange={(e) => set("city", e.target.value)} autoComplete="address-level2" />
            </Field>
            <Field label="Province / State" error={fieldError("state")}>
              <input className={inputCls} value={form.state} onChange={(e) => set("state", e.target.value)} autoComplete="address-level1" />
            </Field>
            <Field label="Country" error={fieldError("country")}>
              <input className={inputCls} value={form.country} onChange={(e) => set("country", e.target.value)} autoComplete="country-name" />
            </Field>
            <Field label="Postal / ZIP" error={fieldError("postal_code")}>
              <input className={inputCls} value={form.postal_code} onChange={(e) => set("postal_code", e.target.value)} autoComplete="postal-code" />
            </Field>
          </div>
          <h3 className={subhead}>Education</h3>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="School" error={fieldError("school")}>
              <input className={inputCls} value={form.school} onChange={(e) => set("school", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Degree" error={fieldError("degree")}>
              <input className={inputCls} value={form.degree} onChange={(e) => set("degree", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="School start date" help="Like Sep 2022" error={fieldError("school_start")}>
              <input className={inputCls} value={form.school_start} onChange={(e) => set("school_start", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Graduation date" help="Like May 2026" error={fieldError("grad_date")}>
              <input className={inputCls} value={form.grad_date} onChange={(e) => set("grad_date", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Major / Discipline" error={fieldError("major")}>
              <input className={inputCls} value={form.major} onChange={(e) => set("major", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Education level" help="Like Bachelor's, Master's" error={fieldError("education_level")}>
              <input className={inputCls} value={form.education_level} onChange={(e) => set("education_level", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="GPA" help="Like 3.8 / 4.0" error={fieldError("gpa")}>
              <input className={inputCls} value={form.gpa} onChange={(e) => set("gpa", e.target.value)} autoComplete="off" />
            </Field>
          </div>
          <h3 className={subhead}>Availability &amp; source</h3>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Earliest start date" help="Like May 2027" error={fieldError("start_date")}>
              <input className={inputCls} value={form.start_date} onChange={(e) => set("start_date", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="How did you hear about us?" help="Like LinkedIn, Company website" error={fieldError("hear_about")}>
              <input className={inputCls} value={form.hear_about} onChange={(e) => set("hear_about", e.target.value)} autoComplete="off" />
            </Field>
          </div>
          <h3 className={subhead}>Common questions</h3>
          <p className="text-pretty text-[13px] text-muted">
            Answers the extension fills when a form asks. Leave blank to have it stop and ask you.
          </p>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Current employer" error={fieldError("current_employer")}>
              <input className={inputCls} value={form.current_employer} onChange={(e) => set("current_employer", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Current job title" error={fieldError("current_title")}>
              <input className={inputCls} value={form.current_title} onChange={(e) => set("current_title", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Salary expectation" help="Like $25/hr or Open / negotiable" error={fieldError("salary_expectation")}>
              <input className={inputCls} value={form.salary_expectation} onChange={(e) => set("salary_expectation", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Years of experience" error={fieldError("years_experience")}>
              <input className={inputCls} value={form.years_experience} onChange={(e) => set("years_experience", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Notice period" help="Like 2 weeks" error={fieldError("notice_period")}>
              <input className={inputCls} value={form.notice_period} onChange={(e) => set("notice_period", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Pronouns" help="Optional" error={fieldError("pronouns")}>
              <input className={inputCls} value={form.pronouns} onChange={(e) => set("pronouns", e.target.value)} autoComplete="off" />
            </Field>
            <Field label="Open to in-person / hybrid work" error={fieldError("onsite_ok")}>
              <YesNoCapSelect value={form.onsite_ok} onChange={(v) => set("onsite_ok", v)} />
            </Field>
            <Field label="Willing to relocate" error={fieldError("relocate")}>
              <YesNoCapSelect value={form.relocate} onChange={(v) => set("relocate", v)} />
            </Field>
            <Field label="Previously worked at the company you&apos;re applying to" help="Answered per company; Jobarr uses this as the default" error={fieldError("previously_employed")}>
              <YesNoCapSelect value={form.previously_employed} onChange={(v) => set("previously_employed", v)} />
            </Field>
            <Field label="18 or older" error={fieldError("age_18")}>
              <YesNoCapSelect value={form.age_18} onChange={(v) => set("age_18", v)} />
            </Field>
            <Field label="Bound by a non-compete or non-solicit" error={fieldError("non_compete")}>
              <YesNoCapSelect value={form.non_compete} onChange={(v) => set("non_compete", v)} />
            </Field>
            <Field label="Agree to companies&apos; AI-use-in-application policy" error={fieldError("ai_policy_ack")}>
              <YesNoCapSelect value={form.ai_policy_ack} onChange={(v) => set("ai_policy_ack", v)} />
            </Field>
            <Field label="Auto-accept privacy / data-processing consent boxes" error={fieldError("consent_ack")}>
              <YesNoCapSelect value={form.consent_ack} onChange={(v) => set("consent_ack", v)} />
            </Field>
          </div>
          <h3 className={subhead}>Work authorization and sponsorship</h3>
          <div className="flex flex-col gap-4">
            <p className="text-[12px] font-medium uppercase tracking-wide text-faint">Canada</p>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field label="Authorized to work in Canada?" error={fieldError("work_auth_ca")}>
                <YesNoSelect value={form.work_auth_ca} onChange={(v) => set("work_auth_ca", v)} />
              </Field>
              <Field label="Need sponsorship in Canada?" error={fieldError("sponsorship_ca")}>
                <YesNoSelect value={form.sponsorship_ca} onChange={(v) => set("sponsorship_ca", v)} />
              </Field>
            </div>
            <p className="text-[12px] font-medium uppercase tracking-wide text-faint">United States</p>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field label="Authorized to work in the US?" error={fieldError("work_auth_us")}>
                <YesNoSelect value={form.work_auth_us} onChange={(v) => set("work_auth_us", v)} />
              </Field>
              <Field label="Need sponsorship in the US?" error={fieldError("sponsorship_us")}>
                <YesNoSelect value={form.sponsorship_us} onChange={(v) => set("sponsorship_us", v)} />
              </Field>
            </div>
          </div>
          <h3 className={subhead}>Voluntary disclosures</h3>
          <Field label="Voluntary disclosures (EEO)" error={fieldError("eeo_default")}>
            <select
              className={inputCls}
              value={form.eeo_default}
              onChange={(e) => set("eeo_default", e.target.value as "" | "decline")}
              autoComplete="off"
            >
              <option value="">Leave blank</option>
              <option value="decline">Decline to self-identify</option>
            </select>
          </Field>
        </section>
        <div>
          <button type="submit" className={primaryBtn} disabled={saving}>
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </form>

      <section className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-4">
        <div className="flex flex-col gap-1">
          <h2 className="text-[15px] font-semibold text-ink">Footer image</h2>
          <p className="text-pretty text-[13px] text-muted">
            Shown at the bottom of your resume when an application has the footer on.
          </p>
        </div>
        {footer ? (
          <img
            src={`/api/profile/footer?v=${footerVer}`}
            alt="Footer image"
            className="max-h-24 w-fit max-w-full rounded-md border border-line bg-white"
          />
        ) : (
          <p className="text-[13px] text-faint">No footer image</p>
        )}
        <div className="flex items-center gap-1">
          <input ref={fileRef} type="file" accept="image/png" className="hidden" onChange={picked} aria-label="Footer image file" />
          <button type="button" className={footer ? quietBtn : primaryBtn} disabled={footerBusy} onClick={() => fileRef.current?.click()}>
            {footer ? "Replace" : "Upload"}
          </button>
          {footer && (
            <button type="button" className={quietBtn} disabled={footerBusy} onClick={() => footerCall(() => api.removeFooter(), "Footer image removed")}>
              Remove
            </button>
          )}
        </div>
        {footerError && <p className="text-[13px] text-flag-ink">{footerError}</p>}
      </section>

      {toast && <UndoToast text={toast.text} error={toast.error} onUndo={toast.undo ? undo : toast.footerUndo ? undoFooter : undefined} />}
    </div>
  );
}
