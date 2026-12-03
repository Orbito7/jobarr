// Shared low-level UI primitives: chips/toggles, copy button, and the
// loading / empty / error states used across all three pages. CSS transitions
// only — no animation library.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Copy, Check, Alert, ChevronDown, Dots } from "./icons";

// --- filter chip / toggle -------------------------------------------------
export function Chip({
  active,
  onClick,
  children,
  tone = "accent",
  title,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
  tone?: "accent" | "flag";
  title?: string;
}) {
  const on =
    tone === "flag"
      ? "bg-flag-soft text-flag-ink border-flag/40"
      : "bg-accent-soft text-accent-ink border-accent/40";
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      aria-pressed={active}
      className={
        "h-9 rounded-md border px-3 text-[14px] font-medium tracking-tight lg:h-7 lg:px-2 lg:text-[12px] " +
        "transition-colors duration-150 active:scale-[0.97] " +
        (active
          ? on
          : "border-line bg-elevated text-muted hover:text-ink hover:border-raised")
      }
    >
      {children}
    </button>
  );
}

export function FieldLabel({ children }: { children: ReactNode }) {
  return (
    <span className="mr-1 w-full select-none text-[11px] uppercase tracking-[0.08em] text-faint lg:mr-0.5 lg:w-auto">
      {children}
    </span>
  );
}

// --- copy-to-clipboard button --------------------------------------------
/** Copy text. navigator.clipboard only exists on HTTPS/localhost; Jobarr may be
 *  served over plain HTTP on a private network, so fall back to a hidden textarea. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to the textarea path
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

export function CopyButton({
  text,
  label = "Copy",
  className = "",
}: {
  text: string;
  label?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        copyText(text).then((ok) => {
          if (!ok) return;
          setCopied(true);
          window.setTimeout(() => setCopied(false), 2000);
        });
      }}
      className={
        "inline-flex h-7 items-center gap-1.5 rounded-md border border-line bg-elevated " +
        "px-2.5 text-[12px] font-medium text-ink transition-colors duration-150 " +
        "hover:border-raised hover:bg-raised active:scale-[0.98] " +
        className
      }
    >
      {copied ? (
        <Check width={13} height={13} className="text-good" />
      ) : (
        <Copy width={13} height={13} className="text-muted" />
      )}
      {copied ? "Copied" : label}
    </button>
  );
}

// --- loading / empty / error states --------------------------------------
export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2.5 py-16 text-muted">
      <span className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-line border-t-accent" />
      <span className="text-[12px]">{label}…</span>
    </div>
  );
}

export function EmptyState({
  title,
  hint,
  icon,
}: {
  title: string;
  hint?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
      {icon && <div className="mb-1 text-faint">{icon}</div>}
      <p className="text-[13px] font-medium text-ink">{title}</p>
      {hint && <p className="max-w-sm text-[12px] leading-relaxed text-muted">{hint}</p>}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-16 text-center">
      <Alert className="text-flag" width={22} height={22} />
      <p className="max-w-sm text-[13px] text-ink">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="h-7 rounded-md border border-line bg-elevated px-3 text-[12px] font-medium text-ink transition-colors hover:border-raised hover:bg-raised active:scale-[0.98]"
        >
          Try again
        </button>
      )}
    </div>
  );
}

// --- inline notice banner -------------------------------------------------
export function Notice({
  tone,
  children,
}: {
  tone: "warn" | "error" | "info";
  children: ReactNode;
}) {
  const map = {
    warn: "border-warn/30 bg-warn-soft text-warn-ink",
    error: "border-flag/30 bg-flag-soft text-flag-ink",
    info: "border-accent/30 bg-accent-soft text-accent-ink",
  } as const;
  return (
    <div className={"break-words rounded-lg border px-3 py-2 text-[12px] leading-relaxed " + map[tone]}>
      {children}
    </div>
  );
}

// --- popovers ---------------------------------------------------------------
// Close on outside pointer-down and on Escape; give focus back to the trigger.
function useDismiss(open: boolean, close: () => void, refs: React.RefObject<HTMLElement | null>[]) {
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (refs.some((r) => r.current?.contains(e.target as Node))) return;
      close();
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, close, refs]);
}

/** A filter dropdown: a labelled trigger and a panel below it (a bottom sheet
 *  on phones). `active` highlights a filter that differs from its default. */
