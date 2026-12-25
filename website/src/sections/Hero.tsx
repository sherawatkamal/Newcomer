import { ArrowDown } from "lucide-react";
import { GitHubLink, MaturityTag, PrimaryLink } from "../components/ui";
import { site } from "../config/site";

export function Hero() {
  return (
    <section aria-labelledby="hero-title" className="mx-auto max-w-6xl px-5 pb-16 pt-16 md:px-8 md:pb-20 md:pt-24">
      <h1 id="hero-title" className="display text-[2.6rem] sm:text-6xl lg:text-[5.25rem]">
        AI debugging. <span className="sm:block">Backed by evidence.</span>
      </h1>
      <div className="mt-9 grid gap-10 lg:grid-cols-[minmax(0,6fr)_minmax(0,6fr)] lg:gap-16">
        <div>
          <p className="max-w-xl text-lg text-soft">
            Newcomer reproduces a failing command in Docker, tests competing explanations in separate
            containers, and checks every repair from scratch. The model runs on your own computer.
          </p>
          <p className="mt-4 text-lg font-medium">Don&rsquo;t guess. Investigate. Verify.</p>
          <div className="mt-8 flex flex-wrap gap-3">
            <PrimaryLink href="#get-started">Get started <ArrowDown aria-hidden className="size-4" /></PrimaryLink>
            <GitHubLink label="View GitHub" variant="button" />
          </div>
        </div>
        <div className="self-end">
          <div className="mb-3 flex flex-wrap items-center gap-3 text-sm text-soft">
            <MaturityTag level={site.publishedToPyPI ? "implemented" : "planned"} />
            {site.publishedToPyPI ? "One command, no install" : "How it will run once it is released"}
          </div>
          <pre className="whitespace-pre-wrap rounded-md border border-line bg-panel px-4 py-3.5 font-mono text-[13px] leading-6 [overflow-wrap:anywhere]">
            <code>{site.plannedCommand}</code>
          </pre>
          {!site.publishedToPyPI && (
            <p className="mt-3 text-sm text-soft">
              Not on PyPI yet, so this doesn&rsquo;t work today.{" "}
              <a href="#get-started" className="text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink">
                Run it from source
              </a>
              .
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
