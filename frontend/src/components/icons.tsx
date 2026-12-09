// Inline SVGs, one consistent 1.5 stroke. No icon dependency, no emoji.
import type { SVGProps } from "react";

type P = SVGProps<SVGSVGElement>;
const base = (p: P) => ({
  width: 16,
  height: 16,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.5,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  ...p,
});

export const Search = (p: P) => (
  <svg {...base(p)}>
    <circle cx="11" cy="11" r="7" />
    <path d="m20 20-3.2-3.2" />
  </svg>
);

export const Star = (p: P) => (
  <svg {...base(p)}>
    <path d="M12 4.5l2.1 4.6 5 .5-3.8 3.4 1.1 4.9L12 15.9 7.6 18.4l1.1-4.9L4.9 9.6l5-.5z" />
  </svg>
);

export const Check = (p: P) => (
  <svg {...base(p)}>
    <path d="M4.5 12.5l4.5 4.5L19.5 6.5" />
  </svg>
);

export const XMark = (p: P) => (
  <svg {...base(p)}>
    <path d="M6 6l12 12M18 6L6 18" />
  </svg>
);

export const External = (p: P) => (
  <svg {...base(p)}>
    <path d="M14 5h5v5" />
    <path d="M19 5l-8 8" />
    <path d="M18 13.5V18a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 18V9a1.5 1.5 0 0 1 1.5-1.5H12" />
  </svg>
);

export const Copy = (p: P) => (
  <svg {...base(p)}>
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path d="M6 15H5a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 5 3h8.5A1.5 1.5 0 0 1 15 4.5V6" />
  </svg>
);

export const Wand = (p: P) => (
  <svg {...base(p)}>
    <path d="M5 19l9-9" />
    <path d="M13.5 5.5l1 1" />
    <path d="M17 4l.6 1.4L19 6l-1.4.6L17 8l-.6-1.4L15 6l1.4-.6z" />
    <path d="M6.5 3.5l.4 1 1 .4-1 .4-.4 1-.4-1-1-.4 1-.4z" />
  </svg>
);

export const Sort = (p: P) => (
  <svg {...base(p)}>
    <path d="M8 4v16M8 20l-3-3M8 20l3-3" />
    <path d="M16 20V4M16 4l-3 3M16 4l3 3" opacity="0.45" />
  </svg>
);

export const Alert = (p: P) => (
  <svg {...base(p)}>
    <path d="M12 4.5l8 14.5H4z" />
    <path d="M12 10v4M12 16.5v.5" />
  </svg>
);

export const House = (p: P) => (
  <svg {...base(p)}>
    <path d="M4 11l8-6.5 8 6.5" />
    <path d="M6 9.5V19h12V9.5" />
  </svg>
);

export const Briefcase = (p: P) => (
  <svg {...base(p)}>
    <rect x="3.5" y="8" width="17" height="11" rx="2" />
    <path d="M9 8V6.5A1.5 1.5 0 0 1 10.5 5h3A1.5 1.5 0 0 1 15 6.5V8" />
    <path d="M3.5 12.5h17" />
  </svg>
);

export const Rows = (p: P) => (
  <svg {...base(p)}>
    <rect x="4" y="5" width="16" height="4.5" rx="1.2" />
    <rect x="4" y="14.5" width="16" height="4.5" rx="1.2" />
  </svg>
);

export const Inbox = (p: P) => (
  <svg {...base(p)}>
    <path d="M4 13.5 6 6.5A2 2 0 0 1 7.9 5h8.2A2 2 0 0 1 18 6.5l2 7" />
    <path d="M4 13.5H8a1 1 0 0 1 1 .8 3 3 0 0 0 6 0 1 1 0 0 1 1-.8h4" />
    <path d="M4 13.5V18a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 20 18v-4.5" />
  </svg>
);

export const Bolt = (p: P) => (
  <svg {...base(p)}>
    <path d="M13 3 5.5 13.5H11L10 21l7.5-10.5H12z" />
  </svg>
);