export function Dropdown({
  label,
  active,
  tall,
  children,
}: {
  label: string;
  active: boolean;
  /** A sheet holding several groups: more height, room between groups. */
  tall?: boolean;
  children: ReactNode;
}) {
  // Rendered into <body>: a blurred/transformed ancestor would otherwise
  // re-anchor the fixed panel (it opened off-screen on phones).
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const open = pos !== null;
  const btn = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const refs = useRef([btn, panel]).current;
  const close = useRef(() => setPos(null)).current;
  useDismiss(open, close, refs);

  function toggle() {
    if (open) return setPos(null);
    const r = btn.current!.getBoundingClientRect();
    setPos({ top: r.bottom + 6, left: Math.min(r.left, window.innerWidth - 300) });
  }

  return (
    <div className="relative shrink-0">
      <button
        ref={btn}
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className={
          "inline-flex h-10 items-center gap-1.5 whitespace-nowrap rounded-md border px-3 text-[13px] font-medium transition-colors sm:h-9 " +
          (active
            ? "border-accent/40 bg-accent-soft text-accent-ink"
            : "border-line bg-elevated text-ink hover:border-raised")
        }
      >
        {label}
        <ChevronDown width={14} height={14} className={open ? "rotate-180" : ""} />
      </button>
      {pos &&
        createPortal(
          <div
            ref={panel}
            style={{ "--dd-top": `${pos.top}px`, "--dd-left": `${pos.left}px` } as React.CSSProperties}
            className={
              "fixed z-50 flex flex-col border border-line bg-raised shadow-xl shadow-black/40 " +
              (tall ? "gap-2.5 p-4 max-h-[80dvh] " : "gap-3 p-3 max-h-[70dvh] ") +
              "inset-x-0 bottom-[var(--bottom-nav)] overflow-y-auto rounded-t-xl " +
              "md:inset-x-auto md:bottom-auto md:left-[var(--dd-left)] md:top-[var(--dd-top)] md:w-72 md:rounded-lg"
            }
          >
            {children}
          </div>,
          document.body,
        )}
    </div>
  );
}

/** A "⋯" row menu, rendered into <body> at the trigger's screen position:
 *  inside the virtualized list's transformed wrapper `fixed` was relative to
 *  that wrapper and the menu opened rows away from its trigger. */
export function RowMenu({
  label,
  items,
}: {
  label: string;
  items: { label: string; onSelect: () => void; active?: boolean }[];
}) {
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const refs = useRef([btn, menu]).current;
  const close = useRef(() => setPos(null)).current;
  useDismiss(pos !== null, close, refs);
  useLayoutEffect(() => {
    if (pos) menu.current?.querySelector("button")?.focus();
  }, [pos]);

  function toggle() {
    if (pos) return setPos(null);
    const r = btn.current!.getBoundingClientRect();
    // Open upward when there's no room below (last rows, above the batch bar).
    const top = r.bottom + 100 > window.innerHeight ? r.top - 92 : r.bottom + 4;
    setPos({ top, right: window.innerWidth - r.right });
  }

  return (
    <>
      <button
        ref={btn}
        type="button"
        onClick={toggle}
        aria-label={label}
        aria-expanded={pos !== null}
        className="grid h-10 w-10 shrink-0 place-items-center rounded-md text-muted transition-colors hover:bg-elevated hover:text-ink sm:h-8 sm:w-8"
      >
        <Dots width={18} height={18} />
      </button>
      {pos &&
        createPortal(
        <div
          ref={menu}
          role="menu"
          style={{ top: pos.top, right: pos.right }}
          className="fixed z-50 flex min-w-40 flex-col rounded-lg border border-line bg-raised p-1 shadow-xl shadow-black/40"
        >
          {items.map((it) => (
            <button
              key={it.label}
              type="button"
              role="menuitem"
              onClick={() => {
                setPos(null);
                it.onSelect();
              }}
              className="flex h-10 items-center gap-2 rounded-md px-3 text-left text-[14px] text-ink hover:bg-elevated sm:h-8 sm:text-[13px]"
            >
              <span className={"h-1.5 w-1.5 rounded-full " + (it.active ? "bg-accent" : "bg-transparent")} aria-hidden />
              {it.label}
            </button>
          ))}
        </div>,
          document.body,
        )}
    </>
  );
}

