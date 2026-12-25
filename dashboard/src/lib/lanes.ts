import type { Sandbox } from "./types";

export interface Placed { sandbox: Sandbox; lane: number; start: number; end: number }

/** Puts each container in the first lane that is free, so that lanes show how many ran at once. */
export function placeSandboxes(sandboxes: Sandbox[], now: number): { placed: Placed[]; lanes: number; from: number; to: number } {
  const times = sandboxes
    .map((sandbox) => {
      const start = new Date(sandbox.started_at).getTime();
      return { sandbox, start, end: Math.max(start, sandbox.ended_at ? new Date(sandbox.ended_at).getTime() : now) };
    })
    .sort((a, b) => a.start - b.start);
  const free: number[] = [];
  const placed = times.map((one) => {
    const found = free.findIndex((until) => until <= one.start);
    const lane = found === -1 ? free.length : found;
    free[lane] = one.end;
    return { ...one, lane };
  });
  const from = Math.min(...times.map((one) => one.start));
  const to = Math.max(...times.map((one) => one.end), from + 1000);
  return { placed, lanes: free.length, from, to };
}
