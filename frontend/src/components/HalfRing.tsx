// Half-donut gauge: one arc segment per part, in order, left to right. Plain SVG.

export interface RingPart {
  key: string;
  label: string;
  count: number;
  color: string;
}

const CX = 110;
const CY = 106;
const RO = 100;
const RI = 70;
const GAP = 0.028; // radians between segments

function arc(a0: number, a1: number): string {
  const p = (r: number, a: number) => [CX + r * Math.sin(a), CY - r * Math.cos(a)].map((n) => n.toFixed(2));
  const large = a1 - a0 > Math.PI ? 1 : 0;
  const [x0, y0] = p(RO, a0);
  const [x1, y1] = p(RO, a1);
  const [x2, y2] = p(RI, a1);
  const [x3, y3] = p(RI, a0);
  return `M${x0},${y0}A${RO},${RO} 0 ${large} 1 ${x1},${y1}L${x2},${y2}A${RI},${RI} 0 ${large} 0 ${x3},${y3}Z`;
}

export function HalfRing({ parts, total, label }: { parts: RingPart[]; total: number; label: string }) {
  const segs: { key: string; d: string; color: string }[] = [];
  let a = -Math.PI / 2;
  const shown = parts.filter((p) => p.count > 0);
  for (const part of shown) {
    const b = a + (part.count / total) * Math.PI;
    const g = shown.length > 1 ? GAP / 2 : 0;
    segs.push({ key: part.key, d: arc(a + g, b - g), color: part.color });
    a = b;
  }
  const summary = parts.map((p) => `${p.label} ${p.count}`).join(", ");
  return (
    <div className="relative mx-auto w-full max-w-[220px]">
      <svg viewBox="0 0 220 110" className="block h-auto w-full" role="img" aria-label={`${total} ${label}: ${summary}`}>
        {total === 0 ? (
          <path d={arc(-Math.PI / 2, Math.PI / 2)} fill="var(--color-line-soft)" />
        ) : (
          segs.map((s) => <path key={s.key} d={s.d} fill={s.color} />)
        )}
      </svg>
      <div className="absolute inset-x-0 bottom-0 text-center leading-tight" aria-hidden="true">
        <span className="tnum block text-[24px] font-semibold tracking-[-0.02em] text-ink">{total}</span>
        <span className="text-[12px] text-faint">{label}</span>
      </div>
    </div>
  );
}