// --- page header ----------------------------------------------------------
// Every page opens with the same title + one-line description, so moving
// between tabs reads as one app. `aside` holds a page-level control (Home's
// range switch).
export function PageHeader({ title, children, aside }: { title: string; children?: ReactNode; aside?: ReactNode }) {
  return (
    <header className="flex items-start justify-between gap-3">
      <div className="flex min-w-0 flex-col gap-1">
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">{title}</h1>
        {children && <p className="text-pretty text-[14px] text-muted">{children}</p>}
      </div>
      {aside && <div className="shrink-0">{aside}</div>}
    </header>
  );
}

// --- undo toast -----------------------------------------------------------
// The bottom toast after a change, with Undo while there's an event to revert.
// Callers own the 5 s timer.
export function UndoToast({ text, error, onUndo }: { text: string; error?: boolean; onUndo?: () => void }) {
  return (
    <div
      role="status"
      className="fixed inset-x-3 bottom-[calc(var(--bottom-nav)+12px)] z-50 flex h-11 items-center justify-between gap-4 rounded-lg border border-line bg-raised pl-3.5 pr-1.5 text-[13px] text-ink shadow-[0_8px_24px_rgba(0,0,0,0.5)] md:inset-x-auto md:left-[calc(50%+100px)] md:min-w-[300px] md:-translate-x-1/2"
    >
      <span className={"truncate " + (error ? "text-flag-ink" : "")}>{text}</span>
      {onUndo && (
        <button type="button" onClick={onUndo} className="h-8 shrink-0 rounded-md px-2.5 font-semibold text-accent-ink hover:bg-elevated">
          Undo
        </button>
      )}
    </div>
  );
}

// --- shared button looks ---------------------------------------------------
export const primaryBtn =
  "inline-flex h-10 items-center justify-center gap-1.5 rounded-md bg-accent px-4 text-[14px] font-semibold text-app transition-[filter,transform] hover:brightness-110 active:scale-[0.98] disabled:opacity-60 sm:h-9 sm:text-[13px]";
export const quietBtn =
  "inline-flex h-10 items-center gap-1.5 rounded-md px-2.5 text-[13px] text-muted transition-colors hover:bg-elevated hover:text-ink disabled:pointer-events-none disabled:opacity-40 sm:h-9";

// --- switch ------------------------------------------------------------------
/** The bare on/off button, for a row that has its own label. */
export function SwitchButton({
  labelledBy,
  ariaLabel,
  checked,
  disabled,
  onChange,
}: {
  labelledBy?: string;
  ariaLabel?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-labelledby={labelledBy}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={
        "relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition-colors disabled:opacity-60 " +
        (checked ? "border-accent bg-accent" : "border-line bg-elevated")
      }
    >
      <span
        className={
          "absolute top-0.5 h-4 w-4 rounded-full transition-[left] " +
          (checked ? "left-[22px] bg-app" : "left-0.5 bg-muted")
        }
      />
    </button>
  );
}

export function Switch({
  id,
  label,
  help,
  checked,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  help: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1">
        <h2 id={id} className="text-[15px] font-semibold text-ink">{label}</h2>
        <p className="text-pretty text-[13px] text-muted">{help}</p>
      </div>
      <SwitchButton labelledBy={id} checked={checked} disabled={disabled} onChange={onChange} />
    </div>
  );
}
