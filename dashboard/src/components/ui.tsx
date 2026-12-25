import type { LucideIcon } from "lucide-react";
import {
  Ban, Circle, CircleAlert, CircleCheck, CircleDashed, CircleHelp, CircleMinus, CircleSlash, CircleX,
  Hourglass, Lightbulb, LoaderCircle, Repeat, ShieldCheck, ShieldX, TriangleAlert,
} from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Link } from "../lib/router";
import type { Status } from "../lib/types";

export const STATUS: Record<Status, { label: string; style: string; Icon: LucideIcon; means: string }> = {
  verified: { label: "Verified", style: "text-code border-code/60 bg-code/15", Icon: ShieldCheck, means: "The failure is gone, and the tests that passed before still pass." },
  target_resolved: { label: "Target resolved", style: "text-warn border-warn/60 bg-warn/10", Icon: CircleAlert, means: "The failing command passes, but it was not shown test by test that nothing else broke. Not verified." },
  rejected: { label: "Rejected", style: "text-fail border-fail/50 bg-fail/10", Icon: ShieldX, means: "The verifier turned the repair down." },
  cause_found: { label: "Cause found", style: "text-model border-model/50 bg-model/10", Icon: Lightbulb, means: "A change that the explanation calls for removed the failure." },
  likely_cause: { label: "Likely cause", style: "text-model border-model/40 border-dashed", Icon: Lightbulb, means: "Observations support an explanation, but no change confirms it." },
  reproduced: { label: "Reproduced", style: "text-ink border-line-strong", Icon: Repeat, means: "The command fails in new containers too." },
  not_reproduced: { label: "Not reproduced", style: "text-soft border-line-strong", Icon: CircleMinus, means: "The failure did not appear in new containers." },
  setup_failed: { label: "Setup failed", style: "text-fail border-fail/50", Icon: CircleX, means: "The failing command was never reached." },
  inconclusive: { label: "Inconclusive", style: "text-soft border-line-strong border-dashed", Icon: CircleHelp, means: "The evidence does not decide it." },
  blocked: { label: "Blocked", style: "text-warn border-warn/50", Icon: Ban, means: "Something that is needed is not available." },
  budget_exhausted: { label: "Budget exhausted", style: "text-warn border-warn/50 border-dashed", Icon: Hourglass, means: "A limit was reached first." },
  cancelled: { label: "Cancelled", style: "text-faint border-line-strong", Icon: CircleSlash, means: "It was stopped." },
  error: { label: "Error", style: "text-fail border-fail/50", Icon: TriangleAlert, means: "Newcomer, Docker or the model broke." },
  running: { label: "Running", style: "text-model border-model/50 bg-model/10", Icon: LoaderCircle, means: "It is running now." },
  unfinished: { label: "Not finished", style: "text-faint border-line-strong border-dashed", Icon: CircleDashed, means: "It has no result: it runs elsewhere, or was killed." },
  unreadable: { label: "Unreadable", style: "text-faint border-line-strong", Icon: CircleHelp, means: "This version can't read it." },
};

