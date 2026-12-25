import type { Change, Expectation } from "./types";

export function duration(seconds: number): string {
  if (seconds < 10) return `${Math.round(seconds * 10) / 10} s`;
  if (seconds < 90) return `${Math.round(seconds)} s`;
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  return hours ? `${hours} h ${minutes} min` : `${minutes} min ${total % 60} s`;
}

export const seconds = (from: string, to: string | number) =>
  Math.max(0, (new Date(to).getTime() - new Date(from).getTime()) / 1000);

export const count = (value: number) => value.toLocaleString("en-US");

export function compact(value: number): string {
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

export const plural = (value: number, one: string, many = `${one}s`) => `${count(value)} ${value === 1 ? one : many}`;

export const dateTime = (at: string) =>
  new Date(at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

export const clock = (at: string) =>
  new Date(at).toLocaleTimeString("en-US", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });

export const words = (name: string) => {
  const text = name.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export function changeText(change: Change): string {
  switch (change.kind) {
    case "edit": return `Edit ${change.path}`;
    case "variable": return `Set ${change.name}=${change.value}`;
    case "package": return `Install ${change.name} ${change.version}`;
    case "runtime": return `Use ${change.language === "node" ? "Node" : "Python"} ${change.version}`;
  }
}

export function expectationText(expected: Expectation): string {
  if (expected.kind === "target") {
    if (expected.result === "passes") return "the failing command passes";
    if (expected.result === "original_failure") return "it still fails in the same way";
    return `it fails differently${expected.error ? `: ${expected.error}` : ""}`;
  }
  const parts = [];
  if (expected.contains) parts.push(`the output contains “${expected.contains}”`);
  if (expected.lacks) parts.push(`the output lacks “${expected.lacks}”`);
  if (expected.exit_code !== null) parts.push(`exit code ${expected.exit_code}`);
  return parts.join(", ");
}
