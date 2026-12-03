// Profile › Details: the name, contact details and links that go on every resume and cover
// letter, and the footer image. A save keeps the previous values so Undo can put them back.
import { useEffect, useRef, useState } from "react";
import type { ProfileData } from "../lib/types";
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
}

const toForm = (p: ProfileData | null): Form => ({
  full_name: p?.full_name ?? "",
  short_name: p?.short_name ?? "",
  email: p?.email ?? "",
  phone: p?.phone ?? "",
  signoff: p?.signoff ?? "",
  links: (p?.links ?? []).slice(0, MAX_LINKS).map(newLink),
});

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

  const set = (k: Exclude<keyof Form, "links">, v: string) => setForm((f) => (f ? { ...f, [k]: v } : f));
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