export function StatusBadge({ status, large = false }: { status: Status; large?: boolean }) {
  const { label, style, Icon, means } = STATUS[status];
  return (
    <span
      title={means}
      className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded border font-medium tracking-normal [font-stretch:100%] ${large ? "px-3 py-1 text-sm" : "px-2 py-0.5 text-xs"} ${style}`}
    >
      <Icon aria-hidden className={`${large ? "size-4" : "size-3.5"} ${status === "running" ? "animate-spin" : ""}`} />
      {label}
    </span>
  );
}

const TONES = {
  good: { style: "text-code", Icon: CircleCheck },
  bad: { style: "text-fail", Icon: CircleX },
  warn: { style: "text-warn", Icon: CircleAlert },
  quiet: { style: "text-soft", Icon: Circle },
  busy: { style: "text-model", Icon: LoaderCircle },
};
export type Tone = keyof typeof TONES;

/** A small result: always an icon and words, never only a color. */
export function Mark({ tone, children }: { tone: Tone; children: ReactNode }) {
  const { style, Icon } = TONES[tone];
  return (
    <span className={`inline-flex items-center gap-1.5 text-[13px] font-medium ${style}`}>
      <Icon aria-hidden className={`size-3.5 shrink-0 ${tone === "busy" ? "animate-spin" : ""}`} /> {children}
    </span>
  );
}

export function Panel({ title, action, children, flush = false }: {
  title: string; action?: ReactNode; children: ReactNode; flush?: boolean;
}) {
  return (
    <section aria-label={title} className="min-w-0 rounded-lg border border-line bg-panel">
      <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line px-4 py-2">
        <h2 className="text-[15px] font-semibold">{title}</h2>
        {action && <div className="text-[13px] text-soft">{action}</div>}
      </div>
      <div className={flush ? "" : "p-4"}>{children}</div>
    </section>
  );
}

export function PageTitle({ title, intro, action }: { title: ReactNode; intro?: ReactNode; action?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="display text-2xl">{title}</h1>
        {intro && <p className="mt-1.5 max-w-2xl text-sm text-soft">{intro}</p>}
      </div>
      {action}
    </header>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-md border border-dashed border-line-strong px-4 py-6 text-center text-sm text-soft">{children}</p>;
}

export function Problem({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md border border-fail/50 bg-fail/10 px-4 py-3 text-sm">
      <TriangleAlert aria-hidden className="size-4 shrink-0 text-fail" />
      <p className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere]">{children}</p>
      {action}
    </div>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p role="status" className="flex items-center gap-2 py-6 text-sm text-soft"><LoaderCircle aria-hidden className="size-4 animate-spin" /> {what}</p>;
}

const BUTTON = "inline-flex min-h-9 items-center justify-center gap-2 rounded-md px-4 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50";
const LOOKS = {
  primary: `${BUTTON} bg-model text-ground enabled:hover:bg-[#8fb6ff]`,
  secondary: `${BUTTON} border border-line-strong enabled:hover:border-soft enabled:hover:bg-raised`,
  danger: `${BUTTON} border border-fail/60 text-fail enabled:hover:bg-fail/10`,
};

export function Button({ look = "secondary", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { look?: keyof typeof LOOKS }) {
  return <button type="button" className={LOOKS[look]} {...rest} />;
}

export function LinkButton({ href, children }: { href: string; children: ReactNode }) {
  return <Link href={href} className={`${BUTTON} bg-model text-ground hover:bg-[#8fb6ff]`}>{children}</Link>;
}

/** Opens the saved output of a command. */
export function TextButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" onClick={onClick} className="text-[13px] text-model underline decoration-model/40 underline-offset-4 hover:decoration-model">
      {children}
    </button>
  );
}

export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="divide-y divide-line text-sm">
      {rows.map(([term, value]) => (
        <div key={term} className="grid gap-x-4 gap-y-0.5 py-2 first:pt-0 last:pb-0 sm:grid-cols-[8.5rem_1fr]">
          <dt className="text-soft">{term}</dt>
          <dd className="min-w-0 [overflow-wrap:anywhere]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Code({ children }: { children: ReactNode }) {
  return <code className="font-mono text-[13px] [overflow-wrap:anywhere]">{children}</code>;
}

export function Commands({ list, none = "None" }: { list: string[]; none?: string }) {
  if (!list.length) return <span className="text-faint">{none}</span>;
  return <ul className="space-y-1">{list.map((command, index) => <li key={index}><Code>{command}</Code></li>)}</ul>;
}

export function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="space-y-1.5 text-[13px] text-soft">
      {items.map((item) => (
        <li key={item} className="grid grid-cols-[1rem_1fr]"><span aria-hidden className="text-faint">–</span><span className="[overflow-wrap:anywhere]">{item}</span></li>
      ))}
    </ul>
  );
}

/** The Investigation N, from the public website. */
export function Logo() {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg viewBox="4.5 2.9 25 25" fill="none" className="size-6" aria-hidden>
        <path d="M7 7l18 18.5" className="stroke-model" strokeWidth="4.25" strokeLinecap="round" />
        <path d="M7 25.5V7M25 25.5V8" stroke="currentColor" strokeWidth="4.25" strokeLinecap="round" />
        <circle cx="25" cy="7.5" r="4.4" className="fill-code" />
      </svg>
      <span className="text-lg font-semibold tracking-tight [font-stretch:110%]">Newcomer</span>
    </span>
  );
}

