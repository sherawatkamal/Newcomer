import { useCallback, useEffect, useState } from "react";

export class ApiError extends Error {
  readonly status: number;
  readonly fields: Record<string, string>;
  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "The server doesn't answer. Is newcomer serve still running?");
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const problem = (body ?? {}) as { error?: string; fields?: Record<string, string> };
    throw new ApiError(response.status, problem.error ?? `The server answered with ${response.status}.`, problem.fields);
  }
  return body as T;
}

export const get = <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal: signal ?? null });

export const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export interface Loaded<T> { data: T | null; error: ApiError | null; reload: () => void }

/** Loads again whenever `version` changes, and keeps showing the old data until then. */
export function useGet<T>(path: string | null, version: string | number = 0, delay = 0): Loaded<T> {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: ApiError | null }>({
    path, data: null, error: null,
  });
  const [again, setAgain] = useState(0);
  useEffect(() => {
    if (path === null) return;
    const control = new AbortController();
    const timer = setTimeout(() => {
      get<T>(path, control.signal).then(
        (data) => setState({ path, data, error: null }),
        (error: unknown) => {
          if (control.signal.aborted) return;
          const problem = error instanceof ApiError ? error : new ApiError(0, String(error));
          setState((old) => ({ path, data: old.path === path ? old.data : null, error: problem }));
        },
      );
    }, delay);
    return () => { clearTimeout(timer); control.abort(); };
  }, [path, version, again, delay]);
  const reload = useCallback(() => setAgain((count) => count + 1), []);
  const fits = state.path === path;
  return { data: fits ? state.data : null, error: fits ? state.error : null, reload };
}

export const investigationUrl = (id: string) => `/api/investigations/${encodeURIComponent(id)}`;
