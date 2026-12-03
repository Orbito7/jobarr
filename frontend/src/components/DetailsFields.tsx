// Pieces of the details form that Profile › Details and the resume import review share: the
// labelled field, the phone normaliser, and the link list (drag to reorder with a grip, arrow
// keys on the grip, Add link, Remove, at most three).
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { quietBtn } from "./ui";
import { Grip, Plus, XMark } from "./icons";

export const MAX_LINKS = 3; // the backend allows at most this many (jobarr/profile.py)

export interface LinkItem {
  id: number;
  v: string;
}

let nextLinkId = 1;
export const newLink = (v: string): LinkItem => ({ id: nextLinkId++, v });

export const inputCls =
  "h-11 w-full rounded-md border border-line bg-surface px-3 text-[16px] text-ink placeholder:text-faint transition-colors focus:border-accent/60 focus:outline-none sm:h-9 sm:text-[13px]";
const iconBtn =
  "inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md border border-line text-muted transition-colors hover:bg-elevated hover:text-ink disabled:pointer-events-none disabled:opacity-40 sm:h-9 sm:w-9";

// Mirrors jobarr/profile.py format_phone: a North American number becomes NNN-NNN-NNNN, anything else stays as typed.
export function formatPhone(text: string): string {
  const t = text.trim();
  let digits = t.replace(/\D/g, "");
  if (digits.length === 11 && digits[0] === "1") digits = digits.slice(1);
  if (digits.length === 10 && /^[0-9 +\-().]*$/.test(t) && !/x/i.test(t)) {
    return `${digits.slice(0, 3)}-${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  return t;
}

export function Field({
  label,
  help,
  error,
  children,
}: {
  label: string;
  help?: string;
  error?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-[13px] font-medium text-muted">{label}</span>
      {children}
      {help && !error && <span className="text-[12px] text-faint">{help}</span>}
      {error && <span className="text-[13px] text-flag-ink">{error}</span>}
    </label>
  );
}

/** The links field. Controlled: the owner keeps `links` and gets every change. `onBlur` fires when
 *  a link's input is left, for owners that save as you go. */
export function LinkList({
  links,
  onChange,
  error,
  onBlur,
}: {
  links: LinkItem[];
  onChange: (links: LinkItem[]) => void;
  error?: string;
  onBlur?: () => void;
}) {
  const linksRef = useRef<HTMLFieldSetElement>(null);
  const [focusLink, setFocusLink] = useState<{ target: string; fallback: string } | null>(null);
  const rowRefs = useRef(new Map<number, HTMLElement>());
  // One drag at a time: where each row sat when it began, and where the pointer started.
  const gesture = useRef<{ id: number; from: number; startY: number; tops: number[]; mids: number[]; h: number; minDy: number; maxDy: number } | null>(null);
  const [drag, setDrag] = useState<{ id: number; dy: number; target: number } | null>(null);
  const [live, setLive] = useState("");

  useEffect(() => {
    if (!drag) return;
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      gesture.current = null;
      setDrag(null);
    };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [drag !== null]); // eslint-disable-line react-hooks/exhaustive-deps
  // After a move, add or remove, put focus back by hand: a moved DOM node can drop it.
  useLayoutEffect(() => {
    if (!focusLink) return;
    const find = (t: string) => linksRef.current?.querySelector<HTMLElement>(`[data-focus="${t}"]`);
    const el = find(focusLink.target);
    (el && !(el as HTMLButtonElement).disabled ? el : find(focusLink.fallback))?.focus();
    setFocusLink(null);
  }, [focusLink]);

  const setLink = (id: number, v: string) => onChange(links.map((x) => (x.id === id ? { ...x, v } : x)));
  const addLink = () => {
    if (links.length >= MAX_LINKS) return;
    const l = newLink("");
    onChange([...links, l]);
    setFocusLink({ target: `in-${l.id}`, fallback: "add" });
  };
  const removeLink = (i: number) => {
    const next = links.filter((_, j) => j !== i);
    onChange(next);
    setFocusLink({ target: next[i] ? `in-${next[i].id}` : "add", fallback: "add" });
    onBlur?.();
  };
  const moveTo = (from: number, to: number) => {
    if (from === to) return;
    const next = [...links];
    const [m] = next.splice(from, 1);
    next.splice(to, 0, m);
    onChange(next);
    onBlur?.();
    return m.id;
  };
  const gripKey = (e: React.KeyboardEvent, i: number) => {
    const to = e.key === "ArrowUp" ? i - 1 : e.key === "ArrowDown" ? i + 1 : -1;
    if (to < 0 || to >= links.length) {
      if (e.key === "ArrowUp" || e.key === "ArrowDown") e.preventDefault();
      return;
    }
    e.preventDefault();
    const id = moveTo(i, to);
    setFocusLink({ target: `grip-${id}`, fallback: `in-${id}` });
    setLive(`Link moved to position ${to + 1} of ${links.length}.`);
  };
  const dragStart = (e: React.PointerEvent<HTMLButtonElement>, i: number) => {
    if (e.button !== 0 || gesture.current) return;
    const rects = links.map((l) => rowRefs.current.get(l.id)!.getBoundingClientRect());
    const me = rects[i];
    const gap = rects[i + 1] ? rects[i + 1].top - me.bottom : rects[i - 1] ? me.top - rects[i - 1].bottom : 12;
    gesture.current = {
      id: links[i].id,
      from: i,
      startY: e.clientY,
      tops: rects.map((r) => r.top),
      mids: rects.map((r) => r.top + r.height / 2),
      h: me.height + gap,
      minDy: rects[0].top - me.top,
      maxDy: rects[rects.length - 1].bottom - me.bottom,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
    setDrag({ id: gesture.current.id, dy: 0, target: i });
  };
  const dragMove = (e: React.PointerEvent) => {
    const g = gesture.current;
    if (!g) return;
    const dy = Math.min(g.maxDy, Math.max(g.minDy, e.clientY - g.startY));
    const center = g.mids[g.from] + dy;
    const target = g.mids.filter((m, k) => k !== g.from && m < center).length;
    setDrag({ id: g.id, dy, target });
  };
  const dragEnd = (commit: boolean) => {
    const g = gesture.current;
    gesture.current = null;
    if (g && commit && drag && drag.target !== g.from) {
      moveTo(g.from, drag.target);
      setLive(`Link moved to position ${drag.target + 1} of ${links.length}.`);
    }
    setDrag(null);
  };

  return (
    <fieldset ref={linksRef} className={"flex flex-col gap-3" + (drag ? " cursor-grabbing select-none" : "")}>
      <legend className="mb-1.5 text-[13px] font-medium text-muted">Links</legend>
      {links.map((l, i) => {
        const dragging = drag?.id === l.id;
        let dy = 0;
        if (drag && dragging) dy = drag.dy;
        else if (drag && gesture.current) {
          const f = gesture.current.from;
          if (f < drag.target && i > f && i <= drag.target) dy = -gesture.current.h;
          else if (f > drag.target && i >= drag.target && i < f) dy = gesture.current.h;
        }
        return (
          <div
            key={l.id}
            ref={(el) => {
              if (el) rowRefs.current.set(l.id, el);
              else rowRefs.current.delete(l.id);
            }}
            style={drag ? { transform: `translateY(${dy}px)` } : undefined}
            className={
              "flex flex-col gap-1 rounded-md" +
              (dragging
                ? " relative z-10 border border-line bg-elevated"
                : drag
                  ? " transition-transform duration-150 ease-out motion-reduce:transition-none"
                  : "")
            }
          >
            <div className="flex items-center gap-1">
              <button
                type="button"
                data-focus={`grip-${l.id}`}
                className={iconBtn + " touch-none cursor-grab border-transparent" + (dragging ? " cursor-grabbing" : "")}
                aria-label={`Reorder link ${i + 1}. Use the up and down arrow keys.`}
                title="Drag to reorder"
                onPointerDown={(e) => dragStart(e, i)}
                onPointerMove={dragMove}
                onPointerUp={() => dragEnd(true)}
                onPointerCancel={() => dragEnd(false)}
                onKeyDown={(e) => (e.key === "Escape" && gesture.current ? dragEnd(false) : gripKey(e, i))}
              >
                <Grip width={16} height={16} />
              </button>
              <input
                data-focus={`in-${l.id}`}
                className={inputCls + " min-w-0 flex-1" + (error ? " border-flag/60" : "")}
                aria-label={`Link ${i + 1}`}
                inputMode="url"
                placeholder="https://…"
                value={l.v}
                onChange={(e) => setLink(l.id, e.target.value)}
                onBlur={onBlur}
              />
              <button type="button" className={iconBtn} aria-label={`Remove link ${i + 1}`} title="Remove" onClick={() => removeLink(i)}>
                <XMark width={14} height={14} />
              </button>
            </div>
            {i === 0 && <span className="pl-11 text-[12px] text-faint">Shown first, next to your phone</span>}
          </div>
        );
      })}
      <span className="sr-only" aria-live="polite">{live}</span>
      {error && <span className="text-[13px] text-flag-ink">{error}</span>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <button type="button" data-focus="add" className={quietBtn + " -ml-2.5"} disabled={links.length >= MAX_LINKS} onClick={addLink}>
          <Plus width={14} height={14} />
          Add link
        </button>
        {links.length >= MAX_LINKS && <span className="text-[12px] text-faint">Up to {MAX_LINKS} links.</span>}
      </div>
    </fieldset>
  );
}