export const Play = (p: P) => (
  <svg {...base(p)}>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M10.5 8.8v6.4l5-3.2z" />
  </svg>
);

export const FileDoc = (p: P) => (
  <svg {...base(p)}>
    <path d="M14 3.5H7.5A1.5 1.5 0 0 0 6 5v14a1.5 1.5 0 0 0 1.5 1.5h9A1.5 1.5 0 0 0 18 19V7.5z" />
    <path d="M14 3.5v4h4M9 12.5h6M9 16h6" />
  </svg>
);

export const ChevronLeft = (p: P) => (
  <svg {...base(p)}>
    <path d="M14.5 6 8.5 12l6 6" />
  </svg>
);

export const ChevronRight = (p: P) => (
  <svg {...base(p)}>
    <path d="M9.5 6l6 6-6 6" />
  </svg>
);

export const Bookmark = (p: P) => (
  <svg {...base(p)}>
    <path d="M7 4.5h10a.5.5 0 0 1 .5.5v15l-5.5-3.6L6.5 20V5a.5.5 0 0 1 .5-.5z" />
  </svg>
);

export const Grip = (p: P) => (
  <svg {...base(p)}>
    <path d="M9 6h.01M9 12h.01M9 18h.01M15 6h.01M15 12h.01M15 18h.01" strokeWidth={2.5} />
  </svg>
);

export const Plus = (p: P) => (
  <svg {...base(p)}>
    <path d="M12 5v14M5 12h14" />
  </svg>
);

export const More = (p: P) => (
  <svg {...base(p)}>
    <circle cx="5" cy="12" r="1.2" fill="currentColor" />
    <circle cx="12" cy="12" r="1.2" fill="currentColor" />
    <circle cx="19" cy="12" r="1.2" fill="currentColor" />
  </svg>
);

export const ChevronDown = (p: P) => (
  <svg {...base(p)}>
    <path d="M6 9.5l6 6 6-6" />
  </svg>
);

export const Dots = (p: P) => (
  <svg {...base(p)}>
    <circle cx="6" cy="12" r="1.1" fill="currentColor" />
    <circle cx="12" cy="12" r="1.1" fill="currentColor" />
    <circle cx="18" cy="12" r="1.1" fill="currentColor" />
  </svg>
);

export const Gear = (p: P) => (
  <svg {...base(p)}>
    <circle cx="12" cy="12" r="3" />
    <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
  </svg>
);

export const Brain = (p: P) => (
  <svg {...base(p)}>
    <path d="M9.5 4.5a2.5 2.5 0 0 0-2.5 2.5v.2A2.8 2.8 0 0 0 5 10a2.8 2.8 0 0 0 1 2.2A3 3 0 0 0 7.5 17 2.5 2.5 0 0 0 12 18.5V6a1.5 1.5 0 0 0-2.5-1.5z" />
    <path d="M14.5 4.5A2.5 2.5 0 0 1 17 7v.2A2.8 2.8 0 0 1 19 10a2.8 2.8 0 0 1-1 2.2 3 3 0 0 1-1.5 4.8A2.5 2.5 0 0 1 12 18.5" />
  </svg>
);

/** Jobarr logo mark (the folded J). Green body, fold in the current text colour so it reads on dark and light. */
export const LogoMark = (p: P) => (
  <svg width={20} height={20} viewBox="34 24 60 80" aria-hidden="true" {...p}>
    <path d="M 36 74 L 54 74 A 10 10 0 0 0 74 74 L 74 96 A 28 28 0 0 1 64 102 A 28 28 0 0 1 36 74 Z" fill="#2c9d6b" />
    <path d="M 74 42 L 92 42 L 92 74 A 28 28 0 0 1 64 102 C 72 98 74 88 74 74 Z" fill="#4cc38a" />
    <path d="M 37 26 L 81 26 L 92 42 L 92 49 C 89 45 85 44 79 44 L 48 44 Z" fill="currentColor" />
  </svg>
);
