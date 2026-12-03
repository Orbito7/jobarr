// Fixed-height row virtualization — no library. Renders only the visible window
// (plus overscan) so the jobs table stays instant even at 16k+ rows.
import { useCallback, useEffect, useRef, useState } from "react";

export function useVirtual(count: number, rowHeight: number, overscan = 12) {
  const ref = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewport, setViewport] = useState(0);

  const onScroll = useCallback(() => {
    if (ref.current) setScrollTop(ref.current.scrollTop);
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setViewport(el.clientHeight);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const start = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan);
  const visible = Math.ceil(viewport / rowHeight) + overscan * 2;
  const end = Math.min(count, start + visible);

  return {
    ref,
    onScroll,
    start,
    end,
    offsetY: start * rowHeight,
    totalHeight: count * rowHeight,
  };
}
