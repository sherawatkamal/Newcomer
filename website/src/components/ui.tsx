/** Small pieces that several sections share. */
import { ArrowRight } from "lucide-react";
import type { ReactNode } from "react";
import type { Maturity } from "../config/features";
import { site } from "../config/site";

export const WIDTH = "mx-auto max-w-[78rem] px-5 md:px-8";

/** Text links inside content. */
export const LINK = "underline decoration-line-strong underline-offset-4 transition-colors hover:decoration-ink";

export function Section({ id, title, intro, action, tone = "ground", children }: {
  id: string;
  title: string;
  intro?: ReactNode;
  /** Shown next to the title, for example a link to the full page. */
  action?: ReactNode;
  tone?: "ground" | "panel";
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      aria-labelledby={`${id}-title`}
      className={`border-t border-line py-16 md:py-24 ${tone === "panel" ? "bg-panel" : ""}`}
    >
      <div className={WIDTH}>
        <div className="flex flex-wrap items-end justify-between gap-x-10 gap-y-5">
          <div>
            <h2 id={`${id}-title`} className="display max-w-3xl text-3xl md:text-[2.6rem]">{title}</h2>
            {intro && <p className="mt-4 max-w-2xl text-lg text-soft">{intro}</p>}
          </div>
          {action}
        </div>
        <div className="mt-10 md:mt-12">{children}</div>
      </div>
    </section>
  );
}

/** The top of every page but home. */
export function PageHeader({ title, intro }: { title: string; intro: ReactNode }) {
  return (
    <header className={`${WIDTH} pb-10 pt-12 md:pb-14 md:pt-16`}>
      <h1 className="display max-w-4xl text-4xl md:text-6xl">{title}</h1>
      <p className="mt-5 max-w-2xl text-lg text-soft">{intro}</p>
    </header>
  );
}

export function ArrowLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} className="group inline-flex min-h-11 items-center gap-2 font-medium text-model">
      {children}
      <ArrowRight aria-hidden className="size-4 transition-transform group-hover:translate-x-1" />
    </a>
  );
}

const MATURITY: Record<Maturity, { label: string; style: string }> = {
  implemented: { label: "Implemented", style: "border-code/40 text-code" },
  beta: { label: "Beta", style: "border-model/45 text-model" },
  development: { label: "In development", style: "border-warn/45 text-warn" },
  planned: { label: "Planned", style: "border-line-strong border-dashed text-soft" },
};

export function MaturityTag({ level }: { level: Maturity }) {
  const { label, style } = MATURITY[level];
  return (
    <span className={`inline-block whitespace-nowrap rounded border px-2 py-0.5 text-xs font-medium ${style}`}>
      {label}
    </span>
  );
}

export function ActorKey() {
  return (
    <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-soft">
      <li className="flex items-center gap-2">
        <span aria-hidden className="size-2.5 rounded-full bg-mark-model" /> The model proposes
      </li>
      <li className="flex items-center gap-2">
        <span aria-hidden className="size-2.5 rounded-[2px] bg-mark-code" /> Code executes and decides
      </li>
    </ul>
  );
}

const BUTTON = "inline-flex min-h-11 items-center justify-center gap-2 rounded-md px-5 font-medium transition-colors";

export function PrimaryLink({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} className={`${BUTTON} bg-model text-ground hover:bg-[#8fb6ff]`}>{children}</a>;
}

export function SecondaryLink({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} className={`${BUTTON} border border-line-strong hover:border-soft hover:bg-raised`}>{children}</a>;
}

function GitHubMark() {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" className="size-4 shrink-0" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

/** Links to the repository. Until the source is there, it says so. */
export function GitHubLink({ label }: { label: string }) {
  return (
    <a href={site.githubUrl} className="inline-flex items-center gap-2 text-soft hover:text-ink">
      <GitHubMark /> {label}
      {!site.sourcePublished && <span className="whitespace-nowrap text-sm text-faint">(no source yet)</span>}
    </a>
  );
}

export function Logo() {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg viewBox="4.5 2.9 25 25" fill="none" className="size-6" aria-hidden>
        <path d="M7 7l18 18.5" className="stroke-model" strokeWidth="4.25" strokeLinecap="round" />
        <path d="M7 25.5V7M25 25.5V8" stroke="currentColor" strokeWidth="4.25" strokeLinecap="round" />
        <circle cx="25" cy="7.5" r="4.4" className="fill-code" />
      </svg>
      <span className="text-lg font-semibold tracking-tight [font-stretch:110%]">{site.name}</span>
    </span>
  );
}
