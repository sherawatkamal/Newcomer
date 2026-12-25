import { CircleCheck, CircleMinus } from "lucide-react";
import { Section } from "../components/ui";
import { evaluation, limitations, metrics } from "../config/metrics";
import { repoFile } from "../config/site";

export function Benchmarks() {
  const longest = Math.max(...evaluation.runs.map((run) => run.seconds));
  const source = repoFile(evaluation.source);
  return (
    <Section
      id="benchmarks"
      title="Small numbers, reported in full"
      intro="These are early results on controlled samples. They are not a promise about your project."
    >
      <dl className="grid gap-x-10 gap-y-10 md:grid-cols-3">
        {metrics.map((metric) => (
          <div key={metric.label} className="flex flex-col border-t border-line-strong pt-5">
            <dt className="order-2 mt-2 font-medium">{metric.label}</dt>
            <dd className="display order-1 text-5xl">{metric.value}</dd>
            <dd className="order-3 mt-1 text-sm text-soft">{metric.scope}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-20 grid gap-12 lg:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]">
        <div>
          <h3 className="text-xl font-semibold">Every run of the diagnosis evaluation</h3>
          <p className="mt-2 text-soft">
            One run per repository on <time dateTime={evaluation.date}>{evaluation.date}</time>, with{" "}
            <code className="font-mono text-[0.9em]">{evaluation.model}</code> on {evaluation.machine}. No run was
            repeated or replaced.
          </p>
          <table className="mt-6 w-full text-left text-sm">
            <thead className="text-[13px] text-faint">
              <tr>
                <th scope="col" className="pb-2 font-normal">Repository</th>
                <th scope="col" className="hidden pb-2 pl-4 font-normal sm:table-cell">Experiments</th>
                <th scope="col" className="w-2/5 pb-2 pl-4 font-normal">Time</th>
              </tr>
            </thead>
            <tbody>
              {evaluation.runs.map((run) => {
                const Icon = run.confirmed ? CircleCheck : CircleMinus;
                return (
                  <tr key={run.repo} className="border-t border-line align-top">
                    <th scope="row" className="py-3.5 font-normal">
                      <span className="block font-mono text-[13px]">{run.repo}</span>
                      <span className={`mt-1 flex items-center gap-1.5 text-[13px] font-medium ${run.confirmed ? "text-code" : "text-warn"}`}>
                        <Icon aria-hidden className="size-3.5 shrink-0" /> {run.confirmed ? "Confirmed" : "Not confirmed"}
                      </span>
                      <span className="mt-0.5 block text-[13px] text-soft">{run.note}</span>
                    </th>
                    <td className="hidden py-3.5 pl-4 tabular-nums sm:table-cell">{run.experiments}</td>
                    <td className="py-3.5 pl-4">
                      <div className="flex items-center gap-2.5">
                        <span className="flex-1">
                          <span
                            aria-hidden
                            className={`block h-3 rounded-r ${run.confirmed ? "bg-mark-code" : "bg-mark-warn"}`}
                            style={{ width: `${(run.seconds / longest) * 100}%` }}
                          />
                        </span>
                        <span className="w-12 text-right tabular-nums">{run.seconds} s</span>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div>
          <h3 className="text-xl font-semibold">What these don&rsquo;t show</h3>
          <ul className="mt-4 space-y-4 text-[15px] text-soft">
            {limitations.map((text) => <li key={text} className="border-l border-line-strong pl-4">{text}</li>)}
          </ul>
          {source && (
            <a href={source} className="mt-6 inline-block underline decoration-line-strong underline-offset-4 hover:decoration-ink">
              Read the full evaluation
            </a>
          )}
        </div>
      </div>
    </Section>
  );
}
