/** Small pieces that several sections share. */
import type { ReactNode } from "react";
import type { Maturity } from "../config/features";
import { site } from "../config/site";

export function Section({ id, title, intro, children }: {
  id?: string;
  title: string;
  intro?: ReactNode;
  children: ReactNode;
}) {
  const headingId = `${id ?? title.toLowerCase().replace(/\W+/g, "-")}-title`;
  return (
    <section id={id} aria-labelledby={headingId} className="border-t border-line py-20 md:py-28">
      <div className="mx-auto max-w-6xl px-5 md:px-8">
        <h2 id={headingId} className="display max-w-3xl text-3xl md:text-[2.6rem]">{title}</h2>
        {intro && <p className="mt-5 max-w-2xl text-lg text-soft">{intro}</p>}
        <div className="mt-12 md:mt-14">{children}</div>
      </div>
    </section>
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

function GitHubMark() {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" className="size-4 shrink-0" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

/** Links to the repository, or says that it isn't public. Never a made-up address. */
export function GitHubLink({ label, variant }: { label: string; variant: "button" | "text" }) {
  const style = variant === "button" ? `${BUTTON} border border-line-strong` : "inline-flex items-center gap-2";
  if (!site.githubUrl) {
    return (
      <span className={`${style} text-soft`}>
        <GitHubMark /> {label} <span className="text-sm text-faint">(not public yet)</span>
      </span>
    );
  }
  return (
    <a href={site.githubUrl} className={`${style} ${variant === "button" ? "hover:border-soft" : "text-soft hover:text-ink"}`}>
      <GitHubMark /> {label}
    </a>
  );
}

export function Logo() {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg viewBox="4 5 23 22" fill="none" className="size-6" aria-hidden>
        <path d="M12 7h11a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H12" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" />
        <path d="M5.5 16H14" className="stroke-model" strokeWidth="2.25" strokeLinecap="round" />
        <circle cx="18.5" cy="16" r="2.75" className="fill-code" />
      </svg>
      <span className="text-lg font-semibold tracking-tight [font-stretch:110%]">{site.name}</span>
    </span>
  );
}
