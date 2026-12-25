import type { ComponentProps, MouseEvent } from "react";
import { useSyncExternalStore } from "react";

const CHANGED = "newcomer:navigate";

function subscribe(tell: () => void) {
  window.addEventListener("popstate", tell);
  window.addEventListener(CHANGED, tell);
  return () => {
    window.removeEventListener("popstate", tell);
    window.removeEventListener(CHANGED, tell);
  };
}

export const useAddress = () => useSyncExternalStore(subscribe, () => window.location.pathname + window.location.search);

export function navigate(to: string, { replace = false } = {}) {
  if (replace) window.history.replaceState(null, "", to);
  else window.history.pushState(null, "", to);
  window.dispatchEvent(new Event(CHANGED));
  if (!replace) window.scrollTo(0, 0);
}

export function Link({ href, onClick, children, ...rest }: ComponentProps<"a"> & { href: string }) {
  const follow = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(href);
  };
  return <a href={href} onClick={follow} {...rest}>{children}</a>;
}

export type Route =
  | { page: "overview" | "new" | "history" | "system" | "missing" }
  | { page: "live"; job: string }
  | { page: "investigation"; id: string }
  | { page: "repair"; id: string; candidate: string };

/** Where to watch a job. Until its first event is saved, it has no investigation. */
export const jobAddress = (job: { id: string; investigation_id: string | null }) =>
  job.investigation_id ? `/investigations/${job.investigation_id}` : `/live/${job.id}`;

export function parseRoute(address: string): Route {
  const parts = (address.split("?")[0] ?? "").split("/").filter(Boolean);
  const [first, id, third, candidate] = parts;
  if (!first) return { page: "overview" };
  if (parts.length === 1 && (first === "new" || first === "history" || first === "system")) return { page: first };
  if (first === "live" && id && parts.length === 2) return { page: "live", job: id };
  if (first === "investigations" && id) {
    if (parts.length === 2) return { page: "investigation", id };
    if (parts.length === 4 && third === "repairs" && candidate) return { page: "repair", id, candidate };
  }
  return { page: "missing" };
}
