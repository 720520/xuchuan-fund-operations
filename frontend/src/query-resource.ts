import { useEffect, useState } from "react";
import { api } from "./api";
import { startQueryRequest } from "./query-request";

export type RecordPage<T> = { items: T[]; total: number; limit: number; offset: number };

/** Keep late responses out even when the transport has already resolved at abort. */
export function useQueryResource<T>(path: string | null, revision: number) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string; loading: boolean }>({ path, loading: Boolean(path) });
  useEffect(() => {
    if (!path) { setState({ path, loading: false }); return; }
    setState(previous => ({ path, data: previous.path === path ? previous.data : undefined, loading: true }));
    return startQueryRequest<T>(
      signal => api<T>(path, { signal }),
      data => setState({ path, data, loading: false }),
      error => setState(previous => ({ path, data: previous.path === path ? previous.data : undefined, error: error.message, loading: false })),
    );
  }, [path, revision]);
  return state.path === path ? state : { path, loading: Boolean(path) };
}

export function useDebouncedValue<T>(value: T, delay = 300) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}
