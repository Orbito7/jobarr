// Tiny async-data hook: runs a fetcher, tracks loading/error/data, and exposes
// reload(). Abort-aware so rapid filter changes don't race. This is the "one
// small data-fetching helper" — hand-rolled, zero dependencies.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

interface State<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

export function useAsync<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
): State<T> & { reload: () => void; refresh: (signal?: AbortSignal) => Promise<void> } {
  const [state, setState] = useState<State<T>>({
    data: null,
    error: null,
    loading: true,
  });
  const [nonce, setNonce] = useState(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  // Quiet refetch for polling: no loading flag, no error state (a failure throws so the
  // poller can back off), and the data object is kept when nothing changed.
  const refresh = useCallback(async (signal?: AbortSignal) => {
    const data = await fetcherRef.current(signal ?? new AbortController().signal);
    if (signal?.aborted) return;
    setState((s) =>
      s.data !== null && JSON.stringify(s.data) === JSON.stringify(data) ? s : { data, error: null, loading: false },
    );
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    let live = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    fetcherRef
      .current(ctrl.signal)
      .then((data) => {
        if (live) setState({ data, error: null, loading: false });
      })
      .catch((err) => {
        if (ctrl.signal.aborted || !live) return;
        const msg = err instanceof ApiError ? err.message : "Something went wrong.";
        setState((s) => ({ ...s, error: msg, loading: false }));
      });
    return () => {
      live = false;
      ctrl.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  return { ...state, reload, refresh };
}
