/** Selected results for the homepage. All of them are on the Benchmarks page. */
import { CircleCheck, CircleMinus } from "lucide-react";
import { useLinks } from "../components/page";
import { ArrowLink, Section } from "../components/ui";
import { evaluation, limitations, metrics } from "../config/metrics";

export function Results() {
  const { to } = useLinks();
  const [main, ...others] = metrics;
  return (
    <Section
      id="results"
      tone="panel"
      title="Measured. Tested. Transparent."
      intro="Early development results on controlled samples, with the runs that didn't work out. They are not a promise about your project."
      action={<ArrowLink href={to("benchmarks")}>All results and limits</ArrowLink>}
    >
      <div className="grid gap-10 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-16">
        {main && (
          <div>
            <p className="display text-7xl md:text-8xl">{main.value}</p>
            <p className="mt-3 text-xl font-medium">{main.label}</p>
            <p className="mt-2 max-w-sm text-[15px] text-soft">{main.scope}</p>
          </div>
        )}
        <div>
          <ul className="grid gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-2">
            {evaluation.runs.map((run) => {
              const Icon = run.validated ? CircleCheck : CircleMinus;
              return (
                <li key={run.repo} className="flex items-center justify-between gap-3 bg-panel px-4 py-3.5">
                  <span className="font-mono text-[13px]">{run.repo}</span>
                  <span className={`flex items-center gap-1.5 text-[13px] font-medium ${run.validated ? "text-code" : "text-warn"}`}>
                    <Icon aria-hidden className="size-4" /> {run.validated ? "Validated" : "Not validated"}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="mt-4 text-sm text-soft">{limitations[0]}</p>
        </div>
      </div>
      <dl className="mt-12 grid gap-8 border-t border-line pt-8 sm:grid-cols-2">
        {others.map((metric) => (
          <div key={metric.label} className="grid grid-cols-[auto_1fr] content-start items-baseline gap-x-5">
            <dd className="display text-3xl">{metric.value}</dd>
            <dt className="font-medium">{metric.label}</dt>
            <dd className="col-start-2 text-sm text-soft">{metric.scope}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}
