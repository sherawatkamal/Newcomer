import { useCallback, useEffect, useState } from "react";
import { send } from "./key";

type Address = `/api/${string}`;

export class ApiError extends Error {
  readonly status: number;
  readonly fields: Record<string, string>;
  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

/** The answer, or an ApiError that says what went wrong. */
async function ask(path: Address, options?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await send(path, options);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "The server doesn't answer. Is newcomer serve still running?");
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const problem = (body ?? {}) as { error?: string; fields?: Record<string, string> };
    throw new ApiError(response.status, problem.error ?? `The server answered with ${response.status}.`, problem.fields);
  }
  return response;
}

async function request<T>(path: Address, options?: RequestInit): Promise<T> {
  return (await ask(path, options)).json() as Promise<T>;
}

export const get = <T>(path: Address, signal?: AbortSignal) => request<T>(path, { signal: signal ?? null });

/** Hands the exact bytes to the browser's downloads. The key is in a header, never in an address. */
export async function download(path: Address, name: string) {
  const url = URL.createObjectURL(await (await ask(path)).blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export const post = <T>(path: Address, body: unknown) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export interface Loaded<T> { data: T | null; error: ApiError | null; reload: () => void }

/** Loads again whenever `version` changes, and keeps showing the old data until then. */
export function useGet<T>(path: Address | null, version: string | number = 0, delay = 0): Loaded<T> {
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

export const investigationUrl = (id: string): Address => `/api/investigations/${encodeURIComponent(id)}`;
